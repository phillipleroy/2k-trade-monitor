import pytest

from monitor import db, service
from monitor.config import Settings
from monitor.sources import twokdb


@pytest.mark.parametrize("status,title,html", [
    (403, "", ""), (429, "", ""), (503, "", ""),
    (200, "Just a moment...", ""),
    (200, "2KDB", '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate"></script>'),
])
def test_block_pages_are_detected(status, title, html):
    with pytest.raises(twokdb.Blocked):
        twokdb.check_response(status, title, html)


def test_normal_page_passes():
    twokdb.check_response(200, "NBA 2K27 Auction House Market Overview / 2KDB", "<main>ok</main>")


def test_block_pauses_collector_until_resumed():
    conn = db.connect(":memory:")
    s = Settings(db_path=":memory:", twokdb_enabled=True, ntfy_topic="")
    calls = []

    def blocked_fetch():
        calls.append(1)
        raise twokdb.Blocked("HTTP 429")

    assert service.collect(conn, s, fetch=blocked_fetch) == 0
    assert db.get_state(conn, service.BLOCK_KEY)["reason"] == "HTTP 429"
    # Paused: further cycles do not touch 2KDB at all.
    assert service.collect(conn, s, fetch=blocked_fetch) == 0
    assert len(calls) == 1
    db.set_state(conn, service.BLOCK_KEY, None)  # what the Resume button does
    service.collect(conn, s, fetch=lambda: [])
    assert db.get_state(conn, service.BLOCK_KEY) is None


def test_resume_endpoint_clears_block():
    from fastapi.testclient import TestClient
    from monitor.api import create_app
    app = create_app(Settings(db_path=":memory:", twokdb_enabled=True), run_loop=False)
    c = TestClient(app)
    conn = app.state.conn
    db.set_state(conn, service.BLOCK_KEY, {"reason": "HTTP 403", "at": 1})
    assert c.get("/api/status").json()["twokdb_blocked"]["reason"] == "HTTP 403"
    c.post("/api/collector/resume")
    assert c.get("/api/status").json()["twokdb_blocked"] is None


def test_repeated_failures_pause_collector():
    conn = db.connect(":memory:")
    s = Settings(db_path=":memory:", twokdb_enabled=True, ntfy_topic="")
    calls = []

    def hanging_fetch():
        calls.append(1)
        raise TimeoutError("Timeout 30000ms exceeded")

    for _ in range(5):
        service.collect(conn, s, fetch=hanging_fetch)
    assert len(calls) == service.MAX_FAILS_IN_A_ROW
    assert "failed checks in a row" in db.get_state(conn, service.BLOCK_KEY)["reason"]


def test_a_success_resets_the_failure_count():
    conn = db.connect(":memory:")
    s = Settings(db_path=":memory:", twokdb_enabled=True, ntfy_topic="")

    def fail():
        raise TimeoutError("t")

    service.collect(conn, s, fetch=fail); service.collect(conn, s, fetch=fail)
    service.collect(conn, s, fetch=lambda: [])
    service.collect(conn, s, fetch=fail); service.collect(conn, s, fetch=fail)
    assert db.get_state(conn, service.BLOCK_KEY) is None
