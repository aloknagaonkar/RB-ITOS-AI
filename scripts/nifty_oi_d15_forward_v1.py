"""FCW_D15_2 / LADDER / NONE forward-only shadow; independent files, no order actions."""
import argparse
from contextlib import closing
from dataclasses import asdict
from datetime import datetime,time,timedelta
import fcntl,hashlib,json,math,os,sqlite3,sys
from pathlib import Path
from time import sleep
from zoneinfo import ZoneInfo
from nifty_oi_fcw_lifecycle_v1 import Basket,CONFIGS
import research_nifty_oi_fec_cec_independent_v1 as common
import replay_nifty_row_g8_research_v1 as g
from qualify_nifty_oi_confirmation_timing_v1 import read_observations

MODEL="NIFTY_OI_D15_FORWARD_V1"
POLICY="FCW_D15_2|LADDER|NONE"
IST=ZoneInfo("Asia/Kolkata")
STEP=timedelta(minutes=3)
WINDOW=timedelta(seconds=60)
FRESH=25
def now():return datetime.now(IST)
def stamp(x):return datetime.fromisoformat(x)
def require(ok,msg):
    if not ok:raise ValueError(msg)
def persist(path,s):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(s,f,allow_nan=False,separators=(",",":"));f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
def fresh(pair,clock):
    return pair is not None and pair["received"]<=pair["recorded"]<=clock and 0<=(clock-pair["received"]).total_seconds()<=FRESH
def new(day,identity,sh,clock):
    return dict(model=MODEL,policy=POLICY,session=day,identity=identity,observation_only=True,broker_execution_enabled=False,
                status="STARTING",updated_at=clock.isoformat(),opening_base=None,basket=None,shifts=[],decisions={},gaps=[],
                ledger=sh.new(day),last_quote_received_at=None,last_quote_id=None,started_at=clock.isoformat())
def recover(path,day,identity,sh,clock):
    if not path.exists():return new(day,identity,sh,clock)
    require(not path.is_symlink(),"STATE_SYMLINK")
    s=json.loads(path.read_text())
    require((s["model"],s["policy"],s["session"],s["identity"],s["observation_only"],s["broker_execution_enabled"])==(MODEL,POLICY,day,identity,True,False),"STATE_IDENTITY")
    s["gaps"].append(dict(at=clock.isoformat(),reason="RESTART"))
    if s["basket"]:s["basket"].update(pending=0,last=None)
    return s
def tracker(s,base):
    if not s["basket"]:return Basket(base,*CONFIGS["FCW_D15_2"])
    b=dict(s["basket"])
    if b["last"]:b["last"]=stamp(b["last"])
    return Basket(**b)
def encode(b):
    d=asdict(b);d["last"]=b.last.isoformat() if b.last else None;return d
def snap(db,day,ident):
    r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,ident)).fetchone()
    require(r is not None,"SNAPSHOT_MISSING");return json.loads(r[0])
def latest(db,day,clock,svc):
    r=db.execute("""SELECT id,recorded_at,snapshot FROM observations
        WHERE session_date=? AND json_extract(snapshot,'$.provider')='upstox'
        AND json_extract(snapshot,'$.underlying')=? AND json_extract(snapshot,'$.expiry')>=?
        AND julianday(recorded_at)<=julianday(?)
        ORDER BY json_extract(snapshot,'$.expiry'),id DESC LIMIT 1""",(day,svc.UNDERLYING,day,clock.isoformat())).fetchone()
    if not r:return None
    ident,rec,raw=r;ss=json.loads(raw)
    pair=dict(id=ident,recorded=svc.stamp(rec),received=svc.stamp(ss["received_at"]),snapshot=ss)
    return pair if fresh(pair,clock) else None
def positions(sh,s):
    led=s["ledger"];return {**led["positions"],"BE30":sh.be30_state(led)["position"]}
