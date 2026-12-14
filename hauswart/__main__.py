"""Startpunkt: ``python -m hauswart --config /etc/hauswart/config.yaml``."""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from . import __version__
from .config import load_config
from .controller import Controller


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hauswart", description=__doc__)
    parser.add_argument("-c", "--config", help="Pfad zur config.yaml (ohne: Simulator-Defaults)")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("hauswart")
    log.info("Hauswart %s startet (LED: %s, WP: %s)", __version__, cfg.led.driver,
             cfg.heatpump.host if cfg.heatpump.enabled else "aus")

    ctrl = Controller(cfg)
    ctrl.start()

    def shutdown(signum, _frame):
        log.info("Beende (Signal %s)", signum)
        ctrl.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    from waitress import serve

    from .web.app import create_app

    serve(create_app(ctrl), host=cfg.web.host, port=cfg.web.port, threads=4)
    return 0


if __name__ == "__main__":
    sys.exit(main())
