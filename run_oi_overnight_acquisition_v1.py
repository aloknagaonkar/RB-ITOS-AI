import os
import sys
import csv
import json
import time
import fcntl
import shutil
import argparse
import subprocess

from pathlib import Path
from datetime import date, datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

import run_oi_pdf_monthly_acquisition_v1 as native
import run_oi_multiday_download_v2 as v2

from market_lab.gateways import UpstoxGateway

os.umask(0o077)

ROOT = v2.ROOT
STATE = v2.STATE
IST = ZoneInfo("Asia/Kolkata")

OUT = ROOT / "overnight-acquisition-v1"
CATALOG = ROOT / "expiry-catalog-v2"

OUT.mkdir(parents=True, exist_ok=True)
CATALOG.mkdir(parents=True, exist_ok=True)

PREFLIGHT = Path(
    "data/research/hilega-oi-v1/"
    "historical-selective-replay-180-v1-"
    "20261214T164039196641/preflight.csv"
)

def log(*args):
    print(
        datetime.now(IST).isoformat(),
        *args, flush=True
    )

def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))

def guard():
    if v2.STOP.exists():
        raise RuntimeError("PROVIDER_STOP_EXISTS")

    if shutil.disk_usage(ROOT).free < 15*1024**3:
        raise RuntimeError("LOW_DISK_SPACE")

def run(*args):
    guard()
    log("RUN", *args)
    subprocess.run(
        [sys.executable, *args],
        check=True
    )
    guard()

def main():

    p = argparse.ArgumentParser()
    p.add_argument("--from-month", default="2026-01")
    p.add_argument("--to-month", default="2026-09")
    p.add_argument("--batch", type=int, default=100)
    args = p.parse_args()

    assert 1 <= args.batch <= 100

    load_dotenv(".env", override=True)

    token = os.getenv(
        "UPSTOX_ACCESS_TOKEN", ""
    ).strip()

    assert token, "TOKEN_MISSING"

    rows = read(PREFLIGHT)

    months = sorted({
        r["date"][:7]
        for r in rows
        if args.from_month <= r["date"][:7]
        <= args.to_month
    })

    assert months

    status = {
        "state": "RUNNING",
        "months": months,
        "current_month": None,
        "completed_months": {},
        "production_changes": False
    }

    def save():
        status["updated_at"] = (
            datetime.now(IST).isoformat()
        )
        v2.dump(OUT/"status.json", status)

    save()

    try:

        for month in months:

            guard()

            status["current_month"] = month
            status["stage"] = "UNDERLYING"
            save()

            sessions = sorted(
                (
                    r for r in rows
                    if r["date"].startswith(month+"-")
                ),
                key=lambda r:r["date"]
            )

            log("MONTH_START", month, len(sessions))

            with (STATE/"download.lock").open("a") as lock:

                fcntl.flock(
                    lock,
                    fcntl.LOCK_EX | fcntl.LOCK_NB
                )

                for r in sessions:

                    guard()

                    day = r["date"]
                    folder = ROOT/month/day
                    folder.mkdir(
                        parents=True, exist_ok=True
                    )

                    if (folder/"underlying.csv").exists():
                        continue

                    log("UNDERLYING_DOWNLOAD", day)

                    native.acquire_ohlc(
                        folder,
                        day,
                        r["expiry"],
                        "underlying",
                        option=False
                    )

                    assert (folder/"underlying.csv").exists()

                    time.sleep(3)

                status["stage"] = "STRIKE_PLANNING"
                save()

                run(
                    "run_oi_monthly_strike_planner_v2.py",
                    "--month", month
                )

                status["stage"] = "CATALOG"
                save()

                plan = ROOT/(
                    f"monthly-planner-v2/{month}/"
                    "contract-requirements.csv"
                )

                expiries = sorted({
                    r["expiry"] for r in read(plan)
                })

                gateway = UpstoxGateway(token)

                try:

                    for expiry in expiries:

                        guard()

                        dest = CATALOG/f"{expiry}.json"

                        if dest.exists():

                            doc = json.loads(
                                dest.read_text()
                            )

                            assert doc["expiry"] == expiry
                            assert doc["contracts"]

                            continue

                        log("CATALOG_DOWNLOAD", expiry)

                        contracts = (
                            gateway.historical_option_contracts(
                                "NSE_INDEX|Nifty 50",
                                date.fromisoformat(expiry)
                            )
                        )

                        assert contracts, "EMPTY_CATALOG"

                        v2.dump(dest, {
                            "expiry": expiry,
                            "underlying": "NSE_INDEX|Nifty 50",
                            "contracts": [
                                c.model_dump(mode="json")
                                for c in contracts
                            ]
                        })

                        time.sleep(3)

                finally:
                    gateway.close()

            status["stage"] = "OPTION_DOWNLOAD"
            save()

            run(
                "run_oi_monthly_download_v22.py",
                "--month", month,
                "--plan-only"
            )

            previous = None

            while True:

                guard()

                progress = json.loads(
                    (
                        ROOT/
                        f"monthly-download-v22/{month}/"
                        "progress.json"
                    ).read_text()
                )

                pending = progress["queue_status"].get(
                    "DOWNLOAD_REQUIRED", 0
                )

                status["current_progress"] = progress
                save()

                log(
                    "MONTH_PROGRESS", month,
                    "PENDING", pending,
                    "MISSING_CANDLES",
                    progress["current_missing_slots"],
                    "MISSING_PRIOR_OI",
                    progress["previous_missing_closes"]
                )

                if pending == 0:
                    break

                if previous is not None and pending >= previous:
                    raise RuntimeError("QUEUE_STALLED")

                previous = pending

                run(
                    "run_oi_monthly_download_v22.py",
                    "--month", month,
                    "--limit", str(min(args.batch,pending)),
                    "--delay", "3"
                )

                time.sleep(10)

            gaps = (
                progress["current_missing_slots"]
                + progress["previous_missing_closes"]
                + progress["conflicts"]
            )

            status["completed_months"][month] = {
                **progress,
                "classification": (
                    "ACQUIRED_WITH_GAPS" if gaps
                    else "REQUIRED_SLOTS_COMPLETE"
                ),
                "strict_session_qualification": False
            }

            save()

            log("MONTH_DOWNLOAD_COMPLETE", month)

            time.sleep(10)

        status["state"] = "DOWNLOAD_QUEUE_COMPLETE"
        status["stage"] = "FINISHED"
        save()

        log("OVERNIGHT_ACQUISITION_COMPLETE")

    except Exception as e:

        status["state"] = "STOPPED"
        status["error"] = str(e).replace(
            token,"[REDACTED]"
        )[:1000]

        save()

        log("OVERNIGHT_SAFE_STOP", status["error"])
        raise SystemExit(1)

if __name__ == "__main__":

    with (OUT/"overnight.lock").open("a") as lock:

        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        main()
