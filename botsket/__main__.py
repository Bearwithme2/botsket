"""Botsket command line.

    python -m botsket crawl data/stores-us.txt        crawl the stores into the index
    python -m botsket verdicts summary.csv            import the checker's agent-checkout verdicts
    python -m botsket serve --port 8720               run the site, API and MCP server
    python -m botsket report --weeks 8                usage by week: agents apart from scanners
    python -m botsket forget example.com              remove a store that opted out by email
    python -m botsket backup-hits DIR                 copy the usage records into DIR/hits-DATE.db

The index is the SQLite file in $BOTSKET_DB (default botsket.db). serve reads $BOTSKET_SITE
(public origin), $BOTSKET_SALT (for hashing IPs) and $BOTSKET_OWN_IPS (comma-separated).
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from botsket import crawl, db, verdicts

# MCP clients that test, rate or catalogue servers instead of shopping: lower-case pieces of
# the names they give. The report lists them apart, so a new one shows up among the agents
# until it is added here.
SCANNERS = (
    "qamcp",
    "brickbluebot",
    "faceabot",
    "mcpyp",
    "kitscout",
    "trustrank",
    "agent-collector",
    "vouch-census",
    "probe",
    "measurement",
    "python-",
)


def is_scanner(client: str) -> bool:
    low = client.lower()
    return any(piece in low for piece in SCANNERS)


def report(db_path: str, weeks: int) -> int:
    conn = db.connect(db_path)
    since = (f"-{weeks * 7} days",)
    calls: dict[str, dict[str, int]] = {}  # client -> week -> tool calls
    for r in conn.execute(
        """SELECT strftime('%Y-W%W', at) AS week, client, COUNT(*) AS n FROM hits
           WHERE channel = 'mcp' AND action IN ('search_products', 'get_offer', 'get_store')
             AND own = 0 AND at >= date('now', ?)
           GROUP BY week, client""",
        since,
    ):
        calls.setdefault(r["client"], {})[r["week"]] = r["n"]

    def week_total(week: str, scanners: bool) -> int:
        return sum(by.get(week, 0) for c, by in calls.items() if is_scanner(c) == scanners)

    rows = conn.execute(
        """SELECT strftime('%Y-W%W', at) AS week,
                  SUM(channel = 'api') AS api_calls,
                  SUM(channel = 'page' AND client IN ('ChatGPT-User', 'Claude-User',
                      'Perplexity-User')) AS agent_pages,
                  SUM(channel = 'page' AND action = '/search'
                      AND query NOT LIKE '%via=link%') AS typed_searches,
                  SUM(channel = 'page' AND action = '/search'
                      AND query LIKE '%via=link%') AS link_searches,
                  COUNT(DISTINCT CASE WHEN channel IN ('mcp', 'api') THEN who END) AS callers
           FROM hits WHERE own = 0 AND at >= date('now', ?)
           GROUP BY week ORDER BY week""",
        since,
    ).fetchall()
    print(
        "week      agent_calls  scanner_calls  api_calls  agent_pages  typed_searches  "
        "link_searches  distinct_callers"
    )
    for r in rows:
        print(
            f"{r['week']}  {week_total(r['week'], False):>11}  "
            f"{week_total(r['week'], True):>13}  {r['api_calls']:>9}  {r['agent_pages']:>11}  "
            f"{r['typed_searches']:>14}  {r['link_searches']:>13}  {r['callers']:>16}"
        )

    seen = [r["week"] for r in rows]

    def by_client(title: str, scanners: bool) -> None:
        print(f"\n{title}")
        print(f"  {'client':<34}" + "".join(f"{w[-3:]:>6}" for w in seen) + "   total")
        chosen = [(c, by) for c, by in calls.items() if is_scanner(c) == scanners]
        for client, by in sorted(chosen, key=lambda kv: (-sum(kv[1].values()), kv[0])):
            counts = "".join(f"{by.get(w, 0):>6}" for w in seen)
            print(f"  {client[:34]:<34}{counts}{sum(by.values()):>8}")

    by_client("MCP tool calls by agent and week (outside traffic):", scanners=False)
    print(
        "  ChatGPT (openai-mcp), Claude and Cursor call from their own servers, so these\n"
        "  counts include our own tests there and the directories' review scans."
    )
    by_client("Left out as scanners:", scanners=True)
    print("\nWho fetched pages (outside traffic):")
    for r in conn.execute(
        """SELECT client, COUNT(*) AS n FROM hits
           WHERE channel = 'page' AND own = 0 AND at >= date('now', ?)
           GROUP BY client ORDER BY n DESC LIMIT 15""",
        since,
    ):
        print(f"  {r['n']:>5}  {r['client']}")
    index_health(conn)
    return 0


def index_health(conn: sqlite3.Connection) -> None:
    """Nothing mails anyone when a crawl fails or the verdicts grow old, so the report that
    gets read anyway says it."""
    stores, products, crawled = db.totals(conn)
    print(
        f"\nIndex: {stores} stores, {products} products, "
        f"last full crawl {(crawled or 'never')[:10]}"
    )
    failed = conn.execute(
        "SELECT domain, products, crawled_at, crawl_detail FROM stores "
        "WHERE crawl_status = 'failed' ORDER BY products DESC, domain"
    ).fetchall()
    print(
        f"Stores whose last crawl failed: {len(failed)} (their products go once no price "
        f"has been confirmed for {db.STALE_DAYS} days)"
    )
    for r in failed:
        last = (r["crawled_at"] or "never")[:10]
        print(
            f"  {r['domain'][:34]:<34}{r['products']:>7} products  last {last}  {r['crawl_detail']}"
        )
    oldest, newest, untested = conn.execute(
        "SELECT MIN(verdict_at), MAX(verdict_at), SUM(verdict = 'not tested') FROM stores "
        "WHERE products > 0 AND crawl_status != 'robots'"
    ).fetchone()
    print(
        f"Agent-checkout verdicts: tested {(oldest or 'never')[:10]} to "
        f"{(newest or 'never')[:10]}, {untested or 0} listed stores not tested"
    )


def backup_hits(db_path: str, out_dir: Path, keep: int) -> int:
    """One copy of the usage records a day, `keep` days of copies. The index can be crawled
    again; the usage records are the measure for the kill rule and cannot. A copy leaves out
    the oldest `keep` days, so that by the time it is deleted nothing in it is older than
    the 90 days the privacy page promises."""
    if not 1 <= keep < db.HIT_RETENTION_DAYS:
        print(f"--keep is 1 to {db.HIT_RETENTION_DAYS - 1} days", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now(UTC).date()
    target = out_dir / f"hits-{today.isoformat()}.db"
    partial = out_dir / "hits.partial"
    partial.unlink(missing_ok=True)
    count = db.copy_hits(db.connect(db_path), str(partial), db.HIT_RETENTION_DAYS - keep)
    partial.replace(target)
    oldest = f"hits-{(today - timedelta(days=keep - 1)).isoformat()}.db"
    gone = [f for f in out_dir.glob("hits-*.db") if f.name < oldest]
    for f in gone:
        f.unlink()
    print(f"{target}: {count} hits, {len(gone)} old copies deleted")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="botsket", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--db", default=os.environ.get("BOTSKET_DB", "botsket.db"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("crawl", help="crawl the stores in a file into the index")
    p.add_argument("stores", type=Path)
    p.add_argument("--delay", type=float, default=3.0, help="seconds between requests to a store")
    p.add_argument("--workers", type=int, default=8, help="stores crawled at the same time")
    p.add_argument("--currency", default="USD", help="keep only prices in this currency")

    p = sub.add_parser("verdicts", help="import agent-checkout verdicts from the checker")
    p.add_argument("summary", type=Path, nargs="+")

    p = sub.add_parser("serve", help="run the site, API and MCP server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8720)

    sub.add_parser("stdio", help="run the MCP server over stdio instead of HTTP")

    p = sub.add_parser("report", help="usage by week, our own traffic left out")
    p.add_argument("--weeks", type=int, default=8)

    p = sub.add_parser("forget", help="remove a store and its products")
    p.add_argument("domain")

    p = sub.add_parser("backup-hits", help="copy the usage records into a dated file")
    p.add_argument("dir", type=Path)
    p.add_argument("--keep", type=int, default=7, help="days of copies to keep")

    args = parser.parse_args(argv)
    if args.cmd == "crawl":
        return crawl.run(args.db, args.stores, args.delay, args.workers, args.currency)
    if args.cmd == "verdicts":
        conn = db.connect(args.db)
        for path in args.summary:
            print(f"{path}: {verdicts.import_summary(conn, path)} verdicts")
        return 0
    if args.cmd == "serve":
        from botsket.app import serve

        own = {ip.strip() for ip in os.environ.get("BOTSKET_OWN_IPS", "").split(",") if ip.strip()}
        serve(
            args.db,
            os.environ.get("BOTSKET_SITE", f"http://{args.host}:{args.port}"),
            args.host,
            args.port,
            os.environ.get("BOTSKET_SALT", ""),
            own,
        )
        return 0
    if args.cmd == "stdio":
        from botsket.app import stdio

        stdio(args.db, os.environ.get("BOTSKET_SITE", "https://botsket.com"))
        return 0
    if args.cmd == "report":
        return report(args.db, args.weeks)
    if args.cmd == "forget":
        removed = db.forget_store(db.connect(args.db), args.domain)
        print(f"{args.domain}: {'removed' if removed else 'not in the index'}")
        return 0
    if args.cmd == "backup-hits":
        return backup_hits(args.db, args.dir, args.keep)
    return 2


if __name__ == "__main__":
    sys.exit(main())
