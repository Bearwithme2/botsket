"""The web app: MCP at /mcp, the JSON API under /api, pages for people and browsing agents,
and a hit log that counts who uses it (the measure for the kill rule)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sqlite3
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from botsket import __version__, db, pages
from botsket.storeapi import FIELDS, HEADERS, endpoint, parse
from botsket.verdicts import MEANING

AgentCheckout = Literal["any", "not_blocked", "clean"]
Handler = Callable[[Request], Awaitable[Response]]
LIVE_FRESH_SECONDS = 600  # a live price younger than this is served without asking again
LIVE_GAP_SECONDS = 3.0  # between live requests to one store
PER_STORE = 3  # offers per store in one result list, so one big store can't fill it
MAX_MCP_BODY = 64 * 1024  # a tool call is a few hundred bytes; the hit log reads the whole body
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"

INSTRUCTIONS = """Botsket searches products from independent US online stores (WooCommerce) and
says whether an AI agent can actually check out at each store. Prices are in USD.

Use search_products to find offers. Before recommending or buying one, call get_offer: it
re-checks price and stock with the store and returns price_checked_at. The search index is
refreshed weekly, so search prices can be a few days old.

Each store has agent_checkout:
- clean: our test agent got from the home page to the card form without obstacles.
- friction: it met a popup, cookie banner, CAPTCHA or an unconfirmed step; may or may not work.
- cannot finish: our test agent could not reach the card form. Prefer other stores.
- not tested: unknown.

Products with variants (sizes, colours) give the lowest price as price and the highest as
price_max. url is the store's own product page; Botsket sells nothing.

