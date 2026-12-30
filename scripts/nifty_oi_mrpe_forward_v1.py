"""Isolated MRPE + assisted FEC shadow service. Read-only source, no broker actions."""
import argparse
from contextlib import closing
from datetime import datetime, time, timedelta
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time as walltime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import nifty_oi_mp001_ack_qualified_core_v1 as detector
from nifty_oi_mp001_ack_quality_core_v1 import assess
from nifty_oi_mp001_fec_overlap_core_v1 import context
from nifty_oi_mp001_fec_early_core_v1 import early_gate, quadrant_ok, outcome

MODEL = "NIFTY_MRPE_FORWARD_V1"
BASE = "FEC-BASE-COMPARATOR"
UNION = "V2D-A-OR-BASE"
MODELS = (BASE, UNION)
IST = ZoneInfo("Asia/Kolkata")
STEP = timedelta(minutes=3)
FRESH = 25
WINDOW = 60
REGISTRY = {"MP-001": {"name": "Bull Trap → Farsh Erosion Cascade", "direction": "BEARISH",
    "policy": "V2D / PURE_OI", "steps": ["Established resistance crossed", "Bull trap suspected",
    "Matched-strike OI erosion", "Second established Farsh broken", "Failed retest below broken wall"]}}
INVALID = {"INVALIDATED_REARM", "INVALIDATED_HALT", "WALL_EVIDENCE_LOST", "EVIDENCE_GAP"}

def stamp(s):
    t = datetime.fromisoformat(s)
    if t.utcoffset() is None: raise ValueError("NAIVE_TIMESTAMP")
    return t

def now_ist(): return datetime.now(IST)

def state_new(day, identity, now):
    return dict(model=MODEL, session=day, identity=identity, observation_only=True,
        broker_execution_enabled=False, full_session_verified=False, started_at=now.isoformat(),
        updated_at=now.isoformat(), status="STARTING", base=None, rows=[], decisions={}, events=[],
        attempts=0, positions={k:None for k in MODELS}, trades={k:[] for k in MODELS},
        last_quote_received_at=None, last_quote_expiry=None, last_observation_id=None, gaps=[], restarts=0)

def restore(path, day, identity, now):
    if not path.exists(): return state_new(day, identity, now)
    if path.is_symlink(): raise ValueError("STATE_SYMLINK")
    s=json.loads(path.read_text())
    if (s.get("model"),s.get("session"),s.get("identity"),s.get("observation_only"),s.get("broker_execution_enabled")) != (MODEL,day,identity,True,False):
        raise ValueError("STATE_IDENTITY_MISMATCH")
    if set(s["positions"])!=set(MODELS) or set(s["trades"])!=set(MODELS): raise ValueError("STATE_VARIANTS")
    s["restarts"]+=1
    s["gaps"].append(dict(at=now.isoformat(), reason="PROCESS_RESTART"))
    for pos in s["positions"].values():
        if pos: pos["sample_gap"]=True
    return s

def atomic(path, s):
    temp=path.with_suffix(".tmp")
    with temp.open("w") as f:
        json.dump(s,f,allow_nan=False,separators=(",",":"));f.flush();os.fsync(f.fileno())
    os.replace(temp,path)

def legs(snapshot, strikes):
    ids={}
    for c in snapshot["catalog"]:
        k=c.get("strike"); side=c.get("side"); key=c.get("key")
        if not detector.num(k) or side not in ("CE","PE") or not isinstance(key,str) or not key:continue
        idx=(float(k),side)
        if idx in ids and ids[idx]!=key:raise ValueError("AMBIGUOUS_CONTRACT_ID")
        ids[idx]=key
    return {k:dict(v,keys=[ids.get((k,"CE")),ids.get((k,"PE"))]) for k,v in strikes.items()}

def decode_rows(rows):
    return [dict(r,legs={float(k):v for k,v in r["legs"].items()}) for r in rows]

