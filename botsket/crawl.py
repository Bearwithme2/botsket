"""Crawl stores' Store APIs into the index, politely: robots.txt first, one request at a time
per store with a pause between them, and nothing kept that the store no longer lists."""

from __future__ import annotations

import json
import sys
import time
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from botsket import db
from botsket.storeapi import (
    HEADERS,
    PER_PAGE,
    ROBOTS_TOKEN,
    StoreAPIError,
    endpoint,
    page_query,
    parse,
    product_list,
    site_endpoint,
    text,
)

MAX_PAGES = 2000  # 200k products; nothing in the US list comes close


def read_stores(path: Path) -> list[str]:
    """One domain or URL per line; # starts a comment."""
    bases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = line.split("#")[0].strip()
        if not entry:
            continue
        if not entry.startswith(("http://", "https://")):
            entry = "https://" + entry
        parsed = urlparse(entry)
        bases.append(f"{parsed.scheme}://{parsed.netloc}")
    return sorted(set(bases))


def robots_allows(c: httpx.Client, base: str) -> bool | None:
    """True or False from robots.txt; None when it cannot be read right now (5xx, timeout),
    which counts as "not now", the way search engines treat it."""
    try:
        resp = c.get(f"{base}/robots.txt")
    except httpx.HTTPError:
        return None
    if resp.status_code >= 500 or resp.status_code == 429:
        return None
    if resp.status_code != 200:
        return True  # no robots.txt: nothing is disallowed
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(resp.text.splitlines())
    return rp.can_fetch(ROBOTS_TOKEN, endpoint(base, "products", page_query(1)))


def get_page(c: httpx.Client, url: str) -> tuple[list[Any], int | None]:
    try:
        resp = c.get(url)
    except httpx.HTTPError as exc:
        raise StoreAPIError(type(exc).__name__) from exc
    items = product_list(resp.status_code, resp.content, resp.headers.get("content-type", ""))
    pages = resp.headers.get("x-wp-totalpages", "")
    return items, int(pages) if pages.isdigit() else None


def site_name(c: httpx.Client, base: str, pretty: bool) -> str:
    try:
        resp = c.get(site_endpoint(base, pretty))
        data = resp.json() if resp.status_code == 200 else {}
    except (httpx.HTTPError, json.JSONDecodeError):
        data = {}
    return text(data.get("name")) if isinstance(data, dict) else ""


def crawl_store(db_path: str, base: str, delay: float, currency: str) -> str:
    domain = urlparse(base).netloc
    conn = db.connect(db_path)
    db.ensure_store(conn, domain, base)
    started = db.now()
    t0 = time.monotonic()

    def pause() -> None:
        time.sleep(delay)

    def failed(detail: str, **fields: object) -> str:
        """Keep what the index has, except prices nobody has confirmed for three weeks."""
        dropped = db.drop_stale(conn, domain, db.STALE_DAYS)
        db.mark_store(conn, domain, crawl_status="failed", crawl_detail=detail, **fields)
        kept = (
            f"dropped {dropped} products not confirmed for {db.STALE_DAYS} days"
            if dropped
            else "kept the previous products"
        )
        return f"{domain}  failed: {detail}, {kept}"

    with httpx.Client(headers=HEADERS, timeout=30.0, follow_redirects=True) as c:
        allowed = robots_allows(c, base)
        if allowed is None:
            return failed("robots.txt unreadable")
        if not allowed:
            dropped = db.drop_products(conn, domain)
            db.mark_store(
                conn, domain, crawl_status="robots", crawl_detail="robots.txt disallows BotsketBot"
            )
            return f"{domain}  robots.txt disallows BotsketBot, dropped {dropped} products"

        pause()
        pretty = True
        try:
            items, pages = get_page(c, endpoint(base, "products", page_query(1), pretty=True))
        except StoreAPIError as first:
            pause()
            pretty = False
            try:
                items, pages = get_page(c, endpoint(base, "products", page_query(1), pretty=False))
            except StoreAPIError:
                return failed(f"Store API: {first}")

        pause()
        name = site_name(c, base, pretty) or domain
        page, kept = 1, 0
        other: dict[str, int] = {}
        while True:
            products = [p for p in (parse(i) for i in items) if p is not None]
            # Multi-currency stores price by visitor location; the server is in Germany, so
            # anything but the market's currency is not what a US shopper pays.
            for p in products:
                if p.currency != currency:
                    other[p.currency or "none"] = other.get(p.currency or "none", 0) + 1
            products = [p for p in products if p.currency == currency]
            db.upsert_products(conn, domain, products, started)
            kept += len(products)
            done = (pages is not None and page >= pages) or len(items) < PER_PAGE
            if done or page >= MAX_PAGES:
                break
            page += 1
            pause()
            url = endpoint(base, "products", page_query(page), pretty)
            try:
                items, pages = get_page(c, url)
            except StoreAPIError:
                time.sleep(max(delay * 5, 1.0))
                try:
                    items, pages = get_page(c, url)
                except StoreAPIError as exc:
                    return failed(f"page {page}: {exc}", name=name)

    dropped = db.drop_unseen(conn, domain, started)
    placeholders = db.drop_placeholder_prices(conn, domain)
    skipped = ", ".join(f"{n} in {cur}" for cur, n in sorted(other.items()))
    db.mark_store(
        conn,
        domain,
        name=name,
        pretty_api=int(pretty),
        crawl_status="ok",
        crawl_detail=f"skipped prices not in {currency}: {skipped}" if skipped else "",
        crawled_at=started,
    )
    return (
        f"{domain}  ok: {kept} products from {page} pages, {dropped} gone, "
        f"{time.monotonic() - t0:.0f}s"
        + (f", skipped {skipped}" if skipped else "")
        + (f", left out {placeholders} with a placeholder price" if placeholders else "")
    )


def run(db_path: str, stores_file: Path, delay: float, workers: int, currency: str = "USD") -> int:
    bases = read_stores(stores_file)
    db.connect(db_path).close()  # create the schema before the threads race for it
    print(
        f"crawling {len(bases)} stores, {workers} at a time, {delay}s between requests",
        file=sys.stderr,
    )

    def one(base: str) -> str:
        try:
            return crawl_store(db_path, base, delay, currency)
        except Exception as exc:  # one broken store must not stop the run
            return f"{urlparse(base).netloc}  error: {type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for line in pool.map(one, bases):
            print(line, flush=True)
    stores, products, _ = db.totals(db.connect(db_path))
    print(f"index: {stores} stores, {products} products", flush=True)
    return 0
