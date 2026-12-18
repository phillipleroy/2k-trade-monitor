"""Command line entry point: `trade-monitor serve` or `trade-monitor poll`."""
from __future__ import annotations

import argparse
import logging

from .config import Settings


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="trade-monitor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="run the dashboard and the background poller")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sub.add_parser("poll", help="run one collect/evaluate/alert cycle and exit")
    ic = sub.add_parser("import-cards", help="load a card list JSON into the database")
    ic.add_argument("path")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings.from_env()
    if args.cmd == "serve":
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(s), host=args.host, port=args.port)
    elif args.cmd == "import-cards":
        from . import db
        print(f"loaded {db.load_catalog(db.connect(s.db_path), args.path)} cards")
    else:
        from . import db, service
        print(service.run_cycle(db.connect(s.db_path), s))


if __name__ == "__main__":
    main()
