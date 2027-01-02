"""Read-only MRPE projection companion: PCR features, not gates or orders."""
import argparse
from collections import Counter
from datetime import datetime,time,timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time as clock
from zoneinfo import ZoneInfo

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_mrpe_three_strike_pcr_v1 as pcr
from research_nifty_oi_mrpe_three_strike_pcr_v1 import core,audit,candidate,need

MODEL="NIFTY_MRPE_PCR_COMPANION_V1"
SOURCE="NIFTY_MRPE_FORWARD_V1"
PIN="0facb5cf91500941e038a3ae5b92f57999301a262c0b01fb6a2ca14daf5e02d5"
IST=ZoneInfo("Asia/Kolkata")
MIN_DAY="2027-01-04"
HORIZONS=candidate.HORIZONS
MAX_BYTES=32*1024*1024
def now():return datetime.now(IST)
def stamp(s):return candidate.stamp(s).astimezone(IST)
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def verify():
    need(hashlib.sha256(Path(pcr.__file__).read_bytes()).hexdigest()==PIN,"PCR_REFERENCE_PIN")
    pcr.verify()
def load(path):
    need(path.is_file() and not path.is_symlink() and path.stat().st_size<=MAX_BYTES,"INVALID_STATE_FILE")
    with path.open("rb") as f:
        data=f.read(MAX_BYTES+1)
    need(len(data)<=MAX_BYTES,"STATE_TOO_LARGE")
    return json.loads(data)
def atomic(path,s):
    tmp=path.with_suffix(".tmp")
    need(not tmp.is_symlink() and not path.is_symlink(),"STATE_SYMLINK")
    with tmp.open("w") as f:
        json.dump(s,f,allow_nan=False,separators=(",",":"));f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
def source_code_hash():return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
def new(day,at):
    return dict(model=MODEL,session=day,observation_only=True,broker_execution_enabled=False,
                lifecycle_gate_enabled=False,companion_identity=source_code_hash(),source_identity=None,base=None,seen={},events={},
                started_at=at.isoformat(),updated_at=at.isoformat(),status="STARTING",errors=0,restarts=0)
def restore(path,day,at):
    if not path.exists():return new(day,at)
    s=load(path)
    need((s.get("model"),s.get("session"),s.get("observation_only"),s.get("broker_execution_enabled"),
          s.get("lifecycle_gate_enabled"))==(MODEL,day,True,False,False),"COMPANION_STATE_IDENTITY")
    need(s.get("companion_identity")==source_code_hash(),"COMPANION_CODE_CHANGED")
    s["restarts"]+=1
    return s

def source_rows(source,day,at,cricket):
    need(source.get("model")==SOURCE and source.get("session")==day and
         source.get("observation_only") is True and source.get("broker_execution_enabled") is False,"SOURCE_BOUNDARY")
    ident=source["identity"]
    need(isinstance(ident,str) and re.fullmatch("[0-9a-f]{64}",ident),"SOURCE_IDENTITY")
    updated=stamp(source["updated_at"])
    need(updated.date().isoformat()==day and updated<=at,"SOURCE_TIME")
    raw=source["rows"];decisions=source["decisions"];base=source["base"]
    need(isinstance(raw,list) and len(raw)<=125 and isinstance(decisions,dict),"SOURCE_ROWS")
    need(not raw or (core.num(base) and base%100==0),"SOURCE_BASE")
    rows=[];previous=None
    for r in raw:
        t,avail,recv=stamp(r["time"]),stamp(r["available_at"]),stamp(r["quote_received_at"])
        d=decisions[r["time"]];decision=stamp(d["decision_at"])
        need(t.date().isoformat()==day and time(9,18)<=t.time()<=time(15,30) and t.minute%3==0 and t.second==0 and t.microsecond==0,
             "ROW_GRID")
        need(t<=recv<=avail<=decision<=updated and decision<t+timedelta(seconds=60) and (decision-recv).total_seconds()<=25,
             "SOURCE_CAUSALITY")
        need(d["status"]=="EVALUATED" and d["observation_id"]==r["observation_id"] and d["expiry"]==r["expiry"] and d["spot"]==r["quote_spot"],"SOURCE_DECISION_IDENTITY")
        need(core.num(r["quote_spot"]) and all(core.num(r["body"].get(k)) for k in ("open","high","low","close")),"ROW_VALUES")
        if previous:
            need(t>stamp(previous["time"]) and avail>stamp(previous["available_at"]) and r["observation_id"]>previous["observation_id"],"ROW_ORDER")
        row=dict(r,legs={float(k):v for k,v in r["legs"].items()});rows.append(row);previous=r
    run=core.run(rows,base,cricket,"V2D","PURE_OI") if rows else {"events":[],"attempts":0}
    need(run["events"]==source["events"] and run["attempts"]==source["attempts"],"MRPE_BASELINE_IDENTITY")
    return rows,run,updated

