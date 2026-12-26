#!/usr/bin/env python3
"""Research-only entry/exit resolution attribution."""

import inspect
import textwrap
from datetime import datetime, timezone, timedelta
from collections import defaultdict, Counter
from decimal import Decimal as D

import run_oi_execution_parity_v8b2 as b

h = b.h
a = b.a

ROOT = h.ROOT

def build_mixed_adapter(fn):
    source = textwrap.dedent(inspect.getsource(fn))
    return source

def make_adapter(same):

    source = build_mixed_adapter(h.simulate_one)

    old = "recorded=False):"
    new = "recorded=False, exit_frames=None):"

    assert source.count(old) == 1
    source = source.replace(old, new, 1)

    old = "    for m in frames[j+1:]:"

    new = """    path = frames if exit_frames is None else exit_frames
    for m in path:
        if m['time'] <= at:continue"""

    assert source.count(old) == 1
    source = source.replace(old, new, 1)

    if same:

        trigger = """        if pending is None:
            if move<=-risk:pending='STOP_LOSS';trigger=now
            elif mfe>=40 and move<=mfe-20:pending='E08_SPOT_TRAILING';trigger=now
"""

        anchor = """        executable=mandatory or (pending is not None and now>trigger+extra*MIN)
"""

        replacement = """        executable=mandatory or (pending is not None and now>=trigger+extra*MIN)
"""

        assert source.count(trigger) == 1
        assert source.count(anchor) == 1

        source = source.replace(trigger, "", 1)
        source = source.replace(
            anchor, trigger + replacement, 1
        )

    ns = dict(vars(h))

    exec(
        compile(source, "<v8c_adapter>", "exec"),
        ns
    )

    return ns["simulate_one"]


