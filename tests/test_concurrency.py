"""Overlapping requests must not share one sqlite3 connection across threads."""
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import uvicorn

from monitor.api import create_app
from monitor.config import Settings


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_overlapping_requests_do_not_fail(tmp_path):
    app = create_app(Settings(db_path=str(tmp_path / "t.db"), drop_weekdays=[]), run_loop=False)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(f"{base}/api/status", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.05)

    paths = ["/api/cards", "/api/cards?q=a", "/api/signals", "/api/portfolio",
             "/api/trades", "/api/status"]
    failures = []
    try:
        with httpx.Client(timeout=30) as client, ThreadPoolExecutor(len(paths)) as pool:
            for _ in range(25):
                for path, r in zip(paths, pool.map(lambda p: client.get(base + p), paths)):
                    if r.status_code != 200:
                        failures.append((path, r.status_code))
                # mix in a write so readers and a writer overlap too
                client.post(f"{base}/api/poll")
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    assert failures == []
