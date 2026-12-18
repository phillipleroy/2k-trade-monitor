"""One poll cycle: collect -> store -> evaluate -> alert."""
from __future__ import annotations

import logging
import sqlite3
import time

from . import alerts, db, signals
from .config import Settings

log = logging.getLogger(__name__)


BLOCK_KEY = "twokdb_blocked"
FAIL_KEY = "twokdb_failures"
# Pages that hang (for example a bot check that never finishes loading) look
# like timeouts, not blocks; stop after this many failures in a row.
MAX_FAILS_IN_A_ROW = 3

# Chromium errors that mean this computer is offline or can't resolve names.
OFFLINE_ERRORS = (
    "ERR_INTERNET_DISCONNECTED", "ERR_NAME_NOT_RESOLVED", "ERR_NETWORK_CHANGED",
    "ERR_ADDRESS_UNREACHABLE", "ERR_NETWORK_ACCESS_DENIED", "ERR_PROXY_CONNECTION_FAILED",
    "ERR_NAME_RESOLUTION_FAILED",
)


def _is_offline(e: Exception) -> bool:
    text = str(e)
    return isinstance(e, (ConnectionError, OSError)) and not isinstance(e, TimeoutError) \
        or any(code in text for code in OFFLINE_ERRORS)


def collect(conn: sqlite3.Connection, s: Settings, fetch=None) -> int:
    if not s.twokdb_enabled:
        return 0
    if db.get_state(conn, BLOCK_KEY):
        return 0  # paused after a block; only you can resume it from the dashboard
    from .sources import twokdb
    try:
        obs = (fetch or twokdb.fetch)()
    except twokdb.Blocked as e:
        db.set_state(conn, BLOCK_KEY, {"reason": str(e), "at": time.time()})
        log.error("2KDB blocked the collector (%s). Paused until you resume it.", e)
        alerts.send_text("2KDB blocked the monitor",
                         f"2KDB refused the price check ({e}). The collector is paused "
                         "until you press Resume on the dashboard.", s)
        return 0
    except Exception as e:  # network, layout change, missing browser, timeouts
        if _is_offline(e):
            # Your own connection dropped; not 2KDB's doing, so don't count it.
            log.warning("2KDB check skipped, no connection: %s", str(e)[:200])
            return 0
        fails = (db.get_state(conn, FAIL_KEY) or {}).get("count", 0) + 1
        db.set_state(conn, FAIL_KEY, {"count": fails, "last": str(e)[:200]})
        log.warning("2KDB collection failed (%d in a row): %s", fails, e)
        if fails >= MAX_FAILS_IN_A_ROW:
            reason = f"{fails} failed checks in a row (last: {str(e)[:120]})"
            db.set_state(conn, BLOCK_KEY, {"reason": reason, "at": time.time()})
            db.set_state(conn, FAIL_KEY, None)
            alerts.send_text("2KDB checks keep failing",
                             f"The collector is paused after {reason}. Press Resume on the "
                             "dashboard to try again.", s)
        return 0
    db.set_state(conn, FAIL_KEY, None)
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