def candidates(rows,base,cricket,mp1):
    """Features evaluated only on prefix ending at each observed baseline event."""
    if not rows:return [],{}
    index={r["time"]:i for i,r in enumerate(rows)}
    tl,wall,_=audit.timeline(rows,base,cricket)
    tmap={stamp(r["time"]):r for r in tl}
    events=[];anchors={}
    def add(pattern,stage,anchor,e,direction,variant,life):
        i=index[e["time"]];a=rows[index[anchor["time"]]];r=rows[i]
        need(index[anchor["time"]]<=i,"FUTURE_ANCHOR")
        f=pcr.features(rows[max(0,i-3):i+1],a,pcr.freeze(a,base,anchor["wall"]),direction,base,cricket)
        local=f["local"]["OPEN_FIXED" if variant==pcr.VARIANTS[2] else "ACK_WALL"]
        events.append(dict(pattern=pattern,stage=stage,time=r["time"],available_at=r["available_at"],
            observation_id=r["observation_id"],expiry=r["expiry"],spot=r["quote_spot"],
            wall=e["wall"],anchor_wall=anchor["wall"],anchor_time=anchor["time"],direction=direction,
            variant=variant,pcr_state=f["states"][variant],pcr=local,lifecycle=life))
    for e in mp1["events"]:
        if e["event"]!="ACK":continue
        if e["stage"]==1:anchors[e["attempt"]]=e
        if e["stage"]==5:
            add("MP001-PCR-V2","ACK5",anchors[e["attempt"]],e,-1,pcr.VARIANTS[2],dict(attempt=e["attempt"]))
    # Baseline wall detector never gated. Only OPPOSED breakouts get a quality label.
    for s in candidate.replay(tl,wall)["sequences"]:
        if s["break_sign_state"]!="OPPOSED":continue
        e=dict(time=s["break_time"],wall=s["wall"])
        add("MP003-PCR-V5","BREAK",e,e,s["direction"],pcr.VARIANTS[5],
            dict(retest=s["retest"]["time"] if s["retest"] else None,
                 role_flip=s["role_flip"]["time"] if s["role_flip"] else None,
                 terminal_status=s["terminal_status"],break_net_lakh=s["break_net_lakh"]))
    return events,tmap

def event_key(e):return "|".join(str(e[k]) for k in ("pattern","stage","time","wall","direction","observation_id"))
def first_seen(row,d,at,started,source_updated,status):
    rec,decision,cut=stamp(row["quote_received_at"]),stamp(d["decision_at"]),stamp(row["time"])
    reason="ON_TIME"
    if decision<started:reason="BEFORE_PROCESS_START"
    elif status!="OBSERVING":reason="SOURCE_NOT_OBSERVING"
    elif (at-source_updated).total_seconds()>15:reason="SOURCE_STALE"
    elif at>=cut+timedelta(seconds=60) or (at-decision).total_seconds()>15 or (at-rec).total_seconds()>25:
        reason="DELIVERY_LATE"
    return dict(hash=digest(row),first_seen_at=at.isoformat(),source_decision_at=d["decision_at"],
                timely=reason=="ON_TIME",reason=reason)
