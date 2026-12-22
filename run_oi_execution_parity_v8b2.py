#!/usr/bin/env python3
"""Research-only full-resolution execution parity diagnostic."""

from pathlib import Path
from datetime import datetime, timezone, timedelta
from collections import defaultdict, Counter
from decimal import Decimal
import json
import traceback

import run_oi_historical_execution_adapter_v2 as h
import run_oi_expanded_frozen_six_v1 as a

ROOT = h.ROOT
H04 = h.H04

V7 = ROOT / "combined-selectivity-v7-20261214T183333137181"
V8A = ROOT / "execution-parity-v8a-20261215T155026680060"

ROUTES = {"K13", "P01", "P07"}

import inspect
import textwrap

# Research-only same-observation exit hypothesis.
# The original adapter module is not modified.

def build_same_observation_adapter():
    source = textwrap.dedent(
        inspect.getsource(h.simulate_one)
    )

    trigger_block = """        if pending is None:
            if move<=-risk:pending='STOP_LOSS';trigger=now
            elif mfe>=40 and move<=mfe-20:pending='E08_SPOT_TRAILING';trigger=now
"""

    anchor = """        executable=mandatory or (pending is not None and now>trigger+extra*MIN)
"""

    replacement = """        executable=mandatory or (pending is not None and now>=trigger+extra*MIN)
"""

    assert source.count(trigger_block) == 1, (
        "TRIGGER_BLOCK_MISMATCH"
    )

    assert source.count(anchor) == 1, (
        "EXECUTION_BLOCK_MISMATCH"
    )

    # Detect the stop/trail before checking executable
    # status, permitting a modeled trigger-frame fill.
    source = source.replace(trigger_block, "", 1)
    source = source.replace(
        anchor, trigger_block + replacement, 1
    )

    namespace = dict(vars(h))

    exec(
        compile(
            source,
            "<v8b2_same_observation>",
            "exec"
        ),
        namespace
    )

    return namespace["simulate_one"]

same_observation_simulate = build_same_observation_adapter()



def identity(r, entry_field="entry_time"):
    return (
        r["date"],
        r["test_id"],
        r["setup"],
        r["side"],
        h.dt(r["signal_time"]),
        h.dt(r[entry_field])
    )

def equal(field, x, y):
    if field in ("entry_time", "exit_time"):
        return h.dt(x) == h.dt(y)

    if field in (
        "entry_spot", "exit_spot", "strike", "quantity",
        "entry_ask", "exit_bid", "initial_risk_spot",
        "gross_pnl", "nifty_points", "spot_mfe"
    ):
        return abs(
            Decimal(str(x)) - Decimal(str(y))
        ) <= Decimal("0.000001")

    return str(x) == str(y)

