"""Read-only live profile comparison. No broker, existing service, or native state writes."""
import hashlib
from collections import Counter, deque
import json
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import time

from market_lab.hilega_e08_independent_combined_v1 import ReviewLedger, LEDGER_NAME, local, require
from market_lab.hilega_e08_independent_combined_v1 import encode
from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_BLOCK_V1, BOUNDARY_DEFER_V2
from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import POLICY_ID, VERSION
import e08_independent_feed_tap as tap

ZERO="0"*64
MARKET="HILEGA_MARKET_EVIDENCE_V1"
MODES=(("legacy",False,"40/20"),("combined-40-20",True,"40/20"),("combined-20-20",True,"20/20"))
PRIMARY_MODE="HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
PRIMARY_MODELS=(("combined-20-20",True,"20/20"),)
SAMPLE_POLICY="FIRST_FRESH_SPOT_PER_DISTINCT_EXCHANGE_TIMESTAMP_V2"

def sha(v):return hashlib.sha256(encode(v).encode()).hexdigest()
def save(path, body):
    p=path.with_suffix(".tmp")
    p.write_text(json.dumps(body,indent=2,allow_nan=False)+"\n")
    os.replace(p,path)

class Tail:
    """Read committed complete lines only, incrementally verify each hash link."""
    def __init__(self,path,model,clock,limit):
        self.path=Path(path);self.model=model;self.clock=clock;self.limit=limit
        self.f=None;self.identity=None;self.seq=0;self.previous=ZERO;self.last=None

    def read(self,at,limit=256):
        if self.f is None:
            if not self.path.exists():return []
            fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW)
            self.f=os.fdopen(fd,"rb");s=os.fstat(fd);self.identity=(s.st_dev,s.st_ino)
        pos=self.f.tell();s=self.path.stat()
        require((s.st_dev,s.st_ino)==self.identity and pos<=s.st_size<=self.limit,"SOURCE_REPLACED_OR_SIZE_LIMIT")
        remaining=s.st_size-pos;out=[]
        for _ in range(limit):
            if not remaining:break
            start=self.f.tell()
            raw=self.f.readline(min(remaining,8*1024*1024+1))
            require(raw and len(raw)<=8*1024*1024,"SOURCE_RECORD_LIMIT")
            if not raw.endswith(b"\n"):
                self.f.seek(start);break
            remaining-=len(raw)
            r=json.loads(raw);h=r["record_hash"];body={k:v for k,v in r.items() if k!="record_hash"}
            require(r["model"]==self.model and r["sequence"]==self.seq+1 and r["previous_hash"]==self.previous and sha(body)==h,"SOURCE_CHAIN_INVALID")
            t=local(r[self.clock]);require(t<=max(at,datetime.now(timezone.utc).astimezone(tap.IST)) and (self.last is None or t>=self.last),"SOURCE_CLOCK_INVALID")
            self.seq+=1;self.previous=h;self.last=t;out.append((t,r))
        return out

    def caught_up(self):
        return self.f is None or self.f.tell()==self.path.stat().st_size

    def close(self):
        if self.f:self.f.close()

