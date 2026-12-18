"""Turn rows extracted from 2KDB pages into Observations.

The browser-side extraction (see sources/twokdb.py) returns one dict per card
row: {"section", "id", "alt", "text"}, where text is the row's visible text
with line breaks replaced by " | ". Keeping parsing here, in pure Python,
lets it be tested against saved fixtures without a browser.
"""
from __future__ import annotations

import re
from typing import Iterable

from .models import (
    AVG_SALE, BID, BUY_NOW, MIN_BUYOUT, SALE, TREND, Badges, Card, Observation,
)

SOURCE = "2kdb"

_PRICE = re.compile(r"([\d,]+)\s*MT")
_BADGE = re.compile(r"(\d+)\s*(LGD|HOF|GLD)")
_ALT = re.compile(r"^\((?P<theme>[^)]*)\)\s*(?P<name>.+?)\s*\((?P<ovr>\d+)\s*OVR\)$")
_AGO = re.compile(r"(\d+|an?|a few)\s+(second|minute|hour|day|week)s?\s+ago")
_CLOCK = re.compile(r"^(\d+):(\d{2}):(\d{2})$")
_VOLUME = re.compile(r"(\d[\d,]*)\s*\|?\s*SALES", re.I)
_UNIT = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800}


def parse_price(text: str) -> int | None:
    m = _PRICE.search(text)
    return int(m.group(1).replace(",", "")) if m else None


def parse_badges(text: str) -> Badges:
    b = Badges()
    for count, kind in _BADGE.findall(text):
        setattr(b, kind.lower(), int(count))
    return b


def parse_ago(text: str, now: float) -> float | None:
    m = _AGO.search(text)
    if not m:
        return None
    qty = m.group(1)
    n = 1 if qty in ("a", "an") else 3 if qty == "a few" else int(qty)
    return now - n * _UNIT[m.group(2)]


def parse_clock(text: str) -> int | None:
    """'00:01:43' -> 103 seconds."""
    m = _CLOCK.match(text.strip())
    if not m:
        return None
    h, mi, s = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + s


def _volume(text: str) -> int | None:
    m = _VOLUME.search(text)
    return int(m.group(1).replace(",", "")) if m else None


def _parts(text: str) -> list[str]:
    return [p.strip() for p in text.split("|") if p.strip()]


def card_from_row(row: dict) -> Card:
    parts = _parts(row.get("text", ""))
    name = parts[0] if parts and not _CLOCK.match(parts[0]) else row.get("name") or "Unknown"
    ovr = theme = None
    alt = (row.get("alt") or "").strip()
    m = _ALT.match(alt)
    if m:
        name, theme, ovr = m.group("name"), m.group("theme"), int(m.group("ovr"))
    else:
        for p in parts[1:]:
            if p.isdigit() and 40 <= int(p) <= 99:
                ovr = int(p)
                break
    return Card(card_id=f"2kdb:{row['id']}", name=name, ovr=ovr, theme=theme)


def parse_market_rows(rows: Iterable[dict], now: float) -> list[Observation]:
    """Rows from https://2kdb.net/auction-house/27/market."""
    out: list[Observation] = []
    for row in rows:
        section = (row.get("section") or "").upper()
        text = row.get("text", "")
        card = card_from_row(row)
        prices = [int(p.replace(",", "")) for p in _PRICE.findall(text)]
        if not prices:
            continue
        if section.startswith("LATEST PACKS DROP"):
            out.append(Observation(card, AVG_SALE, prices[0], now, badges=None, source=SOURCE))
            if "~" in text and len(prices) > 1:
                out.append(Observation(card, MIN_BUYOUT, prices[1], now, badges=None, source=SOURCE))
        elif section.startswith("RECENT HIGH-VALUE SALES"):
            ts = parse_ago(text, now) or now
            out.append(Observation(card, SALE, prices[-1], ts, badges=parse_badges(text), source=SOURCE))
        elif section.startswith("MOST ACTIVE"):
            out.append(Observation(card, AVG_SALE, prices[0], now, badges=None, source=SOURCE,
                                   volume=_volume(text)))
        elif section.startswith("MARKET TRENDS") and len(prices) >= 2:
            out.append(Observation(card, TREND, prices[1], now, badges=None,
                                   source=SOURCE, prev_price=prices[0], volume=_volume(text)))
    return out


def parse_listing_rows(rows: Iterable[dict], now: float) -> list[Observation]:
    """Rows from https://2kdb.net/auction-house/27/active-listings."""
    out: list[Observation] = []
    for row in rows:
        text = row.get("text", "")
        parts = _parts(text)
        card = card_from_row({**row, "text": ""})
        badges = parse_badges(text)
        remaining = parse_clock(parts[0]) if parts else None
        ends_at = now + remaining if remaining is not None else None
        upper = text.upper()
        if "FINAL BID" in upper:
            # An auction that just ended: a real sale at the final bid.
            final = parse_price(text[upper.find("FINAL BID"):])
            if final:
                out.append(Observation(card, SALE, final, now, badges=badges, source=SOURCE))
            continue
        bids_m = re.search(r"(\d+)\s*BIDS?", text)
        bids = int(bids_m.group(1)) if bids_m else None
        bid_part = text[upper.find("CURRENT BID"):upper.find("BUY IT NOW")] if "CURRENT BID" in upper else ""
        bin_part = text[upper.find("BUY IT NOW"):] if "BUY IT NOW" in upper else ""
        bid = parse_price(bid_part)
        bin_ = parse_price(bin_part.split("|")[1] if bin_part.count("|") >= 1 else "")
        if bid:
            out.append(Observation(card, BID, bid, now, badges=badges, source=SOURCE,
                                   ends_at=ends_at, bids=bids))
        if bin_:
            out.append(Observation(card, BUY_NOW, bin_, now, badges=badges, source=SOURCE,
                                   ends_at=ends_at, bids=bids))
    return out