def projection(run, fresh):
    ev=run["events"]
    attempts=[]
    for n in range(1,run["attempts"]+1):
        es=[e for e in ev if e["attempt"]==n]
        invalid=next((e for e in reversed(es) if e["event"]!="ACK"),None)
        status="INVALIDATED" if invalid else "ACTIVE" if fresh else "EVIDENCE_UNAVAILABLE"
        attempts.append(dict(attempt=n,status=status,invalidation=invalid,
            steps=[dict(stage=i,label=REGISTRY["MP-001"]["steps"][i-1],
                evidence=next((e for e in es if e["event"]=="ACK" and e["stage"]==i),None)) for i in range(1,6)]))
    active=bool(fresh and ev and ev[-1]["event"]=="ACK")
    return dict(**REGISTRY["MP-001"], id="MP-001", attempts=attempts,
        stage=ev[-1]["stage"] if active else 0, active=active,
        state="ACTIVE" if active else "WAITING" if fresh else "EVIDENCE_UNAVAILABLE",
        max_stage=run["max_stage"], max_attempts=2,new_attempt_cutoff="13:30 IST")

def view(s,now):
    if not s: return dict(model=MODEL,status="STARTING",session=now.date().isoformat(),observation_only=True,broker_execution_enabled=False,patterns=[],regime="UNAVAILABLE")
    age=(now-stamp(s["updated_at"])).total_seconds()
    qa=(now-stamp(s["last_quote_received_at"])).total_seconds() if s["last_quote_received_at"] else None
    last=s["rows"][-1] if s["rows"] else None
    # At the next boundary's deadline the previous pattern is no longer actionable.
    fresh=(s["session"]==now.date().isoformat() and 0<=age<=15 and qa is not None and 0<=qa<=FRESH
        and s["status"]=="OBSERVING" and last is not None and s.get("last_quote_expiry")==last["expiry"]
        and not any(g["reason"]=="PROCESS_RESTART" and stamp(g["at"])>stamp(last["available_at"]) for g in s["gaps"])
        and now<stamp(last["time"])+STEP+timedelta(seconds=WINDOW))
    run=dict(events=s["events"],attempts=s["attempts"],max_stage=max((e["stage"] for e in s["events"] if e["event"]=="ACK"),default=0))
    p=projection(run,fresh)
    # Regime is pattern context, not a general market-trend prediction.
    regime="BEARISH_PATTERN_ACTIVE" if p["active"] and p["stage"]>=2 else "UNDETERMINED" if fresh else "UNAVAILABLE"
    return {**{k:s[k] for k in ("model","session","updated_at","status","observation_only","broker_execution_enabled","full_session_verified","base","events","decisions","positions","trades","gaps","restarts","last_quote_received_at")},
            "patterns":[p],"regime":regime,"worker_age_seconds":round(age,2),"quote_age_seconds":qa,
            "fresh":fresh,"verified_boundaries":len(s["rows"]),"summaries":{k:outcome(s["trades"][k],int(s["positions"][k] is not None)) for k in MODELS}}

def choose(base, assisted):
    return None if base is None and assisted is None else dict(base or assisted,model=UNION,entry_route="BASE" if base else "ASSISTED")

def admit(s, candidates, cut, now, process_started, pair):
    if not process_started<=cut<=now<cut+timedelta(seconds=WINDOW):return {}
    if not 0<=(now-pair["received"]).total_seconds()<=FRESH:return {}
    result={}
    for k,p in candidates.items():
        if p is None:continue
        if s["positions"][k] is not None:result[k]="ACTIVE_POSITION";continue
        s["positions"][k]=dict(p,entry_time=now.isoformat(),entry_sample_recorded_at=pair["recorded"].isoformat(),
            modeled=True,last_sample_spot=p["entry_spot"],last_sample_ltp=p["entry_ltp"])
        result[k]="ENTRY_MODELED"
    return result

