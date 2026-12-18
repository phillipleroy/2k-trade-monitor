import time
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import db, signals
from monitor.config import Settings
from monitor.models import BID, BUY_NOW, SALE, Badges, Card, Observation

CARD = Card("2kdb:1", "Test Player", 95, "MAGMA")


def settings(**kw):
    base = dict(db_path=":memory:", ah_tax=0.10, min_profit=1000, min_roi=0.05, min_samples=3,
                drop_weekdays=[], ntfy_topic="")
    base.update(kw)
    return Settings(**base)


def seed_sales(conn, now, prices, badges=Badges()):
    db.insert_observations(conn, [
        Observation(CARD, SALE, p, now - 3600 * (i + 1), badges=badges, source="test")
        for i, p in enumerate(prices)])


def test_fair_value_uses_exact_bucket_then_falls_back():
    conn = db.connect(":memory:"); s = settings(); now = time.time()
    seed_sales(conn, now, [100_000, 110_000, 120_000])
    fv = signals.fair_value(conn, CARD.card_id, "plain", now, s)
    assert fv.price == 110_000 and fv.confidence == "high"
    fv2 = signals.fair_value(conn, CARD.card_id, "2L-20H", now, s)
    assert fv2.bucket == "all" and fv2.confidence == "low"


def test_buy_signal_when_listing_below_fair_value():
    conn = db.connect(":memory:"); s = settings(); now = time.time()
    seed_sales(conn, now, [100_000, 100_000, 100_000])
    db.insert_observations(conn, [
        Observation(CARD, BUY_NOW, 70_000, now, source="test"),      # 90k net - 70k = 20k -> BUY
        Observation(CARD, BUY_NOW, 95_000, now + 1, source="test"),  # loses money after tax
    ])
    buys = signals.buy_signals(conn, s, now)
    assert [b.price for b in buys] == [70_000]
    assert buys[0].profit == 20_000


def test_bid_signal_only_when_ending_soon():
    conn = db.connect(":memory:"); s = settings(ending_soon_minutes=10); now = time.time()
    seed_sales(conn, now, [100_000] * 3)
    db.insert_observations(conn, [
        Observation(CARD, BID, 50_000, now, source="test", ends_at=now + 120),
        Observation(CARD, BID, 50_001, now, source="test", ends_at=now + 3600),
    ])
    buys = signals.buy_signals(conn, s, now)
    assert len(buys) == 1 and buys[0].price == int(50_000 * signals.OUTBID_MARKUP)


def test_take_profit_and_pnl():
    conn = db.connect(":memory:"); s = settings(take_profit_roi=0.10); now = time.time()
    db.upsert_card(conn, CARD)
    conn.execute("INSERT INTO trades (card_id, bucket, side, price, ts) VALUES (?, 'plain', 'buy', 50000, ?)", (CARD.card_id, now - 10))
    conn.execute("INSERT INTO trades (card_id, bucket, side, price, ts) VALUES (?, 'plain', 'buy', 60000, ?)", (CARD.card_id, now - 5))
    conn.execute("INSERT INTO trades (card_id, bucket, side, price, ts) VALUES (?, 'plain', 'sell', 70000, ?)", (CARD.card_id, now - 1))
    conn.commit()
    assert signals.realized_pnl(conn, 0.10) == 70000 * 0.9 - 50000
    [pos] = signals.open_positions(conn)
    assert pos.cost == 60000
    seed_sales(conn, now, [80_000] * 3)
    kinds = [x.kind for x in signals.sell_signals(conn, s, now)]
    assert kinds == [signals.TAKE_PROFIT]


def test_drop_warning_day_before_drop():
    conn = db.connect(":memory:"); now = time.time()
    tomorrow = (datetime.fromtimestamp(now, ZoneInfo("Europe/Amsterdam")).weekday() + 1) % 7
    s = settings(drop_weekdays=[tomorrow])
    db.upsert_card(conn, CARD)
    conn.execute("INSERT INTO trades (card_id, bucket, side, price, ts) VALUES (?, 'plain', 'buy', 50000, ?)", (CARD.card_id, now))
    conn.commit()
    assert [w.kind for w in signals.drop_warnings(conn, s, now)] == [signals.DROP_WARNING]
    assert signals.drop_warnings(conn, settings(drop_weekdays=[(tomorrow + 1) % 7]), now) == []


def test_record_dedupes_within_cooldown():
    conn = db.connect(":memory:"); s = settings(alert_cooldown_hours=6); now = time.time()
    sig = signals.Signal(signals.BUY, CARD.card_id, "plain", "msg")
    assert len(signals.record(conn, [sig], s, now)) == 1
    assert signals.record(conn, [sig], s, now + 60) == []
    assert len(signals.record(conn, [sig], s, now + 7 * 3600)) == 1
