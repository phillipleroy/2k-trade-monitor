# 2K27 MyTEAM Trade Monitor

A personal trading monitor for the NBA 2K27 MyTEAM Auction House. It watches
card prices, estimates each card's fair value, and alerts you on your phone and
desktop when a card looks cheap enough to flip or when a card you hold should
be sold. **You make every trade yourself, by hand, in the game.**

## Stay inside 2K's rules

This app is read-only on purpose. It never sends input to your PS5, the game
or your 2K account. Based on the [2K Code of Conduct](https://2k.com/code-of-conduct/)
and the [MyTEAM Auction House Safety](https://support.nba2k.com/hc/en-us/articles/41853700403091-NBA-2K-MyTEAM-Auction-House-Safety) page:

| Safe | Ban risk |
|---|---|
| Reading public price data and charts | Bots, macros, scripts or adapters that bid, buy or list for you |
| Signals and alerts | Remote Play or PC input automation |
| Logging your own trades | Moving MyTEAM Points between accounts, or alt accounts |
| Buying low and selling high by hand | Buying or selling MyTEAM Points or cards for real money |
| | Exploiting Auction House bugs |

Do not add features that click, bid or list for you. That is the line.

## What it does

- **Fair value** per card and badge level (rolling median of recent sales over 48h).
- **Buy signals** when a Buy Now, lowest buyout or soon-ending auction sits below fair value by more than the Auction House tax plus your margin.
- **Sell signals** for cards you hold: take profit, or cut losses when the price keeps falling.
- **Pack drop warnings** the day before new packs drop (Tuesdays and Fridays by default), for cards you hold.
- **Trending up** alerts from the market trends feed.
- **Trade log** with realized and unrealized profit after tax.
- **Dashboard** at http://127.0.0.1:8000 with a watchlist, price charts and the signal feed.

Guesses to tune as you learn the market (all in `.env`):
- Auction House tax: 10% (`TM_AH_TAX`). The 2K27 rate is not confirmed.
- Outbidding a live auction costs about 5% over the current bid.
- Badge buckets: Legend count plus Hall of Fame count in steps of ten.

## Card list

`monitor/data/cards_27.json` holds all 1,501 2K27 MyTEAM cards (name, OVR, tier,
collection, and whether it can be sold on the Auction House). It is a one-time
copy of [2KDB's player list](https://2kdb.net/players/27) taken on 2026-12-18,
loaded into the database every time the app starts. Card IDs match 2KDB's, so
prices from the 2KDB collector attach to the right card later. Cards released
after that date can be added by hand in the dashboard, or by loading a newer
list with `trade-monitor import-cards path/to/cards.json`.

## Price data

2K has no public price API. Two inputs are supported:

1. **Prices you type in.** In the dashboard, pick a card and log a price you saw in game. Always available.
2. **2KDB collector (off by default).** [2KDB](https://2kdb.net/auction-house/27/market) tracks PS5/Xbox/Switch 2 sales and live listings. Its pages load data from an internal `/api/` address that its robots.txt asks bots to avoid, so leave `TM_TWOKDB_ENABLED=false` until the 2KDB creators say it's OK. When enabled it opens their two public pages in a headless browser on the poll interval, like a visitor would. If 2KDB answers with 403/429/503 or a bot-check page, the collector pauses itself, the dashboard shows **2KDB blocked**, you get an alert, and nothing is retried until you press **Resume 2KDB**.

## Setup

Needs Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e '.[dev]'
cp .env.example .env               # then edit it
trade-monitor serve                # dashboard at http://127.0.0.1:8000
```

Only if 2KDB gives permission:

```bash
pip install -e '.[twokdb]'
playwright install chromium
# set TM_TWOKDB_ENABLED=true in .env
```

### Phone and desktop alerts

1. Install the free **ntfy** app on your phone (links on [ntfy.sh](https://ntfy.sh)).
2. Pick a long random topic name (anyone who knows it can read your alerts) and subscribe to it in the app.
3. On desktop, open `https://ntfy.sh/<your-topic>` and allow notifications, or click **Enable notifications** in the dashboard.
4. Set `TM_NTFY_TOPIC=<your-topic>` in `.env`.

## Tests

```bash
pytest
```

## Layout

```
monitor/
  config.py      settings from .env
  models.py      cards, observations, badges
  parsing.py     2KDB rows -> observations (tested with saved fixtures)
  sources/twokdb.py  headless-browser collector (off by default)
  db.py          SQLite storage
  signals.py     fair value, trends, positions, buy/sell signals
  alerts.py      ntfy push alerts
  service.py     one collect -> evaluate -> alert cycle
  api.py         FastAPI JSON API + dashboard
  static/        dashboard (HTML/JS, TradingView Lightweight Charts)
```