def consume(s,pair,now,svc,sh,g):
    ident=pair["id"]; snap=pair["snapshot"]
    if not 0<=(now-pair["received"]).total_seconds()<=FRESH:return
    if s["last_observation_id"] is not None and ident<=s["last_observation_id"]:return
    previous=s["last_quote_received_at"]
    if previous and pair["received"]<=stamp(previous):raise ValueError("QUOTE_TIME_REGRESSION")
    spot,_=svc.unpack(snap)
    if not detector.num(spot):raise ValueError("SPOT_INVALID")
    if previous and (pair["received"]-stamp(previous)).total_seconds()>FRESH:
        s["gaps"].append(dict(at=now.isoformat(),reason="QUOTE_GAP"))
        for p in s["positions"].values():
            if p:p["sample_gap"]=True
    for k,p in s["positions"].items():
        if not p or ident<=p["observation_id"]:continue
        if snap["expiry"]!=p["expiry"]:
            p["sample_gap"]=True;continue
        if pair["received"]<=stamp(p["last_spot_at"]):continue
        price=sh.be30_exit_price(snap,p)
        p.update(last_spot_at=pair["received"].isoformat(),last_sample_spot=spot,last_sample_ltp=price,last_sample_at=pair["received"].isoformat())
        closed=g.exit_update(p,spot,price,pair["recorded"].astimezone(IST),"TRAIL40_20")
        if closed:
            s["trades"][k].append(dict(closed,exit_time=now.isoformat(),exit_observation_id=ident,
                exit_quote_received_at=pair["received"].isoformat()));s["positions"][k]=None
    s["last_observation_id"]=ident;s["last_quote_received_at"]=pair["received"].isoformat();s["last_quote_expiry"]=snap["expiry"]

