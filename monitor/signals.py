"""Fair value, trends, positions and buy/sell signals.

Every signal is advice for a human. Nothing here places a bid or a listing.
"""
from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Settings
from .models import ALL_BUCKET, BID, BUY_NOW, MIN_BUYOUT, PAID_KINDS, TREND

BUY = "BUY"
TAKE_PROFIT = "SELL_TAKE_PROFIT"
STOP_LOSS = "SELL_STOP_LOSS"
DROP_WARNING = "DROP_WARNING"
WATCH_UP = "WATCH_TRENDING_UP"

# Guess: to win an auction you usually need to beat the current bid by a few
# percent. Used to estimate your real cost when the signal is on a live bid.
OUTBID_MARKUP = 1.05


@dataclass
class FairValue:
    price: int
    samples: int
    bucket: str        # bucket the estimate came from (may be "all" as fallback)
    confidence: str    # "high" when from the exact badge bucket, else "low"


@dataclass
class Signal:
    kind: str
    card_id: str
    bucket: str
    message: str
    price: int | None = None
    fair: int | None = None
    profit: int | None = None


@dataclass
class Position:
    card_id: str
    bucket: str
    cost: int
    bought_at: float
    trade_id: int


def _paid_prices(conn, card_id: str, bucket: str | None, since: float) -> list[int]:
    q = f"""SELECT price FROM observations
            WHERE card_id = ? AND ts >= ? AND kind IN ({",".join("?" * len(PAID_KINDS))})"""
    args: list = [card_id, since, *PAID_KINDS]
    if bucket is not None:
        q += " AND bucket = ?"
        args.append(bucket)
    return [r[0] for r in conn.execute(q, args)]


def fair_value(conn: sqlite3.Connection, card_id: str, bucket: str, now: float,
               s: Settings) -> FairValue | None:
    since = now - s.fair_window_hours * 3600
    if bucket != ALL_BUCKET:
        exact = _paid_prices(conn, card_id, bucket, since)
        if len(exact) >= s.min_samples:
            return FairValue(int(statistics.median(exact)), len(exact), bucket, "high")
    # Fall back to every sale/average for the card, regardless of badges.
    allp = _paid_prices(conn, card_id, None, since)
    if not allp:
        return None
    conf = "high" if bucket == ALL_BUCKET and len(allp) >= s.min_samples else "low"
    return FairValue(int(statistics.median(allp)), len(allp), ALL_BUCKET, conf)


def trend_pct(conn: sqlite3.Connection, card_id: str, bucket: str, now: float) -> float | None:
    """Change of the last 6h median vs the 6-48h median, as a fraction."""
    short = _paid_prices(conn, card_id, None if bucket == ALL_BUCKET else bucket, now - 6 * 3600)
    long_ = [p for p in _paid_prices(conn, card_id, None if bucket == ALL_BUCKET else bucket,
                                     now - 48 * 3600)]
    if len(short) < 2 or len(long_) < 4:
        row = conn.execute(
            "SELECT price, prev_price FROM observations WHERE card_id = ? AND kind = ? "
            "ORDER BY ts DESC LIMIT 1", (card_id, TREND)).fetchone()
        if row and row["prev_price"]:
            return row["price"] / row["prev_price"] - 1
        return None
    return statistics.median(short) / statistics.median(long_) - 1


def open_positions(conn: sqlite3.Connection) -> list[Position]:
    """FIFO-match sells against buys per card and badge bucket."""
    rows = conn.execute("SELECT * FROM trades ORDER BY ts, id").fetchall()
    books: dict[tuple[str, str], list[Position]] = {}
    for r in rows:
        key = (r["card_id"], r["bucket"])
        book = books.setdefault(key, [])
        if r["side"] == "buy":
            book.append(Position(r["card_id"], r["bucket"], r["price"], r["ts"], r["id"]))
        elif book:
            book.pop(0)
    return [p for book in books.values() for p in book]


def realized_pnl(conn: sqlite3.Connection, tax: float) -> int:
    rows = conn.execute("SELECT * FROM trades ORDER BY ts, id").fetchall()
    books: dict[tuple[str, str], list[int]] = {}
    pnl = 0.0
    for r in rows:
        book = books.setdefault((r["card_id"], r["bucket"]), [])
        if r["side"] == "buy":
            book.append(r["price"])
        elif book:
            pnl += r["price"] * (1 - tax) - book.pop(0)
    return int(pnl)


def _name(conn, card_id: str) -> str:
    r = conn.execute("SELECT name, ovr, theme FROM cards WHERE card_id = ?", (card_id,)).fetchone()
    if not r:
        return card_id
    bits = [r["name"]]
    if r["ovr"]:
        bits.append(f"{r['ovr']} OVR")
    if r["theme"]:
        bits.append(f"({r['theme']})")
    return " ".join(bits)


def _bucket_label(bucket: str) -> str:
    return "" if bucket in (ALL_BUCKET, "plain") else f" [{bucket}]"


