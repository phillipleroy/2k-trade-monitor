import json
from pathlib import Path

from monitor import parsing
from monitor.models import AVG_SALE, BID, BUY_NOW, MIN_BUYOUT, SALE, TREND

FIX = Path(__file__).parent / "fixtures"
NOW = 1_800_000_000.0


def load(name):
    return json.loads((FIX / name).read_text())


def test_market_rows():
    obs = parsing.parse_market_rows(load("market_rows.json"), NOW)
    kinds = [(o.card.name, o.kind, o.price) for o in obs]
    assert ("Kristaps Porzingis", AVG_SALE, 331924) in kinds
    assert ("Luol Deng", MIN_BUYOUT, 86100) in kinds
    assert ("Jayson Tatum", AVG_SALE, 153512) in kinds
    kd = next(o for o in obs if o.card.name == "Kevin Durant")
    assert kd.kind == SALE and kd.price == 1347750
    assert kd.badges.lgd == 4 and kd.badges.hof == 27
    assert kd.ts == NOW - 6 * 3600
    assert kd.card.ovr == 96 and kd.card.card_id == "2kdb:2757108"
    roy = next(o for o in obs if o.kind == TREND)
    assert roy.prev_price == 264088 and roy.price == 183332
    # Porzingis has no min buyout ("—")
    assert not any(o.card.name == "Kristaps Porzingis" and o.kind == MIN_BUYOUT for o in obs)


def test_listing_rows():
    obs = parsing.parse_listing_rows(load("listing_rows.json"), NOW)
    tatum = next(o for o in obs if o.card.name == "Jayson Tatum")
    assert tatum.kind == BID and tatum.price == 124250
    assert tatum.card.theme == "MAGMA" and tatum.card.ovr == 96
    assert tatum.ends_at == NOW + 103 and tatum.bids == 23
    assert tatum.badges.hof == 8 and tatum.badges.gld == 2
    pritchard = [o for o in obs if o.card.name == "Payton Pritchard"]
    assert {(o.kind, o.price) for o in pritchard} == {(BID, 700), (BUY_NOW, 1500)}


def test_relative_times():
    assert parsing.parse_ago("an hour ago", NOW) == NOW - 3600
    assert parsing.parse_ago("3 days ago", NOW) == NOW - 3 * 86400
    assert parsing.parse_ago("just now", NOW) is None


def test_ended_auction_is_a_sale():
    obs = parsing.parse_listing_rows(load("listing_rows.json"), NOW)
    kd = [o for o in obs if o.card.name == "Kevin Durant"]
    assert [(o.kind, o.price, o.badges.hof) for o in kd] == [(SALE, 134750, 8)]


def test_volumes_and_names_from_alt():
    obs = parsing.parse_market_rows(load("market_rows.json"), NOW)
    tatum = next(o for o in obs if o.card.name == "Jayson Tatum")
    assert tatum.volume == 161 and tatum.card.theme == "MAGMA"
    roy = next(o for o in obs if o.card.name == "Brandon Roy")
    assert roy.volume == 136
    pg = next(o for o in obs if o.card.name == "Paul George")  # no alt: name from text
    assert pg.card.ovr == 96
