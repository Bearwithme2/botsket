"""End to end: what a search returns and in which order, and the search page's filters, on a
small catalog built to trip the stemmer, filler words, duplicate listings and one big store."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from tests.e2e.fixture_stores import FakeStore, product
from tests.e2e.test_search import cli, free_port


@dataclass
class Shop:
    candle: FakeStore
    skate: FakeStore
    socks: FakeStore
    site: str


@pytest.fixture(scope="module")
def shop(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Shop]:
    tmp = tmp_path_factory.mktemp("relevance")
    candle = FakeStore(
        "Candle Co",
        [
            product(1, "Tealight Wicks 100 pack", 756, categories=("Wicks",)),
            product(2, "Tealight Wicks 50 pack", 400, categories=("Wicks",)),
            product(3, "Pre-tabbed Tealight Wicks", 600, categories=("Wicks",)),
            product(4, "Tealight Wicks Long", 900, categories=("Wicks",)),
            product(5, "Cotton Wick Spool", 1299, categories=("Wicks",)),
            product(6, "Soy Wax Flakes", 2500, in_stock=False, categories=("Wax",)),
        ],
    )
    skate = FakeStore(
        "Skate Shop",
        [
            # The porter stemmer in the index makes 'wicked' and 'wicks' the same word.
            product(10, "Wicked Wheels", 4000, brand="Wicked", categories=("Wicked",)),
            product(11, "Inline Skate Wheels 4 pack", 3900, categories=("Wheels",)),
            # Some stores price in whole dollars: currency_minor_unit 0, so 215 is $215.
            product(
                12, "John Wick Leather Jacket", 215, minor_unit=0, categories=("Movie Jackets",)
            ),
            product(13, "Media-Max 90 Sump", 5000, categories=("Sumps",)),
            # Really sold for cents, among other prices.
            product(14, "Bearing Spacer", 50, categories=("Parts",)),
            product(15, "Axle Washer", 100, categories=("Parts",)),
        ],
    )
    # A quote-only catalog: every chair carries a token dollar until someone calls.
    chairs = FakeStore(
        "Banquet Seating",
        [
            *[product(30 + i, f"Banquet Chair Model {i}", 100) for i in range(6)],
            product(40, "Chair Glides 4 pack", 1500),
        ],
    )
    socks = FakeStore(
        "Sock Drawer",
        [
            product(20, "Merino Wool Jeans", 8000, categories=("Pants",)),
            product(21, "Merino Wool Jeans", 8000, categories=("Pants",)),
            product(22, "Cotton Crew Socks", 900, categories=("Socks",)),
            product(23, "Hiking Boots", 12000, categories=("Footwear",)),
            product(24, "Trail Hiking Socks", 1400, categories=("Socks",)),
            product(25, "Wool Boot Socks", 1800, categories=("Socks",)),
            product(26, "Air Max 97 Sneakers", 16000, categories=("Sneakers",)),
        ],
    )
    stores_file = tmp / "stores.txt"
    stores_file.write_text(
        f"{candle.base}\n{skate.base}\n{socks.base}\n{chairs.base}\n", encoding="utf-8"
    )
    summary = tmp / "summary.csv"
    with summary.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["host", "checkout", "access", "checked_at"])
        w.writeheader()
        w.writerow({"host": candle.domain, "checkout": "clean", "access": "open"})
        w.writerow({"host": skate.domain, "checkout": "cannot finish", "access": "open"})

    port = free_port()
    site = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "BOTSKET_DB": str(tmp / "botsket.db"),
        "BOTSKET_SITE": site,
        "BOTSKET_SALT": "test",
    }
    cli(env, "crawl", str(stores_file), "--delay", "0")
    cli(env, "verdicts", str(summary))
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
    yield Shop(candle, skate, socks, site)
    server.terminate()
    server.wait(timeout=10)
    for store in (candle, skate, socks, chairs):
        store.stop()


def offers(shop: Shop, **params: Any) -> list[dict[str, Any]]:
    resp = httpx.get(shop.site + "/api/search", params=params, timeout=30)
    assert resp.status_code == 200, resp.text
    return resp.json()["offers"]  # type: ignore[no-any-return]


def page(shop: Shop, **params: Any) -> str:
    resp = httpx.get(shop.site + "/search", params=params, timeout=30)
    assert resp.status_code == 200
    return resp.text


# --- ranking ---------------------------------------------------------------------------------


def test_stem_only_matches_rank_last_and_never_fill_in(shop: Shop) -> None:
    found = offers(shop, q="wicks")
    names = [o["name"] for o in found]
    assert found[0]["store"]["domain"] == shop.candle.domain
    assert names[-1] == "Wicked Wheels"

    found = offers(shop, q="tealight wicks", limit=20)
    names = [o["name"] for o in found]
    assert "Wicked Wheels" not in names
    assert [o["matched_all_words"] for o in found[:3]] == [True, True, True]
    assert all(o["store"]["domain"] == shop.candle.domain for o in found[:3])


def test_whole_dollar_prices_stay_whole(shop: Shop) -> None:
    found = offers(shop, q="tealight candle wicks", max_price=10, limit=20)
    assert "John Wick Leather Jacket" not in [o["name"] for o in found]

    found = offers(shop, q="leather jacket")
    assert found[0]["name"] == "John Wick Leather Jacket" and found[0]["price"] == 215


def test_filler_words_do_not_have_to_match(shop: Shop) -> None:
    found = offers(shop, q="socks for hiking")
    assert found[0]["name"] == "Trail Hiking Socks" and found[0]["matched_all_words"] is True


def test_partial_matches_are_the_thing_itself_with_half_the_words(shop: Shop) -> None:
    # Not the jeans (merino wool, but no socks), not socks that share nothing else.
    found = offers(shop, q="merino wool socks")
    assert [o["name"] for o in found] == ["Wool Boot Socks"]
    assert found[0]["matched_all_words"] is False

    # A number is not what a product is: the sump shares 'max' and '90', the shoe 'air max'.
    found = offers(shop, q="nike air max 90")
    assert [o["name"] for o in found] == ["Air Max 97 Sneakers"]

    # A size is never the thing being looked for.
    found = offers(shop, q="wool socks 32 oz")
    assert found[0]["name"] == "Wool Boot Socks" and found[0]["matched_all_words"] is False


def test_placeholder_prices_are_left_out_and_real_cheap_ones_stay(shop: Shop) -> None:
    found = offers(shop, q="banquet chair", sort="price")
    assert [o["name"] for o in found] == ["Chair Glides 4 pack"]  # a partial match, at $15
    found = offers(shop, q="bearing spacer")
    assert found[0]["name"] == "Bearing Spacer" and found[0]["price"] == 0.5
    assert offers(shop, q="axle washer")[0]["price"] == 1.0


def test_a_store_listing_a_product_twice_shows_it_once(shop: Shop) -> None:
    found = offers(shop, q="merino wool jeans")
    assert [o["name"] for o in found].count("Merino Wool Jeans") == 1


# --- search page -----------------------------------------------------------------------------


def test_page_separates_partial_matches_and_links_the_capped_store(shop: Shop) -> None:
    html = page(shop, q="tealight wicks")
    more = html.split('<p class="more">')[1].split("</p>")[0]
    assert f"store={shop.candle.domain.replace(':', '%3A')}" in more and "Candle Co" in more
    assert "Wicked Wheels" not in html and "Partial matches" not in html

    html = page(shop, q="tealight wicks", store=shop.candle.domain)
    assert html.index("Tealight Wicks Long") < html.index("Partial matches")
    assert html.index("Partial matches") < html.index("Cotton Wick Spool")

    html = page(shop, q="merino wool socks")
    assert "Nothing matches every word of <b>merino wool socks</b>" in html


def test_page_filters_round_trip(shop: Shop) -> None:
    html = page(shop, q="soy wax")
    assert "Soy Wax Flakes" not in html
    assert 'name="in_stock_only" value="0">' in html  # unchecked
    html = page(shop, q="soy wax", in_stock_only="0")
    assert "Soy Wax Flakes" in html and 'value="0" checked>' in html

    html = page(shop, q="socks", max_price="10")
    assert "Cotton Crew Socks" in html and "Trail Hiking Socks" not in html
    assert 'value="10"' in html

    html = page(shop, q="wicks", agent_checkout="clean")
    assert "Wicked Wheels" not in html and "Tealight Wicks" in html
    assert '<option value="clean" selected>' in html

    html = page(shop, q="tealight wicks", sort="price", store=shop.candle.domain)
    assert "Only Candle Co" in html and "all stores" in html
    prices = [p.split("<")[0] for p in html.split('<span class="price">')[1:]]
    assert prices == ["$4.00", "$6.00", "$7.56", "$9.00", "$12.99"]  # the last one partial


def test_page_ignores_nonsense_filters(shop: Shop) -> None:
    html = page(shop, q="socks", max_price="ten", agent_checkout="bogus", sort="cheapest")
    assert "Cotton Crew Socks" in html and "Trail Hiking Socks" in html

    html = page(shop, q="socks", max_price="1")
    assert "with these filters" in html and 'href="/search?q=socks&amp;via=link"' in html


def test_home_page_examples_and_agent_section(shop: Shop) -> None:
    html = httpx.get(shop.site + "/", timeout=30).text
    assert '<a href="/search?q=soy+wax&amp;via=link">soy wax</a>' in html
    assert html.index('What "agent checkout" means') < html.index('id="agents"')