class Candles:
    """Only completed candles and the next forming candle's open."""
    def __init__(self,day,db):
        self.start=local(day+"T09:15:00+05:30");self.end=local(day+"T15:30:00+05:30")
        self.next=self.start+timedelta(minutes=3)
        self.db=db;db.execute("CREATE TABLE refs(hash TEXT PRIMARY KEY, kind TEXT NOT NULL, response TEXT)")
        self.processes=0
    def ingest(self,row,at,ready):
        kind=row["kind"]
        if kind=="process_start":
            self.processes+=1
            return []
        if row["status"]!="OK" or kind not in ("underlying","option","warmup","contracts"):return []
        if row.get("response_ref") is not None:
            ref=self.db.execute("SELECT kind,response FROM refs WHERE hash=?",(row["response_ref"],)).fetchone()
            require(ref is not None,"UNSEEN_RESPONSE_REFERENCE")
            if kind!="underlying":return []
            require(ref[1] is not None,"NONUNDERLYING_RESPONSE_REFERENCE")
            response=json.loads(ref[1])
        else:
            response=row["response"];raw=encode(response)
            # Store only underlying payloads; remember other hashes for reference integrity.
            self.db.execute("INSERT INTO refs VALUES(?,?,?) ON CONFLICT(hash) DO UPDATE SET response=COALESCE(refs.response,excluded.response)",
                (hashlib.sha256(raw.encode()).hexdigest(),kind,raw if kind=="underlying" else None))
        if kind!="underlying" or self.next>self.end:return []
        clock=row["args"].get("now")
        if clock is None:return []
        observed=local(clock);acquired=local(row["acquired_utc"])
        if observed.date()!=self.start.date():return []
        require(observed<=acquired<=at,"CANDLE_CLOCK_INVALID")
        rows={}
        for r in response:
            t=local(r["timestamp"])
            if not self.start<=t<self.end or t>observed:continue
            require(t not in rows and t.second==0 and t.microsecond==0,"DUPLICATE_MINUTE")
            rows[t]=r
        out=[]
        while self.next<=self.end and self.next<=observed:
            b=self.next;required=[self.start+timedelta(minutes=i) for i in range(int((b-self.start).total_seconds()//60))]
            if b<self.end:required.append(b)
            if not all(t in rows for t in required):break
            mins=[dict(timestamp=t.isoformat(),**{k:rows[t][k] for k in (("open",) if t==b else ("open","high","low","close"))}) for t in required]
            out.append(dict(kind="BOUNDARY",boundary=b.isoformat(),source_as_of=observed.isoformat(),acquired_at=acquired.isoformat(),
                processed_at=at.isoformat(),recovered=acquired>=b+timedelta(minutes=3),feed_ready=ready,minutes=mins,
                source_evidence=dict(sequence=row["sequence"],record_hash=row["record_hash"])))
            self.next+=timedelta(minutes=3)
        return out

class Compare:
    def __init__(self,day,report,seed,*,ledger_factory=ReviewLedger,boundary_policy=BOUNDARY_BLOCK_V1,primary=False):
        require(type(primary) is bool,"INVALID_PRIMARY_SWITCH")
        require(not primary or boundary_policy==BOUNDARY_DEFER_V2,"PRIMARY_REQUIRES_DEFER_AND_RECHECK")
        self.primary=primary
        self.start=local(day+"T09:15:00+05:30");self.end=local(day+"T15:30:00+05:30")
        self.models={name:ledger_factory(report/name/LEDGER_NAME,day,seed,trailing_enabled=enabled,profile=profile,**({} if boundary_policy==BOUNDARY_BLOCK_V1 else {"boundary_policy":boundary_policy}))
                     for name,enabled,profile in (PRIMARY_MODELS if primary else MODES)}
        self.cont=tap.Continuity(day);self.spot_at=None;self.frame_at=None;self.connected=False;self.frame_count=0
        self.last_invalid=0;self.faults=0;self.fault_observations=0;self.coalesced_price_changes=0;self.accepted_samples=0
        # Diagnostic episodes are deliberately independent of strategy readiness.
        # Never clear tracker.block_reason or rebuild a trailing reference here.
        self.ever_caught_up_ready=False
        self.fault_episode_count=0;self.fault_episode=None
        self.fault_reason_counts=Counter();self.recent_fault_episodes=deque(maxlen=32)
        self.suppressed_duplicate_fault_events=0
    def emit(self,event,spot=False):
        for ledger in self.models.values():
            model=ledger.model
            if spot and (not model.tracker.position or model.tracker.block_reason):continue
            ledger.append(event)
    def fault(self,at,kind="DISCONNECT",*,reasons=("UNSPECIFIED_CONTINUITY_FAULT",)):
        # Preserve the original fail-closed transition for every unblocked
        # position, and every market process restart. Only deduplicate repeated
        # flat/already-blocked disconnects in the same unresolved episode.
        active=any(l.model.tracker.position and not l.model.tracker.block_reason
                   for l in self.models.values())
        transition=self.connected or active or kind=="RESTART"
        self.connected=False;self.spot_at=None;self.fault_observations+=1
        if not self.start<=at<=self.end:return
        self.fault_reason_counts.update(reasons)
        if self.fault_episode is None:
            self.fault_episode_count+=1
            self.fault_episode=dict(id=self.fault_episode_count,first_at=at.isoformat(),
                last_at=at.isoformat(),phase=("LIVE" if self.ever_caught_up_ready else "STARTUP_CATCHUP"),
                reasons=Counter(),observations=0,durable_events=0,
                active_unblocked_seen=False,recovered_at=None)
        episode=self.fault_episode
        episode["last_at"]=at.isoformat()
        episode["reasons"].update(reasons);episode["observations"]+=1
        episode["active_unblocked_seen"]|=active
        if transition:
            if active or kind!="DISCONNECT" or not episode["durable_events"]:
                # Keep the existing ledger input contract; reasons are exposed
                # in sample_policy, not added to historical strategy records.
                self.emit(dict(kind=kind,processed_at=at.isoformat()))
                self.faults+=1;episode["durable_events"]+=1
            else:self.suppressed_duplicate_fault_events+=1

    def finish_batch(self,at,caught_up):
        # Only an actual fresh distinct spot, still ready after the batch,
        # and completed input catch-up can end a diagnostic interruption.
        # STATUS frames, duplicates and reconnect indications alone cannot.
        if not caught_up or not self.ready(at):return
        self.ever_caught_up_ready=True
        if self.fault_episode is not None:
            episode=self.fault_episode
            episode["recovered_at"]=at.isoformat()
            self.recent_fault_episodes.append(episode)
            self.fault_episode=None

    def ready(self,at):
        return self.connected and self.spot_at is not None and self.frame_at is not None and 0<=(at-self.spot_at).total_seconds()<=5 and 0<=(at-self.frame_at).total_seconds()<=5
    def frame(self,r,at):
        f=r["frame"];tap.validate(tap.canonical(f),f["pid"],os.getuid())
        received=local(r["receiver_received_at"])
        old_exchange=self.cont.stats["last_spot_at"]
        flags=self.cont.observe(f,received)
        # The original raw capture semantics and proof are unchanged.
        if self.frame_count:require(flags==r["continuity_flags"],"CAPTURE_CONTINUITY_MISMATCH")
        self.frame_count+=1
        # Same exchange timestamp can represent several quote snapshots. Match
        # NativeE08: only the first fresh observation per distinct timestamp
        # enters the strategy. Never infer an exchange order inside a timestamp.
        # All other raw faults, clock checks and sequence checks remain binding.
        same_timestamp=(f["kind"]=="SPOT" and old_exchange is not None and
                        local(f["exchange_at"])==local(old_exchange))
        coalesced=(same_timestamp and flags==["CONFLICTING_DUPLICATE_SPOT"]
                   and r["continuity_flags"]==flags)
        reasons=[]
        if not 0<=(at-received).total_seconds()<=5:
            reasons.append("VALIDATOR_RECEIVER_CLOCK_INVALID" if at<received else "VALIDATOR_RECEIVER_LAG")
        if not f["connected"]:reasons.append("WEBSOCKET_DISCONNECTED")
        if (flags or r["continuity_flags"]) and not coalesced:
            reasons.extend("CAPTURE_"+flag for flag in sorted(set(flags+r["continuity_flags"])))
        if reasons:
            self.fault(at,reasons=tuple(reasons));return
        if coalesced:self.coalesced_price_changes+=1
        self.frame_at=received;self.connected=True
        if f["kind"]!="SPOT" or not self.start<=received<=self.end or at>=self.end:return
        exchange=local(f["exchange_at"]);callback=local(f["received_at"])
        reasons=[]
        if not 0<=(at-exchange).total_seconds()<=5:reasons.append("VALIDATOR_EXCHANGE_AGE_INVALID")
        if not 0<=(callback-exchange).total_seconds()<=5:reasons.append("PUBLISHER_EXCHANGE_AGE_INVALID")
        if reasons:
            self.fault(at,reasons=tuple(reasons));return
        # Even if a fault cleared readiness, a repeated timestamp may not
        # recreate a reference or make stale spot data look newly observed.
        if same_timestamp or self.cont.stats["last_spot_at"]==old_exchange:return
        if self.cont.stats["last_spot_at"] is None or local(self.cont.stats["last_spot_at"])!=exchange:
            self.fault(at,reasons=("CAPTURE_DISTINCT_SPOT_MISMATCH",));return
        self.spot_at=exchange;self.accepted_samples+=1
        self.emit(dict(kind="SPOT",instrument=f["instrument"],spot=f["spot"],exchange_at=exchange.isoformat(),
                       received_at=callback.isoformat(),processed_at=at.isoformat(),capture_record_hash=r["record_hash"]),spot=True)
    def sample_summary(self):
        return dict(policy=SAMPLE_POLICY,accepted_distinct_samples=self.accepted_samples,
                    coalesced_price_changes=self.coalesced_price_changes,fault_transitions=self.faults,
                    fault_observations=self.fault_observations,raw_continuity=self.cont.result(),
                    continuity_diagnostics=dict(version="E08_FAULT_EPISODES_V2",
                        episode_count=self.fault_episode_count,
                        suppressed_duplicate_fault_events=self.suppressed_duplicate_fault_events,
                        reason_counts=dict(self.fault_reason_counts),
                        current_episode=self.fault_episode,recent_episodes=list(self.recent_fault_episodes),
                        tracker_recovery_enabled=False))
    def heartbeat(self,at):
        if self.start<=at<=self.end:
            for l in self.models.values():
                if l.model.tracker.position and not l.model.tracker.block_reason:
                    l.append(dict(kind="HEARTBEAT",processed_at=at.isoformat()))
    def status(self):
        result={}
        for name,l in self.models.items():
            s=l.status()
            s["closed_trades"]=len(s["trades"])
            s["net_modeled_nifty_points"]=round(sum(t["points"] for t in s["trades"]),2)
            s["e08_exits"]=sum("E08_SPOT_TRAILING" in t["exit_reasons"] for t in s["trades"])
            if self.primary:
                # Candle evidence is taken from the actual primary policy
                # engine, not from the protected baseline decision journal.
                s["decision_candles"]=[dict(checkpoint=a["decision_time"],
                    open=a["frame"]["open"],close=a["frame"]["close"],
                    owner_after=a["owner_after"]) for a in l.model.engine.audits]
            result[name]=s
        return result
    def close(self):
        for l in self.models.values():l.close()

def live(repo,report,day,capture,seed,*,boundary_policy=BOUNDARY_BLOCK_V1,primary=False):
    market=Tail(repo/"data/live-observation/hilega-directional-market-evidence-v1"/(day+".jsonl"),MARKET,"acquired_utc",1024**3)
    spots=Tail(capture/"spot-tape.jsonl",tap.MODEL,"receiver_received_at",tap.MAX_TAPE_BYTES)
    db=sqlite3.connect(report/"response-refs.sqlite3",isolation_level=None)
    candles=Candles(day,db);compare=Compare(day,report,seed,boundary_policy=boundary_policy,primary=primary)
    status_path=report/"STATUS.json";last_report=0.;last_heartbeat=0.
    safe=dict(observation_only=True,validation_only=True,broker_execution_enabled=False,existing_services_changed=False,
              native_owner_mutation=False,session=day,profiles=["20/20"] if primary else ["legacy","40/20","20/20"],full_session_verified=False)
    if primary:
        safe.update(strategy_mode=PRIMARY_MODE,strategy_id=POLICY_ID,strategy_version=VERSION,
                    primary_profile="20/20",entry_policy_unchanged=True,legacy_exits_retained=True)
    try:
        while True:
            at=datetime.now(timezone.utc).astimezone(tap.IST)
            if at>compare.end+timedelta(minutes=5):break
            batch=market.read(at)+spots.read(at)
            # Only observations visible at the current poll. Never replay an old
            # event as if it was acted upon at its original exchange timestamp.
            batch.sort(key=lambda row:(row[0],row[1]["model"]!=MARKET))
            health=json.loads((capture/"capture-status.json").read_text())
            require(health["session"]==day and health["capture_only"] is True and health["execution_enabled"] is False,"CAPTURE_SAFETY_CHANGED")
            if health["invalid_frames"]!=compare.last_invalid:
                compare.last_invalid=health["invalid_frames"];compare.fault(at,reasons=("CAPTURE_INVALID_FRAME_COUNTER_CHANGED",))
            if at<compare.end and (health["status"] not in ("WAITING_FOR_SESSION","CAPTURING") or
                                    (at-local(health["timestamp"])).total_seconds()>8):
                if compare.connected:compare.fault(at,reasons=("CAPTURE_HEARTBEAT_NOT_READY_OR_STALE",))
            # A partial file or a batch behind the tail cannot arm a new position.
            caught=market.caught_up() and spots.caught_up()
            for _,r in batch:
                current=datetime.now(timezone.utc).astimezone(tap.IST)
                if r["model"]==tap.MODEL:
                    compare.frame(r,current)
                else:
                    if r["kind"]=="process_start" and candles.processes:
                        compare.fault(current,"RESTART",reasons=("MARKET_EVIDENCE_PROCESS_RESTART",))
                    for event in candles.ingest(r,current,caught and compare.ready(current)):
                        compare.emit(event)
            compare.finish_batch(datetime.now(timezone.utc).astimezone(tap.IST),caught)
            if time.monotonic()-last_heartbeat>=1:
                compare.heartbeat(datetime.now(timezone.utc).astimezone(tap.IST));last_heartbeat=time.monotonic()
            if time.monotonic()-last_report>=2:
                save(status_path,dict(safe,status="WAITING_FOR_SESSION" if at<compare.start else "VALIDATING_ACTIVE_MODEL_EXITS",
                    timestamp=at.isoformat(),market_records=market.seq,spot_records=spots.seq,spot_ready=compare.ready(at),faults=compare.faults,sample_policy=compare.sample_summary(),models=compare.status()))
                last_report=time.monotonic()
            time.sleep(.25)
        proof=tap.verify_tape(capture/"spot-tape.jsonl",day)
        save(status_path,dict(safe,status="SESSION_REVIEW_COMPLETE",timestamp=datetime.now(timezone.utc).isoformat(),
            market_records=market.seq,spot_records=spots.seq,capture_proof=proof,sample_policy=compare.sample_summary(),models=compare.status(),
            all_boundaries_observed=candles.next>candles.end,
            spot_tape_continuity_verified=proof["qualified_for_continuous_replay"]))
    except BaseException as exc:
        save(status_path,dict(safe,status="VALIDATION_STOPPED_FAIL_CLOSED",failure=str(exc),timestamp=datetime.now(timezone.utc).isoformat()))
        raise
    finally:
        compare.close();market.close();spots.close();db.close()
