"""Reproduce pinned Row E and sequential Row F; optionally write separate artifact."""
import argparse, hashlib, json, os, sys
from pathlib import Path
from collections import Counter

E,F="finalized_row_e","row_f_oi_decreasing"
def qualify(root, package, corrected_eligibility=False):
    sys.path.insert(0,str(package/"backend"))
    from market_lab import nifty_oi_quadrant_v1 as q
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    assert Path(svc.__file__).resolve() == package/"backend/market_lab/nifty_three_strike_oi_service_v1.py", "WRONG_SERVICE_IMPORT"
    assert Path(q.__file__).resolve() == package/"backend/market_lab/nifty_oi_quadrant_v1.py", "WRONG_QUADRANT_IMPORT"
    path=root/"scripts/generate_nifty_three_strike_backtest_ledger_v2.py"
    raw=path.read_bytes()
    assert hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()=="8162ec8a8236cf8b8b59d82fb7801a5da54ce822", "ENGINE_PIN_MISMATCH"
    ledger=root/"data/live-observation/nifty-three-strike-oi/backtest_trade_ledger_v2.json"
    ledger_raw=ledger.read_bytes()
    old=json.loads(ledger_raw)
    checks=Counter()
    def gate(conn,best,row,ri,slot):
        rec=q.records(conn.execute,row,slot)
        value=q.evidence(rec,row,slot)
        checks[value["traded"]["quadrant"]]+=1
        row["row_f_quadrant"]=value
        return q.gate(value["traded"]["quadrant"])=="PASS"
    def attach(row,vid,data):
        if vid==F: data["quadrants"]=row.get("row_f_quadrant")
        return data
    s=raw.decode()
    def replace(a,b):
        nonlocal s
        assert s.count(a)==1,a
        s=s.replace(a,b,1)
    replace("    OUT_DIR.mkdir(parents=True, exist_ok=True)","")
    replace("    JSON_OUT.write_text(json.dumps(res, indent=2))","")
    replace("    cur = conn.cursor()","    conn.execute('PRAGMA query_only=ON')\n    cur = conn.cursor()")
    replace('if vid == "finalized_row_e":','if vid in ("finalized_row_e","row_f_oi_decreasing"):')
    replace('                        elif vid == "strict_body_close":',
        '                            if vid == "row_f_oi_decreasing" and ok:\n'
        '                                ok = quadrant_gate(conn,best,row,ri,slot)\n'
        '                        elif vid == "strict_body_close":')
    replace('"trigger_evidence": build_evidence(row)','"trigger_evidence": attach(row,vid,build_evidence(row))')
    if corrected_eligibility:
        # Only the isolated in-memory runner changes; the legacy replay engine
        # and historical ledger stay immutable. Retain its candle methodology.
        replace('d_ok = bool(w_ref and (w_ref.get("distance") or 999) <= 20.0)',
                'd_ok = bool(w_ref and svc.row_e_wall_distance(w_ref.get("distance")) <= svc.ROW_E_MAX_WALL_DISTANCE)')
        replace('p_ok = True if p_v is None else ((p_v >= 0.90) if s_dir == "BULLISH" else (p_v <= 1.15))',
                'p_ok = svc.row_e_pcr_reason(p_v, s_dir == "BULLISH") is None')
        replace('(n_ist <= time(14, 0)) and b_ok and d_ok and p_ok',
                'svc.row_e_entry_window(slot) and b_ok and d_ok and p_ok')
    ns={"__file__":str(path),"__name__":"row_f_qualification","quadrant_gate":gate,"attach":attach}
    # The pinned service import must come from the isolated candidate, not live source.
    exec(compile(s,str(path),"exec"),ns)
    ns["VARIANTS"]=[v for v in ns["VARIANTS"] if v[0] in ("baseline",E)]+[(F,"Row F — ITM OI decreasing","Sequential qualification; research only")]
    result=ns["run_backtest"]()
    assert result["sessions_count"]==old["sessions_count"]==64
    e=result["trades_by_variant"][E]
    f=result["trades_by_variant"][F]
    if corrected_eligibility:
        qualified=root/"data/live-observation/nifty-three-strike-oi/row_f_qualified_v1.json"
        qualified_raw=qualified.read_bytes()
        baseline_f=json.loads(qualified_raw)["trades_by_variant"][F]
        def stats(trades):
            pnl=[t["itm_pnl"] for t in trades]
            return dict(trades=len(trades),wins=sum(x>0 for x in pnl),net_itm_pnl=round(sum(pnl),2))
        summary=dict(row_e_exact=e==old["trades_by_variant"][E],row_f_exact=f==baseline_f,
                     row_e=stats(e),row_f=stats(f))
        assert ledger.read_bytes()==ledger_raw and qualified.read_bytes()==qualified_raw,"REFERENCE_CHANGED"
        print("CORRECTED_ELIGIBILITY_COMPARISON",json.dumps(summary),flush=True)
        assert summary["row_e_exact"] and summary["row_f_exact"],"CORRECTED_ELIGIBILITY_CHANGED_HISTORICAL_TRADES"
        print("CORRECTED_E80_F72_EXACT_PARITY_PASS",flush=True)
        return summary
    assert e==old["trades_by_variant"][E],"ROW_E_PARITY_FAILED"
    assert len(f)==72 and round(sum(t["itm_pnl"] for t in f),2)==31596.50,"ROW_F_PARITY_FAILED"
    assert sum(t["itm_pnl"]>0 for t in f)==45
    assert ledger.read_bytes()==ledger_raw,"REFERENCE_CHANGED"
    out=dict(model="NIFTY_ROW_F_QUALIFIED_V1",reference_sha256=hashlib.sha256(ledger_raw).hexdigest(),
        sessions_count=64,variant_summaries=[s for s in result["variant_summaries"] if s["id"]==F],
        trades_by_variant={F:f},quadrant_checks=dict(checks))
    out["variant_summaries"][0]["net_itm_pnl"]=round(sum(t["itm_pnl"] for t in f),2)
    print("ROW_E_EXACT_PARITY_PASS 80")
    print("ROW_F_SEQUENTIAL_PARITY_PASS",len(f),31596.50)
    return out
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--package",type=Path,required=True)
    p.add_argument("--output",type=Path)
    p.add_argument("--corrected-eligibility",action="store_true",help="Compare corrected replay against both immutable ledgers; fail on drift.")
    a=p.parse_args()
    data=qualify(a.repo.resolve(),a.package.resolve(),a.corrected_eligibility)
    if a.output:
        with a.output.open("x") as f:json.dump(data,f,allow_nan=False,separators=(",",":"))
if __name__=="__main__":main()