Results that match every query word come first. When there are too few, offers matching some
of the words follow, with matched_all_words false; treat those as loose matches."""


class StoreRef(BaseModel):
    domain: str
    name: str
    agent_checkout: str
    page: str = Field(description="Botsket page about this store")


class Offer(BaseModel):
    id: str = Field(description="Pass to get_offer: store domain / product id")
    name: str
    price: float = Field(description="Lowest price an agent can pay, USD")
    price_max: float | None = Field(None, description="Highest variant price, when it differs")
    currency: str
    in_stock: bool
    url: str = Field(description="The product page at the store")
    image: str | None = None
    sku: str | None = None
    brand: str | None = None
    categories: list[str]
    store: StoreRef
    price_checked_at: str = Field(description="When the price came from the store (UTC)")
    live: bool = Field(False, description="True when the price was re-checked for this call")
    matched_all_words: bool | None = Field(
        default=None,
        description="In search results: false when the offer matches only some query words",
    )


class SearchResult(BaseModel):
    query: str
    count: int
    offers: list[Offer]


class StoreInfo(BaseModel):
    domain: str
    name: str
    url: str
    products: int
    agent_checkout: str
    agent_checkout_meaning: str
    agent_checkout_note: str
    agent_checkout_tested_at: str | None
    blocks_agents: list[str] = Field(description="Shopping agents the store turns away")
    catalog_crawled_at: str | None
    page: str


class NotFoundError(Exception):
    pass


def tracked(url: str) -> str:
    """The store's link with our source tag, so the visit shows up in the store's analytics."""
    parts = urlsplit(url)
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k not in ("utm_source", "utm_medium")
    ]
    query += [("utm_source", "botsket"), ("utm_medium", "agent")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def ua_class(ua: str) -> str:
    low = ua.lower()
    for token in (
        "ChatGPT-User",
        "Claude-User",
        "Perplexity-User",
        "OAI-SearchBot",
        "Claude-SearchBot",
        "PerplexityBot",
        "GPTBot",
        "ClaudeBot",
        "Googlebot",
        "bingbot",
        "Amazonbot",
        "meta-externalagent",
        "Applebot",
        "BotsketBot",
    ):
        if token.lower() in low:
            return token
    if not ua:
        return "none"
    if low.startswith("mozilla/") and "bot" not in low:
        return "browser"
    return ua.split("/")[0].split(" ")[0][:40]


class App:
    def __init__(self, db_path: str, site: str, salt: str, own_ips: set[str]) -> None:
        self.conn = db.connect(db_path)
        self.site = site.rstrip("/")
        self.salt = salt
        self.own_ips = own_ips
        self.store_locks: dict[str, asyncio.Lock] = {}
        self.store_last: dict[str, float] = {}
        self.pruned_on = ""

    # --- shared by MCP, API and pages ---------------------------------------------------

    def offer(self, row: sqlite3.Row, live: bool = False) -> Offer:
        return Offer(
            id=f"{row['store']}/{row['product_id']}",
            name=row["name"],
            price=row["price"],
            price_max=row["price_max"],
            currency=row["currency"],
            in_stock=bool(row["in_stock"]),
            url=tracked(row["url"]),
            image=row["image"] or None,
            sku=row["sku"] or None,
            brand=row["brand"] or None,
            categories=[c for c in row["categories"].split(" | ") if c],
            store=StoreRef(
                domain=row["store"],
                name=row["store_name"] or row["store"],
                agent_checkout=row["verdict"],
                page=f"{self.site}/stores/{quote(row['store'])}",
            ),
            price_checked_at=row["checked_at"],
            live=live,
        )

    def search(
        self,
        query: str,
        max_price: float | None = None,
        min_price: float | None = None,
        in_stock_only: bool = True,
        agent_checkout: AgentCheckout = "any",
        sort: Literal["relevance", "price"] = "relevance",
        store: str | None = None,
        limit: int = 10,
    ) -> SearchResult:
        return self.search_more(
            query, max_price, min_price, in_stock_only, agent_checkout, sort, store, limit
        )[0]

    def search_more(
        self,
        query: str,
        max_price: float | None = None,
        min_price: float | None = None,
        in_stock_only: bool = True,
        agent_checkout: AgentCheckout = "any",
        sort: Literal["relevance", "price"] = "relevance",
        store: str | None = None,
        limit: int = 10,
    ) -> tuple[SearchResult, list[str]]:
        """The search, plus the stores that had more full matches than PER_STORE lets through."""
        limit = max(1, min(limit, 50))
        words = db.query_words(query)
        wanted = [db.plain(w) for w in words]
        solid = [db.plain(w) for w in words if not db.is_measure(w)]  # what it is, not how big
        head = db.head_word(query)
        head = db.plain(head) if head else None
        offers: list[Offer] = []
        seen: set[str] = set()
        same: set[tuple[str, str, float]] = set()  # a store listing one product twice
        per_store: dict[str, int] = {}
        more: list[str] = []
        kinds: set[str] = set()  # categories of the products that matched every word
        # Products with every word first; if that finds too little, products with some of them.
        tiers: list[Literal["all", "some"]] = ["all", "some"] if len(words) > 1 else ["all"]
        for tier in tiers:
            if not words or len(offers) >= limit:
                break
            rows = db.search(
                self.conn,
                db.fts_query(words, tier == "some"),
                max_price=max_price,
                min_price=min_price,
                in_stock_only=in_stock_only,
                agent_checkout=agent_checkout,
                store=store,
                by_price=sort == "price",
                limit=limit * 6,
            )
            # The index stems words ('wicked' finds 'wicks'), so rank the words the product
            # really has above stem-only matches, and drop partial matches that are stem-only.
            # Among partial matches, the thing being looked for beats its modifiers. When some
            # products matched every word, a partial match has to share a category with one of
            # them: 'tealight wicks' can fill in with other wicks, not a John Wick jacket. When
            # nothing matched every word there is no category to hold on to, so a partial match
            # has to be the thing itself and share at least half the words, numbers and sizes
            # not counted: 'nike air max 90' can fill in with other Air Max shoes, not with an
            # aquarium sump called 'Media-Max 90'.
            scored: list[tuple[tuple[int, int, int, float], sqlite3.Row]] = []
            for row in rows:
                have = db.plain_words(row["name"], row["brand"], row["categories"], row["sku"])
                in_name = db.plain_words(row["name"])
                hits = sum(w in have for w in wanted)
                cats = {db.fold(c) for c in row["categories"].split(" | ") if c}
                if tier == "all":
                    kinds |= cats
                elif hits == 0:
                    continue
                elif kinds:
                    if not kinds & cats:
                        continue
                elif head not in have or sum(w in have for w in solid) * 2 < len(solid):
                    continue
                has_head = int(tier == "some" and head in have)
                named = sum(w in in_name for w in wanted)
                scored.append(((-has_head, -hits, -named, row["rank"]), row))
            if sort != "price":
                scored.sort(key=lambda s: s[0])
            for _, row in scored:
                key = f"{row['store']}/{row['product_id']}"
                twin = (row["store"], db.fold(row["name"]), row["price"])
                if key in seen or twin in same:
                    continue
                same.add(twin)
                if not store and per_store.get(row["store"], 0) >= PER_STORE:
                    if tier == "all" and row["store"] not in more:
                        more.append(row["store"])
                    continue
                seen.add(key)
                per_store[row["store"]] = per_store.get(row["store"], 0) + 1
                offer = self.offer(row)
                offer.matched_all_words = tier == "all"
                offers.append(offer)
                if len(offers) >= limit:
                    break
        return SearchResult(query=query, count=len(offers), offers=offers), more

    async def live_offer(self, offer_id: str) -> Offer:
        domain, _, pid = offer_id.strip().strip("/").rpartition("/")
        if not domain or not pid.isdigit():
            raise NotFoundError(f"offer id should look like 'store.com/123', got {offer_id!r}")
        row = db.product(self.conn, domain, int(pid))
        if row is None:
            raise NotFoundError(f"no offer {offer_id} in the index")
        checked = datetime.strptime(row["checked_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        if (datetime.now(UTC) - checked).total_seconds() < LIVE_FRESH_SECONDS:
            return self.offer(row)

        lock = self.store_locks.setdefault(domain, asyncio.Lock())
        async with lock:
            wait = self.store_last.get(domain, 0.0) + LIVE_GAP_SECONDS - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self.store_last[domain] = time.monotonic()
            url = endpoint(
                row["base_url"], f"products/{pid}", f"_fields={FIELDS}", bool(row["pretty_api"])
            )
            try:
                async with httpx.AsyncClient(
                    headers=HEADERS, timeout=10.0, follow_redirects=True
                ) as c:
                    resp = await c.get(url)
            except httpx.HTTPError:
                return self.offer(row)  # the store is slow or down: the indexed price, dated
        if resp.status_code == 404:
            db.delete_product(self.conn, domain, int(pid))
            raise NotFoundError(f"{offer_id} is no longer sold by {domain}")
        product = None
        if resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
            try:
                product = parse(resp.json())
            except json.JSONDecodeError:
                product = None
        # A store that prices by visitor location answers our server in Germany in another
        # currency; that is not what a US shopper pays, so the indexed price stands.
        if product is None or product.currency != row["currency"]:
            return self.offer(row)
        db.update_live(self.conn, domain, product, db.now())
        fresh = db.product(self.conn, domain, int(pid))
        return self.offer(fresh if fresh is not None else row, live=True)

    def store_info(self, domain: str) -> StoreInfo:
        r = db.store(self.conn, domain.strip().lower().removeprefix("www."))
        if r is None:
            r = db.store(self.conn, domain.strip().lower())
        if r is None:
            raise NotFoundError(f"no store {domain} in the index")
        return StoreInfo(
            domain=r["domain"],
            name=r["name"] or r["domain"],
            url=r["base_url"] + "/",
            products=r["products"],
            agent_checkout=r["verdict"],
            agent_checkout_meaning=MEANING[r["verdict"]],
            agent_checkout_note=r["verdict_note"],
            agent_checkout_tested_at=r["verdict_at"],
            blocks_agents=[a for a in r["blocks_agents"].split(", ") if a],
            catalog_crawled_at=r["crawled_at"],
            page=f"{self.site}/stores/{quote(r['domain'])}",
        )

    def top_categories(self, domain: str) -> list[str]:
        counts: dict[str, int] = {}
        for (cats,) in self.conn.execute(
            "SELECT categories FROM products WHERE store = ? LIMIT 5000", (domain,)
        ):
            for c in cats.split(" | "):
                if c and c.lower() != "uncategorized":
                    counts[c] = counts.get(c, 0) + 1
        return [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:12]]

    # --- hit log ---------------------------------------------------------------------------

    def who(self, scope: Scope) -> tuple[str, str, bool]:
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        ip = scope["client"][0] if scope.get("client") else ""
        digest = hashlib.sha256(f"{self.salt}{ip}".encode()).hexdigest()[:16]
        return headers.get("user-agent", ""), digest, ip in self.own_ips

    def log(
        self,
        scope: Scope,
        channel: str,
        action: str,
        query: str,
        results: int | None,
        client: str | None = None,
    ) -> None:
        ua, digest, own = self.who(scope)
        db.log_hit(
            self.conn, channel, action, client or ua_class(ua), ua, digest, own, query, results
        )
        today = datetime.now(UTC).date().isoformat()
        if today != self.pruned_on:  # the privacy page promises 90 days
            self.pruned_on = today
            db.prune_hits(self.conn, db.HIT_RETENTION_DAYS)


class HitLog:
    """Logs every request. MCP calls are read from the JSON-RPC body (method, tool, arguments,
    client name); API handlers report their result count through scope["state"]."""

    def __init__(self, app: ASGIApp, core: App) -> None:
        self.app = app
        self.core = core

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        if path.rstrip("/") == "/mcp" and scope["method"] == "POST":
            body = b""
            more = True
            while more:
                message = await receive()
                body += message.get("body", b"")
                more = message.get("more_body", False)
                if len(body) > MAX_MCP_BODY:  # stop reading: the rest never reaches memory
                    self.core.log(scope, "mcp", "too large", "", None)
                    error = {"code": -32600, "message": "request body over 64 KB"}
                    refusal = JSONResponse({"jsonrpc": "2.0", "id": None, "error": error}, 413)
                    await refusal(scope, receive, send)
                    return
            self.log_mcp(scope, body)
            sent = False

            async def replay() -> Message:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            await self.app(scope, replay, send)
            return

        scope.setdefault("state", {})
        status = 0

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, capture)
        if path.startswith("/favicon") or path == "/mcp":
            return
        channel = "api" if path.startswith("/api/") else "page"
        query = scope.get("query_string", b"").decode("latin-1")
        results = scope["state"].get("results")
        action = path if status < 400 else f"{path} {status}"
        self.core.log(scope, channel, action, query, results)

    def log_mcp(self, scope: Scope, body: bytes) -> None:
        try:
            data = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.core.log(scope, "mcp", "invalid", "", None)
            return
        for msg in data if isinstance(data, list) else [data]:
            if not isinstance(msg, dict) or "method" not in msg:
                continue
            raw = msg.get("params")
            params: dict[str, Any] = raw if isinstance(raw, dict) else {}
            method = str(msg["method"])
            if method.startswith("notifications/"):
                continue
            # Handshake clients name themselves in initialize; 2026-07-28 clients name
            # themselves in every request's _meta.
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            info = params.get("clientInfo") or (meta or {}).get(CLIENT_INFO_KEY)
            client = None
            if isinstance(info, dict):
                client = f"{info.get('name', '?')} {info.get('version', '')}".strip()[:80]
            if method == "tools/call":
                args = json.dumps(params.get("arguments") or {}, ensure_ascii=False)
                self.core.log(scope, "mcp", str(params.get("name", "?")), args, None, client)
            else:
                self.core.log(scope, "mcp", method, "", None, client)


def _float(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    number = float(value)
    if not math.isfinite(number):  # float() takes 'nan' and 'inf'
        raise ValueError(value)
    return number


def _price(value: str | None) -> float | None:
    try:
        price = float(value or "")
    except ValueError:
        return None
    return price if math.isfinite(price) and price >= 0 else None


def _bool(value: str | None, default: bool) -> bool:
    if value in (None, ""):
        return default
    return value.lower() not in ("0", "false", "no")


def build(db_path: str, site: str, salt: str = "", own_ips: set[str] | None = None) -> ASGIApp:
    server, core = assemble(db_path, site, salt, own_ips)
    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        # A public, read-only server reached through Caddy under its real host name, so the
        # localhost-only DNS-rebinding guard does not apply.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def not_found(scope: Scope, receive: Receive, send: Send) -> None:
        response = HTMLResponse(pages.not_found(core.site, scope["path"]), 404)
        await response(scope, receive, send)

    app.router.default = not_found
    return HitLog(app, core)


def assemble(
    db_path: str, site: str, salt: str = "", own_ips: set[str] | None = None
) -> tuple[MCPServer[Any], App]:
    """The MCP server with its tools and the site's routes, before a transport is chosen."""
    core = App(db_path, site, salt, own_ips or set())
    server: MCPServer[Any] = MCPServer(
        name="botsket",
        title="Botsket",
        description="Product search over independent US stores, with an agent-checkout verdict.",
        instructions=INSTRUCTIONS,
        website_url=core.site + "/",
        version=__version__,
    )

    # Claude's connector directory wants a title on every tool, and its scan reads it from
    # the annotations rather than the tool itself, so it goes in both.
    def read_only(title: str, open_world: bool = False) -> ToolAnnotations:
        return ToolAnnotations(
            title=title, read_only_hint=True, destructive_hint=False, open_world_hint=open_world
        )

    @server.tool(title="Search products", annotations=read_only("Search products"))
    async def search_products(
        query: Annotated[str, Field(description="What to look for, e.g. 'beeswax tealight wicks'")],
        max_price: Annotated[float | None, Field(description="Highest price in USD")] = None,
        min_price: Annotated[float | None, Field(description="Lowest price in USD")] = None,
        in_stock_only: bool = True,
        agent_checkout: Annotated[
            AgentCheckout,
            Field(
                description="'not_blocked' drops stores where our test agent could not reach "
                "the card form; 'clean' keeps only stores where it went through cleanly"
            ),
        ] = "any",
        sort: Literal["relevance", "price"] = "relevance",
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> SearchResult:
        """Search products across independent US stores. At most three offers per store."""
        return core.search(
            query, max_price, min_price, in_stock_only, agent_checkout, sort, None, limit
        )

    # get_offer asks the store itself, so it reaches outside Botsket.
    @server.tool(
        title="Re-check an offer",
        annotations=read_only("Re-check an offer", open_world=True),
    )
    async def get_offer(
        offer_id: Annotated[
            str, Field(description="The id from search_products, e.g. 'candlewic.com/10001660'")
        ],
    ) -> Offer:
        """Re-check one offer's price and stock with the store right now, and return it."""
        try:
            return await core.live_offer(offer_id)
        except NotFoundError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool(title="Look up a store", annotations=read_only("Look up a store"))
    async def get_store(
        domain: Annotated[str, Field(description="Store domain, e.g. 'candlewic.com'")],
    ) -> StoreInfo:
        """What Botsket knows about a store, including whether an AI agent can check out there."""
        try:
            return core.store_info(domain)
        except NotFoundError as exc:
            raise ToolError(str(exc)) from exc

    def get(path: str) -> Callable[[Handler], Handler]:
        """Register a GET route on the MCP app (the SDK's custom_route is untyped)."""

        def register(handler: Handler) -> Handler:
            server.custom_route(path, methods=["GET"])(handler)
            return handler

        return register

    def json_response(
        request: Request,
        model: BaseModel | dict[str, Any],
        status: int = 200,
        results: int | None = None,
    ) -> JSONResponse:
        if results is not None:
            request.state.results = results
        content = model.model_dump(mode="json") if isinstance(model, BaseModel) else model
        return JSONResponse(content, status, headers={"Access-Control-Allow-Origin": "*"})

    @get("/api/search")
    async def api_search(request: Request) -> Response:
        p = request.query_params
        q = p.get("q", "").strip()
        if not q:
            return json_response(request, {"error": "q is required"}, 400)
        checkout = p.get("agent_checkout", "any")
        sort = p.get("sort", "relevance")
        if checkout not in ("any", "not_blocked", "clean") or sort not in ("relevance", "price"):
            return json_response(
                request,
                {"error": "agent_checkout is any|not_blocked|clean, sort is relevance|price"},
                400,
            )
        try:
            result = core.search(
                q,
                _float(p.get("max_price")),
                _float(p.get("min_price")),
                _bool(p.get("in_stock_only"), True),
                checkout,  # type: ignore[arg-type]
                sort,  # type: ignore[arg-type]
                p.get("store") or None,
                int(p.get("limit") or 10),
            )
        except ValueError:
            return json_response(
                request, {"error": "max_price, min_price and limit are numbers"}, 400
            )
        return json_response(request, result, results=result.count)

    @get("/api/offers/{domain}/{product_id:int}")
    async def api_offer(request: Request) -> Response:
        try:
            offer = await core.live_offer(
                f"{request.path_params['domain']}/{request.path_params['product_id']}"
            )
        except NotFoundError as exc:
            return json_response(request, {"error": str(exc)}, 404, results=0)
        return json_response(request, offer, results=1)

    @get("/api/stores")
    async def api_stores(request: Request) -> Response:
        rows = db.listed_stores(core.conn)
        data = {"stores": [core.store_info(r["domain"]).model_dump(mode="json") for r in rows]}
        return json_response(request, data, results=len(rows))

    @get("/api/stores/{domain}")
    async def api_store(request: Request) -> Response:
        try:
            info = core.store_info(request.path_params["domain"])
        except NotFoundError as exc:
            return json_response(request, {"error": str(exc)}, 404, results=0)
        return json_response(request, info, results=1)

    @get("/")
    async def home(request: Request) -> Response:
        stores, products, crawled = db.totals(core.conn)
        return HTMLResponse(pages.home(core.site, stores, products, crawled))

    @get("/search")
    async def search_page(request: Request) -> Response:
        p = request.query_params
        q = p.get("q", "").strip()
        # A page takes whatever a person typed: values that make no sense mean no filter.
        raw_checkout = p.get("agent_checkout", "any")
        checkout = cast(
            AgentCheckout,
            raw_checkout if raw_checkout in ("any", "not_blocked", "clean") else "any",
        )
        sort: Literal["relevance", "price"] = "price" if p.get("sort") == "price" else "relevance"
        filters = pages.Filters(
            max_price=_price(p.get("max_price")),
            agent_checkout=checkout,
            sort=sort,
            in_stock_only=_bool(p.get("in_stock_only"), True),
            store=(p.get("store") or "").strip().lower() or None,
        )
        offers: list[Offer] = []
        more: list[str] = []
        if q:
            result, more = core.search_more(
                q,
                filters.max_price,
                None,
                filters.in_stock_only,
                checkout,
                sort,
                filters.store,
                20,
            )
            offers = result.offers
        row = db.store(core.conn, filters.store) if filters.store else None
        request.state.results = len(offers)
        return HTMLResponse(
            pages.search_page(
                core.site,
                q,
                [o.model_dump(mode="json") for o in offers],
                filters,
                more,
                (row["name"] or row["domain"]) if row else None,
            )
        )

    @get("/stores")
    async def stores_page(request: Request) -> Response:
        return HTMLResponse(pages.stores_page(core.site, db.listed_stores(core.conn)))

    @get("/stores/{domain}")
    async def store_page(request: Request) -> Response:
        domain = request.path_params["domain"].strip().lower()
        row = db.store(core.conn, domain)
        if row is None:
            return HTMLResponse(pages.not_found(core.site, request.url.path), 404)
        return HTMLResponse(pages.store_page(core.site, row, core.top_categories(domain)))

    @get("/bot")
    async def bot_page(request: Request) -> Response:
        return HTMLResponse(pages.bot_page(core.site))

    @get("/privacy")
    async def privacy_page(request: Request) -> Response:
        return HTMLResponse(pages.privacy_page(core.site))

    @get("/terms")
    async def terms_page(request: Request) -> Response:
        return HTMLResponse(pages.terms_page(core.site))

    @get("/support")
    async def support_page(request: Request) -> Response:
        return HTMLResponse(pages.support_page(core.site))

    @get("/review/demo")
    async def review_demo(request: Request) -> Response:
        return HTMLResponse(pages.demo_page(core.site))

    @get("/review/demo.gif")
    async def review_demo_gif(request: Request) -> Response:
        return Response(
            (static / "demo.gif").read_bytes(),
            media_type="image/gif",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @get("/.well-known/openai-apps-challenge")
    async def openai_challenge(request: Request) -> Response:
        # Token from the OpenAI plugin portal's domain verification; served only when present.
        token = static / "openai-apps-challenge"
        if not token.is_file():
            return HTMLResponse(pages.not_found(core.site, request.url.path), 404)
        return PlainTextResponse(token.read_text(encoding="utf-8").strip())

    # Listing claims from MCP directories that read the registry (mcptry, Agent Tools).
    for claim_file in ("mcptry-verify.txt", "agent-tools-verify.txt"):

        @get(f"/.well-known/{claim_file}")
        async def directory_claim(request: Request, name: str = claim_file) -> Response:
            token = static / name
            if not token.is_file():
                return HTMLResponse(pages.not_found(core.site, request.url.path), 404)
            return PlainTextResponse(token.read_text(encoding="utf-8").strip())

    @get("/llms.txt")
    async def llms_txt(request: Request) -> Response:
        stores, products, crawled = db.totals(core.conn)
        return PlainTextResponse(llms(core.site, stores, products, crawled))

    @get("/robots.txt")
    async def robots_txt(request: Request) -> Response:
        return PlainTextResponse(
            f"User-agent: *\nDisallow: /search\nAllow: /\n\nSitemap: {core.site}/sitemap.xml\n"
        )

    @get("/sitemap.xml")
    async def sitemap(request: Request) -> Response:
        urls: list[tuple[str, str | None]] = [
            (f"{core.site}/", None),
            (f"{core.site}/stores", None),
            (f"{core.site}/bot", None),
            (f"{core.site}/privacy", None),
            (f"{core.site}/terms", None),
            (f"{core.site}/support", None),
        ]
        urls += [
            (f"{core.site}/stores/{quote(r['domain'])}", (r["crawled_at"] or "")[:10] or None)
            for r in db.listed_stores(core.conn)
        ]
        body = "".join(
            f"<url><loc>{u}</loc>{f'<lastmod>{m}</lastmod>' if m else ''}</url>" for u, m in urls
        )
        return Response(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>\n',
            media_type="application/xml",
        )

    @get("/openapi.json")
    async def openapi(request: Request) -> Response:
        return JSONResponse(openapi_spec(core.site), headers={"Access-Control-Allow-Origin": "*"})

    static = files("botsket") / "static"

    @get("/favicon.ico")
    async def favicon_ico(request: Request) -> Response:
        return Response(
            (static / "favicon.ico").read_bytes(),
            media_type="image/x-icon",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @get("/favicon.svg")
    async def favicon_svg(request: Request) -> Response:
        return Response(
            (static / "favicon.svg").read_bytes(),
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @get("/.well-known/mcp-registry-auth")
    async def registry_auth(request: Request) -> Response:
        # Public key that proves to the MCP Registry we own the domain (com.botsket/*).
        return PlainTextResponse((static / "mcp-registry-auth").read_text(encoding="utf-8"))

    return server, core


def llms(site: str, stores: int, products: int, crawled: str | None) -> str:
    return f"""# Botsket

> Product search for AI shopping agents over independent US online stores (WooCommerce),
> with a per-store verdict on whether an agent can actually check out.

Index: {stores} stores, {products} products, last full crawl {(crawled or "pending")[:10]}.
Prices are USD. Botsket links to the stores and sells nothing.

## Use it

- MCP (Streamable HTTP, no auth): {site}/mcp
  Tools: search_products, get_offer (re-checks live price and stock), get_store
- Search: GET {site}/api/search?q=WORDS&max_price=20&agent_checkout=not_blocked&sort=price
- One offer, re-checked live: GET {site}/api/offers/STORE_DOMAIN/PRODUCT_ID
- One store: GET {site}/api/stores/STORE_DOMAIN
- All stores: GET {site}/api/stores
- OpenAPI: {site}/openapi.json

Call get_offer (or the offers endpoint) before you recommend or buy: search prices can be a few
days old, the offer call asks the store again.

Offers with matched_all_words false match only part of the query; they come after the full
matches when there are too few of those.

## agent_checkout

- clean: {MEANING["clean"]}
- friction: {MEANING["friction"]}
- cannot finish: {MEANING["cannot finish"]} Prefer other stores.
- not tested: {MEANING["not tested"]}

## Pages

- [Stores]({site}/stores): every store in the index with its verdict
- [Crawler]({site}/bot): what BotsketBot reads and how stores opt out

Operator: {pages.OPERATOR}, {pages.MAIL}
"""


def openapi_spec(site: str) -> dict[str, Any]:
    def param(name: str, kind: str, desc: str, required: bool = False) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": kind}
        return {
            "name": name,
            "in": "query",
            "required": required,
            "description": desc,
            "schema": schema,
        }

    path_domain = {"name": "domain", "in": "path", "required": True, "schema": {"type": "string"}}
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Botsket",
            "version": __version__,
            "description": INSTRUCTIONS,
        },
        "servers": [{"url": site}],
        "paths": {
            "/api/search": {
                "get": {
                    "operationId": "searchProducts",
                    "summary": "Search products across independent US stores",
                    "parameters": [
                        param("q", "string", "What to look for", required=True),
                        param("max_price", "number", "Highest price in USD"),
                        param("min_price", "number", "Lowest price in USD"),
                        param("in_stock_only", "boolean", "Default true"),
                        {
                            **param("agent_checkout", "string", "any | not_blocked | clean"),
                            "schema": {"type": "string", "enum": ["any", "not_blocked", "clean"]},
                        },
                        {
                            **param("sort", "string", "relevance | price"),
                            "schema": {"type": "string", "enum": ["relevance", "price"]},
                        },
                        param("store", "string", "Only this store domain"),
                        param("limit", "integer", "1 to 50, default 10"),
                    ],
                    "responses": {"200": {"description": "Offers, at most three per store"}},
                }
            },
            "/api/offers/{domain}/{product_id}": {
                "get": {
                    "operationId": "getOffer",
                    "summary": "Re-check one offer's price and stock with the store",
                    "parameters": [
                        path_domain,
                        {
                            "name": "product_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "integer"},
                        },
                    ],
                    "responses": {
                        "200": {"description": "The offer"},
                        "404": {"description": "Not in the index or no longer sold"},
                    },
                }
            },
            "/api/stores/{domain}": {
                "get": {
                    "operationId": "getStore",
                    "summary": "A store and whether an AI agent can check out there",
                    "parameters": [path_domain],
                    "responses": {
                        "200": {"description": "The store"},
                        "404": {"description": "Not in the index"},
                    },
                }
            },
        },
    }


def stdio(db_path: str, site: str) -> None:
    """The same tools over stdio, for clients and directories that start the server themselves.
    Nothing is logged: the usage records come from the HTTP middleware only."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    server, _ = assemble(db_path, site)
    server.run("stdio")


def serve(db_path: str, site: str, host: str, port: int, salt: str, own_ips: set[str]) -> None:
    import uvicorn

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    uvicorn.run(
        build(db_path, site, salt, own_ips),
        host=host,
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        log_level="warning",
    )
