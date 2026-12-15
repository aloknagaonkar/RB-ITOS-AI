"""Optional GET/stream-only publisher hook. No order, native owner or ledger mutation."""
from datetime import datetime,timezone
from pathlib import Path
from .hilega_e08_spot_trailing_v1 import Store,Config,stamp,number
from .hilega_e08_native_observation_v1 import NativeObserver
SPOT="NSE_INDEX|Nifty 50"
class PublisherE08:
    def __init__(self,root,config=Config(True,"C")):
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        self.store=Store(root/"model.sqlite3");self.observer=NativeObserver(self.store,config)
        self.config=config
        # Recovery cannot reconstruct unseen extrema. Persist the block rather
        # than reinitialize or loosen the trail.
        with self.store.tx():
            for s in self.active():
                s["continuity_block"]="RESTART_GAP_NOT_RECONCILED";self.store.save(s)
    def active(self):
        import json
        return [s for (raw,) in self.store.db.execute("SELECT body FROM e08") if (s:=json.loads(raw))["phase"]!="CLOSED"]
    def block(self,reason):
        with self.store.tx():
            for s in self.active():
                s["continuity_block"]=reason;self.store.save(s)
    def audit(self,row,received):
        return self.observer.audit(row,received)
    def tick(self,feed,received):
        for s in self.active():
            if s.get("continuity_block"):continue
            ltpc=feed.get("ltpc") or (feed.get("fullFeed") or {}).get("indexFF",{}).get("ltpc")
            if not isinstance(ltpc,dict) or ltpc.get("ltt") is None or ltpc.get("ltp") is None:continue
            t=datetime.fromtimestamp(float(ltpc["ltt"])/1000,timezone.utc)
            if t<=stamp(s["last_at"]):continue
            if (t-stamp(s["last_at"])).total_seconds()>float(self.config.max_age_seconds):
                self.block("SPOT_OBSERVATION_GAP");continue
            self.observer.spot(s["position_id"],ltpc["ltp"],t,received)
    def close(self):self.store.close()
