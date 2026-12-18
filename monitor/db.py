"""SQLite storage. One file, no server."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from .models import Badges, Card, Observation

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    card_id TEXT PRIMARY KEY,
    name    TEXT NOT NULL,
    ovr     INTEGER,
    theme   TEXT,
    watched INTEGER NOT NULL DEFAULT 0,
    collection TEXT,
    auctionable INTEGER,
    image_url TEXT
);
CREATE TABLE IF NOT EXISTS observations (
    id         INTEGER PRIMARY KEY,
    card_id    TEXT NOT NULL REFERENCES cards(card_id),
    kind       TEXT NOT NULL,
    price      INTEGER NOT NULL,
    ts         REAL NOT NULL,
    bucket     TEXT NOT NULL,
    lgd        INTEGER, hof INTEGER, gld INTEGER,
    source     TEXT NOT NULL,
    ends_at    REAL,
    bids       INTEGER,
    prev_price INTEGER,
    volume     INTEGER,
    seen_at    REAL NOT NULL,
    UNIQUE (card_id, kind, price, bucket, source, ts)
);
CREATE INDEX IF NOT EXISTS obs_card_ts ON observations(card_id, bucket, ts);
CREATE TABLE IF NOT EXISTS trades (
    id      INTEGER PRIMARY KEY,
    card_id TEXT NOT NULL REFERENCES cards(card_id),
    bucket  TEXT NOT NULL DEFAULT 'plain',
    side    TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    price   INTEGER NOT NULL,
    ts      REAL NOT NULL,
    note    TEXT
);
CREATE TABLE IF NOT EXISTS signals (
    id       INTEGER PRIMARY KEY,
    ts       REAL NOT NULL,
    card_id  TEXT NOT NULL,
    bucket   TEXT NOT NULL,
    kind     TEXT NOT NULL,
    price    INTEGER,
    fair     INTEGER,
    profit   INTEGER,
    message  TEXT NOT NULL,
    alerted  INTEGER NOT NULL DEFAULT 0,
    detail   TEXT,
    confidence TEXT,
    basis    TEXT,
    ends_at  REAL,
    version  INTEGER,
    cleared  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS signals_key ON signals(kind, card_id, bucket, ts);
"""


