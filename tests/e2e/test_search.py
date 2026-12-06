"""End to end: crawl fake stores with the real CLI, import verdicts, run the server, and use it
the way an agent does (JSON API, MCP) and the way a person does (pages)."""

from __future__ import annotations

import asyncio
import csv
import os
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp import Client, StdioServerParameters

from tests.e2e.fixture_stores import FakeStore, product

UA_TOKEN = "BotsketBot"


@dataclass
class World:
    wax: FakeStore
    quilt: FakeStore
    private: FakeStore
    db: Path
    stores_file: Path
    site: str
    crawl_output: str
    env: dict[str, str]


def cli(env: dict[str, str], *args: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "botsket", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def age_prices(db: Path, days: int) -> None:
    """Pretend the crawl happened some days ago, so get_offer asks the store again."""
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE products SET checked_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{days} days",),
        )


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    tmp = tmp_path_factory.mktemp("botsket")
    wax = FakeStore(
        "Wick &amp; Wax Supply",
        [
            product(
                1,
                "Tealight Wicks- 1.5&#8243; TL-21 (100)",
                756,
                sku="PC0205",
                categories=("Wicks",),
            ),
            product(2, "Cotton Candle Wick Spool", 1299, categories=("Wicks",)),
            product(3, "Beeswax Pellets", 1200, max_cents=4500, categories=("Wax",)),
            product(4, "Soy Wax Flakes", 2500, in_stock=False, categories=("Wax",)),
            product(
                5,
                "Aurifil 50wt Thread #6722 Sea Biscuit",
                899,
                brand="Aurifil",
                categories=("Thread",),
            ),
            # shown on the site, not sold there
            product(6, "Showroom Mould", 500, purchasable=False),
            *[
                product(100 + i, f"Fragrance Oil No. {i}", 1000 + i, categories=("Fragrance",))
                for i in range(145)
            ],
        ],
    )
    quilt = FakeStore(
        "Quilt Corner",
        [
            product(
                7,
                "Aurifil 50 wt Thread &#8211; #6722 Sea Biscuit",
                695,
                brand="Aurifil",
                categories=("Thread",),
            ),
            product(8, "Tealight Wicks pack of 50", 500, categories=("Candle making",)),
            # priced for a European visitor: not what a US shopper pays
            product(10, "Tealight Wicks Euro pack", 450, currency="EUR"),
        ],
        pretty=False,
    )
    private = FakeStore(
        "Private Candles",
        [product(9, "Secret Tealight Wicks", 100)],
        robots="User-agent: BotsketBot\nDisallow: /\n",
    )
    stores_file = tmp / "stores.txt"
    stores_file.write_text(
        f"# test stores\n{wax.base}\n{quilt.base}/shop  # a path is ignored\n{private.base}\n",
        encoding="utf-8",
    )
    summary = tmp / "summary.csv"
    with summary.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "host",
                "platform",
                "products",
                "access",
                "blocked_agents",
                "checkout",
                "checkout_problems",
                "checkout_friction",
                "schema_missing",
                "checked_at",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "host": wax.domain,
                "checkout": "clean",
                "access": "open",
                "blocked_agents": "",
                "checked_at": "2026-10-29 20:07 UTC",
            }
        )
        w.writerow(
            {
                "host": quilt.domain,
                "checkout": "cannot finish",
                "access": "partly blocked",
                "blocked_agents": "ChatGPT-User, GPTBot, ClaudeBot",
                "checkout_problems": "Open checkout: bot challenge: 'Just a moment...'",
                "checked_at": "2026-10-29 21:00 UTC",
            }
        )

    db = tmp / "botsket.db"
    port = free_port()
    site = f"http://127.0.0.1:{port}"
    env = {**os.environ, "BOTSKET_DB": str(db), "BOTSKET_SITE": site, "BOTSKET_SALT": "test"}
    crawl_output = cli(env, "crawl", str(stores_file), "--delay", "0", "--workers", "3")
    assert "2 verdicts" in cli(env, "verdicts", str(summary))

    server = subprocess.Popen(
        [sys.executable, "-m", "botsket", "serve", "--port", str(port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for _ in range(100):
        try:
            if httpx.get(site + "/", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        server.kill()
        raise RuntimeError(server.stdout.read() if server.stdout else "server did not start")
    yield World(wax, quilt, private, db, stores_file, site, crawl_output, env)
    server.terminate()
    server.wait(timeout=10)
    for store in (wax, quilt, private):
        store.stop()


def api(world: World, path: str, **params: Any) -> Any:
    resp = httpx.get(world.site + path, params=params, timeout=30)
    return resp.status_code, resp.json()


def names(offers: list[dict[str, Any]]) -> list[str]:
    return [o["name"] for o in offers]


# --- crawling -----------------------------------------------------------------------------


def test_crawl_reads_every_page_and_respects_robots(world: World) -> None:
    out = world.crawl_output
    assert f"{world.wax.domain}  ok: 150 products from 2 pages" in out
    assert f"{world.quilt.domain}  ok: 2 products from 1 pages" in out
    assert "skipped 1 in EUR" in out
    assert f"{world.private.domain}  robots.txt disallows BotsketBot" in out
    assert "index: 2 stores, 152 products" in out


def test_crawler_identifies_itself_and_reads_robots_first(world: World) -> None:
    for store in (world.wax, world.quilt, world.private):
        assert store.requests[0][0] == "/robots.txt"
        assert all(UA_TOKEN in ua for _, ua in store.requests)
    # robots.txt said no: nothing else was fetched
    assert [path for path, _ in world.private.requests] == ["/robots.txt"]


# --- JSON API -------------------------------------------------------------------------------


def test_search_finds_offers_across_stores_with_verdicts(world: World) -> None:
    status, data = api(world, "/api/search", q="tealight wicks")
    assert status == 200
    by_store: dict[str, dict[str, Any]] = {}
    for o in data["offers"]:  # best match per store comes first
        by_store.setdefault(o["store"]["domain"], o)
    assert set(by_store) == {world.wax.domain, world.quilt.domain}
    wax = by_store[world.wax.domain]
    assert wax["name"] == "Tealight Wicks- 1.5″ TL-21 (100)"
    assert wax["price"] == 7.56 and wax["currency"] == "USD" and wax["in_stock"] is True
    assert wax["url"] == f"{world.wax.base}/product/p1/?utm_source=botsket&utm_medium=agent"
    assert wax["sku"] == "PC0205" and wax["categories"] == ["Wicks"]
    assert wax["store"]["name"] == "Wick & Wax Supply"
    assert wax["store"]["agent_checkout"] == "clean"
    assert by_store[world.quilt.domain]["store"]["agent_checkout"] == "cannot finish"
    assert "Secret Tealight Wicks" not in names(data["offers"])


def test_variable_products_give_a_price_range(world: World) -> None:
    _, data = api(world, "/api/search", q="beeswax")
    assert data["offers"][0]["price"] == 12.0
    assert data["offers"][0]["price_max"] == 45.0


def test_products_the_store_does_not_sell_are_left_out(world: World) -> None:
    _, data = api(world, "/api/search", q="showroom mould", in_stock_only="false")
    assert data["offers"] == []


def test_filters_price_stock_checkout_and_sort(world: World) -> None:
    _, data = api(world, "/api/search", q="aurifil thread", max_price=7)
    assert names(data["offers"]) == ["Aurifil 50 wt Thread – #6722 Sea Biscuit"]

    _, data = api(world, "/api/search", q="aurifil thread", sort="price")
    assert [o["price"] for o in data["offers"]] == [6.95, 8.99]

    _, data = api(world, "/api/search", q="aurifil", agent_checkout="not_blocked")
    assert [o["store"]["domain"] for o in data["offers"]] == [world.wax.domain]

    _, data = api(world, "/api/search", q="soy wax")
    assert "Soy Wax Flakes" not in names(data["offers"])
    _, data = api(world, "/api/search", q="soy wax", in_stock_only="false")
    assert "Soy Wax Flakes" in names(data["offers"])


def test_one_store_cannot_fill_the_results(world: World) -> None:
    _, data = api(world, "/api/search", q="fragrance oil", limit=10)
    assert len(data["offers"]) == 3
    _, data = api(world, "/api/search", q="fragrance oil", limit=10, store=world.wax.domain)
    assert len(data["offers"]) == 10


def test_any_word_fallback_and_bad_input(world: World) -> None:
    _, data = api(world, "/api/search", q="yellow beeswax pellets")
    assert names(data["offers"]) == ["Beeswax Pellets"]
    assert data["offers"][0]["matched_all_words"] is False
    # No unicorn in the index: beeswax alone is not what was asked for.
    _, data = api(world, "/api/search", q="beeswax unicorn")
    assert data["offers"] == []
    _, data = api(world, "/api/search", q="beeswax pellets")
    assert data["offers"][0]["matched_all_words"] is True
    assert api(world, "/api/search")[0] == 400
    assert api(world, "/api/search", q="wax", sort="cheapest")[0] == 400
    assert api(world, "/api/search", q="wax", max_price="ten")[0] == 400
    assert api(world, "/api/search", q="wax", max_price="nan")[0] == 400


def test_store_api(world: World) -> None:
    status, data = api(world, f"/api/stores/{world.quilt.domain}")
    assert status == 200
    assert data["name"] == "Quilt Corner" and data["products"] == 2
    assert data["agent_checkout"] == "cannot finish"
    assert data["agent_checkout_note"] == "Open checkout: bot challenge: 'Just a moment...'"
    assert data["blocks_agents"] == ["ChatGPT-User"]
    assert api(world, f"/api/stores/{world.private.domain}")[0] == 404
    _, data = api(world, "/api/stores")
    assert len(data["stores"]) == 2


# --- MCP -----------------------------------------------------------------------------------


def test_mcp_tools(world: World) -> None:
    async def run() -> None:
        async with Client(world.site + "/mcp") as client:
            listed = (await client.list_tools()).tools
            assert {t.name for t in listed} == {"search_products", "get_offer", "get_store"}
            # ChatGPT review wants all three hints as explicit booleans on every tool.
            for t in listed:
                hints = t.annotations.model_dump(by_alias=True) if t.annotations else {}
                assert hints.get("readOnlyHint") is True, t.name
                assert hints.get("destructiveHint") is False, t.name
                assert hints.get("openWorldHint") is (t.name == "get_offer"), t.name
                # Claude's connector directory wants a title on every tool.
                assert t.title, t.name
                assert hints.get("title") == t.title, t.name

            found = await client.call_tool("search_products", {"query": "aurifil", "limit": 5})
            assert not found.is_error
            offers = (found.structured_content or {})["offers"]
            assert {o["store"]["domain"] for o in offers} == {world.wax.domain, world.quilt.domain}

            store = await client.call_tool("get_store", {"domain": world.wax.domain})
            assert (store.structured_content or {})["agent_checkout"] == "clean"

            missing = await client.call_tool("get_offer", {"offer_id": "nowhere.com/1"})
            assert missing.is_error

    asyncio.run(run())


def test_mcp_refuses_a_request_body_over_the_cap(world: World) -> None:
    padding = "a" * 200_000
    resp = httpx.post(
        world.site + "/mcp",
        headers={"Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"padding": padding}},
        timeout=30,
    )
    assert resp.status_code == 413 and "64 KB" in resp.json()["error"]["message"]

    # The server is still there for a request of ordinary size.
    resp = httpx.post(
        world.site + "/mcp",
        headers={"Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        timeout=30,
    )
    assert resp.status_code == 200


# --- live price check -----------------------------------------------------------------------


def test_get_offer_rechecks_the_store_when_the_price_is_old(world: World) -> None:
    world.wax.products[1]["prices"]["price"] = "799"
    age_prices(world.db, 3)
    before = len(world.wax.requests)

    status, offer = api(world, f"/api/offers/{world.wax.domain}/1")
    assert status == 200
    assert offer["price"] == 7.99 and offer["live"] is True
    assert world.wax.requests[before][0].startswith("/wp-json/wc/store/v1/products/1?")
    assert UA_TOKEN in world.wax.requests[before][1]

    # Fresh now: the next ask is served without bothering the store.
    _, again = api(world, f"/api/offers/{world.wax.domain}/1")
    assert again["price"] == 7.99 and again["live"] is False
    assert len(world.wax.requests) == before + 1

    # And search shows the corrected price.
    _, data = api(world, "/api/search", q="tealight", store=world.wax.domain)
    assert data["offers"][0]["price"] == 7.99


def test_get_offer_on_a_rest_route_store_and_a_removed_product(world: World) -> None:
    age_prices(world.db, 3)
    world.quilt.products[8]["is_in_stock"] = False
    _, offer = api(world, f"/api/offers/{world.quilt.domain}/8")
    assert offer["in_stock"] is False and offer["live"] is True

    del world.quilt.products[7]
    status, data = api(world, f"/api/offers/{world.quilt.domain}/7")
    assert status == 404 and "no longer sold" in data["error"]
    _, data = api(world, "/api/search", q="aurifil", store=world.quilt.domain)
    assert data["offers"] == []


def test_get_offer_keeps_the_usd_price_when_the_store_answers_in_another_currency(
    world: World,
) -> None:
    age_prices(world.db, 3)
    prices = world.wax.products[2]["prices"]
    prices.update(price="1100", currency_code="EUR")  # what a visitor from Germany is shown
    try:
        status, offer = api(world, f"/api/offers/{world.wax.domain}/2")
    finally:
        prices.update(price="1299", currency_code="USD")
    assert status == 200
    assert offer["price"] == 12.99 and offer["currency"] == "USD" and offer["live"] is False


# --- pages ----------------------------------------------------------------------------------


def page(world: World, path: str) -> tuple[int, str]:
    resp = httpx.get(world.site + path, timeout=30)
    return resp.status_code, resp.text


def test_pages(world: World) -> None:
    status, html = page(world, "/")
    assert status == 200 and f"{world.site}/mcp" in html and "<b>2</b>stores" in html

    _, html = page(world, f"/stores/{world.wax.domain}")
    assert "Wick &amp; Wax Supply" in html and 'class="v v-clean"' in html
    assert "Our test agent got from the home page to the card form" in html
    assert "Fragrance" in html  # top categories

    _, html = page(world, "/search?q=tealight")
    assert "noindex" in html and "TL-21" in html and "utm_source=botsket" in html

    _, html = page(world, "/bot")
    assert "BotsketBot/0.1 (+https://botsket.com/bot)" in html
    assert "User-agent: BotsketBot\nDisallow: /" in html

    _, text = page(world, "/llms.txt")
    assert text.startswith("# Botsket") and f"{world.site}/mcp" in text

    _, xml = page(world, "/sitemap.xml")
    assert f"/stores/{world.wax.domain.replace(':', '%3A')}" in xml
    assert world.private.domain.replace(":", "%3A") not in xml

    assert page(world, "/nope")[0] == 404
    assert page(world, f"/stores/{world.private.domain}")[0] == 404
    assert httpx.get(world.site + "/openapi.json").json()["paths"]["/api/search"]
    auth = httpx.get(world.site + "/.well-known/mcp-registry-auth")
    assert auth.status_code == 200 and auth.text.startswith("v=MCPv1; k=ed25519; p=")

    status, html = page(world, "/privacy")
    assert status == 200 and "salted one-way hash" in html and "90 days" in html
    status, html = page(world, "/terms")
    assert status == 200 and "not a party to any purchase" in html
    status, html = page(world, "/support")
    assert status == 200 and f"{world.site}/mcp" in html
    _, html = page(world, "/")
    assert 'href="/privacy"' in html and 'href="/terms"' in html

    token_file = files("botsket") / "static" / "openai-apps-challenge"
    challenge = httpx.get(world.site + "/.well-known/openai-apps-challenge")
    if token_file.is_file():
        assert challenge.status_code == 200
        assert challenge.text == token_file.read_text(encoding="utf-8").strip()
    else:
        assert challenge.status_code == 404


# --- recrawl and usage --------------------------------------------------------------------


def test_recrawl_drops_what_the_store_removed(world: World) -> None:
    del world.wax.products[2]
    world.wax.products[3]["name"] = "Yellow Beeswax Pellets"
    world.private.robots = ""  # the private store now allows us
    out = cli(world.env, "crawl", str(world.stores_file), "--delay", "0")
    assert f"{world.wax.domain}  ok: 149 products from 2 pages, 1 gone" in out
    assert f"{world.private.domain}  ok: 1 products" in out

    _, data = api(world, "/api/search", q="cotton spool")
    assert data["offers"] == []
    _, data = api(world, "/api/search", q="yellow beeswax")
    assert names(data["offers"]) == ["Yellow Beeswax Pellets"]


def test_a_store_that_keeps_failing_loses_prices_nobody_confirmed(world: World) -> None:
    world.quilt.broken = True
    out = cli(world.env, "crawl", str(world.stores_file), "--delay", "0")
    assert f"{world.quilt.domain}  failed: Store API: HTTP" in out
    assert "kept the previous products" in out
    _, data = api(world, "/api/search", q="tealight", store=world.quilt.domain, in_stock_only="0")
    assert names(data["offers"]) == ["Tealight Wicks pack of 50"]

    # Four weeks of failed crawls later the price is too old to show.
    age_prices(world.db, 28)
    out = cli(world.env, "crawl", str(world.stores_file), "--delay", "0")
    assert "dropped 1 products not confirmed for 21 days" in out
    assert f"{world.wax.domain}  ok: 149 products" in out  # a store that answers keeps all
    _, data = api(world, "/api/search", q="tealight", store=world.quilt.domain, in_stock_only="0")
    assert data["offers"] == []

    report = cli(world.env, "report", "--weeks", "1")
    health = report.split("\nIndex: ")[1]
    assert "Stores whose last crawl failed: 1 " in health
    assert f"{world.quilt.domain}" in health and "Store API: HTTP" in health
    assert "Agent-checkout verdicts: tested 2026-10-29 to 2026-10-29" in health


def test_usage_report_counts_api_mcp_and_clients(world: World) -> None:
    # A directory's scanner calls a tool too; it names itself in the request.
    httpx.post(
        world.site + "/mcp",
        headers={"Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "search_products",
                "arguments": {"query": "wax"},
                "_meta": {
                    "io.modelcontextprotocol/clientInfo": {"name": "qamcp", "version": "0.1.0"}
                },
            },
        },
        timeout=30,
    )
    out = cli(world.env, "report", "--weeks", "1")
    week = out.splitlines()[1].split()
    agent_calls, scanner_calls, api_calls = int(week[1]), int(week[2]), int(week[3])
    assert agent_calls == 3 and scanner_calls == 1 and api_calls >= 15
    agents, scanners = out.split("MCP tool calls by agent and week")[1].split(
        "Left out as scanners:"
    )
    scanners = scanners.split("Who fetched pages")[0]
    # the client's own name from the request, not its HTTP library
    assert agents.strip().splitlines()[2:] and "python-httpx" not in agents
    assert "qamcp" not in agents
    assert [line.split() for line in scanners.strip().splitlines()[1:]] == [
        ["qamcp", "0.1.0", "1", "1"]
    ]


def test_usage_report_tells_typed_searches_from_followed_links(world: World) -> None:
    # Crawlers follow the links the site generates; only searches typed into the form count
    # as people.
    def searches() -> tuple[int, int]:
        week = cli(world.env, "report", "--weeks", "1").splitlines()[1].split()
        return int(week[5]), int(week[6])

    typed, linked = searches()
    _, home = page(world, "/")
    link = home.split('<a href="/search?')[1].split('"')[0].replace("&amp;", "&")
    assert "via=link" in link
    page(world, "/search?" + link)
    page(world, "/search?q=wax")
    assert searches() == (typed + 1, linked + 1)


def test_backup_copies_the_usage_records_and_deletes_old_copies(world: World) -> None:
    backups = world.db.parent / "backups"
    backups.mkdir()
    stale = backups / "hits-2020-01-01.db"
    stale.write_bytes(b"")
    with sqlite3.connect(world.db) as conn:
        (total,) = conn.execute("SELECT COUNT(*) FROM hits").fetchone()
        # Within the 90 days the table keeps, but a copy kept 7 days would hold it too long.
        conn.execute(
            """INSERT INTO hits SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-85 days'),
                   channel, action, client, ua, who, own, 'too old for a copy', results
               FROM hits LIMIT 1"""
        )

    out = cli(world.env, "backup-hits", str(backups))
    assert f"{total} hits, 1 old copies deleted" in out and not stale.exists()
    (copy,) = backups.glob("hits-*.db")
    with sqlite3.connect(copy) as conn:
        count, too_old = conn.execute(
            "SELECT COUNT(*), SUM(query = 'too old for a copy') FROM hits"
        ).fetchone()
    assert count == total and too_old == 0

    # Twice on one day: the day's copy is replaced, not doubled.
    cli(world.env, "backup-hits", str(backups))
    assert len(list(backups.iterdir())) == 1


def test_stdio_serves_the_same_tools_from_the_index(world: World) -> None:
    # Directories such as Glama start the server in a container and talk to it over stdio.
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "botsket", "stdio"], env=world.env
    )

    async def run() -> None:
        async with Client(params) as client:
            listed = (await client.list_tools()).tools
            assert {t.name for t in listed} == {"search_products", "get_offer", "get_store"}
            result = await client.call_tool("get_store", {"domain": world.wax.domain})
            assert not result.is_error
            assert world.wax.domain in str(result.structured_content)

    asyncio.run(run())


def test_forget_removes_a_store(world: World) -> None:
    assert "removed" in cli(world.env, "forget", world.private.domain)
    _, data = api(world, "/api/search", q="secret")
    assert data["offers"] == []
