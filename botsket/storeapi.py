"""Read a WooCommerce store's public Store API (/wp-json/wc/store/v1) as BotsketBot."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

UA = "BotsketBot/0.1 (+https://botsket.com/bot)"
ROBOTS_TOKEN = "BotsketBot"
PER_PAGE = 100
# Only what the index keeps; WordPress trims the response to these keys (about half the bytes).
FIELDS = (
    "id,name,permalink,sku,prices,is_in_stock,is_purchasable,type,categories,images,brands,"
    "attributes"
)
HEADERS = {"User-Agent": UA, "Accept": "application/json"}

_TAGS = re.compile(r"<[^>]+>")


class StoreAPIError(Exception):
    """The store answered, but not with what the Store API returns."""


def text(value: object) -> str:
    """Store API strings arrive HTML-escaped (&#8243;) and sometimes with markup."""
    return " ".join(html.unescape(_TAGS.sub(" ", str(value or ""))).split())


def endpoint(base: str, route: str, query: str = "", pretty: bool = True) -> str:
    """Store API URL; stores without pretty permalinks only answer on ?rest_route=."""
    if pretty:
        return f"{base}/wp-json/wc/store/v1/{route}" + (f"?{query}" if query else "")
    return f"{base}/?rest_route=/wc/store/v1/{route}" + (f"&{query}" if query else "")


def site_endpoint(base: str, pretty: bool) -> str:
    """The WordPress REST index, trimmed to the site name."""
    if pretty:
        return f"{base}/wp-json/?_fields=name"
    return f"{base}/?rest_route=/&_fields=name"


def page_query(page: int) -> str:
    # Ordered by id so pages stay stable while the store edits products mid-crawl.
    return f"per_page={PER_PAGE}&page={page}&orderby=id&order=asc&_fields={FIELDS}"


def product_list(status: int, body: bytes, content_type: str) -> list[Any]:
    if status != 200:
        raise StoreAPIError(f"HTTP {status}")
    if "json" not in content_type:
        raise StoreAPIError(f"answered {content_type or 'without a content type'}, not JSON")
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise StoreAPIError("invalid JSON") from exc
    if not isinstance(data, list):
        raise StoreAPIError("not a product list")
    return data


@dataclass(frozen=True)
class Product:
    product_id: int
    name: str
    url: str
    sku: str
    brand: str
    categories: str  # " | " between names
    image: str
    price: float  # lowest price an agent can pay, in currency units
    price_max: float | None  # highest variant price when it differs
    currency: str
    in_stock: bool
    type: str


def _amount(raw: object, minor_unit: int) -> Decimal | None:
    if raw in (None, ""):
        return None
    try:
        return Decimal(str(raw)) / (Decimal(10) ** minor_unit)
    except InvalidOperation:
        return None


def _brand(item: dict[str, Any]) -> str:
    for brand in item.get("brands") or []:
        if isinstance(brand, dict) and brand.get("name"):
            return text(brand["name"])
    for attr in item.get("attributes") or []:
        if isinstance(attr, dict) and str(attr.get("name", "")).strip().lower() == "brand":
            for term in attr.get("terms") or []:
                if isinstance(term, dict) and term.get("name"):
                    return text(term["name"])
    return ""


def parse(item: object) -> Product | None:
    """One Store API product, or None when it has no link, no price an agent could pay, or
    the store says it cannot be bought there (external and catalog-only products)."""
    if not isinstance(item, dict) or item.get("is_purchasable") is False:
        return None
    prices = item.get("prices")
    url = str(item.get("permalink") or "")
    if not isinstance(prices, dict) or not url.startswith(("http://", "https://")):
        return None
    try:
        product_id = int(item["id"])
        # Stores that price in whole dollars send 0, which is not "missing".
        minor = prices.get("currency_minor_unit")
        unit = 2 if minor in (None, "") else int(minor)
    except (KeyError, TypeError, ValueError):
        return None

    low = _amount(prices.get("price"), unit)
    high = None
    price_range = prices.get("price_range")
    if isinstance(price_range, dict):
        low = _amount(price_range.get("min_amount"), unit) or low
        high = _amount(price_range.get("max_amount"), unit)
    if low is None or low <= 0:
        return None

    images = [i for i in item.get("images") or [] if isinstance(i, dict) and i.get("src")]
    categories = [text(c.get("name")) for c in item.get("categories") or [] if isinstance(c, dict)]
    return Product(
        product_id=product_id,
        name=text(item.get("name")),
        url=url,
        sku=text(item.get("sku")),
        brand=_brand(item),
        categories=" | ".join(c for c in categories if c),
        image=str(images[0]["src"]) if images else "",
        price=float(low),
        price_max=float(high) if high is not None and high > low else None,
        currency=str(prices.get("currency_code") or ""),
        in_stock=bool(item.get("is_in_stock")),
        type=str(item.get("type") or ""),
    )
