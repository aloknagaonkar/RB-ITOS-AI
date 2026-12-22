import csv
import json
import argparse
import hashlib

from pathlib import Path
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

ROOT = Path("data/research/hilega-oi-v1")
MONTHLY = ROOT/"pdf-monthly-acquisition-v1"

PREFLIGHT = ROOT/(
    "historical-selective-replay-180-v1-"
    "20261214T164039196641"
)/"preflight.csv"

IST = ZoneInfo("Asia/Kolkata")

def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))

def write(path, rows):
    assert rows
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",newline="") as f:
        w=csv.DictWriter(
            f,fieldnames=list(rows[0])
        )
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)

def atm50(price):
    lower=int(price//50)*50
    return min(
        (lower,lower+50),
        key=lambda k:(abs(price-k),k)
    )

def main():

    parser=argparse.ArgumentParser()
    parser.add_argument("--month",required=True)
    args=parser.parse_args()

    month=args.month

    out=MONTHLY/"monthly-planner-v2"/month
    out.mkdir(parents=True,exist_ok=True)

    sessions=sorted(
        (
            r for r in read(PREFLIGHT)
            if r["date"].startswith(month+"-")
        ),
        key=lambda r:r["date"]
    )

    assert sessions

    requirements=defaultdict(
        lambda: {
            "current":set(),
            "previous":set()
        }
    )

    session_plan=[]
    minute_plan=[]

    for r in sessions:

        day=r["date"]
        expiry=r["expiry"]
        previous=r["previous_session"]

        assert previous<day<=expiry

        source=MONTHLY/month/day/"underlying.csv"
        assert source.exists(),source

        prices={}

        expected={
            datetime.fromisoformat(day)
            .replace(hour=9,minute=15,tzinfo=IST)
            +timedelta(minutes=i)
            for i in range(375)
        }

        for row in read(source):

            at=datetime.fromisoformat(
                row["timestamp"]
            )

            assert at.tzinfo is not None

            at=at.astimezone(IST)

            if at not in expected:
                continue

            assert at not in prices

            price=Decimal(row["close"])

            assert price.is_finite()
            assert price>0

            prices[at]=price

        assert set(prices)==expected,day

        atms={
            atm50(price)
            for price in prices.values()
        }

        strikes={
            atm+50*i
            for atm in atms
            for i in range(-10,11)
        }

        for strike in strikes:

            for side in ("CE","PE"):

                req=requirements[
                    expiry,strike,side
                ]

                req["current"].add(day)
                req["previous"].add(previous)

        for at,price in sorted(prices.items()):

            minute_plan.append(dict(
                date=day,
                expiry=expiry,
                previous_session=previous,
                candle_start=at.isoformat(),
                available_at=(
                    at+timedelta(minutes=1)
                ).isoformat(),
                spot=str(price),
                atm=atm50(price)
            ))

        session_plan.append(dict(
            date=day,
            expiry=expiry,
            previous_session=previous,
            minimum_atm=min(atms),
            maximum_atm=max(atms),
            required_strikes=len(strikes),
            required_contracts=2*len(strikes),
            underlying_source=str(source),
            source_sha256=hashlib.sha256(
                source.read_bytes()
            ).hexdigest()
        ))

        print(
            "SESSION",day,
            "EXPIRY",expiry,
            "CONTRACTS",2*len(strikes)
        )

    plans=[]

    for (expiry,strike,side),req in sorted(
        requirements.items()
    ):

        current=req["current"]
        previous=req["previous"]

        dates=current|previous

        plans.append(dict(
            expiry=expiry,
            strike=strike,
            side=side,
            from_date=min(dates),
            to_date=max(dates),
            current_dates=json.dumps(
                sorted(current)
            ),
            previous_dates=json.dumps(
                sorted(previous)
            )
        ))

    write(out/"session-plan.csv",session_plan)
    write(out/"minute-plan.csv",minute_plan)
    write(out/"contract-requirements.csv",plans)

    expiry_summary=defaultdict(int)

    for r in plans:
        expiry_summary[r["expiry"]]+=1

    summary=dict(
        month=month,
        sessions=len(sessions),
        minutes=len(minute_plan),
        unique_contracts=len(plans),
        expiry_requirements=dict(expiry_summary)
    )

    (out/"summary.json").write_text(
        json.dumps(summary,indent=2)
    )

    print("\n===== MONTHLY PLAN =====")
    print(json.dumps(summary,indent=2))
    print("OUTPUT",out)
    print("MONTHLY_PLANNER_V2_COMPLETE")

if __name__=="__main__":
    main()
