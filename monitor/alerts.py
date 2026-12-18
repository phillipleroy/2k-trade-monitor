"""Push alerts to phone and desktop through ntfy (https://ntfy.sh).

Install the ntfy app on your phone and subscribe to your topic; on desktop,
open https://ntfy.sh/<topic> (or the ntfy desktop app) and allow notifications.
The dashboard also shows browser notifications while it is open.
"""
from __future__ import annotations

import logging

import httpx

from .config import Settings
from .signals import BUY, DROP_WARNING, STOP_LOSS, TAKE_PROFIT, WATCH_UP, Signal

log = logging.getLogger(__name__)

_TITLES = {
    BUY: ("Buy signal", "high", "moneybag"),
    TAKE_PROFIT: ("Sell signal", "high", "chart_with_upwards_trend"),
    STOP_LOSS: ("Price falling", "default", "chart_with_downwards_trend"),
    DROP_WARNING: ("Pack drop tomorrow", "default", "package"),
    WATCH_UP: ("Trending up", "low", "eyes"),
}


def send(signals: list[Signal], s: Settings, client: httpx.Client | None = None) -> int:
    if not s.ntfy_topic or not signals:
        for sig in signals:
            log.info("signal: %s", sig.message)
        return 0
    own = client is None
    client = client or httpx.Client(timeout=10)
    sent = 0
    try:
        for sig in signals:
            title, priority, tag = _TITLES.get(sig.kind, ("Signal", "default", "bell"))
            if sig.name:
                title = f"{title}: {sig.name}"
            body = sig.message
            if sig.detail:
                body = sig.detail + (f" | profit ~{sig.profit:,} MTP" if sig.profit else "")
            try:
                r = client.post(f"{s.ntfy_server.rstrip('/')}/{s.ntfy_topic}",
                                content=body.encode(),
                                # HTTP headers must be ASCII; the body carries full text.
                                headers={"Title": title.encode("ascii", "ignore").decode(), "Priority": priority, "Tags": tag})
                r.raise_for_status()
                sent += 1
            except httpx.HTTPError as e:
                log.warning("ntfy alert failed: %s", e)
    finally:
        if own:
            client.close()
    return sent


def send_text(title: str, body: str, s: Settings) -> bool:
    """One-off status alert (e.g. the collector was blocked)."""
    if not s.ntfy_topic:
        log.warning("%s: %s", title, body)
        return False
    try:
        httpx.post(f"{s.ntfy_server.rstrip('/')}/{s.ntfy_topic}", content=body.encode(),
                   headers={"Title": title.encode("ascii", "ignore").decode(),
                            "Priority": "high", "Tags": "warning"}, timeout=10).raise_for_status()
        return True
    except httpx.HTTPError as e:
        log.warning("ntfy alert failed: %s", e)
        return False
