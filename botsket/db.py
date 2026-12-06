"""The index: one SQLite file with stores, products, a full-text index and the hit log."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime

from botsket.storeapi import Product

SCHEMA = """
CREATE TABLE IF NOT EXISTS stores (
    domain TEXT PRIMARY KEY,
    base_url TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    pretty_api INTEGER NOT NULL DEFAULT 1,
    products INTEGER NOT NULL DEFAULT 0,
    crawl_status TEXT NOT NULL DEFAULT 'new',  -- new | ok | robots | failed
    crawl_detail TEXT NOT NULL DEFAULT '',
    crawled_at TEXT,                            -- last complete crawl
    verdict TEXT NOT NULL DEFAULT 'not tested', -- clean | friction | cannot finish | not tested
    verdict_note TEXT NOT NULL DEFAULT '',
    blocks_agents TEXT NOT NULL DEFAULT '',     -- buying agents the store turns away, ", " between
    verdict_at TEXT
);

CREATE TABLE IF NOT EXISTS products (
    store TEXT NOT NULL REFERENCES stores(domain) ON DELETE CASCADE,
    product_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    sku TEXT NOT NULL,
    brand TEXT NOT NULL,
    categories TEXT NOT NULL,
    image TEXT NOT NULL,
    price REAL NOT NULL,
    price_max REAL,
    currency TEXT NOT NULL,
    in_stock INTEGER NOT NULL,
    type TEXT NOT NULL,
    seen_at TEXT NOT NULL,     -- crawl that last listed it
    checked_at TEXT NOT NULL,  -- last time the price came from the store (crawl or live check)
    UNIQUE (store, product_id)
);
CREATE INDEX IF NOT EXISTS products_store_seen ON products (store, seen_at);