def consume(sh,s,pair,clock):
    if not fresh(pair,clock) or (s["last_quote_id"] is not None and pair["id"]<=s["last_quote_id"]):return
    if s["last_quote_received_at"] and (pair["received"]-stamp(s["last_quote_received_at"])).total_seconds()>FRESH:
        s["gaps"].append(dict(at=clock.isoformat(),reason="QUOTE_GAP"))
    led=s["ledger"]
    # Exit modeling is the original engine, unchanged; any contract mismatch removes the priced result.
    old={k:v for k,v in positions(sh,s).items() if v}
    sh.consume(led,pair["id"],pair["recorded"],pair["snapshot"])
    for k,p in old.items():
        ledger=sh.be30_state(led)["trades"] if k=="BE30" else led["trades"]
        if not positions(sh,s)[k]:
            for t in reversed(ledger):
                if t["trade_id"]==p["trade_id"]:
                    if sh.be30_exit_price(pair["snapshot"],p) is None:t.update(exit_ltp=None,itm_pnl=None)
                    t["exit_observation_id"]=pair["id"];break
    spot,_=sh.svc.unpack(pair["snapshot"])
    for p in positions(sh,s).values():
        if p and p["expiry"]==pair["snapshot"]["expiry"]:
            mark=sh.be30_exit_price(pair["snapshot"],p)
            p.update(last_sample_spot=spot,last_sample_ltp=mark,last_sample_at=pair["received"].isoformat())
    s["last_quote_id"]=pair["id"];s["last_quote_received_at"]=pair["received"].isoformat()
def evaluate(s,db,repo,cut,pair,e,svc,sh,q):
    if not getattr(e,"caught_up",False) or e.failed:return None,"WAIT_VERIFIED_JOURNAL"
    day=s["session"];opening=cut.replace(hour=9,minute=15,second=0,microsecond=0)
    if not cut<=pair["received"]<=pair["recorded"]<=cut+WINDOW:return None,"WAIT_SLOT_QUOTE"
    meta=read_observations(repo/"data/lab.db",day,svc.stamp)
    source=common.source_rows([x for x in meta if x["recorded"]<=pair["recorded"]],day,svc)
    by=common.anchors(source,opening,svc)
    if not source or source[-1]["id"]!=pair["id"]:return None,"SOURCE_CURSOR_MISMATCH"
    if opening not in by or cut not in by or cut-STEP not in by:return None,"OPEN_OR_SLOT_ANCHOR_MISSING"
    expiry=pair["snapshot"]["expiry"]
    if by[cut]["expiry"]!=expiry or by[cut-STEP]["expiry"]!=expiry:return None,"EXPIRY_MISMATCH"
    body=g.verified_ohlc(cut,pair["received"],e,e.recent,svc,q)
    previous=g.verified_ohlc(cut-STEP,pair["received"],e,e.recent,svc,q)
    if not body or not previous:return None,"WAIT_VERIFIED_OHLC"
    op,_=svc.unpack(snap(db,day,by[opening]["id"]));base=math.floor(op/100)*100
    if s["opening_base"] is not None:require(base==s["opening_base"],"OPENING_BASE_CHANGED")
    b=tracker(s,base);old=b.base
    shifted=b.update(cut,expiry,body["close"])
    # Rebuild historical rows on the CURRENT candidate strikes using only causal anchor samples.
    # This is exactly the COMB-01 row_for/past LADDER rule; no artificial net flow at a basket shift.
    history=[]
    for t,o in sorted(by.items()):
        if t>=cut:break
        if t<cut-4*STEP:continue
        history.append(svc.make_row(snap(db,day,o["id"]),o["id"],t,b.base,history))
    row=svc.make_row(pair["snapshot"],pair["id"],cut,b.base,history)
    if not all(x in row["bases"] for x in [b.base]):return None,"BASKET_UNAVAILABLE"
    ev=q.evidence(q.records(db.execute,row,pair["recorded"].astimezone(IST)),row,pair["recorded"].astimezone(IST))
    ri=row["recommendations"]["ITM"];wall=svc.wall_at(row,"support" if ri.get("side")=="CE" else "resistance")
    reason=sh.eligibility_reason(row,body)
    leg=q.leg(pair["snapshot"],ri.get("strike"),ri.get("side")) if ri.get("side") in ("CE","PE") else None
    # Original E does not need a passing quadrant, but all modeled entries require the exact contract.
    if reason is None and (not leg or leg[1]!=ri.get("ltp")):return None,"CONTRACT_IDENTITY_UNAVAILABLE"
    audit=dict(time=cut.isoformat(),status="EVALUATED",observation_id=pair["id"],quote_received_at=pair["received"].isoformat(),
               quote_recorded_at=pair["recorded"].isoformat(),body=body,base=b.base,pcr=row["pcr"],spot=row["spot"],
               expiry=expiry,selected=row["selected"],signal=row["signal"],net_oi=row["difference"],net_change=row["change"],
               reason=reason,quadrant=ev["traded"],recommendation=ri,wall=wall,shifted=shifted)
    return (base,b,old,audit,row,ev,leg),None
