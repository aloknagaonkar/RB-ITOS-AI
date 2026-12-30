"""Independent forward-only OIP-002A CEC. Read-only inputs; sampled shadow trades."""
from datetime import datetime, time, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parent))
import nifty_oi_fec_forward_watch_v1 as base
import research_nifty_oi_prebreak_formation_v1 as formation
import research_nifty_oi_cec_exits_v1 as exits
import research_nifty_oi_fec_cec_independent_v1 as common

MODEL="NIFTY_OIP002A_CEC_FORWARD_OBSERVATION_V1"
VARIANTS={"CEC-T60":"C_SL30_T60","CEC-TR40":"E_SL30_TRAIL40_20"}
DEPENDENCIES=("nifty_oi_fec_forward_watch_v1.py","research_nifty_oi_prebreak_formation_v1.py",
 "research_nifty_oi_cec_exits_v1.py","research_nifty_oi_fec_cec_independent_v1.py",
 "research_nifty_oi_wall_fingerprints_v1.py","replay_nifty_row_g8_research_v1.py",
 "qualify_nifty_oi_confirmation_timing_v1.py","replay_nifty_row_g6_research_v1.py","replay_nifty_row_g7_research_v1.py")
rules=common.g

def identity():
    folder=Path(__file__).parent
    return hashlib.sha256(Path(__file__).read_bytes()+b"".join((folder/n).read_bytes() for n in DEPENDENCIES)).hexdigest()

def new_state(day,now,ident):
    return dict(model=MODEL,session=day,identity=ident,observation_only=True,broker_execution_enabled=False,
      recorded_live=True,full_session_verified=False,started_at=now.isoformat(),restarts=0,last_poll_at=None,
      last_observation_id=None,last_quote_received_at=None,decisions={},pending=None,
      positions={v:None for v in VARIANTS},trades={v:[] for v in VARIANTS},
      unresolved={v:[] for v in VARIANTS},quiet={},last_exit={},gaps=[],status="STARTING")

def context(db,day,cut,pair,svc):
    # Same fixed opening basket and first causal slot anchors as the research.
    meta=[]
    for i,rec,recv,expiry,provider,underlying in db.execute("""SELECT id,recorded_at,
      json_extract(snapshot,'$.received_at'),json_extract(snapshot,'$.expiry'),
      json_extract(snapshot,'$.provider'),json_extract(snapshot,'$.underlying')
      FROM observations WHERE session_date=? AND id<=? ORDER BY id""",(day,pair["id"])):
        meta.append(dict(id=i,recorded=svc.stamp(rec),received=svc.stamp(recv) if recv else None,
                         expiry=expiry,provider=provider,underlying=underlying))
    start=cut.replace(hour=9,minute=15)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=pair["recorded"]]
    anchors=common.anchors(events,start,svc)
    if not events or events[-1]["id"]!=pair["id"] or start not in anchors or cut not in anchors or cut-timedelta(minutes=3) not in anchors:return None
    expiry=pair["snapshot"]["expiry"]
    if anchors[cut]["expiry"]!=expiry or anchors[cut-timedelta(minutes=3)]["expiry"]!=expiry:return None
    def snap(o):
        return json.loads(db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,o["id"])).fetchone()[0])
    opening=snap(anchors[start]);spot,strikes=svc.unpack(opening);basket=math.floor(spot/100)*100
    if not all(k in strikes for k in (basket,basket+50,basket+100)):return None
    earlier=[];snaps={}
    for t,o in sorted(anchors.items()):
        if t>=cut:break
        if t<cut-timedelta(minutes=15):continue
        s=snap(o);snaps[o["id"]]=s
        earlier.append(svc.make_row(s,o["id"],t,basket,earlier))
    if not earlier:return None
    snaps[pair["id"]]=pair["snapshot"]
    row=svc.make_row(pair["snapshot"],pair["id"],cut,basket,earlier)
    return basket,earlier,row,snaps

def gates(row,prev,body,prior,level,sig,flow,persistence,svc):
    return dict(prewall=formation.prewall(row,prev,body,prior,level,1),
      bullish_cricket=(sig or {}).get("direction")=="BULLISH",
      bullish_flow=bool(flow and formation.f.num(flow[0]) and flow[0]>0),
      pcr_pass=not svc.row_e_pcr_reason(row["pcr"],True),
      fixed_wall_oi_fall_2of3=persistence["oi_fall_2of3"],
      candle_break=body["close"]>body["open"] and body["close"]>prior["high"] and 0<row["spot"]-prior["high"]<=20)

