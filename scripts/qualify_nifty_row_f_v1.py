"""Reproduce pinned Row E and sequential Row F; optionally write separate artifact."""
import argparse, hashlib, json, os, sys
from pathlib import Path
from collections import Counter

E,F="finalized_row_e","row_f_oi_decreasing"
def qualify(root, package):
    sys.path.insert(0,str(package/"backend"))
    from market_lab import nifty_oi_quadrant_v1 as q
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
    ns={"__file__":str(path),"__name__":"row_f_qualification","quadrant_gate":gate,"attach":attach}
    # The pinned service import must come from the isolated candidate, not live source.
    exec(compile(s,str(path),"exec"),ns)
    ns["VARIANTS"]=[v for v in ns["VARIANTS"] if v[0] in ("baseline",E)]+[(F,"Row F — ITM OI decreasing","Sequential qualification; research only")]
    result=ns["run_backtest"]()
    assert result["sessions_count"]==old["sessions_count"]==64
    assert result["trades_by_variant"][E]==old["trades_by_variant"][E],"ROW_E_PARITY_FAILED"
    f=result["trades_by_variant"][F]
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
    a=p.parse_args()
    data=qualify(a.repo.resolve(),a.package.resolve())
    if a.output:
        with a.output.open("x") as f:json.dump(data,f,allow_nan=False,separators=(",",":"))
if __name__=="__main__":main()