def buy_signals(conn: sqlite3.Connection, s: Settings, now: float) -> list[Signal]:
    fresh_since = now - max(s.poll_minutes * 60 * 1.5, 900)
    rows = conn.execute(
        "SELECT * FROM observations WHERE kind IN (?, ?, ?) AND seen_at >= ?",
        (BID, BUY_NOW, MIN_BUYOUT, fresh_since)).fetchall()
    out = []
    for r in rows:
        if r["kind"] == BID:
            if r["ends_at"] is None or not (now <= r["ends_at"] <= now + s.ending_soon_minutes * 60):
                continue
            cost = int(r["price"] * OUTBID_MARKUP)
            how = f"auction ending soon, current bid {r['price']:,}"
        else:
            cost = r["price"]
            how = f"Buy Now at {cost:,}" if r["kind"] == BUY_NOW else f"lowest buyout ~{cost:,}"
        fv = fair_value(conn, r["card_id"], r["bucket"], now, s)
        if not fv or fv.samples < s.min_samples:
            continue
        profit = int(fv.price * (1 - s.ah_tax) - cost)
        if profit >= s.min_profit and profit >= cost * s.min_roi:
            conf = "" if fv.confidence == "high" else " (low confidence: badge mix)"
            out.append(Signal(
                BUY, r["card_id"], r["bucket"], price=cost, fair=fv.price, profit=profit,
                message=(f"BUY {_name(conn, r['card_id'])}{_bucket_label(r['bucket'])}: {how}. "
                         f"Fair value ~{fv.price:,} ({fv.samples} sales). "
                         f"Est. profit after tax ~{profit:,} MTP{conf}.")))
    return out


def sell_signals(conn: sqlite3.Connection, s: Settings, now: float) -> list[Signal]:
    out = []
    for p in open_positions(conn):
        fv = fair_value(conn, p.card_id, p.bucket, now, s)
        if not fv:
            continue
        net = fv.price * (1 - s.ah_tax)
        label = f"{_name(conn, p.card_id)}{_bucket_label(p.bucket)}"
        if net >= p.cost * (1 + s.take_profit_roi):
            out.append(Signal(TAKE_PROFIT, p.card_id, p.bucket, price=fv.price, fair=fv.price,
                              profit=int(net - p.cost),
                              message=(f"SELL {label}: worth ~{fv.price:,}, you paid {p.cost:,}. "
                                       f"Listing now nets ~{int(net - p.cost):,} MTP after tax.")))
        elif fv.price <= p.cost * (1 - s.stop_loss_pct):
            out.append(Signal(STOP_LOSS, p.card_id, p.bucket, price=fv.price, fair=fv.price,
                              profit=int(net - p.cost),
                              message=(f"CUT LOSS? {label} fell to ~{fv.price:,} vs your "
                                       f"{p.cost:,} buy. Consider selling before it drops further.")))
    return out


def drop_warnings(conn: sqlite3.Connection, s: Settings, now: float) -> list[Signal]:
    """Warn about held cards the day before a pack drop (Tue/Fri by default)."""
    local = datetime.fromtimestamp(now, ZoneInfo(s.timezone))
    tomorrow = (local + timedelta(days=1)).weekday()
    if tomorrow not in s.drop_weekdays:
        return []
    day = (local + timedelta(days=1)).strftime("%A")
    return [Signal(DROP_WARNING, p.card_id, p.bucket, price=p.cost,
                   message=(f"New packs drop {day}. {_name(conn, p.card_id)} you hold at "
                            f"{p.cost:,} may dip; consider selling today if it's in profit."))
            for p in open_positions(conn)]


def watch_signals(conn: sqlite3.Connection, s: Settings, now: float,
                  threshold: float = 0.10) -> list[Signal]:
    rows = conn.execute(
        "SELECT * FROM observations WHERE kind = ? AND seen_at >= ? AND prev_price > 0",
        (TREND, now - max(s.poll_minutes * 60 * 1.5, 900))).fetchall()
    out = []
    for r in rows:
        pct = r["price"] / r["prev_price"] - 1
        if pct >= threshold:
            out.append(Signal(WATCH_UP, r["card_id"], ALL_BUCKET, price=r["price"],
                              message=(f"TRENDING UP {_name(conn, r['card_id'])}: "
                                       f"{r['prev_price']:,} -> {r['price']:,} (+{pct:.0%}).")))
    return out


def evaluate(conn: sqlite3.Connection, s: Settings, now: float) -> list[Signal]:
    return (buy_signals(conn, s, now) + sell_signals(conn, s, now)
            + drop_warnings(conn, s, now) + watch_signals(conn, s, now))


def record(conn: sqlite3.Connection, signals: list[Signal], s: Settings, now: float) -> list[Signal]:
    """Store signals, skipping repeats inside the cooldown. Returns the new ones."""
    new = []
    since = now - s.alert_cooldown_hours * 3600
    for sig in signals:
        dup = conn.execute(
            "SELECT 1 FROM signals WHERE kind = ? AND card_id = ? AND bucket = ? AND ts >= ?",
            (sig.kind, sig.card_id, sig.bucket, since)).fetchone()
        if dup:
            continue
        conn.execute(
            "INSERT INTO signals (ts, card_id, bucket, kind, price, fair, profit, message) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (now, sig.card_id, sig.bucket, sig.kind, sig.price, sig.fair, sig.profit, sig.message))
        new.append(sig)
    conn.commit()
    return new