def apply(s,source,at,started,cricket):
    rows,run,updated=source_rows(source,s["session"],at,cricket)
    if s["source_identity"] is not None:
        need(s["source_identity"]==source["identity"],"SOURCE_IDENTITY_CHANGED")
    if s["base"] is not None:need(s["base"]==source["base"],"OPENING_BASE_CHANGED")
    raw=source["rows"];by={r["time"]:r for r in raw}
    need(all(k in by and v["hash"]==digest(by[k]) and v["source_decision_at"]==source["decisions"][k]["decision_at"] for k,v in s["seen"].items()),"SOURCE_HISTORY_REWRITTEN")
    pending=[r for r in raw if r["time"] not in s["seen"]]
    for r in pending:
        # Older missed rows are context only; don't backdate live recognition.
        s["seen"][r["time"]]=first_seen(r,source["decisions"][r["time"]],at,started,updated,source["status"])
    events,tmap=candidates(rows,source["base"],cricket,run)
    keys={event_key(e) for e in events}
    need(set(s["events"])<=keys,"SOURCE_EVENT_HISTORY_REWRITTEN")
    for e in events:
        key=event_key(e);seen=s["seen"][e["time"]]
        old=s["events"].get(key)
        if old:
            need(all(old[k]==e[k] for k in e if k!="lifecycle"),"FEATURE_HISTORY_REWRITTEN")
            old["lifecycle"]=e["lifecycle"]
        else:
            # Admission follows actual observation time. First-seen timestamp
            # remains immutable, including on restart and later outcomes.
            s["events"][key]=dict(e,observed_at=seen["first_seen_at"],
                source_decision_at=seen["source_decision_at"],timely=seen["timely"],
                delivery_reason=seen["reason"],outcomes={})
        r=s["events"][key]
        t=stamp(r["time"])
        for h in HORIZONS:
            hkey=str(h)
            if hkey in r["outcomes"] and r["outcomes"][hkey]["status"]!="PENDING":continue
            if not r["timely"]:
                r["outcomes"][hkey]={"status":"NOT_FORWARD_OBSERVED"};continue
            end=t+timedelta(minutes=h)
            if end.time()>time(15,30):
                r["outcomes"][hkey]={"status":"INCOMPLETE","reason":"BEYOND_SESSION_CLOSE"};continue
            if at<end+timedelta(seconds=60) and end not in tmap:
                r["outcomes"][hkey]={"status":"PENDING"};continue
            # Require each later row to have been seen on time, not merely
            # backfilled into an archive after the observer was unavailable.
            good={k:v for k,v in tmap.items() if s["seen"][v["time"]]["timely"]}
            r["outcomes"][hkey]=candidate.forward(good,t,r["expiry"],r["spot"],r["direction"],h)
    s.update(source_identity=source["identity"],base=source["base"],source_updated_at=source["updated_at"],
             source_status=source["status"],status="OBSERVING" if source["status"]=="OBSERVING" and (at-updated).total_seconds()<=15 else "SOURCE_NOT_FRESH")
    s["counts"]=dict(Counter(e["pattern"]+"|"+("TIMELY" if e["timely"] else "MISSED")+"|"+e["pcr_state"] for e in s["events"].values()))
    s["timely_rows"]=sum(v["timely"] for v in s["seen"].values())

