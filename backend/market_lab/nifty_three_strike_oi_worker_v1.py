"""Separate opt-in scheduler. Run from repository root; never starts the PCR worker."""
import logging
import os
import time
from pathlib import Path
from .nifty_three_strike_oi_service_v1 import History, clock, market_open, slot


NORMAL_POLL_SECONDS=10
PENDING_POLL_SECONDS=2

def poll_delay(shadow, now):
    return PENDING_POLL_SECONDS if shadow.pending is not None and market_open(now) else NORMAL_POLL_SECONDS

def run(engine, history=None, sleep=time.sleep):
    history = history or History()
    captured = None
    from .nifty_oi_row_f_shadow_v1 import Shadow
    shadow=Shadow(decision_clock=clock)
    state=None
    while True:
        try:
            now = clock()
            tick = slot(now)
            if market_open(now) and tick != captured:
                state = history.capture(engine, now)
                if state["status"] == "AVAILABLE":
                    captured = tick
        except Exception:
            logging.warning("Three-strike OI capture unavailable; independent retry")
        try:
            shadow.tick(engine,state,clock())
        except Exception:
            logging.warning("Row F shadow unavailable; existing OI service unchanged")
        sleep(poll_delay(shadow,clock()))


def main():
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from . import storage  # loads existing .env without invoking make_engine/initialize
    _ = storage
    url = os.getenv("DATABASE_URL", "sqlite:///./data/lab.db")
    # Do not call storage.make_engine(): it creates tables and sets journal mode.
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        if not parsed.database or parsed.database == ":memory:":
            raise ValueError("Existing PCR SQLite file required")
        db = Path(parsed.database).resolve(strict=True)
        engine = create_engine(f"sqlite:///file:{db.as_posix()}?mode=ro&uri=true",
                               connect_args={"timeout": 2}, pool_pre_ping=True)
    else:
        engine = create_engine(url, pool_pre_ping=True)
    try:
        run(engine)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
