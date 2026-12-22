import argparse
import csv
import json
import math
import hashlib
import subprocess
import sys

from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict, Counter

from market_lab.historical_oi_auto_enrichment_v1 import (
    _manifest,
    required_raw_wings_from_session
)

from market_lab.historical_oi_cache_reuse_rate_limit_v1 import (
    _run_sidecar_with_retry
)

ROOT = Path("data/research/hilega-oi-v1")

SOURCE = ROOT / (
    "historical-selective-replay-180-v1-"
    "20261214T164039196641"
)

OUTPUT = ROOT / "pdf-monthly-acquisition-v1"

UNDERLYING = "NSE_INDEX|Nifty 50"


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def dump(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(obj, indent=2, default=str)
    )
    tmp.replace(path)


def sha(path):
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def number(value, positive=False):
    try:
        v = float(value)

        if not math.isfinite(v):
            return None

        if positive and v <= 0:
            return None

        if not positive and v < 0:
            return None

        return v

    except (ValueError, TypeError):
        return None


def clock(value):
    return datetime.fromisoformat(value)


def expected_minutes(day):
    start = clock(day + "T09:15:00+05:30")
    return {
        start + timedelta(minutes=i)
        for i in range(375)
    }


def sessions(obj, day):

    if isinstance(obj, dict):

        if (
            obj.get("session_date") == day
            and "wings" in obj
            and "rows" in obj
        ):
            yield obj
            return

        for v in obj.values():
            if isinstance(v, (dict, list)):
                yield from sessions(v, day)

    elif isinstance(obj, list):

        for v in obj:
            yield from sessions(v, day)


def acquire_positioning(
    folder, day, expiry, wings, prefix
):
    stem = f"{prefix}-w{wings}"

    j = folder / f"{stem}.json"
    c = folder / f"{stem}.csv"

    if j.exists() and c.exists():

        try:
            ss = list(sessions(
                json.loads(j.read_text()), day
            ))

            if (
                len(ss) == 1
                and ss[0].get("status") == "AVAILABLE"
                and ss[0].get("expiry") == expiry
                and int(ss[0]["wings"]) == wings
                and c.stat().st_size > 0
            ):
                print("REUSE", c, flush=True)
                return j, c

        except (ValueError, KeyError, OSError):
            pass

    _run_sidecar_with_retry(
        session_date=day,
        expiry=expiry,
        underlying=UNDERLYING,
        wings=wings,
        out_json=j,
        out_csv=c,
        cache_dir=folder / f"{stem}-cache",
        attempts=3,
        delays=(60, 180)
    )

    return j, c


def acquire_ohlc(
    folder, day, expiry, prefix,
    option=False, wings=0
):

    manifest = folder / f"{prefix}-manifest.json"
    j = folder / f"{prefix}.json"
    c = folder / f"{prefix}.csv"

    _manifest(manifest, day, expiry)

    if j.exists() and c.exists():

        try:
            doc = json.loads(j.read_text())

            if (
                doc.get("available_session_count") == 1
                and c.stat().st_size > 0
            ):
                print("REUSE", c, flush=True)
                return c

        except (ValueError, OSError):
            pass

    module = (
        "historical_option_ohlc_sidecar"
        if option else
        "historical_underlying_ohlc_sidecar"
    )

    cmd = [
        sys.executable,
        "-m", "market_lab." + module,
        "--underlying", UNDERLYING,
        "--manifest", str(manifest),
        "--output", str(j),
        "--csv-output", str(c)
    ]

    if option:
        cmd += [
            "--wings", str(wings),
            "--cache-dir",
            str(folder / f"{prefix}-cache")
        ]

    subprocess.run(cmd, check=True)

    return c


def identity(row, side):
    return (
        row["expiry"],
        float(row["strike"]),
        side.upper(),
        row[side + "_instrument_key"]
    )