def main():

    h.verify()
    h.selftest()

    out = ROOT / (
        "execution-attribution-v8c-" +
        datetime.now(timezone.utc).strftime(
            "%Y%m%dT%H%M%S%f"
        )
    )

    out.mkdir()
    print("OUTPUT", out, flush=True)

    same = make_adapter(True)
    nxt = make_adapter(False)

    p, v = a.p, a.v

    ns, source, original = v.init_engine(
        out,
        p.ds.CONTROL[0],
        "frozen-v8c-template"
    )

    refs = [
        r for r in h.read(b.H04 / "trades.csv")
        if r["test_id"] in b.ROUTES
        and r["rr"] == "E08"
    ]

    assert len(refs) == 69

    selected = [
        r for r in h.read(b.V7 / "selected_fills.csv")
        if r["model"] == "RECORDED_H04"
        and r["portfolio"] == "CORE30_50"
        and r["policy"] == "TWO_FRESH_STOP_LOSS"
    ]

    selected_keys = {b.identity(r) for r in selected}

    assert len(selected_keys) == 31

    controls = {
        b.identity(r, "recorded_entry"): r
        for r in h.read(
            b.V8A / "recorded_execution_comparison.csv"
        )
        if r["test_id"] in b.ROUTES
    }

    assert len(controls) == 69

    manifests = {
        r["date"]: r
        for root in (p.DATA, a.NEW)
        for r in h.read_json(
            root / "session_manifest.json"
        )
    }

    groups = defaultdict(list)

    for r in refs:
        groups[r["date"]].append(r)

    results = []

    fields = (
        "entry_time", "exit_time",
        "entry_spot", "exit_spot",
        "strike", "expiry", "instrument_key",
        "quantity", "entry_ask", "exit_bid",
        "initial_risk_spot", "exit_reason",
        "gross_pnl", "nifty_points", "spot_mfe"
    )

    for day, rr in sorted(groups.items()):

        folder = (
            p.DATA if day in a.OLD_DAYS else a.NEW
        ) / day

        market, _, _ = p.load_market(folder, day)

        clocks = [f["time"] for f in market]

        assert clocks == sorted(set(clocks))

        m = manifests[day]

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

        paths = {
            "F": market,
            "M": sampled
        }

        path_clocks = {
            k: [f["time"] for f in fs]
            for k, fs in paths.items()
        }

        for c in path_clocks.values():
            assert c == sorted(set(c))

        def quote(frame, key, side):
            q = ns["valid_quote"](frame, key)

            return (
                None if q is None
                else q[1 if side == "BUY" else 0]
            )

        def lot(frame, key):
            return frame["lots"].get(key)

        for r in rr:

            k = b.identity(r)

            signal = {
                f: r[f] for f in (
                    "setup", "side",
                    "signal_time", "available_at",
                    "stop", "zone", "signal_spot"
                )
            }

            for e in ("F", "M"):

                for x in ("F", "M"):

                    for fill, adapter in (
                        ("SAME", same),
                        ("NEXT", nxt)
                    ):

                        model = e+x+"_"+fill

                        tt, rs = adapter(
                            signal,
                            paths[e],
                            path_clocks[e],
                            lot,
                            quote,
                            "HE01",
                            recorded=True,
                            exit_frames=paths[x]
                        )

                        row = {
                            "date": day,
                            "test_id": r["test_id"],
                            "setup": r["setup"],
                            "side": r["side"],
                            "signal_time": r["signal_time"],
                            "available_at": r["available_at"],
                            "reference_entry": r["entry_time"],
                            "selected_v7": k in selected_keys,
                            "variant": model,
                            "original_net": str(
                                D(r["gross_pnl"]) - D(100)
                            )
                        }

                        if not tt:

                            row.update(
                                status="REJECTED",
                                rejection=str(dict(rs))
                            )

                        else:

                            t = tt[0]

                            row.update(
                                status="COMPARED",
                                **{
                                    f: t[f]
                                    for f in fields
                                },
                                net_pnl=t["modelled_net_pnl"],
                                exit_trigger_at=t["exit_trigger_at"],
                                entry_delay_seconds=t["entry_delay_seconds"],
                                exit_delay_seconds=t["exit_delay_seconds"],
                                giveback=t["giveback"],
                                data_quality=t["data_quality"]
                            )

                        if model == "FF_SAME":

                            assert tt, (
                                "FULL_BASELINE_REJECTED", k
                            )

                            diffs = [
                                f for f in fields
                                if not b.equal(f, r[f], tt[0][f])
                            ]

                            assert not diffs, (
                                "FULL_BASELINE_DRIFT", k, diffs
                            )

                        if model == "MM_NEXT":

                            old = controls[k]

                            assert tt and old["status"] == "COMPARED"

                            assert b.equal(
                                "entry_time",
                                old["sampled_entry"],
                                tt[0]["entry_time"]
                            )

                            assert b.equal(
                                "exit_time",
                                old["sampled_exit"],
                                tt[0]["exit_time"]
                            )

                            assert b.equal(
                                "gross_pnl",
                                old["sampled_gross_pnl"],
                                tt[0]["gross_pnl"]
                            )

                            assert (
                                old["sampled_exit_reason"]
                                == tt[0]["exit_reason"]
                            )

                        results.append(row)

        print(
            "V8C_DAY", day,
            "REFERENCE_TRADES", len(rr),
            "VARIANTS", len(rr)*8,
            flush=True
        )

        h.write(
            out / "execution_attribution.csv",
            results
        )

    assert len(results) == 552

    metrics = []

    for scope in ("ALL_69", "SELECTED_31"):

        for model in (
            "FF_SAME", "FM_SAME",
            "MF_SAME", "MM_SAME",
            "FF_NEXT", "FM_NEXT",
            "MF_NEXT", "MM_NEXT"
        ):

            rr = [
                r for r in results
                if r["variant"] == model
                and (
                    scope == "ALL_69"
                    or r["selected_v7"]
                )
            ]

            valid = [
                r for r in rr
                if r["status"] == "COMPARED"
            ]

            pnl = [D(str(r["net_pnl"])) for r in valid]

            gp = sum(x for x in pnl if x > 0)
            gl = -sum(x for x in pnl if x < 0)

            original_matched = sum(
                D(r["original_net"]) for r in valid
            )

            net = sum(pnl)

            metrics.append(dict(
                scope=scope,
                variant=model,
                attempts=len(rr),
                trades=len(valid),
                rejected=len(rr)-len(valid),
                original_matched_net=str(original_matched),
                net_pnl=str(net),
                difference=str(net-original_matched),
                wins=sum(x > 0 for x in pnl),
                losses=sum(x < 0 for x in pnl),
                win_rate=round(
                    100*sum(x > 0 for x in pnl)/len(pnl),
                    2
                ) if pnl else None,
                profit_factor=str(round(gp/gl, 3))
                    if gl else None
            ))

    h.write(out / "variant_metrics.csv", metrics)

    h.verify()

    h.dump(out / "summary.json", dict(
        attempts=len(results),
        reference_trades=69,
        selected_reference_trades=31,
        full_baseline_parity=True,
        sampled_baseline_parity=True,
        statuses=dict(Counter(
            r["status"] for r in results
        )),
        production_changes=False,
        conditional_replay_only=True,
        metrics=metrics
    ))

    print("V8C_EXECUTION_ATTRIBUTION_COMPLETE")
    print("OUTPUT", out)


if __name__ == "__main__":
    main()
