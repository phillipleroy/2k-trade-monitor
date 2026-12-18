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
from .models import ALL_BUCKET, AVG_SALE, BID, BUY_NOW, MIN_BUYOUT, SALE, TREND

BUY = "BUY"
TAKE_PROFIT = "SELL_TAKE_PROFIT"
STOP_LOSS = "SELL_STOP_LOSS"
DROP_WARNING = "DROP_WARNING"
WATCH_UP = "WATCH_TRENDING_UP"

# Guess: to win an auction you usually need to beat the current bid by a few
# percent. A live auction is only flagged if current bid x this still fits
# under the maximum bid that keeps your margin.
OUTBID_MARKUP = 1.05

# Bump when signal logic changes in a way that makes older stored signals
# wrong; older signals then no longer block new ones through the cooldown.
SIGNAL_VERSION = 2


@dataclass
class FairValue:
    price: int
    samples: int       # real sales behind the estimate (for "average", the source's sale count)
    bucket: str        # bucket the estimate came from (may be "all" as fallback)
    confidence: str    # "high": enough sales in the exact badge bucket; "low": badge mix;
                       # "average": no sale history, only a source-reported average
    basis: str = "sales"  # "sales" or "average"
    discounted: bool = False  # average lowered because it mixes badge levels
    discount: float = 0.0

    def describe(self) -> str:
        if self.basis == "average":
            n = f", {self.samples} sales" if self.samples else ""
            cut = f", all badge levels, cut {self.discount:.0%}" if self.discounted else ", all badge levels"
            return f"2KDB average{n}{cut}"
        return f"{self.samples} sales"


@dataclass
class Signal:
    kind: str
    card_id: str
    bucket: str
    message: str
    price: int | None = None
    fair: int | None = None
    profit: int | None = None
    detail: str | None = None      # short "what to do" line for the dashboard
    confidence: str | None = None  # FairValue.confidence
    basis: str | None = None       # FairValue.describe(), e.g. "12 sales"
    ends_at: float | None = None   # for auctions
    name: str | None = None        # card label for alert titles


@dataclass
class Position:
    card_id: str
    bucket: str
    cost: int
    bought_at: float
    trade_id: int


def _sale_prices(conn, card_id: str, bucket: str | None, since: float) -> list[int]:
    """Prices of individual completed sales (scraped or logged by hand)."""
    q = "SELECT price FROM observations WHERE card_id = ? AND ts >= ? AND kind = ?"
    args: list = [card_id, since, SALE]
    if bucket is not None:
        q += " AND bucket = ?"
        args.append(bucket)
    return [r[0] for r in conn.execute(q, args)]


def latest_average(conn, card_id: str, since: float):
    """Most recent source-reported average sale price for a card, if any."""
    return conn.execute(
        "SELECT price, volume FROM observations WHERE card_id = ? AND kind = ? AND ts >= ? "
        "ORDER BY ts DESC LIMIT 1", (card_id, AVG_SALE, since)).fetchone()


def fair_value(conn: sqlite3.Connection, card_id: str, bucket: str, now: float,
               s: Settings) -> FairValue | None:
    """Median of real sales; falls back to the latest source average.

    Repeated snapshots of the same average never count as extra sales.
    """
    since = now - s.fair_window_hours * 3600
    if bucket != ALL_BUCKET:
        exact = _sale_prices(conn, card_id, bucket, since)
        if len(exact) >= s.min_samples:
            return FairValue(int(statistics.median(exact)), len(exact), bucket, "high")
    allp = _sale_prices(conn, card_id, None, since)
    if len(allp) >= s.min_samples:
        conf = "high" if bucket == ALL_BUCKET else "low"
        return FairValue(int(statistics.median(allp)), len(allp), ALL_BUCKET, conf)
    avg = latest_average(conn, card_id, since)
    if avg:
        price = avg["price"]
        if bucket != ALL_BUCKET:
            # 2KDB's average mixes every badge level, so it overstates what a
            # specific listing (often one with few badges) will resell for.
            price = int(price * (1 - s.avg_discount))
        return FairValue(price, avg["volume"] or 0, ALL_BUCKET, "average", basis="average",
                         discounted=bucket != ALL_BUCKET and s.avg_discount > 0,
                         discount=s.avg_discount)
    if allp:  # a few sales but below min_samples: show it, signals will skip it
        return FairValue(int(statistics.median(allp)), len(allp), ALL_BUCKET, "low")
    return None


def usable_for_signals(fv: FairValue | None, s: Settings) -> bool:
    if fv is None:
        return False
    if fv.basis == "average":
        # An average only counts if the source says many sales sit behind it.
        return fv.samples >= s.min_avg_volume
    return fv.samples >= s.min_samples