def evaluate(s,db,repo,day,cut,pair,e,svc,q,common,g,meta):
    """Same frozen gates; actual observed latest quote, not retrospective earliest fill."""
    if e.failed or not getattr(e,"caught_up",False):return None,"WAIT_AUTHENTICATED_JOURNAL"
    if not cut<=pair["received"]<=pair["recorded"]<=cut+timedelta(seconds=WINDOW):return None,"WAIT_SLOT_QUOTE"
    opening=cut.replace(hour=9,minute=15,second=0,microsecond=0)
    source=[o for o in common.source_rows(meta,day,svc) if opening<=o["received"]<=o["recorded"]<=pair["recorded"]]
    by=common.anchors(source,opening,svc)
    if opening not in by:return None,"OPENING_ANCHOR_MISSING"
    if cut not in by or cut-STEP not in by or by[cut]["expiry"]!=by[cut-STEP]["expiry"]:return None,"WAIT_ANCHORS"
    if not source or source[-1]["id"]!=pair["id"]:return None,"SOURCE_CURSOR_MISMATCH"
    def snapshot(i):
        r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
        if not r:raise ValueError("SNAPSHOT_MISSING")
        return json.loads(r[0])
    op,opstrikes=svc.unpack(snapshot(by[opening]["id"]))
    base=math.floor(op/100)*100
    if not all(k in opstrikes for k in (base,base+50,base+100)):return None,"OPENING_BASKET_MISSING"
    if s["base"] is not None and s["base"]!=base:raise ValueError("OPENING_BASKET_CHANGED")
    body=g.verified_ohlc(cut,pair["received"],e,list(e.recent),svc,q)
    if not body:return None,"WAIT_VERIFIED_OHLC"
    previous=g.verified_ohlc(cut-STEP,pair["received"],e,list(e.recent),svc,q)
    spot,strikes=svc.unpack(pair["snapshot"])
    if not detector.num(spot):raise ValueError("SPOT_INVALID")
    mr=dict(time=cut.isoformat(),available_at=pair["recorded"].astimezone(IST).isoformat(),
        quote_received_at=pair["received"].isoformat(),observation_id=pair["id"],expiry=pair["snapshot"]["expiry"],
        quote_spot=spot,body={k:body[k] for k in ("open","high","low","close")},legs=legs(pair["snapshot"],strikes))
    rows=decode_rows(s["rows"])+[mr]
    run=detector.run(rows,base,svc.cricket,"V2D","PURE_OI")
    ctx=context(rows,run,assess(rows,base,svc.cricket,run),pair["recorded"].isoformat(),mr["expiry"])
    audit=dict(time=cut.isoformat(),observation_id=pair["id"],quote_recorded_at=pair["recorded"].isoformat(),body=body,
        spot=spot,expiry=mr["expiry"],mp_context=ctx,base_reason="OUTSIDE_ENTRY_WINDOW",assisted_reason="OUTSIDE_ENTRY_WINDOW")
    candidates={}
    if svc.row_e_entry_window(cut) and previous:
        earlier=[]
        # Reconstruct the same fixed opening-basket anchor history, not the UI's manually locked basket.
        for t,o in sorted(by.items()):
            if t>=cut:break
            if t<cut-4*STEP:continue
            earlier.append(svc.make_row(snapshot(o["id"]),o["id"],t,base,earlier))
        row=svc.make_row(pair["snapshot"],pair["id"],cut,base,earlier)
        if not earlier or earlier[-1]["expiry"]!=row["expiry"]:return None,"WAIT_ANCHORS"
        recs=q.records(db.execute,row,pair["recorded"].astimezone(IST));cache={}
        def quadrant_of(k,side):
            if k is None:return {"quadrant":"UNAVAILABLE"}
            if (k,side) not in cache:cache[k,side]=q.compare(recs,row,k,side,pair["recorded"])
            return cache[k,side]
        sig,net,flow=g.same_basket_signal(earlier[-3:]+[row],base,svc,locked=True,include_changes=True)
        candidate,why=g.entry_common(row,earlier[-1],body,previous,sig,net,svc,quadrant_of)
        wall=svc.wall_at(earlier[-1],"support");level=wall["strike"] if wall else None
        cross=g.break_setup(row,earlier[-1],False,svc)
        basepos=None;assisted=None
        if candidate and candidate["side"]=="PE" and all(detector.num(candidate.get(x)) for x in ("ltp","stop","target")) and candidate["ltp"]>0:
            wctx=dict(previous_wall_strike=level,wall_crossed=cross,previous_wall=quadrant_of(level,"PE"),opposing_at_wall=quadrant_of(level,"CE"))
            fp=common.pattern(candidate,wctx,net,flow)
            if common.allowed("OIP-001_FEC",candidate,wctx,fp):
                ri=dict(candidate,flow_changes=flow,wall_evidence=wctx["previous_wall"],opposing_evidence=wctx["opposing_at_wall"],
                        context_wall_strike=level,context_wall_distance=abs(spot-level) if level is not None else None)
                basepos=g.new_position(ri,row,body,pair,BASE,pair["snapshot"],svc,q)
                why="eligible" if basepos else "CONTRACT_IDENTITY"
                if basepos:basepos.update(pattern=fp,entry_route="BASE",mp_context=ctx)
            else:why="FEC_FINGERPRINT"
        elif candidate:why="FEC_BEARISH_ONLY"
        trigger,reason=early_gate("A",ctx,spot,body,previous,flow,net,not svc.row_e_pcr_reason(row.get("pcr"),False),sig,cross)
        if trigger:
            setup,ref=trigger;ri=svc.candidate(row,False,"ITM",{"strike":ref})
            if not detector.num(ri.get("ltp")) or ri["ltp"]<=0 or not detector.num(ri.get("stop")) or not detector.num(ri.get("target")):reason="CONTRACT_UNAVAILABLE"
            else:
                ev=quadrant_of(ri["strike"],"PE")
                if not quadrant_ok("A",ev):reason="ITM_QUADRANT"
                else:
                    ri.update(signal=sig,quadrant=ev["quadrant"],quadrant_evidence=ev,continuation_setup=setup,
                        trigger_level=ref,trigger_distance=ref-spot,wall=None,prior_candle=previous,net_oi=net,flow_changes=flow,
                        context_wall_strike=level,context_wall_distance=abs(spot-level) if level is not None else None)
                    assisted=g.new_position(ri,row,body,pair,UNION,pair["snapshot"],svc,q)
                    if assisted:assisted.update(mp_context=ctx,entry_route="ASSISTED")
                    else:reason="CONTRACT_IDENTITY"
        candidates={BASE:basepos,UNION:choose(basepos,assisted)}
        audit.update(base_reason=why,assisted_reason=reason,signal=sig,net_oi=net,flow_changes=flow,pcr=row.get("pcr"),context_wall_strike=level)
    elif svc.row_e_entry_window(cut):
        audit.update(base_reason="NO_VERIFIED_PREVIOUS_BODY",assisted_reason="NO_VERIFIED_PREVIOUS_BODY")
    return (base,mr,run,audit,candidates),None

