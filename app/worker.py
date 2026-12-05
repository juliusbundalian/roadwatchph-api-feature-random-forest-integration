"""Separately runnable durable recommendation worker."""

from __future__ import annotations

import argparse
import logging
import signal
import threading
from collections.abc import Sequence

from app.database import SessionLocal
from app.services.recommendation_jobs import POLL_SECONDS, process_one


logger = logging.getLogger(__name__)


def run_once() -> bool:
    db = SessionLocal()
    try:
        return process_one(db)
    finally:
        db.close()


def run_forever(stop_event: threading.Event | None = None) -> None:
    stopping = stop_event or threading.Event()
    while not stopping.is_set():
        try:
            processed = run_once()
        except Exception:
            logger.exception("Recommendation worker iteration failed")
            processed = False
        if not processed:
            stopping.wait(POLL_SECONDS)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="process at most one due job")
    args = parser.parse_args(argv)
    if args.once:
        run_once()
        return 0

    stop_event = threading.Event()

    def request_stop(signum, frame):
        logger.info("Stopping recommendation worker after signal %s", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    run_forever(stop_event)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
