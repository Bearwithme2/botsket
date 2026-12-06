"""Fake WooCommerce stores for the e2e tests: robots.txt, the WordPress REST index and the
Store API product routes, each store on its own port, recording every request it gets."""

from __future__ import annotations

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit


def product(
    pid: int,
    name: str,
    cents: int,
    *,
    max_cents: int | None = None,
    in_stock: bool = True,
    sku: str = "",
    categories: tuple[str, ...] = (),
    brand: str = "",
    currency: str = "USD",
    minor_unit: int = 2,
    purchasable: bool = True,
) -> dict[str, Any]:
    """A Store API product as WooCommerce returns it; {base} is filled in when served."""
    return {
        "id": pid,
        "name": name,
        "permalink": "{base}/product/p" + str(pid) + "/",
        "sku": sku,
        "type": "variable" if max_cents else "simple",
        "is_in_stock": in_stock,
        "is_purchasable": purchasable,
        "prices": {
            "price": str(cents),
            "regular_price": str(cents),
            "sale_price": str(cents),
            "price_range": {"min_amount": str(cents), "max_amount": str(max_cents)}
            if max_cents
            else None,
            "currency_code": currency,
            "currency_symbol": "$",
            "currency_minor_unit": minor_unit,
        },
        "categories": [
            {"id": i, "name": c, "slug": c.lower(), "link": "{base}/c/"}
            for i, c in enumerate(categories)
        ],
        "images": [{"id": pid, "src": "{base}/img/" + str(pid) + ".jpg", "thumbnail": ""}],
        "brands": [{"id": 1, "name": brand, "slug": brand.lower()}] if brand else [],
        "attributes": [],
    }


class FakeStore:
    def __init__(
        self, name: str, products: list[dict[str, Any]], robots: str = "", pretty: bool = True
    ) -> None:
        self.name = name
        self.products = {p["id"]: p for p in products}
        self.robots = robots
        self.pretty = pretty
        self.broken = False  # the Store API answers 500, as when a store's plugin falls over
        self.requests: list[tuple[str, str]] = []  # (path?query, user agent)
        store = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                store.requests.append((self.path, self.headers.get("User-Agent", "")))
                status, ctype, body, headers = store.route(self.path)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.domain = self.base.removeprefix("http://")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()

    def served(self, p: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(p).replace("{base}", self.base))  # type: ignore[no-any-return]

    def route(self, raw: str) -> tuple[int, str, bytes, dict[str, str]]:
        url = urlsplit(raw)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/robots.txt":
            if self.robots:
                return 200, "text/plain", self.robots.encode(), {}
            return 404, "text/html", b"not found", {}
        route = None
        if self.pretty and url.path.startswith("/wp-json/"):
            route = url.path.removeprefix("/wp-json")
        elif not self.pretty and url.path == "/" and "rest_route" in q:
            route = q["rest_route"]
        if route is None:
            return 404, "text/html", b"<html>not found</html>", {}
        if route in ("/", ""):
            return 200, "application/json", json.dumps({"name": self.name}).encode(), {}
        if self.broken:
            return 500, "text/html", b"<html>critical error</html>", {}
        if route == "/wc/store/v1/products":
            per_page = int(q.get("per_page", 10))
            page = int(q.get("page", 1))
            items = sorted(self.products.values(), key=lambda p: p["id"])
            chunk = items[(page - 1) * per_page : page * per_page]
            headers = {
                "X-WP-Total": str(len(items)),
                "X-WP-TotalPages": str(max(1, math.ceil(len(items) / per_page))),
            }
            body = json.dumps([self.served(p) for p in chunk]).encode()
            return 200, "application/json; charset=UTF-8", body, headers
        if route.startswith("/wc/store/v1/products/"):
            pid = int(route.rsplit("/", 1)[1])
            if pid not in self.products:
                err = {"code": "woocommerce_rest_product_invalid_id", "data": {"status": 404}}
                return 404, "application/json", json.dumps(err).encode(), {}
            body = json.dumps(self.served(self.products[pid])).encode()
            return 200, "application/json", body, {}
        return 404, "application/json", b'{"code":"rest_no_route"}', {}
