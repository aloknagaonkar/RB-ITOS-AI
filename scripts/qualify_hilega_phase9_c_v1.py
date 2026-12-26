"""Private real-journal API projection qualification. Never deploy or start services."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import statistics
import subprocess as sp
import sys
import tempfile
import time
from datetime import datetime
from zoneinfo import ZoneInfo

FILES={
 "hilega_ui_journal_cache_v1.py":"5e78f41c2cf3e597b631e0071313c4bb50bec9da",
 "hilega_directional_candle_ui_v1.py":"4686e3c3ff33e0a759173c6110f0e5775016098d",
 "hilega_directional_live_shadow_ui_v1.py":"5283cebee51ffc158e0304de6394ee5c93540a45",
 "hilega_milega_live_shadow_ui_v1.py":"2ce8355249fe8810f16c90e6adfa02b0eb789417"}
IST=ZoneInfo("Asia/Kolkata")
DATA=Path("data/live-observation")
JOURNAL=DATA/"hilega-directional-v1/step-audit.jsonl"
MILEGA=DATA/"hilega-milega-v1/step-audit.jsonl"
EVIDENCE=DATA/"hilega-directional-market-evidence-v1"
PROTECTED=("hilega-api.service","hilega-e08-lifecycle-v1.service",
           "hilega-e08-validation-monitor.service","nifty-three-strike-oi-worker.service")

def need(ok,message):
    if not ok:raise RuntimeError(message)

def blob(path):
    raw=path.read_bytes()
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()

def services():
    return {u:sp.check_output(["systemctl","--user","show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID"],text=True) for u in PROTECTED}

def stat_key(p):
    s=p.stat();return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def stable_copy(source,dest,required=False):
    if not source.exists():
        need(not required,"REQUIRED_EVIDENCE_MISSING: "+str(source));return
    need(source.is_file() and not source.is_symlink(),"NOT_REGULAR_EVIDENCE: "+str(source))
    before=stat_key(source);dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(source,dest)
    need(stat_key(source)==before and dest.stat().st_size==before[2],"EVIDENCE_CHANGED_DURING_COPY: "+str(source))

def rss():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):return round(int(line.split()[1])/1024,2)
    raise RuntimeError("RSS_UNAVAILABLE")

def digest(value):
    from fastapi.encoders import jsonable_encoder
    return hashlib.sha256(json.dumps(jsonable_encoder(value),sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def child(root,days):
    # No network connections from disposable replay processes.
    import socket
    def denied(*args,**kwargs):raise RuntimeError("OFFLINE_QUALIFICATION_NETWORK_DISABLED")
    socket.socket.connect=denied;socket.socket.connect_ex=denied
    socket.create_connection=denied
    sys.path.insert(0,str(root/"backend"))
    from fastapi import HTTPException
    from market_lab import hilega_directional_live_shadow_ui_v1 as d
    from market_lab import hilega_directional_candle_ui_v1 as c
    from market_lab import hilega_milega_live_shadow_ui_v1 as m
    from market_lab import hilega_ui_journal_cache_v1 as cache
    # Import full API module, but never start lifespan or background broker/controller code.
    from market_lab import api
    need(api.app is not None,"ISOLATED_API_IMPORT_FAILED")
    started=time.monotonic()
    def ready(path):
        e=cache.entry(path)
        until=time.monotonic()+180
        while time.monotonic()<until:
            with e.lock:
                if e.ready and not e.error:return e
            time.sleep(.1)
        raise RuntimeError("CACHE_WARM_TIMEOUT")
    e=ready(d.STEP_AUDIT_PATH);ready(m.STEP_AUDIT_PATH)
    e.want_dashboard=True
    until=time.monotonic()+180
    while time.monotonic()<until:
        try:cache.read_dashboard(d.STEP_AUDIT_PATH);break
        except HTTPException as exc:
            if exc.status_code!=503:raise
            time.sleep(.1)
    else:raise RuntimeError("DASHBOARD_WARM_TIMEOUT")
    initial=time.monotonic()-started
    result={};times={}
    def measure(name,fn,repeats=3):
        values=[];hashes=[]
        for _ in range(repeats):
            start=time.perf_counter()
            try:value={"ok":fn()}
            except HTTPException as exc:value={"error":exc.status_code,"detail":exc.detail}
            values.append(time.perf_counter()-start);hashes.append(digest(value))
            del value
        need(len(set(hashes))==1,"UNSTABLE_RESPONSE: "+name)
        result[name]=hashes[0];times[name]=round(statistics.median(values),6)
    original_dt=d.datetime
    class SessionClock(datetime):
        selected=None
        @classmethod
        def now(cls,tz=None):
            if cls.selected:return datetime.fromisoformat(cls.selected+"T12:00:00+05:30").astimezone(tz or IST)
            return original_dt.now(tz)
    # Frozen session clocks compare both latest real trading day and closed-day status.
    d.datetime=SessionClock
    for day in days:
        SessionClock.selected=day
        measure("status_fast:"+day,lambda:d.status(fast=True))
        measure("gap:"+day,lambda:d.wma_gap_evaluations(limit=100))
        measure("candle:"+day,lambda:c.build_live_directional_candles(day,audit_only=True))
    SessionClock.selected=None
    measure("events",lambda:d.events(limit=200))
    measure("dashboard",d.trade_dashboard)
    # Raw dashboard preserves all historical trades, not current-session only.
    measure("raw_full_dashboard",e.read_dashboard)
    measure("latest_session",c._latest_live_session)
    measure("milega_transitions",lambda:m.transitions(limit=100))
    measure("milega_dashboard",m.trade_dashboard)
    measure("milega_audit_detail_missing",lambda:m.audit_detail("1900-01-01T00:00:00+05:30"))
    for day in days:
        path=c.HIST_ROOT/day/"directional-candle-by-candle.json"
        if path.is_file():measure("historical:"+day,lambda day=day:c.build_historical_directional_candles(day))
    warm_rss=rss()
    # Existing full-chain verification stays intact; separately measure its
    # expensive transient peak rather than pretending it has been optimized.
    measure("status_full_verified",lambda:d.status(fast=False),1)
    measure("milega_decision_audit",lambda:m.decision_audit(limit=200),1)
    measure("milega_status",m.status,1)
    measure("milega_option_shadow",lambda:m.option_shadow(limit=200),1)
    measure("milega_audit_index",lambda:m.audit_index(limit=200),1)
    checkpoint=next((r.get("checkpoint") for r in reversed(m._rows()) if r.get("checkpoint")),None)
    if checkpoint:measure("milega_audit_detail_real",lambda:m.audit_detail(checkpoint),1)
    report={"response_sha256":result,"latency_seconds":times,"initial_seconds":round(initial,3),
            "warm_rss_mib":warm_rss,"after_full_verify_rss_mib":rss(),
            "peak_rss_mib":round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,2)}
    print("PHASE9C_RESULT "+json.dumps(report),flush=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path);p.add_argument("--package",type=Path)
    p.add_argument("--child",type=Path);p.add_argument("--days",nargs="*")
    a=p.parse_args()
    if a.child:child(a.child,a.days);return
    os.umask(0o077)
    repo=a.repo.resolve();package=a.package.resolve()
    before=services()
    for name,sha in FILES.items():
        path=repo/"backend/market_lab"/name
        need(not path.is_symlink() and blob(path)==sha,"LIVE_BASELINE_HASH_MISMATCH: "+name)
    print("LIVE_SOURCE_INTEGRITY_PASS",flush=True)
    with tempfile.TemporaryDirectory(prefix="hilega-phase9c-",dir="/tmp") as tmp:
        root=Path(tmp);shared=root/"evidence";shared.mkdir()
        for rel in (JOURNAL,MILEGA,DATA/"shadow-worker-health.json",
                    DATA/"hilega-upstox-sandbox-v2/manual-exit.json",
                    DATA/"hilega-upstox-sandbox-v2/manual-reset-acks.json"):
            stable_copy(repo/rel,shared/rel,required=rel==JOURNAL)
        evidence=repo/EVIDENCE
        if evidence.is_dir():
            (shared/EVIDENCE).mkdir(parents=True,exist_ok=True)
            # Most recent recorded process-start evidence; older files remain
            # untouched. Verify the selected real file in both isolated variants.
            for src in sorted(evidence.glob("*.jsonl"),reverse=True)[:2]:
                stable_copy(src,shared/EVIDENCE/src.name)
        days={datetime.now(IST).date().isoformat()}
        decision_dates=set()
        with (shared/JOURNAL).open("rb") as f:
            for raw in f:
                if not raw.strip():continue
                r=json.loads(raw)
                if r.get("stage")=="DIRECTIONAL_DECISION":
                    payload=r.get("payload") or {}
                    v=payload.get("decision_timestamp") or payload.get("bar_timestamp")
                    if isinstance(v,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",v[:10]):decision_dates.add(v[:10])
        days=sorted(days|set(sorted(decision_dates)[-3:]))
        need(bool(decision_dates),"NO_REAL_DIRECTIONAL_DECISIONS")
        for day in days:
            rel=Path("data/historical-evidence/hilega-directional-replay-v1")/day/"directional-candle-by-candle.json"
            stable_copy(repo/rel,shared/rel)
        env={"PATH":os.environ.get("PATH","/usr/bin:/bin"),"LANG":"C.UTF-8","HOME":str(root/"home"),"TMPDIR":str(root/"tmp"),
             "LIVE_SHADOW_STRATEGY":"HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT","PYTHONDONTWRITEBYTECODE":"1"}
        (root/"home").mkdir();(root/"tmp").mkdir()
        reports={}
        for mode in ("baseline","candidate"):
            work=root/mode
            shutil.copytree(repo/"backend",work/"backend",
                            ignore=shutil.ignore_patterns("__pycache__","*.db","*.db-*","*.sqlite*","*.jsonl"))
            if mode=="candidate":
                for name in FILES:shutil.copy2(package/"backend/market_lab"/name,work/"backend/market_lab"/name)
                test=work/"tests/test_hilega_phase9_c_v1.py";test.parent.mkdir()
                shutil.copy2(package/"tests/test_hilega_phase9_c_v1.py",test)
                sp.run([sys.executable,"-I","-B",str(test)],env=env,cwd=shared,check=True)
            output=sp.check_output([sys.executable,"-I","-B",str(Path(__file__).resolve()),"--child",str(work),"--days",*days],
                                   cwd=shared,env=env,text=True,timeout=600)
            report=json.loads(next(line.removeprefix("PHASE9C_RESULT ") for line in output.splitlines() if line.startswith("PHASE9C_RESULT ")))
            reports[mode]=report
        b,n=reports["baseline"],reports["candidate"]
        mismatches=[key for key,value in b["response_sha256"].items() if n["response_sha256"].get(key)!=value]
        need(not mismatches and b["response_sha256"].keys()==n["response_sha256"].keys(),"RESPONSE_PARITY_MISMATCH: "+str(mismatches))
        print("REAL_API_RESPONSE_PARITY_PASS",len(b["response_sha256"]),"responses",flush=True)
        print("MEMORY_AND_LATENCY",json.dumps({mode:{k:v for k,v in report.items() if k!="response_sha256"} for mode,report in reports.items()},indent=2),flush=True)
        # Allow sub-250ms absolute overhead for tiny operations, otherwise at
        # most twice the median. No trading decisions are on these UI routes.
        regressions=[k for k,t in n["latency_seconds"].items() if t>max(b["latency_seconds"][k]*2,b["latency_seconds"][k]+.25)]
        need(not regressions,"MATERIAL_LATENCY_REGRESSION: "+str(regressions))
        need(n["warm_rss_mib"]<400 and n["after_full_verify_rss_mib"]<400,"API_400_MIB_RESIDENT_TARGET_NOT_MET")
        need(services()==before,"PROTECTED_SERVICES_CHANGED")
        for name,sha in FILES.items():need(blob(repo/"backend/market_lab"/name)==sha,"LIVE_SOURCE_CHANGED")
        print("PHASE9C_QUALIFICATION_PASS — NO_LIVE_DEPLOYMENT",flush=True)

if __name__=="__main__":main()
