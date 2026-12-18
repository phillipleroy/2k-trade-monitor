"""Settings, read from environment variables (or a .env file) with TM_ prefix."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def _get(name: str, default: str) -> str:
    return os.environ.get(f"TM_{name}", default)


@dataclass
class Settings:
    db_path: str = "data/monitor.db"
    twokdb_enabled: bool = False
    poll_minutes: float = 10
    ah_tax: float = 0.10  # guess: 2K27 rate not confirmed
    min_profit: int = 2000
    min_roi: float = 0.08
    min_samples: int = 3
    min_avg_volume: int = 20  # sales behind a 2KDB average before it may trigger signals
    avg_discount: float = 0.15  # guess: cut applied to 2KDB's all-badge average for one listing
    fair_window_hours: float = 48
    ending_soon_minutes: float = 10
    min_act_minutes: float = 4  # skip auctions ending sooner: no time to find them in game
    take_profit_roi: float = 0.12
    stop_loss_pct: float = 0.15
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    alert_cooldown_hours: float = 6
    drop_weekdays: list[int] = field(default_factory=lambda: [1, 4])
    timezone: str = "Europe/Amsterdam"

    @classmethod
    def from_env(cls, dotenv: bool = True) -> "Settings":
        if dotenv:
            _load_dotenv()
        d = cls()
        return cls(
            db_path=_get("DB_PATH", d.db_path),
            twokdb_enabled=_get("TWOKDB_ENABLED", "false").lower() in ("1", "true", "yes"),
            poll_minutes=float(_get("POLL_MINUTES", str(d.poll_minutes))),
            ah_tax=float(_get("AH_TAX", str(d.ah_tax))),
            min_profit=int(_get("MIN_PROFIT", str(d.min_profit))),
            min_roi=float(_get("MIN_ROI", str(d.min_roi))),
            min_samples=int(_get("MIN_SAMPLES", str(d.min_samples))),
            min_avg_volume=int(_get("MIN_AVG_VOLUME", str(d.min_avg_volume))),
            avg_discount=float(_get("AVG_DISCOUNT", str(d.avg_discount))),
            fair_window_hours=float(_get("FAIR_WINDOW_HOURS", str(d.fair_window_hours))),
            ending_soon_minutes=float(_get("ENDING_SOON_MINUTES", str(d.ending_soon_minutes))),
            min_act_minutes=float(_get("MIN_ACT_MINUTES", str(d.min_act_minutes))),
            take_profit_roi=float(_get("TAKE_PROFIT_ROI", str(d.take_profit_roi))),
            stop_loss_pct=float(_get("STOP_LOSS_PCT", str(d.stop_loss_pct))),
            ntfy_server=_get("NTFY_SERVER", d.ntfy_server),
            ntfy_topic=_get("NTFY_TOPIC", ""),
            alert_cooldown_hours=float(_get("ALERT_COOLDOWN_HOURS", str(d.alert_cooldown_hours))),
            drop_weekdays=[int(x) for x in _get("DROP_WEEKDAYS", "1,4").split(",") if x.strip()],
            timezone=_get("TIMEZONE", d.timezone),
        )
