import csv
import json

from pathlib import Path
from collections import defaultdict, Counter

import run_oi_historical_resolution_v1 as res

a = res.a
v = res.v
f = res.f

ROOT = Path("data/research/hilega-oi-v1")

H04 = ROOT / (
    "historical-resolution-h04-v1-"
    "20261214T051341009913"
)

OUT = ROOT / "acceptance-regression-v8g1"

assert not OUT.exists(), OUT

freeze = a.read_json(
    a.BASE / "freeze_manifest.json"
)

a.verify(freeze)

v.selftest()
v.load_features()

rules = json.loads(
    (H04 / "rules.json").read_text()
)

cfg = rules["selective"]
templates = rules["templates"]

assert len(cfg) == 33
assert len(templates["ORIGINAL_ONLY"]) == 13
assert len(templates["EXPANDED_DEV"]) == 37

assert (
    templates["ORIGINAL_ONLY"]
    == freeze["similarity_templates"]
), "TEMPLATE_DRIFT"

groups = {}

for name, refs in templates.items():

    for same in (True, False):

        g = defaultdict(list)

        for r in refs:
            g[v.dna.group(r, same)].append(r)

        groups[name, same] = g

with (H04 / "signal_features.csv").open() as fh:
    native = list(csv.DictReader(fh))

assert len(native) == 3173

# Remove report-only trade outcomes from runtime
# decision inputs.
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

def decision_input(row):

    return {
        k: val for k, val in row.items()
        if k not in REPORT_ONLY
    }

def evaluate(row):

    r = decision_input(row)
    s = dict(r)

    fid = r["test_id"]

    scores = {}

    for (name, same), g in groups.items():

        candidates = g.get(
            v.dna.group(r, same), []
        )

        score = None

        if (
            candidates
            and v.dna.complete(r)
            and v.base_eligible(r)
        ):

            score = min(
                v.dna.distance(r, ref)
                for ref in candidates
            )

        scores[name, same] = score

    reasons = {}
    eligible = []

    for rid, c in cfg.items():

        if c["fid"] != fid:
            continue

        reason = v.filter_reason(
            c,
            s,
            r,
            scores.get((c["ref"], c["same"]))
        )

        reasons[rid] = reason or "ELIGIBLE"

        if not reason:
            eligible.append(rid)

    if r["feature_status"] != "OK":
        eligible = []

    if "R10" in eligible:
        eligible.extend(f.opening_filters(s, r))

    regime = (
        v.regime(r)
        if v.base_eligible(r)
        else "TIME_INELIGIBLE"
    )

    return eligible, regime, reasons, scores

results = []
counts = Counter()
route_counts = Counter()
regime_counts = Counter()
mismatches = []

for candidate_id, row in enumerate(native):

    expected = json.loads(
        row["eligible_routes"]
    )

    expected_regime = row["market_regime"]

    actual, regime, reasons, scores = evaluate(row)

    route_match = set(actual) == set(expected)
    regime_match = regime == expected_regime

    counts["candidates"] += 1
    counts["route_match"] += int(route_match)
    counts["regime_match"] += int(regime_match)

    counts["route_mismatch"] += int(
        not route_match
    )

    counts["regime_mismatch"] += int(
        not regime_match
    )

    counts["route_order_match"] += int(
        actual == expected
    )

    route_counts.update(actual)
    regime_counts[regime] += 1

    item = dict(
        candidate_id=candidate_id,
        date=row["date"],
        test_id=row["test_id"],
        setup=row["setup"],
        side=row["side"],
        signal_time=row["signal_time"],
        available_at=row["available_at"],
        zone=row["zone"],
        stop=row["stop"],
        native_routes=json.dumps(expected),
        replay_routes=json.dumps(actual),
        native_regime=expected_regime,
        replay_regime=regime,
        route_match=route_match,
        regime_match=regime_match,
        added_routes=json.dumps(
            sorted(set(actual)-set(expected))
        ),
        missing_routes=json.dumps(
            sorted(set(expected)-set(actual))
        ),
        reasons=json.dumps(reasons)
    )

    results.append(item)

    if not route_match or not regime_match:
        mismatches.append(item)

a.verify(freeze)

OUT.mkdir()

with (OUT/"candidate_regression.csv").open(
    "w", newline=""
) as fh:

    writer = csv.DictWriter(
        fh, fieldnames=list(results[0])
    )

    writer.writeheader()
    writer.writerows(results)

passed = (
    counts["candidates"] == 3173
    and counts["route_mismatch"] == 0
    and counts["regime_mismatch"] == 0
    and counts["route_order_match"] == 3173
)

summary = dict(
    counts=dict(counts),
    route_counts=dict(route_counts),
    regime_counts=dict(regime_counts),
    native_acceptance_parity=passed,
    production_changes=False
)

(OUT/"summary.json").write_text(
    json.dumps(summary, indent=2)
)

print("===== NATIVE ACCEPTANCE REGRESSION =====")
print(json.dumps(summary, indent=2))

print("\n===== MISMATCH EXAMPLES =====")

for row in mismatches[:15]:
    print(json.dumps(row))

print("\nOUTPUT", OUT)

print(
    "V8G1_NATIVE_ACCEPTANCE_PARITY_PASS"
    if passed else
    "V8G1_NATIVE_ACCEPTANCE_REVIEW_REQUIRED"
)
