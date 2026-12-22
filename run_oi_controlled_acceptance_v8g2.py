import csv
import json
import math

from pathlib import Path
from collections import defaultdict, Counter
from datetime import timedelta
from bisect import bisect_right

import run_oi_historical_resolution_v1 as res

a = res.a
v = res.v
f = res.f
p = a.p

ROOT = Path("data/research/hilega-oi-v1")

H04 = ROOT / (
    "historical-resolution-h04-v1-"
    "20261214T051341009913"
)

OUT = ROOT / "controlled-acceptance-v8g2"

assert not OUT.exists(), OUT

freeze = a.read_json(
    a.BASE / "freeze_manifest.json"
)

a.verify(freeze)

v.selftest()
v.load_features()

rules = json.loads(
    (H04/"rules.json").read_text()
)

cfg = rules["selective"]
templates = rules["templates"]

assert len(cfg) == 33

assert (
    templates["ORIGINAL_ONLY"]
    == freeze["similarity_templates"]
)

groups = {}

for name, refs in templates.items():

    for same in (True, False):

        g = defaultdict(list)

        for ref in refs:
            g[v.dna.group(ref,same)].append(ref)

        groups[name,same] = g

with (H04/"signal_features.csv").open() as fh:
    native = list(csv.DictReader(fh))

assert len(native) == 3173

REPORT_ONLY = {
    "decision",
    "outcome_label",
    "outcome_net",
    "outcome_mfe",
    "outcome_mae",
    "outcome_exit",
    "actual_initial_risk",
    "market_regime",
    "eligible_routes"
}

VARIANTS = {
    "B01": (5,False,False),
    "B02": (10,False,False),
    "B03": (5,True,False),
    "B04": (10,True,False),
    "B05": (5,False,True),
    "B06": (10,False,True),
    "B07": (5,True,True),
    "B08": (10,True,True)
}

def evaluate(r):

    fid = r["test_id"]
    scores = {}

    for (name,same),g in groups.items():

        refs = g.get(
            v.dna.group(r,same),[]
        )

        scores[name,same] = (
            min(
                v.dna.distance(r,x)
                for x in refs
            )
            if refs
            and v.dna.complete(r)
            and v.base_eligible(r)
            else None
        )

    eligible=[]
    reasons={}

    for rid,c in cfg.items():

        if c["fid"] != fid:
            continue

        reason = v.filter_reason(
            c,r,r,
            scores.get((c["ref"],c["same"]))
        )

        reasons[rid] = reason or "ELIGIBLE"

        if not reason:
            eligible.append(rid)

    if r["feature_status"] != "OK":
        eligible=[]

    if "R10" in eligible:
        eligible.extend(
            f.opening_filters(r,r)
        )

    regime = (
        v.regime(r)
        if v.base_eligible(r)
        else "TIME_INELIGIBLE"
    )

    return eligible,regime,reasons

def minute_price(r,minute,at):

    index = {
        x["at"]:x for x in minute
    }

    boundary = at.replace(
        second=0,microsecond=0
    )

    d = 1 if r["side"] == "CE" else -1

    for n in (1,3,5,10,15):

        suffix=f"_{n}m"

        fields=[
            "directional_move"+suffix,
            "price_range"+suffix,
            "trend_efficiency"+suffix
        ]

        # Preserve native full-resolution availability
        # gating throughout the controlled experiment.
        if any(r.get(k) in ("",None) for k in fields):
            continue

        samples=[
            index.get(
                boundary-timedelta(minutes=i)
            )
            for i in range(n,-1,-1)
        ]

        if any(x is None for x in samples):

            for field in fields:
                r[field]=""

            r["status"+suffix]="NO_HISTORY"
            continue

        prices=[
            float(x["spot"])
            for x in samples
        ]

        assert all(
            math.isfinite(x)
            for x in prices
        )

        move=d*(prices[-1]-prices[0])

        path=sum(
            abs(b-a)
            for a,b in zip(
                prices,prices[1:]
            )
        )

        r["directional_move"+suffix]=round(
            move,4
        )

        r["price_range"+suffix]=round(
            max(prices)-min(prices),4
        )

        r["trend_efficiency"+suffix]=round(
            move/path if path else 0,6
        )

    return r

byday=defaultdict(list)

for i,r in enumerate(native):
    byday[r["date"]].append((i,r))

results=[]
parity=Counter()
mismatches=[]

