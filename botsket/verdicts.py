"""Import the agent-checkout verdicts from the checker's summary table
(checker: python -m agentcheck.summarize --out data/summary.csv)."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from botsket import db

# Agents that act for a shopper in real time; crawler blocks don't stop a purchase.
BUYING_AGENTS = ("ChatGPT-User", "Claude-User", "Perplexity-User")

MEANING = {
    "clean": "Our test agent got from the home page to the card form without obstacles.",
    "friction": (
        "Our test agent met obstacles on the way to the card form, such as a popup, a cookie "
        "banner, a CAPTCHA or a step it could not confirm. An agent may or may not get through."
    ),
    "cannot finish": "Our test agent could not reach the card form.",
    "not tested": "Botsket has not tested this store's checkout yet.",
}


def note(row: dict[str, str]) -> str:
    if row["checkout"] == "cannot finish":
        raw = row.get("checkout_problems", "")
    elif row["checkout"] == "friction":
        raw = row.get("checkout_friction", "")
    else:
        raw = ""
    first = raw.split(" | ")[0].strip()
    return first if len(first) <= 200 else first[:197] + "..."


def import_summary(conn: sqlite3.Connection, path: Path) -> int:
    count = 0
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            verdict = row.get("checkout", "")
            if not row.get("host") or verdict not in db.VERDICTS:
                continue
            blocked = [a.strip() for a in row.get("blocked_agents", "").split(",")]
            db.set_verdict(
                conn,
                row["host"],
                verdict,
                note(row),
                [a for a in BUYING_AGENTS if a in blocked],
                row.get("checked_at", ""),
            )
            count += 1
    return count
