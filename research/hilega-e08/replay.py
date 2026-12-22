"""Offline matched-entry / frozen-candidate replay only. No broker or production imports.
Input contract documented in README. No inferred tick order or option fills.
"""
import argparse,csv,json,sys,tempfile
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from decimal import Decimal
root=Path(__file__).resolve().parent
backend=root/"backend" if (root/"backend").is_dir() else root.parents[1]/"backend"
sys.path.insert(0,str(backend))
from market_lab.hilega_e08_spot_trailing_v1 import Store,Config,stamp,number,positive,profile_config,profile_details,BASELINE_PROFILE
def trade(candidate,mode,db,max_age,profile=BASELINE_PROFILE):
    c=candidate; pid=c["id"]; base=profile_config(profile,enabled=mode!="A",mode=mode); cfg=Config(base.enabled,base.mode,activation=base.activation,distance=base.distance,max_age_seconds=str(max_age))
    e=stamp(c["entry_at"]); q=c["quantity"]
    if type(q) is not int or q<=0:raise ValueError("INVALID_QUANTITY")
    buy=positive(c["option_entry_fill"]); cost=number(c["roundtrip_cost_rupees"])
    if cost<0:raise ValueError("INVALID_COST")
    db.open(pid,c["side"],c["entry_spot"],e,c["entry_spot_at"],e,cfg)
    previous=e; peak=Decimal(0); trigger=None; exit_row=None
    for row in c["observations"]:
        t=stamp(row["at"])
        if t<=previous:raise ValueError("NONCHRONOLOGICAL_INPUT:"+pid)
        previous=t
        if trigger:
            # Execution is strictly subsequent; no fictitious fill at trail level.
            if row.get("option_exit_fill") is not None and row.get("spot") is not None:
                db.confirm_closed(pid,t,remaining_quantity=0,confirmation_id="REPLAY:"+pid)
                exit_row=row;break
            continue
        if row.get("option_bid") is not None:
            bid=positive(row["option_bid"]); pnl=(bid-buy)*q-cost
            peak=max(peak,pnl)
            db.mark_option_pnl(pid,pnl,row["option_quote_at"],t)
        res=db.evaluate(pid,now=t,spot=row.get("spot"),spot_at=row.get("spot_at"),safety=row.get("safety",[]),existing=row.get("existing",[]))
        if res["status"] not in ("FRESH","NO_SPOT"):
            raise ValueError("INVALID_REPLAY_OBSERVATION:"+pid+":"+res["status"])
        if res["intent"]:trigger=res["intent"]
    if not exit_row:raise ValueError("UNRESOLVED_EXIT:"+pid+":"+mode)
    sale=positive(exit_row["option_exit_fill"]); pnl=(sale-buy)*q-cost
    peak=max(peak,pnl); d=db.dashboard(pid)
    return dict(id=pid,side=c["side"],contract=c["contract"],entry_at=e.isoformat(),exit_at=stamp(exit_row["at"]).isoformat(),trigger_at=trigger["trigger_at"],reason=trigger["reason"],quantity=q,entry_spot=float(number(c["entry_spot"])),exit_spot=float(positive(exit_row["spot"])),nifty_points=float((positive(exit_row["spot"])-number(c["entry_spot"]))*(1 if c["side"]=="CE" else -1)),option_entry=float(buy),option_exit=float(sale),net_pnl=float(pnl),peak_pnl=float(peak),giveback=float(peak-pnl),mfe=float(number(d["mfe"])),mae=float(number(d["mae"])))
def metrics(rows):
    rows=sorted(rows,key=lambda r:stamp(r["exit_at"]))
    vals=[number(r["net_pnl"]) for r in rows]; equity=peak=dd=Decimal(0)
    for p in vals:equity+=p;peak=max(peak,equity);dd=max(dd,peak-equity)
    win=sum(p>0 for p in vals); gross=sum(p for p in vals if p>0); loss=-sum(p for p in vals if p<0)
    return dict(trades=len(vals),wins=win,losses=sum(p<0 for p in vals),win_rate=100*win/len(vals) if vals else None,net_pnl=float(sum(vals)),profit_factor=float(gross/loss) if loss else None,closed_trade_max_drawdown=float(dd),nifty_points=sum(r["nifty_points"] for r in rows),peak_profit_sum=sum(r["peak_pnl"] for r in rows),giveback_sum=sum(r["giveback"] for r in rows))
def run(data,out,profile=BASELINE_PROFILE):
    profile_config(profile)
    out.mkdir(parents=True,exist_ok=False)
    candidates=sorted(data["candidates"],key=lambda c:stamp(c["entry_at"]))
    if not candidates or len({c["id"] for c in candidates})!=len(candidates):raise ValueError("EMPTY_OR_DUPLICATE_CANDIDATES")
    if not data.get("baseline_reference"):raise ValueError("BASELINE_REFERENCE_REQUIRED")
    selected=set(data["baseline_reference"])
    if not selected<=set(c["id"] for c in candidates):raise ValueError("MISSING_BASELINE_CANDIDATE")
    results={}
    for kind in ("matched","frozen_candidate_chronological"):
        for mode in "ABC":
            rows=[]; last=None
            with tempfile.TemporaryDirectory() as td:
                db=Store(Path(td)/"replay.db")
                try:
                    for c in candidates:
                        if kind=="matched" and c["id"] not in selected:continue
                        if kind!="matched" and last is not None and stamp(c["entry_at"])<last:continue
                        r=trade(c,mode,db,data.get("max_age_seconds",5),profile);rows.append(r);last=stamp(r["exit_at"])
                finally:db.close()
            if mode=="A":
                reference=data["baseline_reference"]
                if set(r["id"] for r in rows)!=selected:raise ValueError("BASELINE_ENTRY_PARITY_FAIL:"+kind)
                for r in rows:
                    x=reference[r["id"]]
                    if stamp(r["exit_at"])!=stamp(x["exit_at"]) or r["reason"]!=x["reason"] or abs(number(r["net_pnl"])-number(x["net_pnl"]))>Decimal("0.01"):raise ValueError("BASELINE_EXIT_PARITY_FAIL:"+r["id"])
            name=kind+"_"+mode
            with (out/(name+"_trades.csv")).open("w") as f:
                w=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else ["id"]);w.writeheader();w.writerows(rows)
            days=defaultdict(list)
            from zoneinfo import ZoneInfo
            for r in rows:days[str(stamp(r["entry_at"]).astimezone(ZoneInfo("Asia/Kolkata")).date())].append(r)
            daily=[dict(day=k,**metrics(v)) for k,v in sorted(days.items())]
            with (out/(name+"_daily.csv")).open("w") as f:
                w=csv.DictWriter(f,fieldnames=list(daily[0]) if daily else ["day"]);w.writeheader();w.writerows(daily)
            results[name]=metrics(rows)
    (out/"summary.json").write_text(json.dumps(dict(status="FROZEN_CANDIDATE_REPLAY_ONLY",e08_configuration=profile_details(profile),results=results),indent=2))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--input",type=Path,required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--profile",choices=("40/20","20/20"),default=BASELINE_PROFILE);a=p.parse_args();run(json.loads(a.input.read_text()),a.output,a.profile)
