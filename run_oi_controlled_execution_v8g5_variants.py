import csv
import sys
import json
import hashlib

from pathlib import Path
from datetime import datetime
from decimal import Decimal

import run_oi_expanded_frozen_six_v1 as a

ROOT = Path("data/research/hilega-oi-v1")

H04 = ROOT / (
    "historical-resolution-h04-v1-"
    "20261214T051341009913"
)

B03 = ROOT / (
    "controlled-execution-v8g5-b03-"
    "20261216T034201627977Z"
)

SOURCE = Path(
    "run_oi_historical_resolution_v1.py"
)

CONTROLLED = (
    ROOT / "controlled-acceptance-v8g2"
    / "candidate_variants.csv"
)

label = sys.argv[1]
batch = Path(sys.argv[2])

assert label in (
    "B01","B02","B04","B05",
    "B06","B07","B08"
)

OUT = batch / label

assert not OUT.exists(), OUT

def read(path):

    with path.open() as f:
        return list(csv.DictReader(f))

def sha(path):

    return hashlib.sha256(
        Path(path).read_bytes()
    ).hexdigest()

baseline_report = json.loads(
    (B03/"controlled-execution-parity.json").read_text()
)

assert baseline_report[
    "native_h04_execution_parity"
]

assert baseline_report[
    "candidates_checked"
] == 3173

for path,digest in baseline_report[
    "frozen_inputs"
].items():

    assert sha(path) == digest, (
        "FROZEN_INPUT_DRIFT",path
    )

runner = B03/"research-runner-source.py"

assert sha(runner) == baseline_report[
    "patched_source_sha256"
]

rules = json.loads(
    (H04/"rules.json").read_text()
)

for path,digest in rules["source_sha256"].items():

    assert sha(path) == digest, (
        "NATIVE_INPUT_DRIFT",path
    )

freeze = a.read_json(
    a.BASE/"freeze_manifest.json"
)

a.verify(freeze)

native = read(H04/"signal_features.csv")

rows = read(CONTROLLED)

assert len(native) == 3173
assert len(rows) == 3173*8

variant = {
    int(r["candidate_id"]):r
    for r in rows
    if r["variant"] == label
}

assert set(variant) == set(range(3173))

numeric = {
    "interval","signal_spot",
    "zone","stop","oi_momentum"
}

clocks = {
    "signal_time","available_at",
    "confirmation_time"
}

def normalize(key,value):

    if value in ("",None):
        return ""

    if key in numeric:
        return Decimal(str(value))

    if key in clocks:
        return datetime.fromisoformat(str(value))

    return str(value)

cursor = 0
accepted = 0
route_acceptances = 0

def controlled_routes(row,original_routes):

    global cursor
    global accepted
    global route_acceptances

    assert cursor < len(native)

    old = native[cursor]
    selected = variant[cursor]

    for field in (
        "date","test_id","interval",
        "setup","side","signal_time",
        "available_at","signal_spot",
        "zone","stop","oi_momentum",
        "confirmation","entry_tf",
        "confirmation_time"
    ):

        assert normalize(
            field,row.get(field)
        ) == normalize(
            field,old.get(field)
        ),(
            "CANDIDATE_DRIFT",
            cursor,field
        )

    assert selected["date"] == old["date"]
    assert selected["test_id"] == old["test_id"]

    expected = json.loads(
        old["eligible_routes"]
    )

    assert original_routes == expected

    assert json.loads(
        selected["baseline_routes"]
    ) == expected

    assert (
        row["market_regime"]
        == old["market_regime"]
        == selected["baseline_regime"]
    )

    routes = json.loads(
        selected["eligible_routes"]
    )

    # Preserve native execution signal inputs.
    # Record controlled feature provenance separately.
    row["controlled_variant"] = label

    row["controlled_market_regime"] = (
        selected["market_regime"]
    )

    row["controlled_feature_status"] = (
        selected["feature_status"]
    )

    accepted += bool(routes)
    route_acceptances += len(routes)

    cursor += 1

    return routes

print("CONTROLLED_VARIANT",label)
print("OUTPUT",OUT)

sys.argv = [str(SOURCE),"H04"]

exec(
    compile(runner.read_text(),str(SOURCE),"exec"),
    {
        "__name__":"__main__",
        "__file__":str(SOURCE),
        "CONTROL_OUT":OUT,
        "controlled_routes":controlled_routes
    }
)

assert cursor == 3173

assert accepted == sum(
    bool(json.loads(r["eligible_routes"]))
    for r in variant.values()
)

assert route_acceptances == sum(
    len(json.loads(r["eligible_routes"]))
    for r in variant.values()
)

# Verify that unaffected native F controls
# have not changed during variant replay.
parity = {}

for name in (
    "daily.csv",
    "trades.csv",
    "decisions.csv"
):

    expected = [
        r for r in read(B03/name)
        if r["test_id"].startswith("F")
    ]

    actual = [
        r for r in read(OUT/name)
        if r["test_id"].startswith("F")
    ]

    parity[name] = dict(
        expected=len(expected),
        actual=len(actual),
        passed=expected == actual
    )

    assert expected == actual,(
        "NATIVE_CONTROL_DRIFT",name
    )

daily = read(OUT/"daily.csv")

trades = read(OUT/"trades.csv")

assert len(daily) == 1188

unresolved = sum(
    int(r["unresolved"])
    for r in daily
)

a.verify(freeze)

for path,digest in baseline_report[
    "frozen_inputs"
].items():

    assert sha(path) == digest

assert sha(runner) == baseline_report[
    "patched_source_sha256"
]

for path,digest in rules["source_sha256"].items():

    assert sha(path) == digest

summary = dict(
    variant=label,
    sessions=33,
    candidates_checked=cursor,
    accepted_any=accepted,
    route_acceptances=route_acceptances,
    daily_records=len(daily),
    trade_records=len(trades),
    unresolved=unresolved,
    native_control_parity=parity,
    simulator="NATIVE_E08",
    baseline="B03",
    scope="Controlled route acceptance sensitivity",
    baseline_features_retained=True,
    controlled_regime_reported_separately=True,
    production_changes=False,
    status=(
        "COMPLETE"
        if unresolved == 0
        else "REVIEW_REQUIRED"
    )
)

(OUT/"controlled-variant-summary.json").write_text(
    json.dumps(summary,indent=2)
)

print("\n===== CONTROLLED VARIANT SUMMARY =====")
print(json.dumps(summary,indent=2))

print("V8G5_VARIANT_COMPLETE",label)

assert unresolved == 0,"UNRESOLVED_EXECUTION_REVIEW"