def trend_pct(conn: sqlite3.Connection, card_id: str, bucket: str, now: float) -> float | None:
    """Change of the last 6h median sale vs the 6-48h median, as a fraction.

    Uses individual sales only; falls back to the source's latest trend figure.
    """
    b = None if bucket == ALL_BUCKET else bucket
    short = _sale_prices(conn, card_id, b, now - 6 * 3600)
    older = [r[0] for r in conn.execute(
        "SELECT price FROM observations WHERE card_id = ? AND kind = ? AND ts >= ? AND ts < ?"
        + (" AND bucket = ?" if b else ""),
        [card_id, SALE, now - 48 * 3600, now - 6 * 3600] + ([b] if b else []))]
    if len(short) >= 2 and len(older) >= 2:
        return statistics.median(short) / statistics.median(older) - 1
    row = conn.execute(
        "SELECT price, prev_price FROM observations WHERE card_id = ? AND kind = ? "
        "ORDER BY ts DESC LIMIT 1", (card_id, TREND)).fetchone()
    if row and row["prev_price"]:
        return row["price"] / row["prev_price"] - 1
    return None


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
        is_bid = r["kind"] == BID
        # Auctions: only ones ending soon, but not so soon that they are over
        # before you can find them in game (polls are minutes apart).
        if is_bid and (r["ends_at"] is None or not (
                now + s.min_act_minutes * 60 <= r["ends_at"] <= now + s.ending_soon_minutes * 60)):
            continue
        fv = fair_value(conn, r["card_id"], r["bucket"], now, s)
        if not usable_for_signals(fv, s):
            continue
        net = fv.price * (1 - s.ah_tax)  # what reselling at fair value brings in
        if is_bid:
            # Highest bid that still leaves your margin: profit >= min_profit and
            # profit >= min_roi of what you pay.
            max_bid = int(min(net - s.min_profit, net / (1 + s.min_roi)))
            # Only worth flagging if you can still outbid at or under that ceiling.
            if r["price"] * OUTBID_MARKUP > max_bid:
                continue
            cost = max_bid
            how = f"auction ending soon, current bid {r['price']:,}, bid up to {max_bid:,}"
            detail = f"Auction ending soon · current bid {r['price']:,} · don't bid over {max_bid:,}"
        else:
            cost = r["price"]
            how = f"Buy Now at {cost:,}" if r["kind"] == BUY_NOW else f"lowest buyout ~{cost:,}"
            detail = f"Buy Now {cost:,}" if r["kind"] == BUY_NOW else f"Lowest buyout ~{cost:,}"
        profit = int(net - cost)
        if profit >= s.min_profit and profit >= cost * s.min_roi:
            conf = {"high": "", "low": " (low confidence: badge mix)",
                    "average": " (based on 2KDB's average, not individual sales)"}[fv.confidence]
            out.append(Signal(
                BUY, r["card_id"], r["bucket"], price=cost, fair=fv.price, profit=profit,
                detail=detail, confidence=fv.confidence, basis=fv.describe(),
                ends_at=r["ends_at"] if is_bid else None,
                message=(f"BUY {_name(conn, r['card_id'])}{_bucket_label(r['bucket'])}: {how}. "
                         f"Fair value ~{fv.price:,} ({fv.describe()}). "
                         f"Profit after tax at that price ~{profit:,} MTP{conf}.")))
    return out


def sell_signals(conn: sqlite3.Connection, s: Settings, now: float) -> list[Signal]:
    out = []
    for p in open_positions(conn):
        fv = fair_value(conn, p.card_id, p.bucket, now, s)
        if not usable_for_signals(fv, s):
            continue
        net = fv.price * (1 - s.ah_tax)
        label = f"{_name(conn, p.card_id)}{_bucket_label(p.bucket)}"
        if net >= p.cost * (1 + s.take_profit_roi):
            out.append(Signal(TAKE_PROFIT, p.card_id, p.bucket, price=fv.price, fair=fv.price,
                              profit=int(net - p.cost), confidence=fv.confidence,
                              basis=fv.describe(),
                              detail=f"List at ~{fv.price:,} · you paid {p.cost:,}",
                              message=(f"SELL {label}: worth ~{fv.price:,}, you paid {p.cost:,}. "
                                       f"Listing now nets ~{int(net - p.cost):,} MTP after tax.")))
        elif fv.price <= p.cost * (1 - s.stop_loss_pct):
            out.append(Signal(STOP_LOSS, p.card_id, p.bucket, price=fv.price, fair=fv.price,
                              profit=int(net - p.cost), confidence=fv.confidence,
                              basis=fv.describe(),
                              detail=f"Now ~{fv.price:,} · you paid {p.cost:,}",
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
                   detail=f"Packs drop {day} · you hold at {p.cost:,}",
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
                              detail=f"{r['prev_price']:,} → {r['price']:,} (+{pct:.0%})",
                              message=(f"TRENDING UP {_name(conn, r['card_id'])}: "
                                       f"{r['prev_price']:,} -> {r['price']:,} (+{pct:.0%}).")))
    return out


def evaluate(conn: sqlite3.Connection, s: Settings, now: float) -> list[Signal]:
    out = (buy_signals(conn, s, now) + sell_signals(conn, s, now)
           + drop_warnings(conn, s, now) + watch_signals(conn, s, now))
    for sig in out:
        sig.name = _name(conn, sig.card_id)
    return out


def record(conn: sqlite3.Connection, signals: list[Signal], s: Settings, now: float) -> list[Signal]:
    """Store signals, skipping repeats inside the cooldown. Returns the new ones."""
    new = []
    since = now - s.alert_cooldown_hours * 3600
    for sig in signals:
        dup = conn.execute(
            "SELECT 1 FROM signals WHERE kind = ? AND card_id = ? AND bucket = ? AND ts >= ?"
            " AND version = ?",
            (sig.kind, sig.card_id, sig.bucket, since, SIGNAL_VERSION)).fetchone()
        if dup:
            continue
        conn.execute(
            "INSERT INTO signals (ts, card_id, bucket, kind, price, fair, profit, message,"
            " detail, confidence, basis, ends_at, version)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (now, sig.card_id, sig.bucket, sig.kind, sig.price, sig.fair, sig.profit, sig.message,
             sig.detail, sig.confidence, sig.basis, sig.ends_at, SIGNAL_VERSION))
        new.append(sig)
    conn.commit()
    return new