def qualify(
    day, previous_day, expiry,
    current, previous, price, warmup, options
):

    expected = expected_minutes(day)
    previous_expected = expected_minutes(previous_day)

    result = {}
    issues = Counter()

    prices = {}
    warm_prices = {}

    for path, target, wanted in (
        (price, prices, expected),
        (warmup, warm_prices, previous_expected)
    ):
        for r in read(path):

            at = clock(r["timestamp"])

            if at not in wanted:
                continue

            if at in target:
                issues["duplicate_price"] += 1

            o, h, l, c = [
                number(r[k], positive=True)
                for k in ("open", "high", "low", "close")
            ]

            if (
                None in (o, h, l, c)
                or not l <= min(o, c) <= max(o, c) <= h
            ):
                issues["invalid_price"] += 1
                continue

            target[at] = r

    prior = {}

    for r in read(previous):

        at = clock(r["timestamp"])

        if (
            at != max(previous_expected)
            or r["expiry"] != expiry
        ):
            continue

        for side in ("ce", "pe"):

            oi = number(r[side + "_open_interest"])

            if oi is None or not r[side + "_instrument_key"]:
                continue

            k = identity(r, side)

            if k in prior:
                issues["duplicate_prior"] += 1

            prior[k] = oi

    panel = {}

    for r in read(options):

        at = clock(r["timestamp"])

        if at not in expected:
            issues["excluded_option_rows"] += 1
            continue

        if r["expiry"] != expiry:
            issues["wrong_expiry"] += 1
            continue

        k = (
            at,
            r["expiry"],
            float(r["strike"]),
            r["side"].upper(),
            r["instrument_key"]
        )

        if k in panel:
            issues["duplicate_option"] += 1
            continue

        o,h,l,c = [
            number(r[x], positive=True)
            for x in ("open","high","low","close")
        ]

        oi = number(r["open_interest"])
        vol = number(r["volume"])

        if (
            None in (o,h,l,c,oi,vol)
            or not l <= min(o,c) <= max(o,c) <= h
        ):
            issues["invalid_option"] += 1
            continue

        panel[k] = r

    frames = defaultdict(dict)

    for r in read(current):

        at = clock(r["timestamp"])

        if at not in expected:
            continue

        if r["expiry"] != expiry:
            issues["wrong_expiry"] += 1
            continue

        strike = float(r["strike"])

        if strike in frames[at]:
            issues["duplicate_positioning"] += 1

        frames[at][strike] = r

    for wing in (5,10):

        counts = Counter()

        for at in sorted(expected):

            if at not in prices:
                counts["missing_price"] += 1
                continue

            spot = float(prices[at]["close"])

            lower = math.floor(spot / 50) * 50

            atm = min(
                (lower, lower + 50),
                key=lambda x: (abs(x-spot), x)
            )

            complete = True

            for offset in range(-wing, wing+1):

                strike = atm + offset * 50
                r = frames[at].get(strike)

                if r is None:
                    counts["missing_strike"] += 1
                    complete = False
                    continue

                for side in ("ce","pe"):

                    k = identity(r, side)

                    if not k[-1]:
                        counts["missing_identity"] += 1
                        complete = False
                        continue

                    oi = number(
                        r[side+"_open_interest"]
                    )

                    premium = number(
                        r[side+"_close"],
                        positive=True
                    )

                    if oi is None or premium is None:
                        counts["invalid_positioning"] += 1
                        complete = False

                    if k not in prior:
                        counts["missing_prior_oi"] += 1
                        complete = False

                    q = panel.get((at,*k))

                    if q is None:
                        counts["missing_option_ohlc"] += 1
                        complete = False
                        continue

                    if number(q["open_interest"]) != oi:
                        counts["oi_mismatch"] += 1
                        complete = False

                    if premium is None or abs(
                        float(q["close"]) - premium
                    ) > 0.000001:
                        counts["premium_mismatch"] += 1
                        complete = False

            if complete:
                counts["complete_minutes"] += 1

        result[f"ATM{wing}"] = dict(counts)

    fatal = sum(
        v for k,v in issues.items()
        if k != "excluded_option_rows"
    )

    cleared = (
        len(prices) == 375
        and len(warm_prices) == 375
        and result["ATM5"].get("complete_minutes") == 375
        and result["ATM10"].get("complete_minutes") == 375
        and fatal == 0
    )

    return dict(
        status=(
            "QUALIFIED" if cleared
            else "REVIEW_REQUIRED"
        ),
        price_minutes=len(prices),
        warmup_minutes=len(warm_prices),
        previous_contracts=len(prior),
        valid_option_rows=len(panel),
        issues=dict(issues),
        baskets=result
    )