def commit(s,result,cut,pair,clock,started,sh,svc):
    if not (started<=cut<=clock<cut+WINDOW and fresh(pair,clock)) or cut.isoformat() in s["decisions"]:return False
    base,b,old,audit,row,ev,leg=result
    s["opening_base"]=base;s["basket"]=encode(b)
    if audit["shifted"]:s["shifts"].append(dict(time=cut.isoformat(),old=old,new=b.base,verified_close=audit["body"]["close"],observation_id=pair["id"]))
    audit["decision_at"]=clock.isoformat()
    if svc.row_e_entry_window(cut):
        led=s["ledger"]
        sh.enter(led,row,audit["body"],ev,clock,pair["id"])
        audit["statuses"]={**led["decisions"][-1]["statuses"],"BE30":sh.be30_state(led)["decisions"][-1]["status"]}
        for k,p in positions(sh,s).items():
            if p and p["observation_id"]==pair["id"]:
                p.update(trade_id=MODEL+"-"+p["trade_id"],contract_key=leg[0],entry_base=b.base,
                         original_wall=audit["wall"],setup=audit["recommendation"].get("reason","").split(":")[0],
                         signal_time=cut.isoformat(),entry_quote_received_at=pair["received"].isoformat())
    s["decisions"][cut.isoformat()]=audit;return True
def run(repo,root,identity,svc,sh,q):
    day=None;started=now();s=None
    while True:
        clock=now();today=clock.date().isoformat()
        if today!=day:
            day=today;path=root/f"session_{day}.json";s=recover(path,day,identity,sh,clock)
            e=sh.Evidence(repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl")
        if clock.weekday()>=5 or not time(9,15)<=clock.time()<time(15,31):s["status"]="OUTSIDE_SESSION"
        else:
            cut=svc.slot(clock);first=clock.replace(hour=9,minute=18,second=0,microsecond=0)
            for i in range(125):
                t=first+i*STEP;k=t.isoformat()
                if t>clock or k in s["decisions"]:continue
                why="MISSED_START_OR_RESTART" if t<started else "DEADLINE_EXPIRED" if clock>=t+WINDOW else None
                if why:
                    s["decisions"][k]=dict(time=k,status=why)
                    if s["basket"]:s["basket"].update(pending=0,last=None)
            try:
                e.refresh()
                with closing(common.connect(repo/"data/lab.db")) as db:
                    db.execute("BEGIN");pair=latest(db,day,clock,svc)
                    s["status"]="WAIT_FRESH_QUOTE" if not pair else "OBSERVING"
                    if pair:
                        consume(sh,s,pair,now())
                        # A fresh mid-session install cannot reconstruct missed adaptive shifts.
                        if stamp(s["started_at"])>first:s["status"]="PARTIAL_SESSION_NO_NEW_ENTRIES"
                        elif first<=cut and started<=cut<=clock<cut+WINDOW and cut.isoformat() not in s["decisions"]:
                            result,reason=evaluate(s,db,repo,cut,pair,e,svc,sh,q)
                            if not result or not commit(s,result,cut,pair,now(),started,sh,svc):s["status"]=reason or "DEADLINE_OR_STALE"
            except (OSError,sqlite3.Error,KeyError,ValueError,TypeError,ArithmeticError,AttributeError) as exc:
                s["status"]="DATA_UNAVAILABLE:"+type(exc).__name__
        s["updated_at"]=now().isoformat();persist(path,s);sleep(2 if time(9,15)<=clock.time()<time(15,31) else 5)
def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--state-dir",type=Path,required=True);p.add_argument("--check",action="store_true");a=p.parse_args()
    repo=a.repo.resolve();root=a.state_dir.resolve();require(repo!=root and repo not in root.parents,"STATE_MUST_BE_OUTSIDE_REPO")
    for file,h in common.PINS.items():
        f=repo/"backend/market_lab"/file;require(f.is_file() and not f.is_symlink() and hashlib.sha256(f.read_bytes()).hexdigest()==h,"RUNTIME_PIN_MISMATCH:"+file)
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    with closing(common.connect(repo/"data/lab.db")) as db:
        require(db.execute("PRAGMA query_only").fetchone()[0]==1,"NOT_QUERY_ONLY");db.execute("SELECT id,recorded_at,snapshot,session_date FROM observations LIMIT 0")
    identity=hashlib.sha256(b"".join(x.read_bytes() for x in sorted(Path(__file__).resolve().parent.glob("*.py")))).hexdigest()
    print("D15_RUNTIME_READ_ONLY_PASS",identity,flush=True)
    if a.check:return
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (root/"worker.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);run(repo,root,identity,svc,sh,q)
if __name__=="__main__":main()