def evaluate(db,repo,day,cut,pair,e,svc,q):
    if not cut<=pair["received"]<=pair["recorded"]<=cut+timedelta(seconds=60):return None,"WAIT_SLOT_QUOTE"
    if e.failed or not getattr(e,"caught_up",False):return None,"WAIT_AUTHENTICATED_CANDLE"
    body=rules.verified_ohlc(cut,pair["received"],e,list(e.recent),svc,q)
    prior=rules.verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,list(e.recent),svc,q)
    if not body or not prior:return None,"WAIT_VERIFIED_OHLC"
    ctx=context(db,day,cut,pair,svc)
    if ctx is None:return None,"WAIT_CAUSAL_OPENING_BASKET_OR_ANCHORS"
    basket,earlier,row,snaps=ctx;prev=earlier[-1]
    wall=svc.wall_at(prev,"resistance")
    sig,net,flow=rules.same_basket_signal(earlier[-3:]+[row],basket,svc,locked=True,include_changes=True)
    audit=dict(time=cut.isoformat(),status="EVALUATED",observation_id=pair["id"],quote_received_at=pair["received"].isoformat(),
        quote_recorded_at=pair["recorded"].isoformat(),spot=row["spot"],pcr=row["pcr"],body=body,previous=prior,
        signal=sig,net_oi=net,flow_changes=flow,opening_basket=basket,wall=wall,setups={},admission={})
    positions={};reason="missing_previous_resistance"
    if wall:
        level=wall["strike"];trace=formation.fixed_trace(level,"CE",earlier+[row],snaps,svc,q)
        pers=formation.persistence(trace,"CE")
        check=gates(row,prev,body,prior,level,sig,flow,pers,svc)
        audit.update(gates=check,trace=trace,wall_persistence=pers,wall_distance=level-row["spot"])
        reason=next((k for k,v in check.items() if v is not True),"eligible")
        if reason=="eligible":
            r=dict(time=cut.isoformat(),recorded_at=pair["recorded"].isoformat(),quote_received_at=pair["received"].isoformat(),
                observation_id=pair["id"],expiry=row["expiry"],spot=row["spot"],wall=level)
            o=dict(pair,expiry=row["expiry"])
            for v,policy in VARIANTS.items():
                p=exits.new_position(r,o,row["spot"],pair["snapshot"],svc,q,"CEC_PERSISTENT|"+policy)
                if p:
                    p.update(variant=v,pattern="OIP-002A",modeled=True,last_sample_spot=p["entry_spot"],
                        last_sample_ltp=p["entry_ltp"],last_sample_at=pair["received"].isoformat())
                    positions[v]=p
    for v in VARIANTS:audit["setups"][v]=dict(reason=reason if v in positions or reason!="eligible" else "identity_unavailable")
    return (audit,positions),None

def admit(state,cut,result,now,started):
    key=cut.isoformat()
    if key in state["decisions"] or not started<=cut<=now<cut+timedelta(seconds=60):return False
    audit,candidates=result;audit["decision_at"]=now.isoformat()
    if state.get("pending") and state["pending"]["time"]==key:audit["timing"]=state["pending"];state["pending"]=None
    if candidates:
        p=next(iter(candidates.values()));episode=str(p["wall"])+"|"+p["expiry"]
        t=datetime.fromisoformat(audit["quote_recorded_at"]);last=state["quiet"].get(episode)
        fresh=last is None or t-datetime.fromisoformat(last)>=timedelta(minutes=15)
        state["quiet"][episode]=t.isoformat()
        for v,p in candidates.items():
            if not fresh:why="SAME_EROSION_EPISODE"
            elif state["unresolved"][v]:why="UNRESOLVED_POSITION_BLOCK"
            elif state["positions"][v]:why="ACTIVE_POSITION"
            elif state["last_exit"].get(v)==p["entry_observation_id"]:why="SAME_SAMPLE_EXIT"
            else:
                state["positions"][v]=dict(p,entry_time=now.isoformat(),entry_sample_recorded_at=audit["quote_recorded_at"])
                why="ENTRY_MODELED"
            audit["admission"][v]=why
    state["decisions"][key]=audit;return True

def unresolved(state,v,reason):
    p=state["positions"][v]
    if p:state["unresolved"][v].append(dict(p,unresolved_reason=reason));state["positions"][v]=None

def consume(state,pair,now,svc,sh,q):
    ident=pair["id"]
    if state["last_observation_id"] is not None and ident<=state["last_observation_id"]:return
    snap=pair["snapshot"];spot,_=svc.unpack(snap);o=dict(pair,expiry=snap["expiry"])
    for v,p in state["positions"].items():
        if not p or ident<=p["entry_observation_id"]:continue
        status,result=exits.update(p,o,spot,snap,svc,q)
        if status=="UNRESOLVED":
            state["unresolved"][v].append(result);state["positions"][v]=None
        elif status=="CLOSED":
            state["trades"][v].append(dict(result,exit_time=now.isoformat(),exit_sample_recorded_at=o["recorded"].isoformat()))
            state["positions"][v]=None;state["last_exit"][v]=ident
        else:
            leg=q.leg(snap,p["strike"],"CE")
            p.update(last_sample_spot=spot,last_sample_ltp=leg[1] if leg and leg[0]==p["key"] else None,last_sample_at=o["received"].isoformat())
    state["last_observation_id"]=ident;state["last_quote_received_at"]=o["received"].isoformat()