def self_test():
    t=stamp("2027-01-04T10:00:00+05:30")
    r=dict(time=t.isoformat(),quote_received_at=(t+timedelta(seconds=5)).isoformat())
    d=dict(decision_at=(t+timedelta(seconds=7)).isoformat())
    seen=first_seen(r,d,t+timedelta(seconds=8),t-timedelta(seconds=1),t+timedelta(seconds=7),"OBSERVING")
    need(seen["timely"],"ON_TIME")
    need(not first_seen(r,d,t+timedelta(seconds=8),t+timedelta(seconds=8),t+timedelta(seconds=7),"OBSERVING")["timely"],"NO_BACKDATE")
    need(not first_seen(r,d,t+timedelta(seconds=35),t,t+timedelta(seconds=34),"OBSERVING")["timely"],"LATE_QUOTE")
    pcr.self_test()
    # Synthetic source projection follows original ACK5; no source mutation.
    path=[140,140,140,155,145,140,95,90,89]
    raw=[];decs={}
    for i,c in enumerate(path):
        at=t+i*core.STEP;ts=at.isoformat()
        row=dict(time=ts,available_at=ts,quote_received_at=ts,observation_id=i,expiry="2027-01-05",
                 quote_spot=c,body=dict(open=c+2,high=99 if i>=7 else c+2,low=c-2,close=c),
                 legs={str(k):dict(keys=[f"C{k}",f"P{k}"],call_oi=3_000_000,put_oi=2_600_000-50_000*i,call_chg=0,put_chg=0) for k in (100,150,200)})
        raw.append(row);decs[ts]=dict(decision_at=ts,status="EVALUATED",observation_id=i,expiry=row["expiry"],spot=c)
    s=new("2027-01-04",t)
    for i in range(len(raw)):
        rs=raw[:i+1];decoded=[dict(r,legs={float(k):v for k,v in r["legs"].items()}) for r in rs]
        run=core.run(decoded,100,lambda _:None,"V2D","PURE_OI")
        at=stamp(rs[-1]["time"])
        source=dict(model=SOURCE,session=s["session"],identity="a"*64,observation_only=True,
            broker_execution_enabled=False,updated_at=at.isoformat(),status="OBSERVING",base=100,
            rows=rs,decisions={r["time"]:decs[r["time"]] for r in rs},events=run["events"],attempts=run["attempts"])
        before=digest(source);apply(s,source,at+timedelta(seconds=1),t,lambda _:None)
        need(digest(source)==before,"SOURCE_MUTATION")
    e=[x for x in s["events"].values() if x["pattern"]=="MP001-PCR-V2"]
    need(len(e)==1 and e[0]["pcr_state"]=="PASS" and e[0]["timely"] and e[0]["outcomes"]["3"]["status"]=="COMPLETE","ACK5_OBSERVATION")
    copy=json.loads(json.dumps(s))
    apply(copy,source,at+timedelta(seconds=2),at+timedelta(seconds=1),lambda _:None)
    need(copy["events"]==s["events"],"RESTART_DEDUP")
    # A genuinely opposed wall break with positive PCR momentum. Lifecycle
    # may reach retest/role flip later; never changes the original label.
    xs=[]
    for i,c in enumerate((140,140,140,140,155,160,165,170)):
        at=t+i*core.STEP;opening=140 if i==4 else 152 if i==5 else c-2
        xs.append(dict(time=at.isoformat(),available_at=at.isoformat(),quote_received_at=at.isoformat(),
            observation_id=i,expiry="2027-01-05",quote_spot=c,body=dict(open=opening,high=c+2,low=min(opening,c)-1,close=c),
            legs={float(k):dict(keys=[f"C{k}",f"P{k}"],call_oi=3_000_000,put_oi=1_500_000+100_000*i,
                               call_chg=100,put_chg=0) for k in (100,150,200)}))
    baseline={"events":[]}
    early,_=candidates(xs[:5],100,lambda _:None,baseline)
    later,_=candidates(xs,100,lambda _:None,baseline)
    need(len(early)==len(later)==1 and early[0]["pcr_state"]=="PASS" and early[0]["pattern"]=="MP003-PCR-V5","MP003_OPPOSED_BREAK_TEST")
    need(all(early[0][k]==later[0][k] for k in early[0] if k!="lifecycle"),"MP003_CAUSAL_LABEL_TEST")
    print("MRPE_PCR_COMPANION_SELF_TEST_PASS",flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test",action="store_true");ap.add_argument("--check",action="store_true")
    for k in ("repo","source-dir","state-dir"):ap.add_argument("--"+k,type=Path)
    a=ap.parse_args();verify();self_test()
    if a.self_test:return
    if not all((a.repo,a.source_dir,a.state_dir)):ap.error("repo, source-dir, state-dir required")
    repo=a.repo.resolve();source=a.source_dir.resolve();root=a.state_dir.resolve()
    need(source.is_dir() and not a.source_dir.is_symlink() and not a.state_dir.is_symlink(),"DIRECTORY_IDENTITY")
    need(root!=source and root not in source.parents and source not in root.parents and root!=repo and repo not in root.parents,"ISOLATION")
    deps=pcr.dependencies(repo);cricket=deps[1].cricket
    if a.check:
        files=sorted(source.glob("session_????-??-??.json"),reverse=True)
        checked=False
        for path in files[:14]:
            s=load(path)
            if not s.get("rows"):continue
            rows,run,_=source_rows(s,s["session"],now(),cricket)
            ev,_=candidates(rows,s["base"],cricket,run)
            print("MRPE_PCR_SOURCE_BASELINE_PASS",s["session"],len(rows),len(ev),flush=True)
            checked=True;break
        need(checked,"NO_NONEMPTY_SOURCE_SESSION_TO_VERIFY")
        print("MRPE_PCR_COMPANION_READ_ONLY_CHECK_PASS",flush=True);return
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    need(not (root/"worker.lock").is_symlink(),"LOCK_SYMLINK")
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        started=now();day=None;s=None
        while True:
            at=now();today=at.date().isoformat()
            if day!=today:
                day=today;dest=root/f"session_{day}.json";s=restore(dest,day,at)
            try:
                if day<MIN_DAY or at.weekday()>=5:s["status"]="OUTSIDE_FORWARD_COHORT"
                elif not time(9,15)<=at.time()<time(15,32):
                    s["status"]="OUTSIDE_SESSION"
                    if at.time()>=time(15,32):
                        for e in s["events"].values():
                            for k,v in e["outcomes"].items():
                                if v["status"]=="PENDING":e["outcomes"][k]={"status":"INCOMPLETE","reason":"SESSION_ENDED_WITHOUT_TIMELY_EVIDENCE"}
                else:
                    path=source/f"session_{day}.json"
                    if not path.exists():s["status"]="WAIT_SOURCE"
                    else:
                        # Commit only a complete, valid projection; failures don't
                        # contaminate the immutable event or seen ledger.
                        incoming=load(path)
                        working=json.loads(json.dumps(s))
                        apply(working,incoming,now(),started,cricket);s=working
                s.pop("last_error",None)
            except (ValueError,KeyError,TypeError,OSError,ArithmeticError) as exc:
                s.update(status="SOURCE_UNAVAILABLE",last_error=str(exc),errors=s["errors"]+1)
            s["updated_at"]=now().isoformat();atomic(dest,s)
            clock.sleep(2 if time(9,15)<=at.time()<time(15,32) and at.weekday()<5 else 10)
if __name__=="__main__":main()