def acquire(row, month):

    day = row["date"]
    expiry = row["expiry"]
    previous_day = row["previous_session"]

    assert previous_day < day <= expiry

    folder = OUTPUT / month / day
    folder.mkdir(parents=True, exist_ok=True)

    report = folder / "qualification.json"

    if report.exists():

        old = json.loads(report.read_text())

        if (
            old.get("status") == "QUALIFIED"
            and old.get("expiry") == expiry
            and old.get("previous_session") == previous_day
            and old.get("source_hashes")
            and all(
                (folder / name).is_file()
                and sha(folder / name) == digest
                for name,digest
                in old["source_hashes"].items()
            )
        ):
            print("SKIP_QUALIFIED", day, flush=True)
            return old

    price = acquire_ohlc(
        folder, day, expiry, "underlying"
    )

    warmup = acquire_ohlc(
        folder, previous_day, expiry,
        "previous-underlying"
    )

    j, current = acquire_positioning(
        folder, day, expiry, 10, "positioning"
    )

    ss = list(sessions(
        json.loads(j.read_text()), day
    ))

    assert len(ss) == 1

    coverage = required_raw_wings_from_session(
        ss[0], analytical_wings=10
    )

    required = max(
        10, int(coverage["required_raw_wings"])
    )

    if required > 10:

        j, current = acquire_positioning(
            folder, day, expiry,
            required, "positioning"
        )

    options = acquire_ohlc(
        folder, day, expiry,
        f"option-ohlc-w{required}",
        option=True, wings=required
    )

    # Determine a conservative prior-session range
    # covering all current raw strikes.
    previous_anchor_rows = [
        r for r in read(warmup)
        if clock(r["timestamp"]).strftime("%H:%M")
        == "09:20"
    ]

    assert len(previous_anchor_rows) == 1

    anchor_spot = float(
        previous_anchor_rows[0]["close"]
    )

    lo = math.floor(anchor_spot/50)*50

    previous_atm = min(
        (lo, lo+50),
        key=lambda x: (abs(x-anchor_spot), x)
    )

    strikes = {
        float(r["strike"]) for r in read(current)
    }

    prior_wings = max(
        20,
        math.ceil(max(
            abs(s-previous_atm)
            for s in strikes
        ) / 50) + 1
    )

    # Stop for review rather than make an
    # unexpectedly large acquisition.
    if max(required, prior_wings) > 50:
        raise ValueError("EXCESSIVE_RAW_WINGS")

    _, previous = acquire_positioning(
        folder, previous_day, expiry,
        prior_wings, "previous-positioning"
    )

    quality = qualify(
        day, previous_day, expiry,
        current, previous, price, warmup, options
    )

    quality.update(
        date=day,
        expiry=expiry,
        previous_session=previous_day,
        raw_wings=required,
        previous_raw_wings=prior_wings,
        provenance="HISTORICAL_CANDLE_RECONSTRUCTION",
        production_changes=False,
        execution_certified=False,
        source_hashes={
            p.name:sha(p) for p in (
                price,warmup,current,previous,options
            )
        }
    )

    dump(report,quality)

    return quality


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--month", required=True)
    parser.add_argument("--limit", type=int, default=0)

    args = parser.parse_args()

    datetime.strptime(args.month,"%Y-%m")

    metadata = read(SOURCE / "preflight.csv")

    required_fields = {
        "date","expiry","previous_session"
    }

    assert metadata and required_fields <= set(
        metadata[0]
    ), "HISTORICAL_METADATA_SCHEMA_REVIEW_REQUIRED"

    selected = sorted(
        (
            r for r in metadata
            if r["date"].startswith(args.month+"-")
        ),
        key=lambda r:r["date"]
    )

    assert selected, "NO_VERIFIED_METADATA_FOR_MONTH"

    assert len({r["date"] for r in selected}) == len(
        selected
    ), "DUPLICATE_SESSION_METADATA"

    folder = OUTPUT / args.month
    folder.mkdir(parents=True,exist_ok=True)

    dump(folder/"cohort.json",{
        "month":args.month,
        "sessions":[
            {
                k:r[k] for k in (
                    "date","expiry","previous_session"
                )
            }
            for r in selected
        ],
        "selection_basis":"existing historical metadata",
        "retrospective":True
    })

    if args.limit:
        selected = selected[:args.limit]

    for row in selected:

        print("\nACQUIRING",row["date"],flush=True)

        try:
            result = acquire(row,args.month)

        except Exception as exc:

            dayfolder = folder / row["date"]
            dayfolder.mkdir(parents=True,exist_ok=True)

            result = dict(
                date=row["date"],
                status="BLOCKED",
                error=type(exc).__name__
            )

            dump(
                dayfolder/"qualification.json",
                result
            )

            print("BLOCKED",result,flush=True)
            raise

        print(
            "SESSION_RESULT",
            json.dumps(result),
            flush=True
        )

    reports = [
        json.loads(p.read_text())
        for p in sorted(
            folder.glob("*/qualification.json")
        )
    ]

    summary = dict(
        month=args.month,
        sessions_attempted=len(reports),
        status_counts=dict(Counter(
            r["status"] for r in reports
        )),
        production_changes=False,
        sessions=reports
    )

    dump(folder/"monthly_summary.json",summary)

    print(
        "MONTHLY_ACQUISITION_SUMMARY",
        summary["status_counts"]
    )

    print("OUTPUT",folder)


if __name__ == "__main__":
    main()
