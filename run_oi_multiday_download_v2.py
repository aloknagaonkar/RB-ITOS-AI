import os
import csv
import json
import time
import math
import hashlib
import argparse
import fcntl

from pathlib import Path
from datetime import datetime, timedelta
from collections import Counter
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

os.umask(0o077)

ROOT = Path(
    "data/research/hilega-oi-v1/"
    "pdf-monthly-acquisition-v1"
)

CACHE = ROOT / "contract-cache-v2"
STATE = ROOT / "acquisition-state-v2"

IST = ZoneInfo("Asia/Kolkata")

CACHE.mkdir(parents=True, exist_ok=True)
STATE.mkdir(parents=True, exist_ok=True)

STOP = STATE / "provider-stop.json"

def dump(path, obj):

    tmp = path.with_suffix(".tmp")

    tmp.write_text(
        json.dumps(obj, indent=2, default=str)
    )

    tmp.replace(path)

def cache_path(key, start, end):

    digest = hashlib.sha256(
        key.encode()
    ).hexdigest()[:16]

    return CACHE / (
        f"{digest}_{start}_{end}.json"
    )

def valid_number(x, positive=False):

    if isinstance(x, bool):
        return False

    try:
        n = float(x)

        return math.isfinite(n) and (
            n > 0 if positive else n >= 0
        )

    except (ValueError, TypeError):
        return False

def validate(candles, start, end):

    daily = Counter()
    invalid = []
    closing = {}
    seen = set()

    for c in candles:

        try:

            assert len(c) >= 7

            dt = datetime.fromisoformat(c[0])

            assert dt.tzinfo is not None

            at = dt.astimezone(IST)

            day = at.date().isoformat()

            assert start <= day <= end

            assert (
                "09:15"
                <= at.strftime("%H:%M")
                <= "15:29"
            )

            assert at.second == 0
            assert at.microsecond == 0
            assert at not in seen

            assert all(
                valid_number(x, True)
                for x in c[1:5]
            )

            o,h,l,cl = map(float,c[1:5])

            assert h >= max(o,l,cl)
            assert l <= min(o,h,cl)

            assert valid_number(c[5])
            assert valid_number(c[6])

            seen.add(at)
            daily[day] += 1

            if at.strftime("%H:%M") == "15:29":

                closing[day] = dict(
                    timestamp=at.isoformat(),
                    close=c[4],
                    volume=c[5],
                    oi=c[6]
                )

        except (
            AssertionError,
            ValueError,
            TypeError,
            IndexError
        ):

            invalid.append(c)

    return daily, closing, invalid

def fetch(token, key, start, end):

    url = (
        "https://api.upstox.com/v2/"
        "expired-instruments/historical-candle/"
        f"{quote(key,safe='')}/"
        f"1minute/{end}/{start}"
    )

    request = Request(
        url,
        headers={
            "Authorization":f"Bearer {token}",
            "Accept":"application/json",
            "User-Agent":"HILEGA-Research/1.0"
        }
    )

    try:

        with urlopen(
            request, timeout=45
        ) as response:

            raw = response.read()

    except HTTPError as e:

        error = dict(
            timestamp=datetime.now(IST).isoformat(),
            http_status=e.code,
            retry_after=e.headers.get("Retry-After"),
            instrument=key,
            from_date=start,
            to_date=end
        )

        if e.code in (401,403,429):

            dump(STOP,error)

        print("HTTP_ERROR",json.dumps(error))

        raise SystemExit(1)

    except URLError as e:

        print(
            "NETWORK_ERROR",
            type(e.reason).__name__
        )

        raise SystemExit(1)

    doc = json.loads(raw)

    assert doc.get("status") == "success"

    candles = doc.get(
        "data",{}
    ).get("candles",[])

    assert isinstance(candles,list)

    daily,closing,invalid = validate(
        candles,start,end
    )

    if not candles:

        status = "EMPTY_RESPONSE"

    elif invalid:

        status = "INVALID_RESPONSE"

    else:

        status = "VALID_CANDLES_RECEIVED"

    return dict(
        instrument=key,
        from_date=start,
        to_date=end,
        interval="1minute",
        status=status,
        downloaded_at=datetime.now(IST).isoformat(),
        daily_counts=dict(daily),
        closing_values=closing,
        invalid_count=len(invalid),
        response_sha256=hashlib.sha256(
            raw
        ).hexdigest(),
        candles=candles
    )