def main():

    h.verify()
    h.selftest()

    out = ROOT / (
        "execution-parity-v8b2-" +
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    )

    out.mkdir()

    print("OUTPUT", out, flush=True)

    p, v = a.p, a.v

    ns, source, original = v.init_engine(
        out, p.ds.CONTROL[0], "frozen-v8b-template"
    )

    refs = [
        r for r in h.read(H04 / "trades.csv")
        if r["test_id"] in ROUTES and r["rr"] == "E08"
    ]

    assert len(refs) == 69

    selected = [
        r for r in h.read(V7 / "selected_fills.csv")
        if r["model"] == "RECORDED_H04"
        and r["portfolio"] == "CORE30_50"
        and r["policy"] == "TWO_FRESH_STOP_LOSS"
    ]

    assert len(selected) == 31

    selected_keys = {identity(r) for r in selected}
    assert len(selected_keys) == 31

    controls = [
        r for r in h.read(
            V8A / "recorded_execution_comparison.csv"
        )
        if r["test_id"] in ROUTES
    ]

    control_index = {
        identity(r, "recorded_entry"): r
        for r in controls
    }

    assert len(control_index) == 69

    manifests = {
        r["date"]: r
        for root in (p.DATA, a.NEW)
        for r in h.read_json(root / "session_manifest.json")
    }

    groups = defaultdict(list)

    for r in refs:
        groups[r["date"]].append(r)

    fields = (
        "entry_time", "exit_time",
        "entry_spot", "exit_spot",
        "strike", "expiry", "instrument_key",
        "quantity", "entry_ask", "exit_bid",
        "initial_risk_spot", "exit_reason",
        "gross_pnl", "nifty_points", "spot_mfe"
    )

    results = []
    sampled_controls = []
    blocked = []

    for day, rr in sorted(groups.items()):

        try:
            folder = (
                p.DATA if day in a.OLD_DAYS else a.NEW
            ) / day

            market, _, _ = p.load_market(folder, day)
            m = manifests[day]

            clocks = [f["time"] for f in market]

            assert clocks == sorted(set(clocks))

            ns.update(
                DATE=day,
                PREV_DATE=m["previous_session"],
                EXPECTED_EXPIRY=m["expiry"],
                market=market,
                times=clocks
            )

            byminute = {}

            for frame in market:
                at = frame["time"]
                boundary = at.replace(
                    second=0, microsecond=0
                )

                if at-boundary <= timedelta(seconds=30):
                    byminute.setdefault(boundary, frame)

            sampled = list(byminute.values())
            sampled_clocks = [
                f["time"] for f in sampled
            ]

            def quote(frame, key, side):
                q = ns["valid_quote"](frame, key)
                return (
                    None if q is None
                    else q[1 if side == "BUY" else 0]
                )

            def lot(frame, key):
                return frame["lots"].get(key)

            for r in rr:

                k = identity(r)

                signal = {
                    f: r[f] for f in (
                        "setup", "side",
                        "signal_time", "available_at",
                        "stop", "zone", "signal_spot"
                    )
                }

                base = {
                    "date": day,
                    "test_id": r["test_id"],
                    "setup": r["setup"],
                    "side": r["side"],
                    "signal_time": r["signal_time"],
                    "available_at": r["available_at"],
                    "selected_v7": k in selected_keys
                }

                # V8B: Full recorded observation path.

                tt, rs = same_observation_simulate(
                    signal, market, clocks,
                    lot, quote, "HE01",
                    recorded=True
                )

                result = dict(base)

                result.update({
                    "original_" + f: r[f]
                    for f in fields
                })

                if not tt:
                    result.update(
                        status="REJECTED",
                        rejection=str(dict(rs))
                    )
                else:
                    t = tt[0]

                    differences = [
                        f for f in fields
                        if not equal(f, r[f], t[f])
                    ]

                    result.update({
                        "replayed_" + f: t[f]
                        for f in fields
                    })

                    result.update(
                        status=(
                            "EXACT" if not differences
                            else "MISMATCH"
                        ),
                        changed_fields=";".join(differences),
                        gross_difference=round(
                            float(t["gross_pnl"]) -
                            float(r["gross_pnl"]), 2
                        )
                    )

                results.append(result)

                # Regression control: V8A minute sampling.

                ss, sr = h.simulate_one(
                    signal, sampled, sampled_clocks,
                    lot, quote, "HE01",
                    recorded=True
                )

                old = control_index[k]

                if ss:
                    s = ss[0]

                    control_ok = (
                        old["status"] == "COMPARED"
                        and equal(
                            "entry_time",
                            old["sampled_entry"],
                            s["entry_time"]
                        )
                        and equal(
                            "exit_time",
                            old["sampled_exit"],
                            s["exit_time"]
                        )
                        and equal(
                            "gross_pnl",
                            old["sampled_gross_pnl"],
                            s["gross_pnl"]
                        )
                        and old["sampled_exit_reason"]
                        == s["exit_reason"]
                    )
                else:
                    control_ok = (
                        old["status"] == next(iter(sr), "")
                    )

                sampled_controls.append({
                    **base,
                    "status": (
                        "EXACT" if control_ok
                        else "MISMATCH"
                    )
                })

            print(
                "V8B_DAY", day,
                "TRADES", len(rr),
                "OBSERVATIONS", len(market),
                flush=True
            )

        except Exception as err:
            blocked.append({
                "date": day,
                "error": repr(err),
                "trace": traceback.format_exc()
            })

            print("BLOCKED", day, repr(err), flush=True)

        h.write(out / "full_resolution_parity.csv", results)
        h.write(out / "sampled_regression.csv", sampled_controls)
        h.write(out / "blocked.csv", blocked)

    chosen = [r for r in results if r["selected_v7"]]

    summary = {
        "reference_trades": len(refs),
        "completed_comparisons": len(results),
        "full_resolution_status": dict(
            Counter(r["status"] for r in results)
        ),
        "selected_v7_trades": len(chosen),
        "selected_v7_status": dict(
            Counter(r["status"] for r in chosen)
        ),
        "sampled_control_status": dict(
            Counter(r["status"] for r in sampled_controls)
        ),
        "mismatch_fields": dict(Counter(
            f
            for r in results
            for f in r.get("changed_fields", "").split(";")
            if f
        )),
        "blocked_sessions": len(blocked),
        "exact_execution_parity": (
            len(results) == 69
            and len(chosen) == 31
            and all(r["status"] == "EXACT" for r in results)
            and len(sampled_controls) == 69
            and all(
                r["status"] == "EXACT"
                for r in sampled_controls
            )
            and not blocked
        ),
        "production_changes": False
    }

    h.verify()
    h.dump(out / "summary.json", summary)

    print(json.dumps(summary, indent=2))
    print("V8B2_DIAGNOSTIC_COMPLETE")

if __name__ == "__main__":
    main()