def record(s,result,cut,now,started,pair):
    if not started<=cut<=now<cut+timedelta(seconds=WINDOW) or not 0<=(now-pair["received"]).total_seconds()<=FRESH:return False
    key=cut.isoformat()
    if key in s["decisions"]:return False
    base,row,run,audit,candidates=result
    audit=dict(audit,decision_at=now.isoformat(),status="EVALUATED")
    audit["admission"]=admit(s,candidates,cut,now,started,pair)
    s.update(base=base,events=run["events"],attempts=run["attempts"])
    s["rows"].append(row);s["decisions"][key]=audit
    return True

def latest(db,day,now,started,svc,common):
    r=db.execute("SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id DESC LIMIT 1",(day,)).fetchone()
    if not r:return None
    ident,rec,raw=r;snap=json.loads(raw);at=svc.stamp(rec);recv=svc.stamp(snap["received_at"])
    if snap.get("provider")!="upstox" or snap.get("underlying")!=svc.UNDERLYING or not isinstance(snap.get("expiry"),str) or snap["expiry"]<day:return None
    if not started<=recv<=at<=now or (now-recv).total_seconds()>FRESH:return None
    return dict(id=ident,recorded=at,received=recv,snapshot=snap)

def run_loop(repo,root,identity,svc,sh,q,common,g,read_observations,shared,mutex):
    day=None;started=now_ist();s=None;meta_id=None;meta=None
    while True:
        now=now_ist();today=now.date().isoformat()
        if today!=day:
            day=today;path=root/f"session_{day}.json";s=restore(path,day,identity,now);meta_id=None;meta=None
            e=sh.Evidence(repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl")
            # Skip first next boundary on process restart with existing detector history to guarantee gap reset.
            skip_until=svc.slot(now)+STEP if s["rows"] else None
        if now.weekday()>=5 or not time(9,15)<=now.time()<time(15,31):
            s["status"]="OUTSIDE_SESSION"
        else:
            cut=svc.slot(now);key=cut.isoformat()
            open_at=now.replace(hour=9,minute=18,second=0,microsecond=0)
            for i in range(125):
                t=open_at+i*STEP
                if t>now or t.isoformat() in s["decisions"]:continue
                reason="MISSED_START_OR_RESTART" if t<started or (skip_until and t<=skip_until) else "DEADLINE_EXPIRED" if now>=t+timedelta(seconds=WINDOW) else None
                if reason:s["decisions"][t.isoformat()]=dict(time=t.isoformat(),status=reason)
            pending=open_at<=cut and key not in s["decisions"] and started<=cut<=now<cut+timedelta(seconds=WINDOW)
            try:
                e.refresh()
                with closing(common.connect(repo/"data/lab.db")) as db:
                    db.execute("BEGIN")
                    pair=latest(db,day,now,started,svc,common)
                    s["status"]="WAIT_FRESH_QUOTE" if not pair else "OBSERVING"
                    if pair:
                        consume(s,pair,now_ist(),svc,sh,g)
                        if pending and getattr(e,"caught_up",False) and not e.failed and e.body(cut,pair["received"]):
                            if meta_id!=pair["id"]:
                                meta=[o for o in read_observations(repo/"data/lab.db",day,svc.stamp) if o["recorded"]<=pair["recorded"]]
                                meta_id=pair["id"]
                            result,why=evaluate(s,db,repo,day,cut,pair,e,svc,q,common,g,meta)
                            if result and record(s,result,cut,now_ist(),started,pair):s["status"]="OBSERVING"
                            else:s["status"]=why or "DEADLINE_OR_STALE_PAIR"
                        elif pending:s["status"]="WAIT_VERIFIED_OHLC"
            except (OSError,sqlite3.Error,KeyError,ValueError,TypeError,ArithmeticError) as exc:
                s["status"]="DATA_UNAVAILABLE:"+type(exc).__name__
        s["updated_at"]=now_ist().isoformat()
        atomic(path,s)
        with mutex:shared["state"]=view(s,now_ist())
        walltime.sleep(2 if time(9,15)<=now.time()<time(15,31) and now.weekday()<5 else 5)

def handler(shared,mutex,html):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            p=urlsplit(self.path)
            if p.path in ("/","/compact"):
                raw=html; mime="text/html; charset=utf-8"
            elif p.path=="/api/mrpe/status" and not p.query:
                with mutex:s=dict(shared.get("state") or view(None,now_ist()))
                # Recompute heartbeat freshness even when the worker has stalled.
                if s.get("updated_at") and (now_ist()-stamp(s["updated_at"])).total_seconds()>15:
                    s.update(status="WORKER_STALE",fresh=False,regime="UNAVAILABLE")
                    s["patterns"]=[dict(x,active=False,stage=0,state="EVIDENCE_UNAVAILABLE") for x in s["patterns"]]
                raw=json.dumps(s,allow_nan=False).encode();mime="application/json"
            else:self.send_error(404);return
            self.send_response(200);self.send_header("Content-Type",mime);self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff");self.send_header("Content-Security-Policy","default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'")
            self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    return H

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--state-dir",type=Path,required=True)
    p.add_argument("--port",type=int,default=8124);p.add_argument("--check",action="store_true");a=p.parse_args()
    repo=a.repo.resolve();root=a.state_dir.resolve()
    if root==repo or repo in root.parents:raise ValueError("STATE_DIR_MUST_BE_OUTSIDE_REPO")
    sys.path.insert(0,str(repo/"backend"))
    import research_nifty_oi_fec_cec_independent_v1 as common
    import replay_nifty_row_g8_research_v1 as g
    from qualify_nifty_oi_confirmation_timing_v1 import read_observations
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        src=Path(mod.__file__)
        if hashlib.sha256(src.read_bytes()).hexdigest()!=common.PINS[src.name]:raise ValueError("RUNTIME_PIN_MISMATCH:"+src.name)
    with closing(common.connect(repo/"data/lab.db")) as db:
        assert db.execute("PRAGMA query_only").fetchone()[0]==1
        db.execute("SELECT id,recorded_at,snapshot,session_date FROM observations LIMIT 0")
    directory=Path(__file__).resolve().parent
    identity=hashlib.sha256(b"".join(x.read_bytes() for x in sorted(directory.glob("*.py")))+ (directory/"nifty_oi_mrpe_monitor_v1.html").read_bytes()).hexdigest()
    print("MRPE_READ_ONLY_RUNTIME_PINS_PASS",identity,flush=True)
    if a.check:return
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        shared={};mutex=threading.Lock()
        with ThreadingHTTPServer(("127.0.0.1",a.port),handler(shared,mutex,(directory/"nifty_oi_mrpe_monitor_v1.html").read_bytes())) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:run_loop(repo,root,identity,svc,sh,q,common,g,read_observations,shared,mutex)
            finally:server.shutdown()
if __name__=="__main__":main()
