"""One poll cycle: collect -> store -> evaluate -> alert."""
from __future__ import annotations

import logging
import sqlite3
import time

from . import alerts, db, signals
from .config import Settings

log = logging.getLogger(__name__)


def collect(conn: sqlite3.Connection, s: Settings) -> int:
    if not s.twokdb_enabled:
        return 0
    from .sources import twokdb
    try:
        obs = twokdb.fetch()
    except Exception as e:  # network, layout change, missing browser
        log.warning("2KDB collection failed: %s", e)
        return 0
    return db.insert_observations(conn, obs)


def run_cycle(conn: sqlite3.Connection, s: Settings, now: float | None = None) -> dict:
    added = collect(conn, s)
    now = now or time.time()
    new = signals.record(conn, signals.evaluate(conn, s, now), s, now)
    sent = alerts.send(new, s)
    if sent:
        ids = conn.execute("SELECT id FROM signals ORDER BY id DESC LIMIT ?", (len(new),))
        conn.executemany("UPDATE signals SET alerted = 1 WHERE id = ?", [(r[0],) for r in ids])
        conn.commit()
    log.info("cycle: %d new observations, %d new signals, %d alerts", added, len(new), sent)
    return {"observations": added, "signals": len(new), "alerts": sent}
