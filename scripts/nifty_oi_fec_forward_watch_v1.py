"""Forward-only independent OIP-001 FEC shadow lifecycle. No broker imports, no historical entry recovery."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, time
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time as walltime

sys.path.insert(0,str(Path(__file__).resolve().parent))
import replay_nifty_row_g8_research_v1 as rules

MODEL="NIFTY_OIP001_FEC_FORWARD_OBSERVATION_V1"
VARIANTS={"OIP-001":dict(gate="CONTEXT_TRIPLE",exit="TRAIL40_20")}
FRESH_SECONDS=25
POLL_SECONDS=2
SOURCE_PINS={
 "nifty_three_strike_oi_service_v1.py":"7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720",
 "nifty_oi_row_f_shadow_v1.py":"9e0e55b07ee954cee0e9fe3f41d406dfe582a8aa775c1a5b3dc60cf49934fc9a",
 "nifty_oi_quadrant_v1.py":"7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a",
}

def connect(path):
    if not path.is_file():raise FileNotFoundError(path)
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)
    db.execute("PRAGMA query_only=ON")
    return db

def new_state(day,now,identity):
    return dict(model=MODEL,session=day,identity=identity,observation_only=True,
        broker_execution_enabled=False,recorded_live=True,full_session_verified=False,
        started_at=now.isoformat(),restarts=0,last_poll_at=None,last_observation_id=None,last_quote_received_at=None,
        decisions={},pending=None,positions={v:None for v in VARIANTS},trades={v:[] for v in VARIANTS},
        gaps=[],status="STARTING")

def boundary_list(now):
    start=now.replace(hour=9,minute=30,second=0,microsecond=0)
    return [start+timedelta(minutes=3*i) for i in range(91)]

def expired(state,now,process_started):
    """Never backfill missed entries, even after a restart inside a boundary."""
    for cut in boundary_list(now):
        key=cut.isoformat()
        if cut>now or key in state["decisions"]:continue
        if cut<process_started:
            state["decisions"][key]=dict(time=key,status="MISSED_START_OR_RESTART",decision_at=now.isoformat())
        elif now>=cut+timedelta(seconds=rules.WINDOW):
            state["decisions"][key]=dict(time=key,status="DEADLINE_EXPIRED",decision_at=now.isoformat())
        if key in state["decisions"] and state.get("pending") and state["pending"]["time"]==key:
            state["decisions"][key]["timing"]=state.pop("pending")
            state["pending"]=None

def latest(db,day,now,svc,process_started):
    raw=db.execute("SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id DESC LIMIT 1",(day,)).fetchone()
    if not raw:return None
    ident,recorded,snap=raw; snap=json.loads(snap)
    rec,recv=svc.stamp(recorded),svc.stamp(snap["received_at"])
    if snap.get("provider")!="upstox" or snap.get("underlying")!=svc.UNDERLYING:return None
    if not isinstance(snap.get("expiry"),str) or snap["expiry"]<day:return None
    # No use of pre-process-start quotes; fresh sampled shadow values only.
    if not process_started<=recv<=rec<=now or (now-recv).total_seconds()>FRESH_SECONDS:return None
    return dict(id=ident,recorded=rec,received=recv,snapshot=snap)

def history_context(db,repo,day,cut,pair,svc):
    original,_=rules.read_history(repo,day)
    matched=[i for i,r in enumerate(original) if svc.stamp(r["time"])==cut]
    if len(matched)!=1:return None
    i=matched[0];r=original[i];earlier=original[:i]
    if not earlier or svc.stamp(earlier[-1]["time"])+timedelta(minutes=3)!=cut:return None
    if r["expiry"]!=pair["snapshot"]["expiry"] or earlier[-1]["expiry"]!=r["expiry"]:return None
    if any(svc.stamp(x["time"])>=cut for x in earlier):return None
    # Confirm original and comparable history observations existed at the chosen quote.
    for x in earlier[-4:]+[r]:
        rec=db.execute("SELECT recorded_at FROM observations WHERE session_date=? AND id=?",(day,x["observation_id"])).fetchone()
        if not rec or svc.stamp(rec[0])>pair["recorded"]:return None
    # Same nearest expiry rule as the source selection in the research replay.
    nearest=db.execute("""SELECT min(json_extract(snapshot,'$.expiry')) FROM observations
        WHERE session_date=? AND id<=? AND json_extract(snapshot,'$.provider')='upstox'
        AND json_extract(snapshot,'$.underlying')=? AND json_extract(snapshot,'$.expiry')>=?""",
        (day,pair["id"],svc.UNDERLYING,day)).fetchone()[0]
    if nearest!=r["expiry"]:return None
    return r,earlier

def fec_reason(candidate,ctx,net,flow):
    """OIP-001, independently admitted; exact research FEC fingerprint, PE only."""
    if candidate["side"]!="PE":return "fec_bearish_only"
    if not flow or flow[0] is None or net is None:return "fec_flow_unavailable"
    if flow[0]>=0:return "fec_flow_not_eroding"
    if candidate.get("continuation_setup")!="CANDLE_BREAK":return "fec_prior_low_break_required"
    if ctx.get("wall_crossed") is not None:return "fec_wall_already_crossed"
    if candidate.get("quadrant")!="SHORT_COVERING":return "fec_itm_short_covering_required"
    return rules.quadrant_gate(candidate,"CONTEXT_TRIPLE",ctx)

def evaluate(db,repo,day,cut,pair,e,svc,q):
    if not cut<=pair["received"]<=pair["recorded"]<=cut+timedelta(seconds=rules.WINDOW):return None,"WAIT_FRESH_SLOT_QUOTE"
    try:context=history_context(db,repo,day,cut,pair,svc)
    except FileNotFoundError:return None,"WAIT_HISTORY"
    if context is None:return None,"WAIT_HISTORY_CONTEXT"
    if e.failed or not getattr(e,"caught_up",False):return None,"WAIT_AUTHENTICATED_CANDLE"
    body=e.body(cut,pair["received"])
    if not body:return None,"WAIT_VERIFIED_BODY"
    r,earlier=context
    row=svc.make_row(pair["snapshot"],pair["id"],cut,r["base"],earlier)
    previous=rules.verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,list(e.recent),svc,q)
    # If prior candle is missing, wait rather than classify a valid candle break as no setup.
    if not previous:return None,"WAIT_VERIFIED_PREVIOUS_CANDLE"
    recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
    cache={}
    def quadrant_of(strike,side):
        key=strike,side
        if key not in cache:cache[key]=q.compare(recs,row,strike,side,pair["recorded"])
        return cache[key]
    sig,net,flow=rules.same_basket_signal(earlier[-3:]+[row],r["base"],svc,locked=True,include_changes=True)
    ev={}
    for bull in (True,False):
        side="CE" if bull else "PE";other="PE" if bull else "CE"
        ri=svc.candidate(row,bull,"ITM")
        wall=svc.wall_at(earlier[-1],"resistance" if bull else "support")
        level=wall["strike"] if wall else None
        missing={"quadrant":"UNAVAILABLE","reason":"MISSING_PREVIOUS_WALL"}
        ev[side]=dict(itm=quadrant_of(ri["strike"],side),
          previous_wall=quadrant_of(level,side) if wall else missing,
          opposing_at_wall=quadrant_of(level,other) if wall else missing,
          wall_crossed=rules.break_setup(row,earlier[-1],bull,svc),previous_wall_strike=level,
          context_wall_distance=abs(row["spot"]-level) if wall else None)
    candidate,common=rules.entry_common(row,earlier[-1],body,previous,sig,net,svc,quadrant_of)
    audit=dict(time=cut.isoformat(),status="EVALUATED",observation_id=pair["id"],
        quote_received_at=pair["received"].isoformat(),quote_recorded_at=pair["recorded"].isoformat(),
        spot=row["spot"],pcr=row.get("pcr"),body=body,previous=previous,signal=sig,net_oi=net,
        flow_changes=flow,quadrants=ev,setups={},admission={})
    candidates={}
    for v,c in VARIANTS.items():
        why=common
        if candidate:why=fec_reason(candidate,ev[candidate["side"]],net,flow) or "eligible"
        audit["setups"][v]=dict(reason=why,trigger=candidate.get("trigger_level") if candidate else None,
            selected=candidate.get("continuation_setup") if candidate else None)
        if candidate and why=="eligible":
            ctx=ev[candidate["side"]]
            ri=dict(candidate,flow_changes=flow,trend_rule="NONE",gate_rule=c["gate"],
                    wall_evidence=ctx["previous_wall"],opposing_evidence=ctx["opposing_at_wall"],
                    context_wall_strike=ctx["previous_wall_strike"],context_wall_distance=ctx["context_wall_distance"])
            pos=rules.new_position(ri,row,body,pair,v,pair["snapshot"],svc,q)
            if pos:
                pos.update(pattern="OIP-001",early_erosion=net>0,last_sample_spot=pos["entry_spot"],last_sample_ltp=pos["entry_ltp"],last_sample_at=pair["received"].isoformat())
                candidates[v]=pos
            else:audit["setups"][v]["reason"]="contract_identity_unavailable"
    return (audit,candidates),None

def admit(state,cut,result,now,process_started):
    key=cut.isoformat()
    if key in state["decisions"]:return False
    if not process_started<=cut<=now<cut+timedelta(seconds=rules.WINDOW):return False
    audit,candidates=result
    audit["decision_at"]=now.isoformat()
    if state.get("pending") and state["pending"]["time"]==key:
        audit["timing"]=state["pending"]
        state["pending"]=None
    for v,p in candidates.items():
        # Entry time is actual evaluation time, not a retrospective quote timestamp.
        if state["positions"][v] is not None:
            audit["admission"][v]="ACTIVE_POSITION";continue
        state["positions"][v]=dict(p,entry_time=now.isoformat(),entry_sample_recorded_at=audit["quote_recorded_at"],
                                   modeled=True)
        audit["admission"][v]="ENTRY_MODELED"
    state["decisions"][key]=audit
    return True

def consume(state,pair,now,svc,sh):
    ident=pair["id"]
    if not pair["received"]<=pair["recorded"]<=now or (now-pair["received"]).total_seconds()>FRESH_SECONDS:return
    if state["last_observation_id"] is not None and ident<=state["last_observation_id"]:return
    snap=pair["snapshot"];spot,_=svc.unpack(snap)
    last=state.get("last_quote_received_at")
    if last:
        gap=(pair["received"]-svc.stamp(last)).total_seconds()
        if gap<=0:return
        if gap>FRESH_SECONDS:
            state["gaps"].append(dict(at=now.isoformat(),reason="OBSERVED_QUOTE_GAP",seconds=gap))
            for p in state["positions"].values():
                if p:p["sample_gap"]=True
    for v,p in state["positions"].items():
        if not p or snap["expiry"]!=p["expiry"] or ident<=p["observation_id"]:continue
        if pair["received"]<=svc.stamp(p["last_spot_at"]):continue
        # Exit at the actual observation time; never synthesize a historical fill.
        p["last_spot_at"]=pair["received"].isoformat()
        price=sh.be30_exit_price(snap,p)
        p.update(last_sample_spot=spot,last_sample_ltp=price,last_sample_at=pair["received"].isoformat())
        closed=rules.exit_update(p,spot,price,pair["recorded"].astimezone(svc.IST),VARIANTS[v]["exit"])
        if closed:
            closed.update(exit_time=now.isoformat(),exit_observation_id=ident,exit_quote_received_at=pair["received"].isoformat(),
                          exit_quote_recorded_at=pair["recorded"].isoformat())
            state["trades"][v].append(closed);state["positions"][v]=None
    state["last_observation_id"]=ident
    state["last_quote_received_at"]=pair["received"].isoformat()

def save(path,state,now,sh):
    state["updated_at"]=now.isoformat()
    state["summary"]={v:rules.summary(state["trades"][v],int(state["positions"][v] is not None)) for v in VARIANTS}
    sh.atomic(path,state)

def run(repo,svc,sh,q,identity):
    root=repo/"data/live-observation/nifty-oi-fec-forward-v1"
    root.mkdir(parents=True,exist_ok=True)
    # Separate lock, separate state. Never acquire existing service locks.
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        process_started=svc.clock();day=None;state=None;pending=None
        while True:
            now=svc.clock();today=now.date().isoformat()
            if today!=day:
                day=today;path=root/f"session_{day}.json";pending=None
                if path.exists():
                    state=json.loads(path.read_text())
                    if (state.get("model")!=MODEL or state.get("session")!=day or state.get("identity")!=identity
                       or state.get("observation_only") is not True or state.get("broker_execution_enabled") is not False
                       or set(state["positions"])!=set(VARIANTS) or set(state["trades"])!=set(VARIANTS)):
                        raise RuntimeError("STATE_IDENTITY_OR_SAFETY_MISMATCH")
                    state["restarts"]+=1
                    state["gaps"].append(dict(at=now.isoformat(),reason="PROCESS_RESTART"))
                    for p in state["positions"].values():
                        if p:p["sample_gap"]=True
                else:state=new_state(day,now,identity)
                e=sh.Evidence(repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl")
            if now.weekday()>=5 or not time(9,15)<=now.time()<=time(15,30):
                state["status"]="OUTSIDE_SESSION"
                if now.weekday()<5 and now.time()>time(15,30):expired(state,now,process_started)
                save(path,state,now,sh);walltime.sleep(30);continue
            last=state["last_poll_at"]
            if last and (now-svc.stamp(last)).total_seconds()>FRESH_SECONDS:
                state["gaps"].append(dict(at=now.isoformat(),reason="POLL_GAP",seconds=(now-svc.stamp(last)).total_seconds()))
                for p in state["positions"].values():
                    if p:p["sample_gap"]=True
            state["last_poll_at"]=now.isoformat();expired(state,now,process_started)
            cut=svc.slot(now);key=cut.isoformat()
            pending=(svc.row_e_entry_window(cut) and key not in state["decisions"]
                     and process_started<=cut<=now<cut+timedelta(seconds=rules.WINDOW))
            if pending:
                if not state.get("pending") or state["pending"]["time"]!=key:
                    state["pending"]=dict(time=key,attempts=0,pending_since=now.isoformat())
                state["pending"]["attempts"]+=1;state["pending"]["last_attempt_at"]=now.isoformat()
            try:
                e.refresh()
                with closing(connect(repo/"data/lab.db")) as db:
                    db.execute("BEGIN")
                    pair=latest(db,day,now,svc,process_started)
                    if pair:consume(state,pair,svc.clock(),svc,sh)
                    state["status"]="OBSERVING" if pair else "WAIT_FRESH_QUOTE"
                    if pending:
                        if pair:
                            result,reason=evaluate(db,repo,day,cut,pair,e,svc,q)
                            decided=svc.clock()
                            if result and (decided-pair["received"]).total_seconds()<=FRESH_SECONDS:
                                admit(state,cut,result,decided,process_started)
                            else:state["status"]=reason or "WAIT_FRESH_QUOTE"
            except (OSError,sqlite3.Error,ValueError,KeyError,TypeError) as exc:
                state["status"]="DATA_UNAVAILABLE:"+type(exc).__name__
            now=svc.clock()
            if pending and state.get("pending"):state["pending"]["last_wait_reason"]=state["status"]
            expired(state,now,process_started)
            save(path,state,now,sh);walltime.sleep(POLL_SECONDS if pending or any(state["positions"].values()) else 5)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--check",action="store_true");a=p.parse_args()
    repo=a.repo.resolve();sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    from market_lab import nifty_oi_row_f_shadow_v1 as sh
    from market_lab import nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        path=Path(mod.__file__)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=SOURCE_PINS[path.name]:
            raise SystemExit("SOURCE_PIN_MISMATCH:"+path.name)
    identity=hashlib.sha256(b"".join(Path(x).read_bytes() for x in
        (__file__,rules.__file__,Path(__file__).parent/"qualify_nifty_oi_confirmation_timing_v1.py",Path(__file__).parent/"replay_nifty_row_g6_research_v1.py",Path(__file__).parent/"replay_nifty_row_g7_research_v1.py"))).hexdigest()
    with closing(connect(repo/"data/lab.db")) as db:
        db.execute("SELECT id,recorded_at,snapshot,session_date FROM observations LIMIT 0")
        assert db.execute("PRAGMA query_only").fetchone()[0]==1
    print("FORWARD_READ_ONLY_SOURCE_PINS_PASS",identity,flush=True)
    if not a.check:run(repo,svc,sh,q,identity)

if __name__=="__main__":main()