def main():

    parser=argparse.ArgumentParser()

    parser.add_argument(
        "--limit",type=int,default=20
    )

    parser.add_argument(
        "--delay",type=float,default=3
    )

    parser.add_argument(
        "--resume-provider",
        action="store_true"
    )

    args=parser.parse_args()

    assert args.limit > 0
    assert args.delay >= 3

    if STOP.exists():

        print(
            "PREVIOUS_PROVIDER_STOP",
            STOP.read_text()
        )

        if not args.resume_provider:

            raise SystemExit(
                "Review provider stop before resuming"
            )

        archived = STATE / (
            "provider-stop-"
            +datetime.now(IST).strftime(
                "%Y%m%dT%H%M%S%f"
            )
            +".json"
        )

        STOP.rename(archived)

    load_dotenv(".env",override=True)

    token=os.getenv(
        "UPSTOX_ACCESS_TOKEN",""
    ).strip()

    assert token,"TOKEN_MISSING"

    source = ROOT / (
        "2026-01/2026-01-08/"
        "option-ohlc-w15.csv"
    )

    assert source.exists(),source

    with source.open() as f:

        rows=list(csv.DictReader(f))

    keys=sorted({
        r["instrument_key"]
        for r in rows
        if r.get("instrument_key")
        and r["instrument_key"].endswith(
            "|13-01-2026"
        )
    })

    # Missing contract and verified control first.
    priority=[
        "NSE_FO|46133|13-01-2026",
        "NSE_FO|46132|13-01-2026"
    ]

    keys=list(dict.fromkeys(priority+keys))

    start="2026-01-07"
    end="2026-01-09"

    expected_days=[
        "2026-01-07",
        "2026-01-08",
        "2026-01-09"
    ]

    counters=Counter()
    requests=0

    print("TOKEN_LOADED YES")
    print("CONTRACT_UNIVERSE",len(keys))
    print("DATE_RANGE",start,end)

    for key in keys:

        out=cache_path(key,start,end)

        if out.exists():

            doc=json.loads(out.read_text())

            assert doc["instrument"] == key
            assert doc["from_date"] == start
            assert doc["to_date"] == end

            daily,closing,invalid=validate(
                doc["candles"],start,end
            )

            assert not invalid

            assert all(
                daily.get(day,0)==375
                for day in expected_days
            )

            counters["CACHE_REUSED"]+=1

            continue

        # Incomplete results are retained separately
        # and not considered valid complete cache.
        marker=STATE / (
            out.stem+".incomplete.json"
        )

        if marker.exists():

            counters["REVIEW_REQUIRED"]+=1
            continue

        if requests>=args.limit:
            break

        if requests:
            time.sleep(args.delay)

        requests+=1

        print(
            "\nDOWNLOAD",requests,
            key,flush=True
        )

        doc=fetch(
            token,key,start,end
        )

        complete=(
            doc["status"]
            =="VALID_CANDLES_RECEIVED"
            and all(
                doc["daily_counts"].get(day,0)==375
                for day in expected_days
            )
        )

        if complete:

            doc["qualification"]="COMPLETE"
            dump(out,doc)
            counters["NEW_COMPLETE"]+=1

        else:

            doc["qualification"]="REVIEW_REQUIRED"
            dump(marker,doc)
            counters["NEW_INCOMPLETE"]+=1

        print(
            "RESULT",
            doc["qualification"],
            doc["status"],
            doc["daily_counts"],
            flush=True
        )

        if key==priority[0]:

            print(
                "JAN08_CLOSING_OI",
                doc["closing_values"].get(
                    "2026-01-08"
                )
            )

    print("\n===== DOWNLOAD SUMMARY =====")

    print("API_REQUESTS",requests)
    print("COUNTS",dict(counters))
    print("CACHE",CACHE)
    print("STATE",STATE)

    print("ACQUISITION_V2_BATCH_COMPLETE")

if __name__=="__main__":

    with (STATE/"download.lock").open("a") as lock:

        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        main()
