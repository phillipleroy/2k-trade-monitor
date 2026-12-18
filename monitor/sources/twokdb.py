"""Read 2KDB's public Auction House pages with a headless browser.

OFF BY DEFAULT (TM_TWOKDB_ENABLED=false). 2KDB loads prices from its internal
/api/ address, which its robots.txt asks automated visitors to avoid. Only turn
this on once the 2KDB creators have said it's OK, and keep the poll interval
slow (10 minutes or more).

This only reads a fan website. It never touches the game or your 2K account.
Requires: pip install '.[twokdb]' && playwright install chromium
"""
from __future__ import annotations

import logging
import time

from ..models import Observation
from ..parsing import parse_listing_rows, parse_market_rows

log = logging.getLogger(__name__)

BASE = "https://2kdb.net/auction-house/27"
MARKET_URL = f"{BASE}/market"
LISTINGS_URL = f"{BASE}/active-listings"
USER_AGENT = "2k-trade-monitor/0.1 (personal, low-frequency; see README)"

# Runs in the page. Returns one {section, id, alt, text} per card row.
EXTRACT_JS = r"""
() => {
  const SECTIONS = ['LATEST PACKS DROP', 'RECENT HIGH-VALUE SALES', 'MOST ACTIVE CARDS', 'MARKET TRENDS'];
  const LINK = 'a[href^="/player/"]';
  const out = [];
  for (const a of document.querySelectorAll('main ' + LINK)) {
    // Climb to the largest element that still holds only this one card.
    let row = a.closest('tr');
    if (!row) {
      row = a;
      while (row.parentElement && row.parentElement.querySelectorAll(LINK).length === 1) row = row.parentElement;
    }
    let sec = null, node = row;
    while (node && !sec) {
      let p = node.previousElementSibling;
      while (p && !sec) { const t = p.innerText || ''; sec = SECTIONS.find(s => t.includes(s)) || null; p = p.previousElementSibling; }
      node = node.parentElement;
    }
    const img = a.querySelector('img') || row.querySelector('img');
    out.push({
      section: sec,
      id: a.getAttribute('href').split('/').pop(),
      alt: img ? img.getAttribute('alt') : null,
      text: row.innerText.replace(/\t/g, ' ').replace(/\n+/g, ' | '),
    });
  }
  return out;
}
"""


class Blocked(Exception):
    """2KDB refused us (403/429 or a bot challenge). The collector must stop."""


# Text that bot-protection pages (Cloudflare and similar) show instead of the site.
CHALLENGE_MARKERS = (
    "just a moment", "checking your browser", "attention required", "verify you are human",
    "cf-chl", "challenge-platform", "access denied", "too many requests",
)


def check_response(status: int | None, title: str, html: str) -> None:
    """Raise Blocked if a page load looks like a refusal or a bot challenge."""
    if status in (401, 403, 429, 503):
        raise Blocked(f"HTTP {status}")
    low_title = (title or "").lower()
    head = (html or "")[:20000].lower()
    for marker in CHALLENGE_MARKERS:
        if marker in low_title or (marker.startswith(("cf-", "challenge")) and marker in head):
            raise Blocked(f"bot check page ({title or marker})")


def fetch(timeout_ms: int = 30000) -> list[Observation]:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout  # optional dependency
    from playwright.sync_api import sync_playwright

    observations: list[Observation] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=USER_AGENT)
            for url, mode in ((MARKET_URL, "market"), (LISTINGS_URL, "listings")):
                # Check the answer as soon as the page arrives: a bot-check page
                # may never settle, so waiting for the network first would hide it.
                resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                check_response(resp.status if resp else None, page.title(), page.content())
                try:
                    page.wait_for_load_state("networkidle", timeout=timeout_ms)
                except PlaywrightTimeout:
                    pass  # some pages keep a connection open; the selector wait below decides
                check_response(None, page.title(), page.content())
                page.wait_for_selector('main a[href^="/player/"]', timeout=timeout_ms)
                rows = page.evaluate(EXTRACT_JS)
                now = time.time()
                parsed = (parse_market_rows if mode == "market" else parse_listing_rows)(rows, now)
                log.info("2kdb %s: %d rows -> %d observations", mode, len(rows), len(parsed))
                observations += parsed
        finally:
            browser.close()
    return observations