def _open(path: str, check_same_thread: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=check_same_thread, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def connect(path: str) -> sqlite3.Connection:
    """Open the database and make sure the schema is current.

    The returned connection must be used from one thread at a time. For
    multi-threaded code (the web server), use ThreadLocalConnection.
    """
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = _open(path, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


class ThreadLocalConnection:
    """Gives each thread its own sqlite3 connection to the same file.

    sqlite3 connections are not safe to share between threads; the web server
    answers requests on a thread pool and the poller runs on another thread.
    WAL mode lets readers and one writer work at the same time.
    """

    def __init__(self, path: str):
        if path == ":memory:":
            raise ValueError("ThreadLocalConnection needs a file path, not :memory:")
        connect(path).close()  # create/migrate once
        self.path = path
        self._local = threading.local()

    def get(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._local.conn = _open(self.path)
        return conn

    def __getattr__(self, name):
        return getattr(self.get(), name)


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(cards)")}
    for col, typ in (("collection", "TEXT"), ("auctionable", "INTEGER"), ("image_url", "TEXT")):
        if col not in cols:  # databases created by older versions
            conn.execute(f"ALTER TABLE cards ADD COLUMN {col} {typ}")
    scols = {r["name"] for r in conn.execute("PRAGMA table_info(signals)")}
    for col, typ in (("detail", "TEXT"), ("confidence", "TEXT"), ("basis", "TEXT"),
                     ("ends_at", "REAL"), ("version", "INTEGER"),
                     ("cleared", "INTEGER NOT NULL DEFAULT 0")):
        if col not in scols:
            conn.execute(f"ALTER TABLE signals ADD COLUMN {col} {typ}")
    conn.commit()


CATALOG = Path(__file__).parent / "data" / "cards_27.json"


def load_catalog(conn: sqlite3.Connection, path: Path | str = CATALOG) -> int:
    """Load a card list (JSON array of {id, name, ovr, theme, collection, auctionable}).

    Cards are keyed by their 2KDB id so prices from 2KDB attach to them later.
    Existing cards keep their watchlist flag and observations.
    """
    import json
    path = Path(path)
    if not path.exists():
        return 0
    rows = json.loads(path.read_text())
    for r in rows:
        conn.execute(
            """INSERT INTO cards (card_id, name, ovr, theme, collection, auctionable, image_url)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(card_id) DO UPDATE SET
                 name = excluded.name,
                 ovr = COALESCE(excluded.ovr, cards.ovr),
                 theme = COALESCE(excluded.theme, cards.theme),
                 collection = COALESCE(excluded.collection, cards.collection),
                 auctionable = COALESCE(excluded.auctionable, cards.auctionable),
                 image_url = COALESCE(excluded.image_url, cards.image_url)""",
            (f"2kdb:{r['id']}", r["name"], r.get("ovr"), r.get("theme"), r.get("collection"),
             None if r.get("auctionable") is None else int(r["auctionable"]),
             # Optional card art link; only https links are kept.
             r["image_url"] if str(r.get("image_url", "")).startswith("https://") else None))
    conn.commit()
    return len(rows)


def upsert_card(conn: sqlite3.Connection, card: Card) -> None:
    conn.execute(
        """INSERT INTO cards (card_id, name, ovr, theme) VALUES (?, ?, ?, ?)
           ON CONFLICT(card_id) DO UPDATE SET
             name = excluded.name,
             ovr = COALESCE(excluded.ovr, cards.ovr),
             theme = COALESCE(excluded.theme, cards.theme)""",
        (card.card_id, card.name, card.ovr, card.theme),
    )


def _round_ts(obs: Observation) -> float:
    # Scraped sales carry relative times ("6 hours ago") that drift between
    # polls; round them to the hour so the same sale isn't stored twice.
    # Manual entries and snapshot kinds keep their exact time.
    from .models import SALE
    if obs.kind == SALE and obs.source != "manual":
        return round(obs.ts / 3600) * 3600
    return obs.ts


# A scraped sale shows up again on every poll while it stays on the page, with a
# relative time ("6 hours ago") that drifts. Treat the same card, price and badge
# loadout within this window as the same sale. (Two genuinely separate sales at
# the exact same price and badges within the window are counted once; rare for
# the high-value cards 2KDB lists, and only makes estimates more conservative.)
SALE_DEDUPE_SECONDS = 90 * 60


def _is_repeat(conn: sqlite3.Connection, o: Observation) -> bool:
    from .models import SALE, SNAPSHOT_KINDS
    if o.kind == SALE and o.source != "manual":
        return conn.execute(
            """SELECT 1 FROM observations WHERE card_id = ? AND kind = ? AND price = ?
               AND source = ? AND lgd IS ? AND hof IS ? AND gld IS ?
               AND ABS(ts - ?) <= ? LIMIT 1""",
            (o.card.card_id, SALE, o.price, o.source,
             *((o.badges.lgd, o.badges.hof, o.badges.gld) if o.badges else (None, None, None)),
             o.ts, SALE_DEDUPE_SECONDS),
        ).fetchone() is not None
    if o.kind in SNAPSHOT_KINDS:
        # Store a snapshot only when the figure changed since the last one.
        last = conn.execute(
            """SELECT price, prev_price, volume FROM observations
               WHERE card_id = ? AND kind = ? AND bucket = ? AND source = ?
               ORDER BY ts DESC, id DESC LIMIT 1""",
            (o.card.card_id, o.kind, o.bucket, o.source)).fetchone()
        return last is not None and (last["price"], last["prev_price"], last["volume"]) == (
            o.price, o.prev_price, o.volume)
    return False


def insert_observations(conn: sqlite3.Connection, observations: list[Observation]) -> int:
    now = time.time()
    added = 0
    for o in observations:
        upsert_card(conn, o.card)
        if _is_repeat(conn, o):
            continue
        b = o.badges
        cur = conn.execute(
            """INSERT OR IGNORE INTO observations
               (card_id, kind, price, ts, bucket, lgd, hof, gld, source,
                ends_at, bids, prev_price, volume, seen_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (o.card.card_id, o.kind, o.price, _round_ts(o), o.bucket,
             b.lgd if b else None, b.hof if b else None, b.gld if b else None,
             o.source, o.ends_at, o.bids, o.prev_price, o.volume, now),
        )
        added += cur.rowcount
    conn.commit()
    return added


def row_to_obs(row: sqlite3.Row, card: Card | None = None) -> Observation:
    badges = None if row["lgd"] is None else Badges(row["lgd"], row["hof"], row["gld"])
    card = card or Card(row["card_id"], row["name"] if "name" in row.keys() else row["card_id"])
    return Observation(card=card, kind=row["kind"], price=row["price"], ts=row["ts"],
                       badges=badges, source=row["source"], ends_at=row["ends_at"],
                       bids=row["bids"], prev_price=row["prev_price"], volume=row["volume"])


def get_card(conn: sqlite3.Connection, card_id: str) -> Card | None:
    r = conn.execute("SELECT * FROM cards WHERE card_id = ?", (card_id,)).fetchone()
    return Card(r["card_id"], r["name"], r["ovr"], r["theme"]) if r else None


def get_state(conn: sqlite3.Connection, key: str) -> dict | None:
    import json
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else None


def set_state(conn: sqlite3.Connection, key: str, value: dict | None) -> None:
    import json
    if value is None:
        conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
    else:
        conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))
    conn.commit()
