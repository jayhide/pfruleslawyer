"""Per-request usage log for the web server.

One SQLite table (``PFRULES_USAGE_DB``, default ``data/usage.db``) records
who asked what kind of question, which model answered, the tokens it used and
what it cost. The daily budget in ``limits`` reads today's total from here,
and ``pfrules-server --usage`` prints a summary by user.

Lookup requests are logged with a zero cost: the search itself makes no model
call, and the optional Haiku quote tier costs about a tenth of a cent.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent.parent.parent.parent / "data" / "usage.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    user TEXT,
    mode TEXT NOT NULL,
    model TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    status INTEGER NOT NULL DEFAULT 200,
    question_chars INTEGER NOT NULL DEFAULT 0,
    followup INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS requests_ts ON requests (ts);
CREATE INDEX IF NOT EXISTS requests_user_ts ON requests (user, ts);
"""


@dataclass
class UsageRecord:
    user: str | None
    mode: str                 # ruling, cite, lookup, build
    model: str | None
    tokens: dict | None = None  # input/output/cache_read/cache_write
    cost_usd: float | None = None
    elapsed_ms: int = 0
    status: int = 200
    question_chars: int = 0
    followup: bool = False


class UsageLog:
    """Thread-safe append-only log; one connection per call, so any thread may write."""

    def __init__(self, path: str | Path | None = None):
        env = os.environ.get("PFRULES_USAGE_DB", "").strip()
        self.path = Path(path or env or DEFAULT_PATH)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def record(self, rec: UsageRecord) -> None:
        tokens = rec.tokens or {}
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO requests (ts, user, mode, model, input_tokens, output_tokens, "
                "cache_read_tokens, cache_write_tokens, cost_usd, elapsed_ms, status, question_chars, followup) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    rec.user, rec.mode, rec.model,
                    int(tokens.get("input", 0)), int(tokens.get("output", 0)),
                    int(tokens.get("cache_read", 0)), int(tokens.get("cache_write", 0)),
                    float(rec.cost_usd or 0.0), int(rec.elapsed_ms), int(rec.status),
                    int(rec.question_chars), int(rec.followup),
                ),
            )

    def spent_since(self, since: datetime) -> float:
        """USD spent on requests logged at or after ``since`` (UTC)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) AS total FROM requests WHERE ts >= ?",
                (since.astimezone(timezone.utc).isoformat(timespec="seconds"),),
            ).fetchone()
        return float(row["total"])

    def spent_today(self) -> float:
        """USD spent since midnight UTC."""
        now = datetime.now(timezone.utc)
        return self.spent_since(now.replace(hour=0, minute=0, second=0, microsecond=0))

    def summary(self, days: int = 7) -> list[dict]:
        """Requests, cost and tokens per user and mode over the last ``days`` days."""
        since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        since = since.fromtimestamp(since.timestamp() - (days - 1) * 86400, tz=timezone.utc)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT COALESCE(user, '(anonymous)') AS user, mode, COUNT(*) AS requests, "
                "SUM(cost_usd) AS cost_usd, SUM(input_tokens + cache_read_tokens + cache_write_tokens) AS input_tokens, "
                "SUM(output_tokens) AS output_tokens, AVG(elapsed_ms) AS avg_ms, "
                "SUM(CASE WHEN status >= 400 THEN 1 ELSE 0 END) AS errors "
                "FROM requests WHERE ts >= ? GROUP BY user, mode ORDER BY cost_usd DESC",
                (since.isoformat(timespec="seconds"),),
            ).fetchall()
        return [dict(r) for r in rows]


def format_summary(rows: list[dict], days: int) -> str:
    if not rows:
        return f"No requests in the last {days} day(s)."
    lines = [f"Usage, last {days} day(s):", ""]
    lines.append(f"{'user':<32} {'mode':<7} {'reqs':>5} {'errors':>6} {'cost USD':>9} {'in tok':>9} {'out tok':>8} {'avg ms':>7}")
    total = 0.0
    for r in rows:
        total += r["cost_usd"] or 0.0
        lines.append(
            f"{r['user'][:32]:<32} {r['mode']:<7} {r['requests']:>5} {r['errors']:>6} "
            f"{(r['cost_usd'] or 0):>9.4f} {int(r['input_tokens'] or 0):>9,} {int(r['output_tokens'] or 0):>8,} "
            f"{int(r['avg_ms'] or 0):>7,}"
        )
    lines.append("")
    lines.append(f"Total: ${total:.4f}")
    return "\n".join(lines)
