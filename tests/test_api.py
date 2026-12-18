from fastapi.testclient import TestClient

from monitor.api import create_app
from monitor.config import Settings


def client():
    return TestClient(create_app(Settings(db_path=":memory:", min_samples=2, min_profit=500,
                                          min_roi=0.05, drop_weekdays=[]), run_loop=False))


def test_manual_flow():
    c = client()
    card = c.post("/api/cards", json={"name": "Test Guy", "ovr": 94, "theme": "DM"}).json()
    cid = card["card_id"]
    for p in (10_000, 10_000):
        assert c.post("/api/observations", json={"card_id": cid, "kind": "sale", "price": p}).status_code == 200
    c.post("/api/observations", json={"card_id": cid, "kind": "buy_now", "price": 7_000})
    assert c.post("/api/poll").json()["signals"] == 1
    sigs = c.get("/api/signals").json()
    assert sigs[0]["kind"] == "BUY" and "Test Guy" in sigs[0]["message"]

    c.post("/api/trades", json={"card_id": cid, "side": "buy", "price": 7_000})
    port = c.get("/api/portfolio").json()
    assert port["positions"][0]["unrealized"] == 2_000  # 10k * 0.9 - 7k
    cards = c.get("/api/cards").json()
    assert cards[0]["fair"] == 10_000
    hist = c.get(f"/api/cards/{cid}/history").json()
    assert len(hist["observations"]) == 3
    assert c.get("/").status_code == 200


def test_rejects_bad_input():
    c = client()
    assert c.post("/api/observations", json={"card_id": "nope", "price": 5}).status_code == 404
    assert c.post("/api/trades", json={"card_id": "x", "side": "hold", "price": 5}).status_code == 422


def test_card_list_is_searchable(tmp_path, monkeypatch):
    import json
    from monitor import db
    cat = tmp_path / "cards.json"
    cat.write_text(json.dumps([
        {"id": "1", "name": "LaMelo Ball", "ovr": 96, "theme": "MAGMA", "collection": "Season 3"},
        {"id": "2", "name": "Allen Iverson", "ovr": 98, "theme": "GOAT", "collection": "Welcome to MyTEAM"},
    ]))
    monkeypatch.setattr(db.load_catalog, "__defaults__", (cat,))
    c = client()
    names = [x["name"] for x in c.get("/api/cards").json()]
    assert names == ["Allen Iverson", "LaMelo Ball"]  # highest OVR first
    assert [x["name"] for x in c.get("/api/cards?q=season").json()] == ["LaMelo Ball"]
    assert [x["card_id"] for x in c.get("/api/cards?q=melo").json()] == ["2kdb:1"]


def test_bundled_card_list_loads_and_filters_tradeable():
    c = client()
    all_cards = c.get("/api/cards?limit=2000").json()
    assert len(all_cards) == 1501
    tradeable = c.get("/api/cards?limit=2000&tradeable=true").json()
    assert len(tradeable) == 1109
    tatum = c.get("/api/cards?q=Jayson Tatum&limit=50").json()
    assert any(x["card_id"] == "2kdb:2755173" and x["theme"] == "MAGMA" for x in tatum)


def test_card_list_keeps_only_https_image_links(tmp_path):
    import json
    from monitor import db
    cat = tmp_path / "cards.json"
    cat.write_text(json.dumps([
        {"id": "1", "name": "A", "image_url": "https://example.com/a.png"},
        {"id": "2", "name": "B", "image_url": "javascript:alert(1)"},
    ]))
    conn = db.connect(":memory:")
    db.load_catalog(conn, cat)
    rows = dict(conn.execute("SELECT card_id, image_url FROM cards").fetchall())
    assert rows == {"2kdb:1": "https://example.com/a.png", "2kdb:2": None}


def test_signal_has_fields_for_the_dashboard():
    c = client()
    cid = c.post("/api/cards", json={"name": "Test Guy", "ovr": 94, "theme": "DM"}).json()["card_id"]
    for p in (10_000, 10_000):
        c.post("/api/observations", json={"card_id": cid, "kind": "sale", "price": p})
    c.post("/api/observations", json={"card_id": cid, "kind": "bid", "price": 6_000, "ends_in_minutes": 6})
    c.post("/api/poll")
    [sig] = c.get("/api/signals").json()
    assert sig["kind"] == "BUY" and sig["name"] == "Test Guy" and sig["theme"] == "DM"
    assert sig["detail"].startswith("Auction ending soon") and sig["ends_at"]
    assert sig["confidence"] == "high" and sig["basis"] == "2 sales"
    # Max bid keeps the margin: 10,000 * 0.9 = 9,000 net, minus 500 minimum profit.
    assert sig["price"] == 8_500 and sig["fair"] == 10_000 and sig["profit"] == 500


def test_clear_signals_hides_them_but_keeps_cooldown():
    c = client()
    cid = c.post("/api/cards", json={"name": "Test Guy", "ovr": 94}).json()["card_id"]
    for p in (10_000, 10_000):
        c.post("/api/observations", json={"card_id": cid, "kind": "sale", "price": p})
    c.post("/api/observations", json={"card_id": cid, "kind": "buy_now", "price": 7_000})
    c.post("/api/poll")
    assert len(c.get("/api/signals").json()) == 1
    assert c.post("/api/signals/clear").json()["cleared"] == 1
    assert c.get("/api/signals").json() == []
    c.post("/api/poll")  # same opportunity inside the cooldown: not shown again
    assert c.get("/api/signals").json() == []


def test_ended_auction_signals_are_hidden(monkeypatch):
    import time as _time
    c = client()
    cid = c.post("/api/cards", json={"name": "Test Guy", "ovr": 94}).json()["card_id"]
    for p in (10_000, 10_000):
        c.post("/api/observations", json={"card_id": cid, "kind": "sale", "price": p})
    c.post("/api/observations", json={"card_id": cid, "kind": "bid", "price": 6_000, "ends_in_minutes": 6})
    c.post("/api/poll")
    assert len(c.get("/api/signals").json()) == 1
    real = _time.time
    monkeypatch.setattr(_time, "time", lambda: real() + 7 * 60)  # the auction is over
    assert c.get("/api/signals").json() == []
    assert len(c.get("/api/signals?include_ended=true").json()) == 1


def test_history_reports_live_prices():
    c = client()
    cid = c.post("/api/cards", json={"name": "Test Guy", "ovr": 94}).json()["card_id"]
    c.post("/api/observations", json={"card_id": cid, "kind": "sale", "price": 10_000})
    for p in (9_500, 9_000):
        c.post("/api/observations", json={"card_id": cid, "kind": "buy_now", "price": p})
    c.post("/api/observations", json={"card_id": cid, "kind": "bid", "price": 6_000, "ends_in_minutes": 6})
    c.post("/api/observations", json={"card_id": cid, "kind": "bid", "price": 8_000, "ends_in_minutes": -1})
    live = c.get(f"/api/cards/{cid}/history").json()["live"]
    assert live["buy_now"]["price"] == 9_000 and live["bid"]["price"] == 6_000
    assert live["last_sale"]["price"] == 10_000
