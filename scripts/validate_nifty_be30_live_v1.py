"""Read-only next-session monitor check; no market simulation or service controls."""
import argparse
import json
from datetime import datetime
from pathlib import Path
import subprocess
from urllib.request import build_opener, ProxyHandler
from zoneinfo import ZoneInfo

IST=ZoneInfo("Asia/Kolkata")
UNITS=("hilega-api.service","nifty-three-strike-oi-worker.service","hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service")
def get(path):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+path,timeout=15) as r:
        return json.load(r)
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,default=Path.cwd())
    args=p.parse_args()
    now=datetime.now(IST);day=now.date().isoformat()
    health=get("/api/health")
    if health!={"status":"ok","execution":"not_enabled"}:
        raise RuntimeError("EXECUTION_NOT_CONFIRMED_DISABLED")
    result={}
    for u in UNITS:
        info=dict(l.split("=",1) for l in subprocess.check_output(["systemctl","--user","show",u,"-p","MainPID,ActiveState,NRestarts"],text=True).splitlines())
        if info.get("ActiveState")!="active" or int(info.get("MainPID",0))<=0:
            raise RuntimeError("SERVICE_NOT_ACTIVE:"+u)
        pid=int(info["MainPID"])
        status=Path(f"/proc/{pid}/status").read_text().splitlines()
        rss=next(int(l.split()[1])/1024 for l in status if l.startswith("VmRSS:"))
        result[u]=dict(pid=pid,restarts=int(info["NRestarts"]),rss_mib=round(rss,1))
    d=get("/api/nifty-three-strike-oi/trades?session_date="+day)
    if d.get("session_date")!=day or d.get("execution_enabled") is not False or d.get("observation_only") is not True:
        raise RuntimeError("TRADE_MONITOR_SAFETY")
    rows=d["daily_summary"]["by_strategy"]
    route_names=("Row E","Row F","Row F BE30","HILEGA Normal","HILEGA Old In-Zone")
    summary={r:rows[r] for r in route_names}
    sources=d["sources"]
    if sources.get("row_f_be30")=="SOURCE_UNAVAILABLE":
        raise RuntimeError("BE30_SOURCE_INVALID")
    a=[t for t in d["active_trades"] if t["strategy_route"]=="Row F BE30"]
    c=[t for t in d["completed_trades"] if t["strategy_route"]=="Row F BE30"]
    for t in a:
        if t["be_armed"] and t["sl_or_trail_level"]!=t["entry_spot"]:
            raise RuntimeError("ARMED_STOP_MISMATCH")
    for t in c:
        if t["exit_reason"]=="BREAKEVEN_30PT" and not t["be_armed"]:
            raise RuntimeError("UNARMED_BREAKEVEN_EXIT")
        if t["exit_price"] is None and t["realized_pnl_inr"] is not None:
            raise RuntimeError("INVENTED_EXIT_PNL")
    e08=get("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status")
    path=args.repo/"data/runtime/hilega-e08-lifecycle-v1/STATUS.json"
    lifecycle=json.loads(path.read_text()) if path.is_file() else {}
    print("SERVICE_RESOURCES",json.dumps(result))
    print("E08_ROLLOVER",json.dumps({k:lifecycle.get(k) for k in ("session","status","checked_at","observation_only","broker_execution_enabled")}))
    print("E08_VIEW",json.dumps({k:e08.get(k) for k in ("session","session_date","status","strategy_version","primary_profile","spot_ready")}))
    print("MONITOR_SOURCES",json.dumps(sources))
    print("DAILY_STRATEGY_SUMMARY",json.dumps(summary))
    print("BE30_ACTIVE",json.dumps([{k:t.get(k) for k in ("trade_id","entry_spot","be_armed","be_armed_at","sl_or_trail_level","feed_status","feed_age_seconds")} for t in a]))
    print("BE30_EXIT",json.dumps([{k:t.get(k) for k in ("trade_id","exit_reason","exit_price","realized_pnl_inr")} for t in c]))
    print("BE30_DECISION",json.dumps(d.get("be30_status",{})))
    print("READ_ONLY_MONITOR_CHECK_PASS")
    print("FORWARD_BE30_PROOF:", "BREAKEVEN_EXIT_RECORDED" if any(t["exit_reason"]=="BREAKEVEN_30PT" for t in c)
          else "ARMED_OBSERVED" if any(t["be_armed"] for t in a+c) else "ENTRY_OBSERVED" if a or c
          else "PENDING_QUALIFIED_SIGNAL")
    print("E08_FULL_SESSION_CONTINUITY_CERTIFIED: false")
if __name__=="__main__":main()
