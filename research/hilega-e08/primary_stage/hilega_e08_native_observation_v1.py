"""E08 native Hilega model adapter. No broker transport. Never mutates live owner.
The chronological replay can explicitly replace the MODEL owner after a tick
exit. Live observations are advisory until the native exit lifecycle is wired.
"""
from datetime import timedelta
from .hilega_e08_spot_trailing_v1 import Config, REASON, Store, stamp, positive

VERSION = "rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional"
ENTRY = {"ENTRY_PATH1_ROUTE_A_CROSS_RSI50_ABOVE_WMA21":"CE",
         "ENTRY_BEARISH_ROUTE_B_STRUCTURAL":"PE"}
EXIT = {"STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21":"CE",
        "STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21":"PE"}
POLICY = "RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"

class NativeObserver:
    """Position key is native session + side + exact modeled entry timestamp.
    Do not call with an actual broker position. Caller must verify audit chain.
    """
    def __init__(self, store, config=Config()):
        self.store=store
        self.config=config
    def key(self,side,entry_at):
        return "NATIVE_MODEL:"+side+":"+stamp(entry_at).isoformat()
    def position(self,side,entry_at,entry_price,seen_at):
        pid=self.key(side,entry_at)
        old=self.store.get(pid)
        if old:
            if old["entry_spot"] != str(positive(entry_price)) and positive(old["entry_spot"]) != positive(entry_price):
                raise ValueError("NATIVE_ENTRY_REFERENCE_CHANGED")
            return pid
        # No backdating a reference from an old audit on restart. The exact
        # native model price is not a broker entry spot; label it explicitly.
        self.store.open(pid,side,entry_price,entry_at,entry_at,seen_at,self.config)
        return pid
    def audit(self,row,seen_at,*,entry_handler=None,exit_handler=None):
        p=row.get("payload") or {}
        if p.get("strategy_version")!=VERSION or p.get("policy_id")!=POLICY:
            return []
        if row.get("stage") not in ("DIRECTIONAL_DECISION","DIRECTIONAL_SESSION_CUTOFF") or row.get("status")!="PROCESSED" or p.get("reconstructed") is True:
            return []
        names=p.get("accepted_events",[])
        if not isinstance(names,list) or any(n not in ENTRY and n not in EXIT for n in names):
            raise ValueError("UNKNOWN_NATIVE_EVENT")
        if len(names)!=len(set(names)) or sum(n in ENTRY for n in names)>1 or sum(n in EXIT for n in names)>1:
            raise ValueError("AMBIGUOUS_NATIVE_EVENT")
        actions=[]
        for name in sorted(names,key=lambda n: n in ENTRY):
            ds=[d for d in p.get("event_details",[]) if d.get("event_type")==name]
            if len(ds)!=1:raise ValueError("NATIVE_EVENT_DETAIL_REQUIRED")
            d=ds[0]; at=stamp(d["event_time"])
            boundary=stamp(p.get("decision_timestamp") or p.get("cutoff_timestamp"))
            if at!=boundary or at>stamp(seen_at):raise ValueError("NATIVE_EVENT_TIME_INVALID")
            side=(ENTRY if name in ENTRY else EXIT)[name]
            ent=stamp(d["entry_time"]);pid=self.key(side,ent)
            if name in ENTRY:
                if ent!=at:raise ValueError("NATIVE_ENTRY_TIME_INVALID")
                if entry_handler is None:
                    self.position(side,ent,d["entry_price"],seen_at)
                    actions.append({"event":"MODEL_ENTRY","position_id":pid})
                else:
                    actions.append(entry_handler(side,ent,d["entry_price"],seen_at))
            else:
                if exit_handler is not None:exit_handler(pid)
                s=self.store.get(pid)
                if s is None:
                    actions.append({"event":"UNTRACKED_MODEL_EXIT","position_id":pid})
                    continue
                if s["phase"]!="CLOSED":
                    # Legacy closure itself is authoritative for the model;
                    # never turn a pending E08 observation into an actual fill.
                    if s["phase"]=="OPEN":
                        self.store.evaluate(pid,now=at,existing=[d.get("exit_reason") or "NATIVE_EXIT"])
                    if self.store.get(pid)["intent"] is not None:
                        self.store.confirm_closed(pid,at,remaining_quantity=0,confirmation_id="NATIVE_MODEL_EXIT:"+pid)
                    else:raise ValueError("NATIVE_EXIT_NOT_RECORDED")
                actions.append({"event":"MODEL_EXIT","position_id":pid,"native_reason":d.get("exit_reason")})
        return actions
    def spot(self,pid,price,exchange_at,received_at):
        return self.store.evaluate(pid,now=received_at,spot=price,spot_at=exchange_at)
    def view(self,pid):
        d=self.store.dashboard(pid)
        return None if d is None else dict(d,reference_basis="NATIVE_MODELED_ENTRY",observation_only=True,broker_orders_sent=False,actual_exit_timestamp=None,modeled_exit_timestamp=d["closed_at"])