for day,rr in sorted(byday.items()):

    folder=(
        p.DATA if day in a.OLD_DAYS
        else a.NEW
    )/day

    _,_,raw=p.load_market(folder,day)

    clocks=[x["at"] for x in raw]

    minute=res.sample_minutes(day,raw)

    minute_clocks=[
        x["at"] for x in minute
    ]

    cache={}

    for candidate_id,source in rr:

        base={
            k:x for k,x in source.items()
            if k not in REPORT_ONLY
        }

        identity=(
            source["available_at"],
            source["side"]
        )

        baseline_routes=json.loads(
            source["eligible_routes"]
        )

        baseline_regime=source["market_regime"]

        for label,(wing,oi_min,price_min) in (
            VARIANTS.items()
        ):

            cache_key=identity+(
                wing,oi_min
            )

            if cache_key not in cache:

                cache[cache_key]=res.quality_features(
                    base,
                    raw,
                    clocks,
                    minute if oi_min else raw,
                    minute_clocks if oi_min else clocks,
                    wing,
                    oi_min
                )

            r=dict(base)
            r.update(cache[cache_key])

            if price_min:

                r=minute_price(
                    r,minute,
                    p.dt(r["available_at"])
                )

            actual,regime,reasons=evaluate(r)

            same_routes=(
                actual==baseline_routes
            )

            same_regime=(
                regime==baseline_regime
            )

            item=dict(
                candidate_id=candidate_id,
                date=day,
                test_id=source["test_id"],
                setup=source["setup"],
                side=source["side"],
                signal_time=source["signal_time"],
                available_at=source["available_at"],
                zone=source["zone"],
                stop=source["stop"],
                variant=label,
                baseline_routes=json.dumps(
                    baseline_routes
                ),
                eligible_routes=json.dumps(actual),
                baseline_regime=baseline_regime,
                market_regime=regime,
                feature_status=r["feature_status"],
                same_routes=same_routes,
                same_regime=same_regime,
                added_routes=json.dumps(sorted(
                    set(actual)-set(baseline_routes)
                )),
                removed_routes=json.dumps(sorted(
                    set(baseline_routes)-set(actual)
                )),
                reasons=json.dumps(reasons)
            )

            results.append(item)

            if label=="B03":

                parity["records"]+=1

                parity["route_match"]+=int(
                    same_routes
                )

                parity["regime_match"]+=int(
                    same_regime
                )

                if not same_routes or not same_regime:
                    mismatches.append(item)

    print(
        "SESSION_COMPLETE",day,
        "CANDIDATES",len(rr),
        flush=True
    )

a.verify(freeze)

assert len(results)==3173*8

passed=(
    parity["records"]==3173
    and parity["route_match"]==3173
    and parity["regime_match"]==3173
)

OUT.mkdir()

with (OUT/"candidate_variants.csv").open(
    "w",newline=""
) as fh:

    w=csv.DictWriter(
        fh,fieldnames=list(results[0])
    )

    w.writeheader()
    w.writerows(results)

print("\n===== CONTROLLED H04 BASELINE =====")
print(dict(parity))
print("BASELINE_PARITY",passed)

for r in mismatches[:10]:
    print("MISMATCH",json.dumps(r))

summary=[]

for label in VARIANTS:

    rr=[
        r for r in results
        if r["variant"]==label
    ]

    counts=Counter()

    for r in rr:

        counts.update(
            json.loads(r["eligible_routes"])
        )

    item=dict(
        variant=label,
        candidates=len(rr),
        accepted_any=sum(
            bool(json.loads(r["eligible_routes"]))
            for r in rr
        ),
        total_route_acceptances=sum(
            counts.values()
        ),
        same_routes=sum(
            r["same_routes"] for r in rr
        ),
        same_regime=sum(
            r["same_regime"] for r in rr
        ),
        route_counts=dict(counts)
    )

    summary.append(item)

    print("VARIANT",json.dumps(item))

(OUT/"summary.json").write_text(
    json.dumps({
        "baseline_parity":passed,
        "parity":dict(parity),
        "variants":summary,
        "production_changes":False,
        "execution_replay":False
    },indent=2)
)

print("TOTAL_ROWS",len(results))
print("OUTPUT",OUT)

print(
    "V8G2_CONTROLLED_ACCEPTANCE_COMPLETE"
    if passed else
    "V8G2_BASELINE_REVIEW_REQUIRED"
)
