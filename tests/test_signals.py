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
    # Logged by hand, so identical prices count as separate sales.
    db.insert_observations(conn, [
        Observation(CARD, SALE, p, now - 3600 * (i + 1), badges=badges, source="manual")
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
        Observation(CARD, BID, 50_000, now, source="test", ends_at=now + 300),
        Observation(CARD, BID, 50_001, now, source="test", ends_at=now + 3600),
        Observation(CARD, BID, 50_002, now, source="test", ends_at=now + 120),  # too late to act
    ])
    buys = signals.buy_signals(conn, s, now)
    # Max bid = min(90,000 - 1,000, 90,000 / 1.05) = 85,714; profit is measured at that bid.
    assert len(buys) == 1 and buys[0].price == 85_714 and buys[0].profit == 90_000 - 85_714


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


def test_repeated_average_snapshots_do_not_count_as_sales():
    """Polling the same 2KDB average again must not create 'sales'."""
    from monitor.models import AVG_SALE
    conn = db.connect(":memory:"); s = settings(min_avg_volume=20); now = time.time()
    for i in range(5):
        db.insert_observations(conn, [Observation(CARD, AVG_SALE, 312_513, now - 60 * i,
                                                  badges=None, source="2kdb", volume=161)])
    assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 1
    fv = signals.fair_value(conn, CARD.card_id, "plain", now, s)
    assert fv.basis == "average" and fv.confidence == "average"
    assert fv.describe() == "2KDB average, 161 sales, all badge levels, cut 15%"
    assert fv.price == int(312_513 * 0.85)  # mixed-badge average is discounted for one listing
    # A changed average is stored, still not as a sale.
    db.insert_observations(conn, [Observation(CARD, AVG_SALE, 300_000, now + 60, badges=None,
                                              source="2kdb", volume=165)])
    assert signals._sale_prices(conn, CARD.card_id, None, 0) == []


def test_average_without_volume_does_not_trigger_buy():
    from monitor.models import AVG_SALE
    conn = db.connect(":memory:"); s = settings(min_avg_volume=20); now = time.time()
    db.insert_observations(conn, [
        Observation(CARD, AVG_SALE, 300_000, now, badges=None, source="2kdb"),  # no volume
        Observation(CARD, BUY_NOW, 150_000, now, source="2kdb"),
    ])
    assert signals.buy_signals(conn, s, now) == []
    db.insert_observations(conn, [
        Observation(CARD, AVG_SALE, 300_000, now + 1, badges=None, source="2kdb", volume=50)])
    [sig] = signals.buy_signals(conn, s, now)
    assert sig.confidence == "average" and "2KDB average" in sig.basis


def test_same_scraped_sale_seen_on_two_polls_is_stored_once():
    conn = db.connect(":memory:"); now = time.time()
    b = Badges(lgd=4, hof=27)
    first = Observation(CARD, SALE, 1_347_750, now - 6 * 3600, badges=b, source="2kdb")
    later = Observation(CARD, SALE, 1_347_750, now - 6 * 3600 + 1800, badges=b, source="2kdb")
    other = Observation(CARD, SALE, 1_347_750, now - 6 * 3600, badges=Badges(lgd=1), source="2kdb")
    db.insert_observations(conn, [first]); db.insert_observations(conn, [later, other])
    assert len(signals._sale_prices(conn, CARD.card_id, None, 0)) == 2


def test_bid_signal_shows_ceiling_not_current_bid():
    """Worth 6,690 with a 900 bid: advise the most you should bid, not 945."""
    conn = db.connect(":memory:"); s = settings(min_profit=1000, min_roi=0.05); now = time.time()
    seed_sales(conn, now, [6_690] * 3)
    db.insert_observations(conn, [Observation(CARD, BID, 900, now, source="test", ends_at=now + 300)])
    [sig] = signals.buy_signals(conn, s, now)
    assert sig.price == 5_021 and sig.profit == 1_000  # 6,690 * 0.9 = 6,021 net
    # A bid already above the ceiling is not flagged.
    conn2 = db.connect(":memory:"); seed_sales(conn2, now, [6_690] * 3)
    db.insert_observations(conn2, [Observation(CARD, BID, 5_000, now, source="test", ends_at=now + 300)])
    assert signals.buy_signals(conn2, s, now) == []


def test_old_version_signals_do_not_block_new_ones():
    conn = db.connect(":memory:"); s = settings(alert_cooldown_hours=6); now = time.time()
    conn.execute("INSERT INTO signals (ts, card_id, bucket, kind, message) VALUES (?, ?, 'plain', 'BUY', 'old')",
                 (now, CARD.card_id))
    sig = signals.Signal(signals.BUY, CARD.card_id, "plain", "new")
    assert len(signals.record(conn, [sig], s, now + 60)) == 1


def test_offline_errors_do_not_count_toward_pause():
    from monitor import service
    conn = db.connect(":memory:")
    s = Settings(db_path=":memory:", twokdb_enabled=True, ntfy_topic="")

    def offline():
        raise RuntimeError("Page.goto: net::ERR_INTERNET_DISCONNECTED at https://2kdb.net/")

    for _ in range(5):
        service.collect(conn, s, fetch=offline)
    assert db.get_state(conn, service.BLOCK_KEY) is None
    assert db.get_state(conn, service.FAIL_KEY) is None


def test_auction_too_close_to_ending_is_skipped():
    conn = db.connect(":memory:"); s = settings(min_act_minutes=4); now = time.time()
    seed_sales(conn, now, [100_000] * 3)
    db.insert_observations(conn, [Observation(CARD, BID, 50_000, now, source="test", ends_at=now + 180)])
    assert signals.buy_signals(conn, s, now) == []
    assert len(signals.buy_signals(conn, settings(min_act_minutes=2), now)) == 1