def save(path,state,now,sh):
    state["updated_at"]=now.isoformat()
    state["summary"]={v:exits.stats(state["trades"][v],state["unresolved"][v]) for v in VARIANTS}
    sh.atomic(path,state)

def run(repo,svc,sh,q,ident):
    # Isolated process/lock/state. Never backfill historical entries.
    import fcntl,time as walltime
    root=repo/"data/live-observation/nifty-oi-cec-forward-v1";root.mkdir(parents=True,exist_ok=True)
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);started=svc.clock();day=None;state=None
        while True:
            now=svc.clock();today=now.date().isoformat()
            if today!=day:
                if state:
                    for v in VARIANTS:unresolved(state,v,"SESSION_ENDED_WITHOUT_QUALIFIED_EXIT")
                    save(path,state,svc.stamp(state["updated_at"]),sh)
                day=today;path=root/f"session_{day}.json"
                if path.exists():
                    state=json.loads(path.read_text())
                    if state.get("identity")!=ident or state.get("session")!=day or state.get("model")!=MODEL or state.get("observation_only") is not True or state.get("broker_execution_enabled") is not False:raise RuntimeError("STATE_IDENTITY_OR_SAFETY_MISMATCH")
                    state["restarts"]+=1
                    for v in VARIANTS:unresolved(state,v,"PROCESS_RESTART")
                else:state=new_state(day,now,ident)
                e=sh.Evidence(repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl")
            if now.weekday()>=5 or not time(9,15)<=now.time()<=time(15,30):
                state["status"]="OUTSIDE_SESSION"
                if now.time()>time(15,30):
                    base.expired(state,now,started)
                    for v in VARIANTS:unresolved(state,v,"SESSION_ENDED_WITHOUT_QUALIFIED_EXIT")
                save(path,state,now,sh);walltime.sleep(10);continue
            state["last_poll_at"]=now.isoformat();base.expired(state,now,started)
            cut=svc.slot(now);key=cut.isoformat()
            pending=svc.row_e_entry_window(cut) and key not in state["decisions"] and started<=cut<=now<cut+timedelta(seconds=60)
            if pending:
                if not state.get("pending") or state["pending"]["time"]!=key:state["pending"]=dict(time=key,attempts=0,pending_since=now.isoformat())
                state["pending"]["attempts"]+=1
            try:
                e.refresh()
                with closing(base.connect(repo/"data/lab.db")) as db:
                    db.execute("BEGIN");pair=base.latest(db,day,now,svc,started)
                    # Reject wrong expiry even on exits; a new nearest expiry resolves only as unavailable.
                    if pair:
                        nearest=db.execute("""SELECT min(json_extract(snapshot,'$.expiry')) FROM observations
                          WHERE session_date=? AND id<=? AND json_extract(snapshot,'$.provider')='upstox'
                          AND json_extract(snapshot,'$.underlying')=? AND json_extract(snapshot,'$.expiry')>=?""",
                          (day,pair["id"],svc.UNDERLYING,day)).fetchone()[0]
                        if nearest!=pair["snapshot"]["expiry"]:pair=None
                    if pair:consume(state,pair,svc.clock(),svc,sh,q)
                    state["status"]="OBSERVING" if pair else "WAIT_FRESH_QUOTE"
                    if pending and pair:
                        result,reason=evaluate(db,repo,day,cut,pair,e,svc,q)
                        decided=svc.clock()
                        if result and 0<=(decided-pair["received"]).total_seconds()<=25:admit(state,cut,result,decided,started)
                        else:state["status"]=reason or "WAIT_FRESH_QUOTE"
            except (OSError,ValueError,TypeError,KeyError,base.sqlite3.Error) as exc:state["status"]="DATA_UNAVAILABLE:"+type(exc).__name__
            now=svc.clock()
            for v,p in state["positions"].items():
                if p and (now-svc.stamp(p["last_at"])).total_seconds()>exits.MAX_GAP:unresolved(state,v,"SAMPLED_FEED_GAP")
            if pending and state.get("pending"):state["pending"]["last_wait_reason"]=state["status"]
            base.expired(state,now,started);save(path,state,now,sh);walltime.sleep(2)

def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--check",action="store_true");a=p.parse_args()
    repo=a.repo.resolve();sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=base.SOURCE_PINS[Path(mod.__file__).name]:raise SystemExit("SOURCE_PIN_MISMATCH:"+mod.__file__)
    with closing(base.connect(repo/"data/lab.db")) as db:
        db.execute("SELECT id,recorded_at,snapshot,session_date FROM observations LIMIT 0")
        assert db.execute("PRAGMA query_only").fetchone()[0]==1
    print("CEC_FORWARD_READ_ONLY_SOURCE_PINS_PASS",identity(),flush=True)
    if not a.check:run(repo,svc,sh,q,identity())

if __name__=="__main__":main()