CREATE VIRTUAL TABLE IF NOT EXISTS products_fts USING fts5(
    name, brand, categories, sku,
    content='products', content_rowid='rowid',
    tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS products_ai AFTER INSERT ON products BEGIN
    INSERT INTO products_fts (rowid, name, brand, categories, sku)
    VALUES (new.rowid, new.name, new.brand, new.categories, new.sku);
END;
CREATE TRIGGER IF NOT EXISTS products_ad AFTER DELETE ON products BEGIN
    INSERT INTO products_fts (products_fts, rowid, name, brand, categories, sku)
    VALUES ('delete', old.rowid, old.name, old.brand, old.categories, old.sku);
END;
CREATE TRIGGER IF NOT EXISTS products_au AFTER UPDATE OF name, brand, categories, sku ON products
BEGIN
    INSERT INTO products_fts (products_fts, rowid, name, brand, categories, sku)
    VALUES ('delete', old.rowid, old.name, old.brand, old.categories, old.sku);
    INSERT INTO products_fts (rowid, name, brand, categories, sku)
    VALUES (new.rowid, new.name, new.brand, new.categories, new.sku);
END;

CREATE TABLE IF NOT EXISTS hits (
    at TEXT NOT NULL,
    channel TEXT NOT NULL,   -- mcp | api | page
    action TEXT NOT NULL,    -- MCP method or tool, API route, page path
    client TEXT NOT NULL,    -- MCP client name or user-agent class
    ua TEXT NOT NULL,
    who TEXT NOT NULL,       -- salted hash of the IP, to count distinct callers
    own INTEGER NOT NULL,    -- 1 for our own traffic
    query TEXT NOT NULL,
    results INTEGER
);
CREATE INDEX IF NOT EXISTS hits_at ON hits (at);
"""

# Weights for name, brand, categories, sku in bm25 ranking.
RANK = "bm25(products_fts, 10.0, 5.0, 2.0, 3.0)"
VERDICTS = ("clean", "friction", "cannot finish", "not tested")
HIT_RETENTION_DAYS = 90  # the privacy page promises it, for the table and for its backups
STALE_DAYS = 21  # three missed weekly crawls: a store that keeps failing loses its old prices


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=60, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def ensure_store(conn: sqlite3.Connection, domain: str, base_url: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO stores (domain, base_url) VALUES (?, ?) ON CONFLICT(domain) DO NOTHING",
            (domain, base_url),
        )


def mark_store(conn: sqlite3.Connection, domain: str, **fields: object) -> None:
    allowed = {"name", "pretty_api", "crawl_status", "crawl_detail", "crawled_at"}
    if not set(fields) <= allowed:
        raise ValueError(f"unknown store fields: {set(fields) - allowed}")
    sets = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(f"UPDATE stores SET {sets} WHERE domain = ?", (*fields.values(), domain))
        conn.execute(
            "UPDATE stores SET products = (SELECT COUNT(*) FROM products WHERE store = ?) "
            "WHERE domain = ?",
            (domain, domain),
        )


def upsert_products(
    conn: sqlite3.Connection, domain: str, products: Iterable[Product], seen_at: str
) -> None:
    rows = [
        (
            domain,
            p.product_id,
            p.name,
            p.url,
            p.sku,
            p.brand,
            p.categories,
            p.image,
            p.price,
            p.price_max,
            p.currency,
            int(p.in_stock),
            p.type,
            seen_at,
            seen_at,
        )
        for p in products
    ]
    with conn:
        conn.executemany(
            """INSERT INTO products (store, product_id, name, url, sku, brand, categories, image,
                   price, price_max, currency, in_stock, type, seen_at, checked_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(store, product_id) DO UPDATE SET
                   name = excluded.name, url = excluded.url, sku = excluded.sku,
                   brand = excluded.brand, categories = excluded.categories,
                   image = excluded.image, price = excluded.price,
                   price_max = excluded.price_max, currency = excluded.currency,
                   in_stock = excluded.in_stock, type = excluded.type,
                   seen_at = excluded.seen_at, checked_at = excluded.checked_at""",
            rows,
        )


def drop_unseen(conn: sqlite3.Connection, domain: str, seen_at: str) -> int:
    """After a complete crawl: products the store no longer lists."""
    with conn:
        cur = conn.execute(
            "DELETE FROM products WHERE store = ? AND seen_at < ?", (domain, seen_at)
        )
    return cur.rowcount


def drop_stale(conn: sqlite3.Connection, domain: str, days: int) -> int:
    """After a failed crawl: products whose price nobody has confirmed for `days` days,
    neither a crawl nor a live check."""
    with conn:
        cur = conn.execute(
            "DELETE FROM products WHERE store = ? "
            "AND checked_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (domain, f"-{days} days"),
        )
    return cur.rowcount


def drop_placeholder_prices(conn: sqlite3.Connection, domain: str) -> int:
    """Quote-only catalogs put the same token price on everything ('$1.00, call us'). When
    at least half of a store's products, and at least five, share one price of a dollar or
    less, that price is not what anyone pays, so those products go. A store that really
    sells penny parts has many different prices and is left alone."""
    (total,) = conn.execute("SELECT COUNT(*) FROM products WHERE store = ?", (domain,)).fetchone()
    top = conn.execute(
        "SELECT price, COUNT(*) AS n FROM products WHERE store = ? AND price <= 1.0 "
        "GROUP BY price ORDER BY n DESC LIMIT 1",
        (domain,),
    ).fetchone()
    if top is None or top["n"] < 5 or top["n"] * 2 < total:
        return 0
    with conn:
        cur = conn.execute(
            "DELETE FROM products WHERE store = ? AND price = ?", (domain, top["price"])
        )
    return cur.rowcount


def drop_products(conn: sqlite3.Connection, domain: str) -> int:
    with conn:
        cur = conn.execute("DELETE FROM products WHERE store = ?", (domain,))
    return cur.rowcount


def forget_store(conn: sqlite3.Connection, domain: str) -> bool:
    with conn:
        conn.execute("DELETE FROM products WHERE store = ?", (domain,))
        cur = conn.execute("DELETE FROM stores WHERE domain = ?", (domain,))
    return cur.rowcount > 0


def set_verdict(
    conn: sqlite3.Connection,
    domain: str,
    verdict: str,
    note: str,
    blocks_agents: list[str],
    checked_at: str,
) -> None:
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    with conn:
        conn.execute(
            "INSERT INTO stores (domain, base_url) VALUES (?, ?) ON CONFLICT(domain) DO NOTHING",
            (domain, f"https://{domain}"),
        )
        conn.execute(
            "UPDATE stores SET verdict = ?, verdict_note = ?, blocks_agents = ?, verdict_at = ? "
            "WHERE domain = ?",
            (verdict, note, ", ".join(blocks_agents), checked_at, domain),
        )


# Filler words an agent's query carries ("socks for hiking") that no product name needs.
STOPWORDS = frozenset({"a", "an", "and", "for", "in", "of", "the", "with"})
# Size words: with a number they say how much of the thing, never what the thing is.
UNITS = frozenset({"oz", "ml", "lb", "lbs", "kg", "mm", "cm", "inch", "inches", "ft", "gal", "qt"})


def is_measure(word: str) -> bool:
    """A number or a size unit ('90', '32', 'oz'): half the catalog has one somewhere."""
    return word.isdigit() or word in UNITS


def fold(text: str) -> str:
    """Lower case without diacritics, as the FTS tokenizer sees text."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def query_words(text: str) -> list[str]:
    """The words of a query the way the FTS tokenizer splits them, minus filler words
    (unless the query is nothing else)."""
    found = re.findall(r"[^\W_]+", fold(text))
    kept = [w for w in found if w not in STOPWORDS] or found
    return kept[:16]


def head_word(text: str) -> str | None:
    """The thing being looked for: the last word, or the last before 'for', 'with', 'in' or
    'of' ('socks for hiking' -> socks, 'merino wool socks' -> socks). Never a number or a
    size ('water bottle 32 oz' -> bottle)."""
    found = re.findall(r"[^\W_]+", fold(text))
    for i, w in enumerate(found):
        if i and w in ("for", "with", "in", "of"):
            found = found[:i]
            break
    content = [w for w in found if w not in STOPWORDS and not is_measure(w)]
    return content[-1] if content else None


def plain(word: str) -> str:
    """A word without its plural ending: 'wicks' and 'wick' meet, 'wicked' stays apart (the
    porter stemmer in the index makes all three 'wick')."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("es") and word[:-2].endswith(("s", "x", "z", "ch", "sh")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us")):
        return word[:-1]
    return word


def plain_words(*texts: str) -> set[str]:
    return {plain(w) for text in texts for w in re.findall(r"[^\W_]+", fold(text))}


def fts_query(words: list[str], any_word: bool) -> str:
    return (" OR " if any_word else " ").join(f'"{w}"' for w in words)


def search(
    conn: sqlite3.Connection,
    match: str,
    *,
    max_price: float | None,
    min_price: float | None,
    in_stock_only: bool,
    agent_checkout: str,
    store: str | None,
    by_price: bool,
    limit: int,
) -> list[sqlite3.Row]:
    where = ["products_fts MATCH ?"]
    args: list[object] = [match]
    if max_price is not None:
        where.append("p.price <= ?")
        args.append(max_price)
    if min_price is not None:
        where.append("COALESCE(p.price_max, p.price) >= ?")
        args.append(min_price)
    if in_stock_only:
        where.append("p.in_stock = 1")
    if agent_checkout == "clean":
        where.append("s.verdict = 'clean'")
    elif agent_checkout == "not_blocked":
        where.append("s.verdict != 'cannot finish'")
    if store:
        where.append("p.store = ?")
        args.append(store)
    order = "p.price, rank" if by_price else "rank"
    sql = f"""
        SELECT p.*, s.name AS store_name, s.verdict, {RANK} AS rank
        FROM products_fts
        JOIN products p ON p.rowid = products_fts.rowid
        JOIN stores s ON s.domain = p.store
        WHERE {" AND ".join(where)}
        ORDER BY {order}
        LIMIT ?"""
    return list(conn.execute(sql, (*args, limit)))


def product(conn: sqlite3.Connection, domain: str, product_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        """SELECT p.*, s.name AS store_name, s.verdict, s.base_url, s.pretty_api
           FROM products p JOIN stores s ON s.domain = p.store
           WHERE p.store = ? AND p.product_id = ?""",
        (domain, product_id),
    ).fetchone()
    return row


def update_live(conn: sqlite3.Connection, domain: str, p: Product, checked_at: str) -> None:
    with conn:
        conn.execute(
            """UPDATE products SET name = ?, url = ?, image = ?, price = ?, price_max = ?,
                   currency = ?, in_stock = ?, checked_at = ?
               WHERE store = ? AND product_id = ?""",
            (
                p.name,
                p.url,
                p.image,
                p.price,
                p.price_max,
                p.currency,
                int(p.in_stock),
                checked_at,
                domain,
                p.product_id,
            ),
        )


def delete_product(conn: sqlite3.Connection, domain: str, product_id: int) -> None:
    with conn:
        conn.execute(
            "DELETE FROM products WHERE store = ? AND product_id = ?", (domain, product_id)
        )
        conn.execute(
            "UPDATE stores SET products = products - 1 WHERE domain = ? AND products > 0",
            (domain,),
        )


def listed_stores(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Stores an agent can find products from: crawled, and not opted out."""
    return list(
        conn.execute(
            "SELECT * FROM stores WHERE products > 0 AND crawl_status != 'robots' "
            "ORDER BY name COLLATE NOCASE, domain"
        )
    )


def store(conn: sqlite3.Connection, domain: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM stores WHERE domain = ? AND products > 0 AND crawl_status != 'robots'",
        (domain,),
    ).fetchone()
    return row


def totals(conn: sqlite3.Connection) -> tuple[int, int, str | None]:
    stores, products, crawled = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(products), 0), MAX(crawled_at) FROM stores "
        "WHERE products > 0 AND crawl_status != 'robots'"
    ).fetchone()
    return int(stores), int(products), crawled


def prune_hits(conn: sqlite3.Connection, days: int) -> int:
    with conn:
        cur = conn.execute(
            "DELETE FROM hits WHERE at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{days} days",),
        )
    return cur.rowcount


def copy_hits(conn: sqlite3.Connection, path: str, days: int) -> int:
    """Write the hits of the last `days` days into a new SQLite file with one table, hits.
    To put them back: ATTACH the file AS b, then INSERT INTO hits SELECT * FROM b.hits."""
    conn.execute("ATTACH DATABASE ? AS backup", (path,))
    try:
        conn.execute(
            "CREATE TABLE backup.hits AS SELECT * FROM main.hits "
            "WHERE at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{days} days",),
        )
        conn.commit()
        (count,) = conn.execute("SELECT COUNT(*) FROM backup.hits").fetchone()
    finally:
        conn.execute("DETACH DATABASE backup")
    return int(count)


def log_hit(
    conn: sqlite3.Connection,
    channel: str,
    action: str,
    client: str,
    ua: str,
    who: str,
    own: bool,
    query: str,
    results: int | None,
) -> None:
    with conn:
        conn.execute(
            "INSERT INTO hits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (now(), channel, action, client, ua[:300], who, int(own), query[:500], results),
        )
