"""Independent forward-only Row E reference/Row F model; no order interfaces.
The live adapter requires three completed exchange 1m bars in the recorded
HILEGA evidence. It never assumes a PCR-sampled wick is a verified body.
"""
from datetime import timedelta, time
from pathlib import Path
import fcntl, hashlib, json, math, os, tempfile
from . import nifty_three_strike_oi_service_v1 as svc
from . import nifty_oi_quadrant_v1 as q

MODEL="NIFTY_ROW_F_FORWARD_SHADOW_V1"
ROOT=svc.ROOT/"data/live-observation/nifty-three-strike-oi"
BATCH=256
BE30="row_f_be30_shadow"
BE30_ARM_POINTS=30.0

def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()

def atomic(path,obj):
    fd,tmp=tempfile.mkstemp(prefix=".row-f-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(canonical(obj)); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

class Evidence:
    """Incrementally authenticate the existing local evidence chain.
    Memory holds only a bounded set of recent underlying response references.
    Missing reference or broken chain => no verified entry.
    """
    def __init__(self,path):
        self.path=path; self.offset=0; self.seq=0; self.tip="0"*64
        self.refs={}; self.latest=None; self.identity=None; self.failed=False
    def refresh(self):
        if self.failed or not self.path.is_file():return
        with self.path.open("rb") as f:
            st=os.fstat(f.fileno()); ident=(st.st_dev,st.st_ino)
            if (self.identity is not None and self.identity!=ident) or st.st_size<self.offset:
                self.failed=True; return
            self.identity=ident;f.seek(self.offset)
            # Bounded work; catch up over several ticks after a restart.
            for _ in range(128):
                line=f.readline(4*1024*1024)
                if not line or not line.endswith(b"\n"):break
                try:
                    r=json.loads(line); digest=r.pop("record_hash")
                    if (r["model"]!="HILEGA_MARKET_EVIDENCE_V1" or r["sequence"]!=self.seq+1
                            or r["previous_hash"]!=self.tip
                            or hashlib.sha256(canonical(r)).hexdigest()!=digest):
                        raise ValueError("chain")
                    if r["kind"]=="underlying" and r["status"]=="OK":
                        if r.get("response_ref"):
                            value=self.refs.get(r["response_ref"])
                        else:
                            value=r.get("response")
                            self.refs[hashlib.sha256(canonical(value)).hexdigest()]=value
                            while len(self.refs)>8:self.refs.pop(next(iter(self.refs)))
                        self.latest=(q.stamp(r["acquired_utc"]),value)
                    self.seq+=1;self.tip=digest;self.offset=f.tell()
                except (ValueError,KeyError,TypeError):
                    self.failed=True;self.latest=None;return
            # A partially read chain cannot provide a current verified candle.
            self.caught_up=self.offset==st.st_size
    def body(self,cut,asof):
        if self.failed or not getattr(self,"caught_up",False) or not self.latest:return None
        acquired,rows=self.latest
        if not cut<=acquired<=asof or not isinstance(rows,list):return None
        periods=[cut-timedelta(minutes=i) for i in (3,2,1)]
        found={}
        try:
            for r in rows:
                t=q.stamp(r["timestamp"])
                if t in periods:
                    if t in found:return None
                    vals=[r[k] for k in ("open","high","low","close")]
                    if not all(q.number(v) and v>0 for v in vals):return None
                    o,h,l,c=vals
                    if not l<=min(o,c)<=max(o,c)<=h:return None
                    found[t]=r
            if len(found)!=3:return None
            return dict(open=found[periods[0]]["open"],close=found[periods[-1]]["close"],
                        candle_start=periods[0].isoformat(),candle_end=cut.isoformat(),
                        acquired_at=acquired.isoformat(),source="RECORDED_EXCHANGE_1M_BODY")
        except (ValueError,KeyError,TypeError):return None

def eligibility_reason(row,body):
    """Return None for eligibility, otherwise a stable diagnostic reason."""
    s=row.get("signal"); ri=row.get("recommendations",{}).get("ITM",{})
    bull=bool(s and s["direction"]=="BULLISH")
    pcr_reason=svc.row_e_pcr_reason(row.get("pcr"),bull)
    if pcr_reason:return pcr_reason
    if not s or ri.get("action") not in ("BUY CALL (CE)","BUY PUT (PE)"):return "recommendation_wait"
    wall=svc.wall_at(row,"support" if bull else "resistance")
    setup=ri.get("reason","").split(":")[0].strip()
    if setup not in ("Farsh Bounce","Chhat Rejection") or s["score"] not in (1,4,6):
        return "setup_or_signal"
    if not svc.row_e_entry_window(q.stamp(row["time"])):return "entry_window"
    distance=svc.row_e_wall_distance(wall.get("distance") if wall else None)
    if not q.number(distance) or distance > svc.ROW_E_MAX_WALL_DISTANCE:
        return "wall_distance"
    if not body or not (body["close"]>body["open"] if bull else body["close"]<body["open"]):return "candle_body"
    if not (q.number(ri.get("ltp")) and ri["ltp"]>0 and q.number(ri.get("stop")) and q.number(ri.get("target"))):
        return "contract_unavailable"
    return None


def eligible(row,body):
    return eligibility_reason(row,body) is None


def be30_state(state):
    # Additive, lazily migrated inside the existing atomically persisted state.
    # Never import already-open F positions; only fresh, subsequently accepted entries.
    return state.setdefault(BE30,dict(variant=BE30,observation_only=True,
        broker_execution_enabled=False,position=None,trades=[],decisions=[]))


def new(day):
    return dict(model=MODEL,session=day,cursor=0,last_slot=None,positions={"E":None,"F":None},
                trades=[],decisions=[],observation_only=True,broker_execution_enabled=False)

def enter(state,row,body,ev,at,id):
    cut=q.stamp(row["time"])
    slot=cut.isoformat()
    if state["last_slot"] is not None and q.stamp(state["last_slot"])>=cut:return
    state["last_slot"]=slot
    ri=row["recommendations"]["ITM"]
    reason=eligibility_reason(row,body)
    accepted=reason is None
    quadrant=ev["traded"]["quadrant"]
    statuses={}
    for v in ("E","F"):
        if state["positions"][v]:statuses[v]="ACTIVE"
        elif not accepted:statuses[v]="WAIT" if body else "UNAVAILABLE"
        elif v=="F" and q.gate(quadrant)!="PASS":statuses[v]=q.gate(quadrant)
        else:
            trade=dict(trade_id=f"{state['session']}-{v}-{id}",variant=v,side=ri["side"],
                       strike=ri["strike"],expiry=row["expiry"],entry_at=at.isoformat(),
                       entry_spot=row["spot"],entry_ltp=ri["ltp"],stop=ri["stop"],target=ri["target"],
                       observation_id=id,body=body,quadrants=ev)
            state["positions"][v]=trade;statuses[v]="ENTRY_MODELED"
    state["decisions"].append(dict(time=slot,observation_id=id,body=body,quadrants=ev,statuses=statuses,eligibility_reason=reason))
    overlay=be30_state(state)
    if overlay["position"]:
        status="ACTIVE"
    elif not accepted:
        status="WAIT" if body else "UNAVAILABLE"
    elif q.gate(quadrant)!="PASS":
        status=q.gate(quadrant)
    else:
        overlay["position"]=dict(trade_id=f"{state['session']}-{BE30}-{id}",variant=BE30,
            side=ri["side"],strike=ri["strike"],expiry=row["expiry"],entry_at=at.isoformat(),
            entry_spot=row["spot"],entry_ltp=ri["ltp"],stop=ri["stop"],target=ri["target"],
            observation_id=id,body=body,quadrants=ev,contract_key=ev["traded"].get("key"),be_armed=False,
            be_armed_at=None,last_spot_at=at.isoformat())
        status="ENTRY_MODELED"
    overlay["decisions"].append(dict(time=slot,observation_id=id,status=status,eligibility_reason=reason))

def be30_exit_price(snapshot,trade):
    """A captured premium can be available even if exit OI is missing."""
    keys=[c["key"] for c in snapshot.get("catalog",[]) if c.get("strike")==trade["strike"] and c.get("side")==trade["side"]]
    if len(keys)!=1 or (trade.get("contract_key") is not None and keys[0]!=trade["contract_key"]):return None
    prices=[v.get("ltp") for v in snapshot.get("quotes",[]) if v.get("key")==keys[0]]
    return prices[0] if len(prices)==1 and q.number(prices[0]) and prices[0]>0 else None


def consume_be30(state,id,at,snapshot):
    """Observe BE30 only; baseline positions/trades never share this object."""
    overlay=be30_state(state)
    t=overlay["position"]
    if not t or id<=t["observation_id"] or at<=q.stamp(t["entry_at"]):return
    if snapshot.get("expiry")!=t["expiry"]:return
    if snapshot.get("provider")!="upstox" or snapshot.get("underlying")!=svc.UNDERLYING:return
    try:
        observed=q.stamp(snapshot["received_at"])
        if not 0<=(at-observed).total_seconds()<=svc.MAX_AGE:return
        if observed<=q.stamp(t["last_spot_at"]):return
        spot,_=svc.unpack(snapshot)
    except (ValueError,KeyError,TypeError,AttributeError):
        # An invalid snapshot must not stall the original E/F cursor when
        # BE30 is the only open variant.
        return
    bull=t["side"]=="CE"
    favorable=spot-t["entry_spot"] if bull else t["entry_spot"]-spot
    t["last_spot_at"]=observed.isoformat()
    if not t["be_armed"] and favorable>=BE30_ARM_POINTS:
        t["be_armed"]=True
        t["be_armed_at"]=observed.isoformat()
    target=spot>=t["target"] if bull else spot<=t["target"]
    stop=spot<=t["stop"] if bull else spot>=t["stop"]
    be=t["be_armed"] and favorable<=0.0
    # Target -> armed breakeven -> original stop -> 15:15 time exit.
    # If a quote gaps through both stops, retain the actual observed exit price.
    reason=("TARGET" if target else "BREAKEVEN_30PT" if be else
            "STOP_LOSS" if stop else "EOD_1515" if at.astimezone(svc.IST).time()>=time(15,15) else None)
    if reason is None:return
    try:
        price=be30_exit_price(snapshot,t)
    except (KeyError,TypeError,AttributeError):
        price=None
    overlay["trades"].append(dict(t,exit_at=at.isoformat(),exit_observed_at=observed.isoformat(),
        exit_spot=spot,exit_ltp=price,exit_reason=reason,
        itm_pnl=round((price-t["entry_ltp"])*65,2) if price is not None else None))
    overlay["position"]=None


def consume(state,id,at,snapshot):
    """Observe actual captured option/spot samples for exits, no inferred option fills."""
    for v,t in state["positions"].items():
        if not t or id<=t["observation_id"] or at<=q.stamp(t["entry_at"]):continue
        if snapshot.get("expiry")!=t["expiry"]:continue
        if not 0<=(at-q.stamp(snapshot["received_at"])).total_seconds()<=120:continue
        spot,_=svc.unpack(snapshot);bull=t["side"]=="CE"
        target=spot>=t["target"] if bull else spot<=t["target"]
        stop=spot<=t["stop"] if bull else spot>=t["stop"]
        if not (target or stop or at.astimezone(svc.IST).time()>=time(15,15)):continue
        leg=q.leg(snapshot,t["strike"],t["side"])
        price=leg[1] if leg else None
        state["trades"].append(dict(t,exit_at=at.isoformat(),exit_spot=spot,exit_ltp=price,
            exit_reason="TARGET" if target else "STOP_LOSS" if stop else "EOD_1515",
            itm_pnl=round((price-t["entry_ltp"])*65,2) if price is not None else None))
        state["positions"][v]=None
    consume_be30(state,id,at,snapshot)
    state["cursor"]=id

class Shadow:
    """Single existing OI worker writes a dated independent state.
    No retroactive entries after a restart or stale/missed snapshot.
    """
    def __init__(self,root=ROOT):
        self.root=Path(root);self.day=None;self.evidence=None;self.attached_at=None
    def tick(self,engine,view,now):
        day=now.date().isoformat()
        if not svc.market_open(now):return
        self.root.mkdir(parents=True,exist_ok=True)
        path=self.root/f"row_f_shadow_{day}.json"
        with (self.root/"row_f_shadow.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            existing=path.exists()
            state=json.loads(path.read_text()) if existing else new(day)
            if (state["model"],state["session"],state["broker_execution_enabled"])!=(MODEL,day,False):
                raise ValueError("shadow state invalid")
            if self.day!=day:
                self.day=day;self.attached_at=now
                self.evidence=Evidence(svc.ROOT/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl")
            self.evidence.refresh()
            with engine.connect() as conn:
                query=conn.exec_driver_sql
                if not existing:
                    # Skip old intraday snapshots as entry opportunities on first attachment.
                    state["cursor"]=query("SELECT coalesce(max(id),0) FROM observations WHERE session_date=?",(day,)).scalar()
                records=query("""SELECT id,recorded_at,snapshot FROM observations
                   INDEXED BY ix_observations_session_date_id WHERE session_date=? AND id>?
                   ORDER BY id LIMIT ?""",(day,state["cursor"],BATCH)).fetchall()
                for id,ts,raw in records:
                    t=q.stamp(ts)
                    if t>now:break
                    snap=json.loads(raw)
                    if snap.get("provider")=="upstox" and snap.get("underlying")==svc.UNDERLYING:
                        consume(state,id,t,snap)
                    else:state["cursor"]=id
                row=view.get("latest") if view and view.get("status")=="AVAILABLE" else None
                # Capture entry only from a fresh new row, never from historical UI replay.
                if (row and len(records)<BATCH and row["observation_id"]==state["cursor"]
                        and 0<=(now-q.stamp(row["time"])).total_seconds()<=45
                        and q.stamp(row["observed_at"])>=self.attached_at
                        and 0<=(now-q.stamp(row["observed_at"])).total_seconds()<=45):
                    cut=q.stamp(row["time"])
                    # Only use candle data already acquired at the trigger observation.
                    body=self.evidence.body(cut,q.stamp(row["observed_at"]))
                    ev=row.get("quadrants")
                    if ev:
                        # No fill until actual row/verified candle both available.
                        enter(state,row,body,ev,q.stamp(row["observed_at"]),row["observation_id"])
            if not existing or records or state["decisions"]:
                # Avoid rewriting unchanged heartbeats.
                if not existing or canonical(state)!=path.read_bytes():atomic(path,state)

def read_state(day,root=ROOT):
    try:
        if svc.date.fromisoformat(day).isoformat()!=day:return None
        p=Path(root)/f"row_f_shadow_{day}.json"
        if not p.is_file() or p.is_symlink():return None
        s=json.loads(p.read_text())
        return s if s.get("model")==MODEL and s.get("session")==day and s.get("broker_execution_enabled") is False else None
    except (OSError,ValueError,TypeError):return None
