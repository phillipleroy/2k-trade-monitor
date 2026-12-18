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
