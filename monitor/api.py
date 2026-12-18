"""FastAPI app: JSON API + the dashboard."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, service, signals
from .config import Settings
from .models import KINDS, Badges, Card, Observation

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class CardIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    ovr: int | None = Field(default=None, ge=40, le=99)
    theme: str | None = Field(default=None, max_length=40)


class ObservationIn(BaseModel):
    card_id: str
    kind: str = "sale"
    price: int = Field(gt=0)
    lgd: int = 0
    hof: int = 0
    gld: int = 0
    ends_in_minutes: float | None = None


class TradeIn(BaseModel):
    card_id: str
    side: str = Field(pattern="^(buy|sell)$")
    price: int = Field(gt=0)
    lgd: int = 0
    hof: int = 0
    gld: int = 0
    note: str | None = Field(default=None, max_length=200)


class WatchIn(BaseModel):
    watched: bool


def create_app(settings: Settings | None = None, run_loop: bool = True) -> FastAPI:
    s = settings or Settings.from_env()
    path = s.db_path
    if path == ":memory:":  # tests: a throwaway file so every thread sees the same data
        fd, path = tempfile.mkstemp(suffix=".db", prefix="trade-monitor-")
        os.close(fd)
    conn = db.ThreadLocalConnection(path)
    log.info("card list: %d cards loaded", db.load_catalog(conn))
    lock = threading.Lock()
    state = {"last_cycle": None, "last_result": None}

    def cycle():
        with lock:
            state["last_result"] = service.run_cycle(conn, s)
            state["last_cycle"] = time.time()
        return state["last_result"]

    async def loop():
        while True:
            try:
                await asyncio.to_thread(cycle)
            except Exception:
                log.exception("poll cycle failed")
            await asyncio.sleep(s.poll_minutes * 60)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(loop()) if run_loop else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="2K27 Trade Monitor", lifespan=lifespan)
    app.state.conn = conn
    app.state.settings = s

    def card_or_404(card_id: str) -> Card:
        card = db.get_card(conn, card_id)
        if not card:
            raise HTTPException(404, "card not found")
        return card

    @app.get("/api/status")
    def status():
        return {
            "twokdb_enabled": s.twokdb_enabled,
            "poll_minutes": s.poll_minutes,
            "ah_tax": s.ah_tax,
            "alerts": bool(s.ntfy_topic),
            "last_cycle": state["last_cycle"],
            "last_result": state["last_result"],
            "observations": conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
            "twokdb_blocked": db.get_state(conn, service.BLOCK_KEY),
        }

    @app.post("/api/collector/resume")
    def resume_collector():
        """Clear a 2KDB block so the next cycle tries again."""
        db.set_state(conn, service.BLOCK_KEY, None)
        return {"ok": True}

    @app.post("/api/poll")
    def poll():
        return cycle()

    @app.get("/api/cards")
    def cards(q: str = "", watched: bool = False, tradeable: bool = False, limit: int = 100):
        now = time.time()
        sql = """SELECT c.*, COUNT(o.id) AS n, MAX(o.ts) AS last_ts
                 FROM cards c LEFT JOIN observations o ON o.card_id = c.card_id
                 WHERE (c.name LIKE ? OR c.collection LIKE ? OR c.theme LIKE ?)"""
        if watched:
            sql += " AND c.watched = 1"
        if tradeable:  # hide cards the catalog marks as unauctionable
            sql += " AND COALESCE(c.auctionable, 1) = 1"
        sql += (" GROUP BY c.card_id ORDER BY c.watched DESC, (last_ts IS NULL), last_ts DESC,"
                " c.ovr DESC, c.name LIMIT ?")
        like = f"%{q.strip()}%"
        out = []
        for r in conn.execute(sql, (like, like, like, limit)):
            fv = signals.fair_value(conn, r["card_id"], "all", now, s)
            tr = signals.trend_pct(conn, r["card_id"], "all", now)
            out.append({**dict(r), "fair": fv.price if fv else None,
                        "samples": fv.samples if fv else 0,
                        "basis": fv.basis if fv else None,
                        "trend": round(tr, 4) if tr is not None else None})
        return out

    @app.post("/api/cards")
    def add_card(body: CardIn):
        slug = re.sub(r"[^a-z0-9]+", "-", f"{body.name} {body.ovr or ''} {body.theme or ''}".lower()).strip("-")
        card = Card(f"m:{slug}", body.name, body.ovr, body.theme)
        db.upsert_card(conn, card)
        conn.commit()
        return card.__dict__

    @app.post("/api/cards/{card_id}/watch")
    def watch(card_id: str, body: WatchIn):
        card_or_404(card_id)
        conn.execute("UPDATE cards SET watched = ? WHERE card_id = ?", (int(body.watched), card_id))
        conn.commit()
        return {"ok": True}

    @app.get("/api/cards/{card_id}/history")
    def history(card_id: str, hours: float = 168):
        card = card_or_404(card_id)
        rows = conn.execute(
            "SELECT * FROM observations WHERE card_id = ? AND ts >= ? ORDER BY ts",
            (card_id, time.time() - hours * 3600)).fetchall()
        buckets = sorted({r["bucket"] for r in rows})
        now = time.time()
        fair = {b: (fv.__dict__ if (fv := signals.fair_value(conn, card_id, b, now, s)) else None)
                for b in buckets}
        return {"card": card.__dict__, "observations": [dict(r) for r in rows], "fair": fair,
                "live": live_prices(card_id, now)}

    def live_prices(card_id: str, now: float) -> dict:
        """What the market shows right now: listings seen in the latest polls,
        plus the last sale. Old listings are left out (they may be sold)."""
        fresh_since = now - max(s.poll_minutes * 60 * 1.5, 900)
        rows = conn.execute(
            """SELECT * FROM observations WHERE card_id = ? AND kind IN ('buy_now', 'bid')
               AND seen_at >= ? AND (ends_at IS NULL OR ends_at > ?)""",
            (card_id, fresh_since, now)).fetchall()
        buy_now = min((r for r in rows if r["kind"] == "buy_now"), key=lambda r: r["price"], default=None)
        bid = max((r for r in rows if r["kind"] == "bid"), key=lambda r: r["price"], default=None)
        last = lambda kind: conn.execute(  # noqa: E731
            "SELECT * FROM observations WHERE card_id = ? AND kind = ? ORDER BY ts DESC LIMIT 1",
            (card_id, kind)).fetchone()
        pick = lambda r: dict(r) if r else None  # noqa: E731
        return {"buy_now": pick(buy_now), "bid": pick(bid), "last_sale": pick(last("sale")),
                "avg_sale": pick(last("avg_sale")), "min_buyout": pick(last("min_buyout")),
                "listings": len(rows), "fresh_minutes": round((now - fresh_since) / 60)}

    @app.post("/api/observations")
    def add_observation(body: ObservationIn):
        if body.kind not in KINDS:
            raise HTTPException(400, f"kind must be one of {sorted(KINDS)}")
        card = card_or_404(body.card_id)
        now = time.time()
        obs = Observation(card, body.kind, body.price, now,
                          badges=Badges(body.lgd, body.hof, body.gld), source="manual",
                          ends_at=now + body.ends_in_minutes * 60 if body.ends_in_minutes else None)
        db.insert_observations(conn, [obs])
        return {"ok": True}

    @app.get("/api/signals")
    def list_signals(limit: int = 100, include_ended: bool = False):
        # Auction signals disappear once the auction is over: nothing left to act on.
        rows = conn.execute(
            """SELECT s.*, c.name, c.ovr, c.theme, c.image_url FROM signals s
               LEFT JOIN cards c ON c.card_id = s.card_id
               WHERE s.cleared = 0 AND (? OR s.ends_at IS NULL OR s.ends_at > ?)
               ORDER BY s.ts DESC LIMIT ?""", (include_ended, time.time(), limit))
        return [dict(r) for r in rows]

    @app.post("/api/signals/clear")
    def clear_signals():
        """Hide every signal on the dashboard. They stay stored, so the alert
        cooldown still applies and cleared signals don't pop straight back."""
        cur = conn.execute("UPDATE signals SET cleared = 1 WHERE cleared = 0")
        conn.commit()
        return {"cleared": cur.rowcount}

    @app.get("/api/trades")
    def list_trades():
        rows = conn.execute(
            """SELECT t.*, c.name, c.ovr, c.theme FROM trades t
               LEFT JOIN cards c ON c.card_id = t.card_id ORDER BY t.ts DESC""")
        return [dict(r) for r in rows]

    @app.post("/api/trades")
    def add_trade(body: TradeIn):
        card_or_404(body.card_id)
        bucket = Badges(body.lgd, body.hof, body.gld).bucket()
        cur = conn.execute(
            "INSERT INTO trades (card_id, bucket, side, price, ts, note) VALUES (?, ?, ?, ?, ?, ?)",
            (body.card_id, bucket, body.side, body.price, time.time(), body.note))
        conn.commit()
        return {"id": cur.lastrowid}

    @app.delete("/api/trades/{trade_id}")
    def delete_trade(trade_id: int):
        conn.execute("DELETE FROM trades WHERE id = ?", (trade_id,))
        conn.commit()
        return {"ok": True}

    @app.get("/api/portfolio")
    def portfolio():
        now = time.time()
        positions = []
        for p in signals.open_positions(conn):
            fv = signals.fair_value(conn, p.card_id, p.bucket, now, s)
            card = db.get_card(conn, p.card_id)
            net = int(fv.price * (1 - s.ah_tax)) if fv else None
            positions.append({
                "card_id": p.card_id, "name": card.name if card else p.card_id,
                "ovr": card.ovr if card else None, "bucket": p.bucket, "cost": p.cost,
                "fair": fv.price if fv else None, "net_if_sold": net,
                "unrealized": net - p.cost if net is not None else None,
            })
        return {"positions": positions, "realized": signals.realized_pnl(conn, s.ah_tax),
                "unrealized": sum(p["unrealized"] or 0 for p in positions)}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
