"""1 January discovery audit. Reads archived evidence; writes only external reports."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from types import FunctionType

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_nifty_oi_session_v1 as audit
import research_nifty_oi_mp002_qualification_v1 as mp
import nifty_oi_mp001_ack_qualified_core_v1 as core

DAY = "2027-01-01"
REFERENCE = "2026-12-31"
POLICIES = dict(mp.POLICIES, V2F_MAX4=(4, 810))
MODEL = "NIFTY_OI_JAN01_DISCOVERY_AUDIT_V1"

def pins():
    p = Path(mp.__file__)
    if hashlib.sha256(p.read_bytes()).hexdigest() != "0a2ea6fbfc27968b51157ae936c94552b3a27461d45449a751b9226e2936874f":
        raise ValueError("MP002_SOURCE_PIN_MISMATCH")
    mp.verify_pins()

def runs(rows, base, cricket):
    primary = {p: core.run(rows, base, cricket, p, "PURE_OI") for p in core.POLICIES}
    mirror = FunctionType(mp.replay.__code__, dict(mp.replay.__globals__, POLICIES=POLICIES))
    bullish = [mirror(rows, base, cricket, p, m) for p in POLICIES for m in ("PURE_OI", "CRICKET")]
    return primary, bullish

def brief(r):
    return {k:r[k] for k in ("policy", "mode", "max_stage", "attempts", "counts", "events", "excursions")}

def adaptive(day, root):
    path = root / f"session_{day}.json"
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError("RECORDED_STATE_UNAVAILABLE")
        s = json.loads(path.read_text())
        if (s.get("session"),s.get("model"),s.get("policy"),s.get("observation_only"),s.get("broker_execution_enabled")) != (
            day,"NIFTY_OI_D15_FORWARD_V1","FCW_D15_2|LADDER|NONE",True,False):
            raise ValueError("ADAPTIVE_SESSION_OR_SAFETY_MISMATCH")
        return {k:s[k] for k in ("session","policy","status","started_at","updated_at","opening_base","basket","shifts","decisions","gaps","ledger") if k in s}
    except (OSError,ValueError,TypeError,KeyError) as e:
        return {"unavailable":str(e)}

def attribution(ws, candles, walls):
    for entry in ws.get("entry_attribution",{}).get("entries",{}).values():
        level=entry.get("wall_level"); cut=entry.get("signal_time"); body=entry.get("body") or {}
        if not core.num(level) or not cut or not core.num(body.get("open")): continue
        def side(x):
            return "FROM_ABOVE" if x>level else "FROM_BELOW" if x<level else "AT_WALL"
        entry["approach_at_signal_candle_open"]=side(body["open"])
        prior=[x for x in candles if x["time"]<cut]
        c=prior[-1]["close"] if prior and datetime.fromisoformat(cut)-datetime.fromisoformat(prior[-1]["time"])==audit.STEP else None
        entry["prior_verified_close"]=c
        entry["approach_prior_close"]=side(c) if core.num(c) else "UNAVAILABLE"
        earlier=[x for x in walls if x["time"]<cut and x["wall"]==level and x["kind"]=="WALL_ESTABLISHED" and x["expiry"]==entry.get("expiry")]
        entry["prior_establishment_evidence"]=earlier[-1]["time"] if earlier else None

def reference(path):
    if not path:return None
    s=json.loads(path.read_text())
    if s.get("day")!=REFERENCE or s.get("discovery_only") is not True:
        raise ValueError("WRONG_31_DEC_AUDIT")
    return dict(day=REFERENCE,coverage=s["coverage"],opening_base=s.get("opening_base"),
        phases=s.get("phases"),wall_counts=dict(Counter(e["kind"] for e in s["wall_events"])),
        flow_sign=s.get("flow_sign"),mp001={k:brief(v) for k,v in s["mp001"].items()},
        mp002={k:brief(v) for k,v in s["mp002_exploratory_mirror"].items()})

def worker_brief(s):
    if "unavailable" in s:return s
    ledger=s.get("ledger",s)
    ds=s.get("decisions",ledger.get("decisions",{}))
    ds=ds.values() if isinstance(ds,dict) else ds
    return dict(status=s.get("status"),decision_counts=dict(Counter(str(d.get("status","UNSPECIFIED")) for d in ds)),
        trades=ledger.get("trades"),positions=ledger.get("positions"),
        be30=ledger.get("row_f_be30_shadow"),gaps=s.get("gaps"),shifts=s.get("shifts"))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path);p.add_argument("--report",type=Path)
    p.add_argument("--reference",type=Path);p.add_argument("--self-test",action="store_true")
    a=p.parse_args();pins();mp.self_test()
    # The extension leaves both original policy dictionaries untouched.
    assert set(POLICIES)-set(mp.POLICIES)=={"V2F_MAX4"} and POLICIES["V2F_MAX4"]==(4,810)
    assert set(core.POLICIES)=={"V2C","V2D"}
    if a.self_test:
        print("JAN01_RESEARCH_SELF_TEST_PASS");return
    if not a.repo or not a.report:p.error("--repo and --report required")
    repo=a.repo.resolve();out=a.report.resolve();audit.safe_out(repo,out)
    out.mkdir(parents=True,exist_ok=False)
    summary=dict(model=MODEL,day=DAY,discovery_only=True,observation_only=True,
        broker_execution_enabled=False,entry_rules_changed=False,qualified_rule_change=False)
    try:
        deps=audit.dependencies(repo)
        base,rows,candles,coverage=audit.paired_rows(repo,DAY,deps)
        if base is None or not rows or not candles:raise ValueError("MISSING_SESSION_EVIDENCE")
        tl,wall,flow=audit.timeline(rows,base,deps[1].cricket)
        mp1,mp2=runs(rows,base,deps[1].cricket)
        ws=audit.workers(repo,DAY)
        attribution(ws,candles,wall)
        ws["ADAPTIVE_D15"]=adaptive(DAY,Path.home()/".local/state/nifty-oi-d15-forward-v1")
        actual=mp.recorded_mrpe(DAY,mp1["V2D"])
        cec=mp.cec_diagnostics(repo,DAY,[r for r in mp2 if r["mode"]=="PURE_OI"])
        ps=audit.phases(candles)
        coverage_label="FULL_CANDLE_HIGH_PAIR_COVERAGE" if coverage["verified_candles"]==125 and coverage.get("verified",0)>=119 and coverage["observations"]>=1300 else "PARTIAL_DISCOVERY_EVIDENCE"
        ref=reference(a.reference)
        summary.update(status="DISCOVERY_AUDIT_COMPLETE",coverage_label=coverage_label,coverage=coverage,
            opening_base=base,phases=ps,wall_counts=dict(Counter(e["kind"] for e in wall)),
            flow_sign=flow,mp001={k:brief(v) for k,v in mp1.items()},
            mp002={r["policy"]+"|"+r["mode"]:brief(r) for r in mp2},mrpe_recorded=actual,
            cec_recorded=cec,reference_31=ref,workers={k:worker_brief(v) for k,v in ws.items() if k not in ("entry_attribution","HILEGA_E08")},
            entry_attribution=ws.get("entry_attribution"),e08=dict(unavailable=ws["HILEGA_E08"].get("unavailable"),
                status=ws["HILEGA_E08"].get("status"),table_counts={k:len(v) for k,v in ws["HILEGA_E08"].get("tables",{}).items()}),
            notes=["Same causal pairs, wall lifecycle, phase blocks, and flow calculations as 31 Dec.",
                   "MP002 and V2F max4 exploratory only. No PCR trade replay, no assisted trades.",
                   "MFE/MAE use later sampled spot for evaluation only; no fills or P&L inferred.",
                   "Wall establishment and role flips are structural evidence, not proof of a PAT-04 trade."])
        audit.write_atomic(out/f"{DAY}.json",dict(summary,candles=candles,timeline=tl,wall_events=wall,full_workers=ws))
        audit.write_atomic(out/"summary.json",summary)
        for k in ("coverage_label","coverage","phases","wall_counts","flow_sign","mp001","mp002","mrpe_recorded","cec_recorded","workers","entry_attribution","e08"):
            audit.emit(k.upper(),DAY,summary[k])
        for e in wall:
            if e["kind"]!="WALL_WEAKENING":audit.emit("WALL_EVENT",DAY,e)
        print("JAN01_READ_ONLY_DISCOVERY_COMPLETE",out,flush=True)
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as e:
        summary.update(status="SESSION_UNAVAILABLE",reason=type(e).__name__+":"+str(e))
        audit.write_atomic(out/"summary.json",summary)
        print("SESSION_UNAVAILABLE",summary["reason"],"REPORT",out,flush=True)
        raise SystemExit(2)

if __name__=="__main__":main()
