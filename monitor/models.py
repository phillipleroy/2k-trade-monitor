"""Plain data types shared across the package."""
from __future__ import annotations

from dataclasses import dataclass, field

# Observation kinds
SALE = "sale"              # one completed auction at a known price
AVG_SALE = "avg_sale"      # an average of recent sales reported by a source
MIN_BUYOUT = "min_buyout"  # lowest Buy Now currently listed
BID = "bid"                # current bid on a live auction
BUY_NOW = "buy_now"        # Buy Now price on a live auction
TREND = "trend"            # source-reported price change (price = new price)

KINDS = {SALE, AVG_SALE, MIN_BUYOUT, BID, BUY_NOW, TREND}
# Kinds that are snapshots of a source's current figure; repeated identical
# snapshots are stored once.
SNAPSHOT_KINDS = (AVG_SALE, MIN_BUYOUT, TREND)

# Bucket used for prices that mix every badge loadout.
ALL_BUCKET = "all"


@dataclass
class Badges:
    lgd: int = 0
    hof: int = 0
    gld: int = 0

    def bucket(self) -> str:
        """Group cards whose badge loadouts should trade at similar prices.

        Guess: Legend badges matter most, Hall of Fame counts matter in steps of
        ten, Gold badges are ignored. Tune once there is enough data.
        """
        if self.lgd == 0 and self.hof == 0 and self.gld == 0:
            return "plain"
        return f"{self.lgd}L-{(self.hof // 10) * 10}H"

    def label(self) -> str:
        parts = []
        if self.lgd:
            parts.append(f"{self.lgd} LGD")
        if self.hof:
            parts.append(f"{self.hof} HOF")
        if self.gld:
            parts.append(f"{self.gld} GLD")
        return " / ".join(parts) or "no badges"


@dataclass
class Card:
    card_id: str
    name: str
    ovr: int | None = None
    theme: str | None = None


@dataclass
class Observation:
    card: Card
    kind: str
    price: int
    ts: float  # unix seconds, UTC
    # None means the price covers all badge loadouts (e.g. a site-wide average).
    badges: Badges | None = field(default_factory=Badges)
    source: str = "manual"
    ends_at: float | None = None  # for live auctions
    bids: int | None = None
    prev_price: int | None = None  # for TREND
    volume: int | None = None      # number of sales behind an AVG_SALE / TREND

    @property
    def bucket(self) -> str:
        return ALL_BUCKET if self.badges is None else self.badges.bucket()

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown observation kind: {self.kind}")
