"""Optional GET/stream-only publisher hook. No order, native owner or ledger mutation."""
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import json
from pathlib import Path
from .hilega_e08_spot_trailing_v1 import Store,Config,stamp,number
from .hilega_e08_native_observation_v1 import NativeObserver
SPOT="NSE_INDEX|Nifty 50"
class PublisherE08:
    def __init__(self,root,config=Config(True,"C")):
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        self.store=Store(root/"model.sqlite3");self.observer=NativeObserver(self.store,config)
        self.config=config
        self.pending={}
        self.root=root
        # Recovery cannot reconstruct unseen extrema. Persist the block rather
        # than reinitialize or loosen the trail.
        with self.store.tx():
            for s in self.active():
                s["continuity_block"]="RESTART_GAP_NOT_RECONCILED";self.store.save(s)
    def active(self):
        import json
        return [s for (raw,) in self.store.db.execute("SELECT body FROM e08") if (s:=json.loads(raw))["phase"]!="CLOSED"]
    def block(self,reason):
        for pid in list(self.pending):
            self.pending.pop(pid);self.record("PENDING_CANCELLED",pid,reason)
        with self.store.tx():
            for s in self.active():
                s["continuity_block"]=reason;self.store.save(s)
    def record(self,event,pid,reason=None,**extra):
        with (self.root/"capture-events.jsonl").open("a") as f:
            f.write(json.dumps(dict(event=event,position_id=pid,reason=reason,**extra),sort_keys=True)+"\n")
    def queue_entry(self,side,ent,price,received):
        pid=self.observer.key(side,ent)
        seen=stamp(received); ent=stamp(ent)
        if self.store.get(pid) is not None or pid in self.pending:
            return dict(event="DUPLICATE_ENTRY_IGNORED",position_id=pid)
        if seen.astimezone(ZoneInfo("Asia/Kolkata")).date()!=ent.astimezone(ZoneInfo("Asia/Kolkata")).date() or not 0<=(seen-ent).total_seconds()<=90:
            self.record("ENTRY_REJECTED",pid,"NATIVE_SIGNAL_TOO_OLD",signal_at=ent.isoformat(),received_at=seen.isoformat())
            return dict(event="ENTRY_REJECTED",position_id=pid)
        self.pending[pid]=dict(side=side,signal_at=ent.isoformat(),signal_spot=str(number(price)),received_at=seen.isoformat())
        self.record("ENTRY_QUEUED",pid,signal_at=ent.isoformat(),received_at=seen.isoformat())
        return dict(event="ENTRY_QUEUED",position_id=pid)
    def cancel_entry(self,pid):
        if self.pending.pop(pid,None) is not None:self.record("PENDING_CANCELLED",pid,"NATIVE_EXIT_BEFORE_REFERENCE")
    def audit(self,row,received,handled=None):
        from .hilega_e08_native_exit_candidate_v1 import handoff_timing
        for timing in handoff_timing(row,received,handled):
            pid=self.observer.key(timing["side"],timing["signal_at"])
            self.record("ENTRY_HANDOFF_TIMING",pid,**timing)
        return self.observer.audit(row,received,entry_handler=self.queue_entry,exit_handler=self.cancel_entry)
    def tick(self,feed,received):
        at=stamp(received)
        ltpc=feed.get("ltpc") or (feed.get("fullFeed") or {}).get("indexFF",{}).get("ltpc")
        if not isinstance(ltpc,dict) or ltpc.get("ltt") is None or ltpc.get("ltp") is None:return
        t=datetime.fromtimestamp(float(ltpc["ltt"])/1000,timezone.utc)
        for pid,p in list(self.pending.items()):
            seen=stamp(p["received_at"])
            if (at-seen).total_seconds()>15:
                self.pending.pop(pid);self.record("ENTRY_REJECTED",pid,"NO_FRESH_SPOT_WITHIN_15_SECONDS");continue
            if t<seen or not 0<=(at-t).total_seconds()<=float(self.config.max_age_seconds):continue
            self.store.open(pid,p["side"],ltpc["ltp"],t,t,at,self.config,native_reference=p)
            self.pending.pop(pid)
            self.record("ENTRY_CAPTURED",pid,reference_at=t.isoformat(),spot=str(ltpc["ltp"]))
        for s in self.active():
            if s.get("continuity_block"):continue
            if t<=stamp(s["last_at"]):continue
            if (t-stamp(s["last_at"])).total_seconds()>float(self.config.max_age_seconds):
                self.block("SPOT_OBSERVATION_GAP");continue
            self.observer.spot(s["position_id"],ltpc["ltp"],t,received)
    def close(self):self.store.close()
