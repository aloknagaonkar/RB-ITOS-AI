import os
import csv
import json
import time
import hashlib
import argparse
import fcntl

from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict, Counter
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

import run_oi_multiday_download_v2 as v2

os.umask(0o077)

ROOT = v2.ROOT
STATE = v2.STATE
IST = ZoneInfo("Asia/Kolkata")

CACHE = ROOT / "monthly-contract-cache-v22"
CACHE.mkdir(parents=True, exist_ok=True)

def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))

def expected(day):

    start = datetime.fromisoformat(day).replace(
        hour=9, minute=15, tzinfo=IST
    )

    return {
        start+timedelta(minutes=i)
        for i in range(375)
    }

def stamp(value):

    at = datetime.fromisoformat(value)

    assert at.tzinfo is not None

    return at.astimezone(IST)

def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--month", required=True)

    parser.add_argument(
        "--limit", type=int, default=50
    )

    parser.add_argument(
        "--delay", type=float, default=3
    )

    parser.add_argument(
        "--plan-only", action="store_true"
    )

    args = parser.parse_args()

    assert args.delay >= 3
    assert args.limit > 0

    month = args.month

    plan = ROOT / "monthly-planner-v2" / month
    out = ROOT / "monthly-download-v22" / month

    out.mkdir(parents=True, exist_ok=True)

    requirements = read(
        plan/"contract-requirements.csv"
    )

    minute_plan = read(
        plan/"minute-plan.csv"
    )

    sessions = read(
        plan/"session-plan.csv"
    )

    catalog = {}
    keys = {}

    expiries = sorted({
        r["expiry"] for r in requirements
    })

    for expiry in expiries:

        path = ROOT / (
            f"expiry-catalog-v2/{expiry}.json"
        )

        doc = json.loads(path.read_text())

        assert doc["expiry"] == expiry

        for c in doc["contracts"]:

            assert c["expiry"] == expiry
            assert c["underlying"] == (
                "NSE_INDEX|Nifty 50"
            )

            ident = (
                expiry,
                float(c["strike"]),
                c["side"]
            )

            assert ident not in catalog, ident

            catalog[ident] = c

    for r in requirements:

        ident = (
            r["expiry"],
            float(r["strike"]),
            r["side"]
        )

        assert ident in catalog, (
            "CATALOG_MAPPING_MISSING", ident
        )

        keys[catalog[ident]["instrument_key"]] = (
            catalog[ident]
        )

    print("REQUIREMENTS",len(requirements))
    print("MAPPED_CONTRACTS",len(keys))

    assert len(keys)==len(requirements)

    # Exact minute-level requirements.
    needed = defaultdict(set)
    prior_needed = defaultdict(set)

    for r in minute_plan:

        day = r["date"]
        expiry = r["expiry"]
        previous = r["previous_session"]
        at = stamp(r["candle_start"])

        atm = int(r["atm"])

        for offset in range(-10,11):

            strike = atm + offset*50

            for side in ("CE","PE"):

                c = catalog[
                    expiry,float(strike),side
                ]

                key = c["instrument_key"]

                needed[key,day].add(at)

                prior_needed[
                    key,previous
                ].add(
                    datetime.fromisoformat(
                        previous
                    ).replace(
                        hour=15,
                        minute=29,
                        tzinfo=IST
                    )
                )

    evidence = defaultdict(dict)
    conflicts = set()
    sources = Counter()
    source_hashes = {}
    attempts = set()

    def ingest(key,c,source):

        if key not in keys:
            return

        try:

            at = stamp(c[0])
            day = at.date().isoformat()

            daily,_,invalid = v2.validate(
                [c],day,day
            )

            if invalid:
                return

            values = tuple(
                float(x) for x in c[1:7]
            )

            ident = key,day

            old = evidence[ident].get(at)

            if old is not None and old != values:

                conflicts.add((key,at))
                return

            evidence[ident][at] = values

            sources[source] += 1

        except (
            ValueError, TypeError,
            IndexError, AssertionError
        ):
            return

    # Reuse previously acquired local OHLC.
    for r in sessions:

        day = r["date"]

        folder = ROOT/month/day

        for path in folder.glob(
            "option-ohlc*.csv"
        ):

            source_hashes[str(path)] = (
                hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            )

            for row in read(path):

                key = row.get(
                    "instrument_key",""
                )

                if key not in keys:
                    continue

                c = [
                    row["timestamp"],
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                    row["volume"],
                    row["open_interest"]
                ]

                ingest(key,c,"LOCAL_OHLC")

    # Reuse all existing V2 and V2.2 evidence.
    cache_files = (
        list(v2.CACHE.glob("*.json"))
        + list(v2.STATE.glob(
            "*.incomplete.json"
        ))
        + list(CACHE.glob("*.json"))
    )

    for path in sorted(cache_files):

        doc = json.loads(path.read_text())

        key = doc.get("instrument")

        if key not in keys:
            continue

        source_hashes[str(path)] = (
            hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        )

        if "from_date" in doc and "to_date" in doc:

            attempts.add((
                key,
                doc["from_date"],
                doc["to_date"]
            ))

        for c in doc.get("candles",[]):

            ingest(key,c,"MULTIDAY_CACHE")

    def missing():

        result = defaultdict(set)

        for requirement in (
            needed,prior_needed
        ):

            for (key,day),times in (
                requirement.items()
            ):

                present = evidence.get(
                    (key,day),{}
                )

                for at in times:

                    if (
                        at not in present
                        or (key,at) in conflicts
                    ):

                        result[key].add(day)

        return result

    def queue():

        rows=[]

        for key,days in sorted(
            missing().items()
        ):

            days=sorted(days)

            # Bound each date-range request to
            # at most seven calendar days.
            chunks=[]

            for day in days:

                if not chunks:
                    chunks.append([day])
                    continue

                span=(
                    datetime.fromisoformat(day)
                    -datetime.fromisoformat(
                        chunks[-1][0]
                    )
                ).days

                if span<=6:
                    chunks[-1].append(day)
                else:
                    chunks.append([day])

            for chunk in chunks:

                start,end=chunk[0],chunk[-1]

                # Do not repeatedly download
                # ranges already attempted.
                attempted=all(
                    any(
                        k==key and lo<=d<=hi
                        for k,lo,hi in attempts
                    )
                    for d in chunk
                )

                rows.append(dict(
                    instrument_key=key,
                    expiry=keys[key]["expiry"],
                    strike=keys[key]["strike"],
                    side=keys[key]["side"],
                    from_date=start,
                    to_date=end,
                    missing_dates=chunk,
                    status=(
                        "REVIEW_REQUIRED"
                        if attempted
                        else "DOWNLOAD_REQUIRED"
                    )
                ))

        return rows

    def report(label):

        q=queue()

        v2.dump(
            out/"download-queue.json",q
        )

        v2.dump(
            out/"source-hashes.json",
            source_hashes
        )

        current_total=sum(
            len(x) for x in needed.values()
        )

        prior_total=sum(
            len(x)
            for x in prior_needed.values()
        )

        current_missing=sum(
            at not in evidence.get((key,day),{})
            or (key,at) in conflicts
            for (key,day),times in needed.items()
            for at in times
        )

        prior_missing=sum(
            at not in evidence.get((key,day),{})
            or (key,at) in conflicts
            for (key,day),times
            in prior_needed.items()
            for at in times
        )

        summary=dict(
            month=month,
            stage=label,
            required_contracts=len(keys),
            current_required_slots=current_total,
            current_missing_slots=current_missing,
            previous_required_closes=prior_total,
            previous_missing_closes=prior_missing,
            conflicts=len(conflicts),
            queue_status=dict(Counter(
                r["status"] for r in q
            )),
            source_records=dict(sources),
            production_changes=False
        )

        v2.dump(
            out/"progress.json",summary
        )

        print(
            json.dumps(summary,indent=2),
            flush=True
        )

        return q

    print("\n===== CACHE AUDIT =====")

    q=report("BEFORE_DOWNLOAD")

    if args.plan_only:

        print("MONTHLY_QUEUE_PLAN_COMPLETE")
        return

    assert not v2.STOP.exists(),(
        "REVIEW_PROVIDER_STOP",v2.STOP
    )

    load_dotenv(".env",override=True)

    token=os.getenv(
        "UPSTOX_ACCESS_TOKEN",""
    ).strip()

    assert token,"TOKEN_MISSING"

    requests=0

    for r in q:

        if r["status"]!="DOWNLOAD_REQUIRED":
            continue

        if requests>=args.limit:
            break

        key=r["instrument_key"]

        start=r["from_date"]
        end=r["to_date"]

        digest=hashlib.sha256(
            key.encode()
        ).hexdigest()[:16]

        path=CACHE/(
            f"{digest}_{start}_{end}.json"
        )

        assert not path.exists(),path

        if requests:
            time.sleep(args.delay)

        requests+=1

        print(
            "DOWNLOAD",requests,
            key,start,end,
            flush=True
        )

        doc=v2.fetch(
            token,key,start,end
        )

        v2.dump(path,doc)

        source_hashes[str(path)]=(
            hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        )

        attempts.add((key,start,end))

        for c in doc["candles"]:

            ingest(
                key,c,"NEW_MULTIDAY"
            )

        print(
            "RESULT",
            doc["status"],
            doc["daily_counts"],
            flush=True
        )

        report("DOWNLOAD_IN_PROGRESS")

    print("\n===== FINAL BATCH REPORT =====")

    report("BATCH_COMPLETE")

    print("API_REQUESTS",requests)
    print("OUTPUT",out)

    print("MONTHLY_DOWNLOAD_V22_BATCH_COMPLETE")

if __name__=="__main__":

    with (STATE/"download.lock").open("a") as lock:

        fcntl.flock(
            lock,
            fcntl.LOCK_EX|fcntl.LOCK_NB
        )

        main()