def replay_engine(engine, bars, minutes, observations, config=Config(True,"C")):
    """Full chronological native engine replay with explicit timestamped spot.
    Native decisions precede spot observations at equal timestamps. E08
    triggers on a fresh sample; modeled exit uses next subsequent fresh sample.
    Legacy route-owned exits retain priority at a boundary. NIFTY points only.
    """
    if config.mode not in ("A","C"):raise ValueError("NATIVE_REPLAY_MODE_UNSUPPORTED")
    obs=list(observations)
    times=[stamp(o["exchange_at"]) for o in obs]
    if any(b<=a for a,b in zip(times,times[1:])):raise ValueError("OBSERVATION_ORDER_INVALID")
    if config.enabled and not obs:raise ValueError("EXPLICIT_SPOT_OBSERVATIONS_REQUIRED")
    store=Store(":memory:"); adapter=NativeObserver(store,config); idx=0; events=[]
    def pid_for(t):return adapter.key(t["side"],t["entry_time"])
    def tick(o):
        if engine.active is None:return
        t=engine.active;pid=pid_for(t)
        before=store.get(pid)
        r=adapter.spot(pid,o["spot"],o["exchange_at"],o["received_at"])
        if r["status"]!="FRESH":raise ValueError("REPLAY_SPOT_INVALID:"+r["status"])
        if r["intent"]:events.append(dict(event="E08_TRIGGER",**r["intent"]))
        if before["phase"]=="EXIT_PENDING" and before["intent"]["reason"]==REASON:
            at=stamp(o["exchange_at"])
            if at<=stamp(before["intent"]["trigger_at"]):return
            p=float(positive(o["spot"]));sign=1 if t["side"]=="CE" else -1
            d=store.dashboard(pid);points=sign*(p-t["entry_price"])
            t=dict(t,exit_time=at.isoformat(),exit_signal_time=before["intent"]["trigger_at"],exit_price=p,points=points,exit_reasons=[REASON],
                   exit_fill_basis="NEXT_FRESH_SPOT_OBSERVATION_MODELED",peak_positive_points=float(d["mfe"]),giveback_points=float(d["mfe"])-points,worst_unrealized_points=-float(d["mae"]),e08=d)
            engine.trades.append(t);engine.active=None
            store.confirm_closed(pid,at,remaining_quantity=0,confirmation_id="REPLAY_MODEL_EXIT:"+pid)
            events.append(dict(event="E08_EXIT",trade_id=t["trade_id"],at=at.isoformat(),price=p,reason=REASON))
    try:
        for bar in bars:
            boundary=stamp(bar["start"])+timedelta(minutes=3)
            while idx<len(obs) and times[idx]<boundary:
                if stamp(obs[idx]["received_at"])>=boundary and engine.active is not None:raise ValueError("OBSERVATION_ARRIVAL_CROSSES_DECISION_BOUNDARY")
                tick(obs[idx]);idx+=1
            prev=engine.active
            audit=engine.advance(bar,minutes)
            for ev in audit["events"]:
                if ev["event"]=="EXIT" and prev is not None:
                    pid=pid_for(prev);s=store.get(pid)
                    if s and s["phase"]!="CLOSED":
                        if s["phase"]=="OPEN":store.evaluate(pid,now=boundary,existing=["NATIVE_EXIT"])
                        store.confirm_closed(pid,boundary,remaining_quantity=0,confirmation_id="NATIVE_MODEL_EXIT:"+pid)
                elif ev["event"]=="ENTRY":
                    t=engine.active;adapter.position(t["side"],t["entry_time"],t["entry_price"],boundary)
            while idx<len(obs) and times[idx]==boundary:
                # Exact native modeled entry is already the reference; its
                # same-timestamp sample does not count as a subsequent tick.
                if engine.active and times[idx]>stamp(engine.active["entry_time"]):tick(obs[idx])
                idx+=1
        if engine.active is not None:raise ValueError("REPLAY_SESSION_NOT_CLOSED")
        return dict(engine.result(),e08_events=events,e08_configuration=config.mode,
                    e08_activation_points=float(config.activation), e08_trailing_distance_points=float(config.distance),
                    evidence_basis="EXPLICIT_TIMESTAMPED_SPOT_OBSERVATIONS",actual_option_fills=False)
    finally:store.close()

def build_native_replay(day,rows,warmup,observations,config=Config(True,"C")):
    """Use the unchanged current native Engine and exact reviewed session inputs."""
    from datetime import date
    from .hilega_rsi_two_route_v1.calendar import required_sessions,validate_rows,IST
    from .hilega_rsi_two_route_v1.data import bars
    from .hilega_rsi_two_route_v1.engine import Engine
    target=date.fromisoformat(day)
    needed=[str(d) for d in required_sessions(target)]
    if len(warmup)!=len(needed) or [d for d,_ in warmup]!=needed:raise ValueError("EXACT_RECENT_20_WARMUP_REQUIRED")
    seed=[b for d,rs in warmup for b in bars(validate_rows(rs,date.fromisoformat(d)),date.fromisoformat(d))]
    checked=validate_rows(rows,target)
    if config.enabled:
        times=[stamp(x["exchange_at"]).astimezone(IST) for x in observations]
        if not times or any(t.date()!=target for t in times):raise ValueError("TICK_SESSION_MISMATCH")
        start=stamp(checked[0]["timestamp"])
        end=stamp(checked[-1]["timestamp"])+timedelta(minutes=1)
        gap=float(config.max_age_seconds)
        if times[0]<start or times[-1]>=end or (times[0]-start).total_seconds()>gap or (end-times[-1]).total_seconds()>gap or any((b-a).total_seconds()>gap for a,b in zip(times,times[1:])):
            raise ValueError("RECORDED_SPOT_COVERAGE_INSUFFICIENT")
    return replay_engine(Engine(day,seed),bars(checked,target),checked,observations,config)
