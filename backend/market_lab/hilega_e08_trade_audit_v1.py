"""Read-only trade audit projection from the actual E08 matched/combined ledgers.

No existing database is opened for writes. For the combined ledger, the tracker
alone is replayed in memory from its hash-verified recorded events. It never
recomputes entries or chooses exits for the strategy.
"""
from contextlib import contextmanager
from collections import deque
from threading import Condition
import logging
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from .hilega_e08_spot_trailing_v1 import stamp, profile_details, positive, REASON
from .hilega_e08_native_exit_candidate_v1 import NativeE08, BOUNDARY_BLOCK_V1, boundary_policy as validate_boundary_policy
from .hilega_e08_native_shadow_ledger_v1 import MODEL as MATCHED_MODEL, digest as matched_digest

MAX_EVENTS=150000
# Combined-only bounded historical scan accommodates the Dec 18 raw fault ledger.
MAX_COMBINED_EVENTS=300000
MAX_BYTES=256*1024*1024
MAX_TIMELINE=500
# One read-only, hash-verifying scan at a time. An immediate try-lock let
# repeated browser retries lose to the monitor or another reader. Admit a
# bounded FIFO queue instead; no parallel scans or unbounded request backlog.
class AuditReadSlot:
    def __init__(self, wait_seconds=12.0, max_waiters=2):
        self._condition=Condition()
        self._held=False
        self._queue=deque()
        self._wait_seconds=wait_seconds
        self._max_waiters=max_waiters

    def acquire(self, blocking=True):
        with self._condition:
            if not self._held and not self._queue:
                self._held=True
                return True
            if not blocking or len(self._queue)>=self._max_waiters:
                logging.getLogger(__name__).warning("E08_AUDIT_READER_QUEUE_FULL")
                return False
            ticket=object()
            self._queue.append(ticket)
            started=time.monotonic()
            deadline=started+self._wait_seconds
            try:
                while True:
                    left=deadline-time.monotonic()
                    if left<=0:
                        logging.getLogger(__name__).warning("E08_AUDIT_READER_WAIT_TIMEOUT")
                        return False
                    if not self._held and self._queue[0] is ticket:
                        self._queue.popleft()
                        self._held=True
                        logging.getLogger(__name__).info("E08_AUDIT_READER_ADMITTED wait_seconds=%.3f",time.monotonic()-started)
                        return True
                    self._condition.wait(left)
            finally:
                # Remove expired or interrupted requests so they cannot block
                # the following request. A successful admission already popped.
                if ticket in self._queue:
                    self._queue.remove(ticket)
                    self._condition.notify_all()

    def release(self):
        with self._condition:
            if not self._held:
                raise RuntimeError("AUDIT_READER_NOT_HELD")
            self._held=False
            self._condition.notify_all()

    def queued(self):
        with self._condition:
            return len(self._queue)

READ_SLOT=AuditReadSlot()
COMBINED_MODEL="HILEGA_E08_INDEPENDENT_COMBINED_REVIEW_V1"
COMBINED_APP_ID=0x45303843
SAFE=dict(observation_only=True,execution_enabled=False,broker_orders_sent=False)

def need(ok, reason):
    if not ok:raise ValueError(reason)

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

@contextmanager
def readonly(path):
    p=Path(path)
    need(p.is_absolute() and not any(x.is_symlink() for x in (p,*p.parents)) and p.is_file(),"AUDIT_DATABASE_UNAVAILABLE")
    need(READ_SLOT.acquire(),"AUDIT_READER_BUSY")
    c=None
    try:
        c=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=1)
        c.execute("PRAGMA query_only=ON");c.execute("BEGIN")
        # Limit request work even on an unexpectedly large session.
        deadline=time.monotonic()+8
        c.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
        yield c
    finally:
        # The slot must be released even if SQLite cleanup itself fails.
        try:
            if c is not None:c.close()
        finally:
            READ_SLOT.release()

def normalized(state, side, config, phase, block=None):
    state=state or {}
    active=state.get("active") is True
    ref=state.get("entry_spot")
    activation=None if ref is None else str(positive(ref)+Decimal(config["activation_points"])*(1 if side=="CE" else -1))
    return dict(phase=phase,armed=active,activation_level=activation,reference_spot=ref,reference_at=state.get("entry_spot_at"),
                current_spot=state.get("current_spot"),highest=state.get("highest"),lowest=state.get("lowest"),
                favourable_excursion=state.get("mfe"),adverse_excursion=state.get("mae"),trailing_stop=state.get("trail"),
                last_spot_at=state.get("last_at"),block_reason=block)

class Timeline:
    def __init__(self):
        self.first=[];self.recent=deque(maxlen=MAX_TIMELINE-10);self.count=0
    def add(self,kind,at,state,seq,*,exchange=None,reason=None):
        row=dict(sequence=seq,event=kind,processed_at=at,exchange_at=exchange,reason=reason,**state)
        self.count+=1
        if len(self.first)<10:self.first.append(row)
        else:self.recent.append(row)
    def result(self):
        return dict(timeline=self.first+list(self.recent),timeline_count=self.count,timeline_truncated=self.count>MAX_TIMELINE)

def changes(before,after):
    if before.get("reference_spot") is None and after.get("reference_spot") is not None:return "REFERENCE_CAPTURED"
    if not before.get("armed") and after.get("armed"):return "E08_ARMED"
    if before.get("trailing_stop")!=after.get("trailing_stop"):return "TRAIL_MOVED"
    return None

def matched_audit(path, position_id=None, entry_at=None, side=None):
    need(bool(position_id) != bool(entry_at),"EXACT_POSITION_OR_BOUNDARY_REQUIRED")
    if entry_at:need(side in ("CE","PE"),"SIDE_REQUIRED")
    if entry_at:entry_at=stamp(entry_at)
    with readonly(path) as db:
        positions={}
        pos_bytes=0
        for i,(pid,body) in enumerate(db.execute("SELECT id,body FROM positions"),1):
            pos_bytes+=len(body);need(i<=MAX_EVENTS and pos_bytes<=MAX_BYTES,"AUDIT_POSITION_RESOURCE_LIMIT")
            p=json.loads(body);need(pid==p["position_id"],"MATCHED_POSITION_ID_MISMATCH");positions[pid]=p
        ids=[pid for pid,p in positions.items() if (pid==position_id if position_id else
                 p["side"]==side and stamp(p["entry_at"])==entry_at)]
        need(len(ids)<=1,"AMBIGUOUS_NATIVE_TRADE")
        selected=ids[0] if ids else None
        latest={};prev=None;total=0;timeline=Timeline();last={};config=None;seq=0
        for expected,(n,body) in enumerate(db.execute("SELECT sequence,body FROM events ORDER BY sequence"),1):
            total+=len(body);need(expected<=MAX_EVENTS and total<=MAX_BYTES,"AUDIT_RESOURCE_LIMIT")
            row=json.loads(body);h=row.pop("record_hash")
            need(n==expected and row["sequence"]==n and row["model"]==MATCHED_MODEL and row["previous_hash"]==prev
                 and matched_digest(row)==h and row["position_id"]==row["position"]["position_id"],"MATCHED_AUDIT_CHAIN_INVALID")
            prev=h;pos=row["position"];latest[row["position_id"]]=pos
            if row["position_id"]!=selected:continue
            cfg=pos.get("e08_configuration") or profile_details("40/20")
            need(cfg==profile_details(cfg["profile"]) and (config is None or cfg==config),"MATCHED_PROFILE_CHANGED")
            config=cfg
            phase=pos["phase"];state=normalized(pos,pos["side"],config,phase,pos.get("continuity_block"))
            if "boundary_policy" in pos:
                state.update(boundary_policy=validate_boundary_policy(pos["boundary_policy"]),
                             boundary_deferred=pos.get("boundary_deferred"))
            event=row["event"];when=None;reason=None
            if event=="NATIVE_ENTRY":when=pos["bound_at"];reason=pos.get("continuity_block")
            elif event=="SPOT_OBSERVATION":
                event=changes(last,state);when=row.get("processed_at")
            elif event=="E08_MODELED_EXIT":when=row.get("processed_at") or pos.get("modeled_exit_timestamp");reason=pos.get("exit_reason")
            elif event in ("E08_BOUNDARY_DEFERRED","E08_BOUNDARY_RECHECK_CLEARED"):
                when=row.get("processed_at");reason=event
            elif event=="CONTINUITY_BLOCK":reason=row.get("reason") # older ledger stores no block event clock
            elif event=="BASELINE_EXIT":
                when=pos.get("baseline_exit_at");reason=pos.get("baseline_exit_reason")
                if phase=="INVALIDATED":event="E08_EXIT_INVALIDATED"
            if event:timeline.add(event,when,state,n,exchange=pos.get("last_at") if row["event"] in ("SPOT_OBSERVATION","E08_MODELED_EXIT","E08_BOUNDARY_DEFERRED","E08_BOUNDARY_RECHECK_CLEARED") else None,reason=reason)
            last=state;seq=n
        need(latest==positions,"MATCHED_POSITION_STATE_MISMATCH")
        if not selected:return dict(SAFE,status="NO_MATCHED_POSITION",source="NATIVE_MATCHED_RECORDED",timeline=[])
        p=positions[selected]
        return dict(SAFE,status="TRADE_AUDIT_AVAILABLE",source="NATIVE_MATCHED_RECORDED",trade_id=selected,side=p["side"],
                    entry_time=p["entry_at"],entry_price=p["native_entry_price"],configuration=config,state=last,
                    last_sequence=seq,chain_verified=True,modeled_exit_at=p.get("modeled_exit_timestamp"),modeled_exit_price=p.get("modeled_exit_price"),
                    exit_reason=p.get("exit_reason"),baseline_exit_reason=p.get("baseline_exit_reason"),baseline_open=p["baseline_open"],**timeline.result())

def combined_audit(path,session,trade_id):
    config=profile_details("20/20");tracker=NativeE08(enabled=True,profile="20/20")
    timeline=Timeline();owner=None;state={};phase=None;block=None;exit_at=None;exit_price=None;exit_reason=None;seq=0;last_at=None;boundary=None;policy=BOUNDARY_BLOCK_V1
    def current():
        s=normalized(tracker.store.get(trade_id),owner["side"],config,phase,block or tracker.block_reason)
        if policy!=BOUNDARY_BLOCK_V1:s.update(boundary_policy=policy,boundary_deferred=tracker.boundary_deferred)
        return s
    def expire(at):
        if not tracker.position or tracker.block_reason:return
        s=tracker.store.get(trade_id)
        if s is None and (at-stamp(tracker.position["bound_at"])).total_seconds()>15:tracker.block("NO_FRESH_SPOT_WITHIN_15_SECONDS")
        elif s and (at-stamp(s["last_at"])).total_seconds()>5:tracker.block("SPOT_OBSERVATION_GAP")
    try:
        with readonly(path) as db:
            need(db.execute("PRAGMA application_id").fetchone()[0]==COMBINED_APP_ID,"COMBINED_DATABASE_ID_INVALID")
            meta=json.loads(db.execute("SELECT value FROM review_meta WHERE id=1").fetchone()[0])
            need(meta["model"]==COMBINED_MODEL and meta["session"]==session and meta["trailing_enabled"] is True and
                 meta.get("e08_profile")=="20/20","COMBINED_PROFILE_MISMATCH")
            policy=validate_boundary_policy(meta.get("boundary_policy",BOUNDARY_BLOCK_V1))
            previous=digest(meta);total=0;done=False
            for expected,(n,body,h) in enumerate(db.execute("SELECT seq,body,hash FROM review_events ORDER BY seq"),1):
                total+=len(body);need(expected<=MAX_COMBINED_EVENTS and total<=MAX_BYTES,"AUDIT_RESOURCE_LIMIT")
                row=json.loads(body)
                need(n==expected and row["seq"]==n and row["previous_hash"]==previous and digest(row)==h,"COMBINED_AUDIT_CHAIN_INVALID")
                previous=h;e=row["input"];out=row["output"];at=stamp(e["processed_at"]);kind=e["kind"]
                need(last_at is None or at>=last_at,"COMBINED_AUDIT_CLOCK_REGRESSION");last_at=at
                if done:continue
                if kind=="BOUNDARY":boundary=stamp(e["boundary"])
                if owner is None:
                    if kind!="BOUNDARY":continue
                    entries=[x for x in out["decision"]["events"] if x["event"]=="ENTRY" and x.get("trade_id")==trade_id]
                    if not entries:continue
                    need(len(entries)==1,"COMBINED_DUPLICATE_OWNER")
                    x=entries[0];owner=dict(trade_id=trade_id,side=x["side"],entry_time=e["boundary"],entry_price=x["fill"])
                    if e["feed_ready"] is True:
                        tracker.bind(owner,at);phase="WAITING_REFERENCE"
                    else:phase="BLOCKED";block="FEED_NOT_READY_AT_ENTRY"
                    state=current();timeline.add("ENTRY",at.isoformat(),state,n,reason=block);seq=n;continue
                old=state
                if kind!="SPOT":expire(at)
                event=None;reason=None;exchange=None
                if kind=="SPOT":
                    need(e["instrument"]=="NSE_INDEX|Nifty 50","COMBINED_INSTRUMENT_MISMATCH")
                    ex=stamp(e["exchange_at"]);receipt=stamp(e["received_at"]);exchange=e["exchange_at"];req=None;boundary_event=None
                    if not tracker.position or tracker.block_reason:decision="NO_ARMED_OWNER"
                    elif not (0<=(receipt-ex).total_seconds()<=5 and 0<=(at-receipt).total_seconds()<=5):
                        tracker.block("SPOT_DELIVERY_NOT_FRESH");decision="BLOCKED"
                    else:
                        expire(at);req,boundary_event=tracker.tick_for_boundary(owner,spot=e["spot"],exchange_at=ex,received_at=at,
                                                                                boundary=boundary,policy=policy)
                        if req and out["decision"]=="E08_MODELED_EXIT":
                            t=out["trade"]
                            need(t["trade_id"]==trade_id and t["e08"]==vars(req) and REASON in t["exit_reasons"],"COMBINED_EXIT_EVIDENCE_MISMATCH")
                            decision="E08_MODELED_EXIT";phase="CLOSED";exit_at=t["exit_time"];exit_price=t["exit_price"];exit_reason=REASON
                            event=decision;reason=REASON;done=True
                            need(out.get("boundary_event")==boundary_event,"COMBINED_DEFERRED_RECHECK_DIVERGENCE")
                        elif req:
                            tracker.block("NATIVE_BOUNDARY_NOT_CURRENT_AT_TRIGGER");decision="BLOCKED"
                        else:
                            decision="BLOCKED" if tracker.block_reason else (boundary_event or "OBSERVED")
                            if boundary_event:event=boundary_event;reason=boundary_event
                    need(out["decision"]==decision,"COMBINED_TRAILING_REPLAY_DIVERGENCE")
                elif kind in ("RESTART","DISCONNECT","QUEUE_DROP"):
                    tracker.block({"RESTART":"PROCESS_RESTART","DISCONNECT":"SPOT_STREAM_DISCONNECTED","QUEUE_DROP":"SPOT_QUEUE_DROP"}[kind])
                elif kind=="MANUAL_RESET":
                    need(e["trade_id"]==trade_id,"COMBINED_MANUAL_OWNER_MISMATCH")
                    phase="ENDED_NO_FILL";exit_reason="MANUAL_EXIT";exit_at=at.isoformat();event="MANUAL_RESET";reason=exit_reason;done=True
                elif kind=="BOUNDARY":
                    events=out["decision"]["events"];exits=[x for x in events if x["event"]=="EXIT"]
                    if exits:
                        need(len(exits)==1 and exits[0]["side"]==owner["side"],"COMBINED_EXIT_OWNER_MISMATCH")
                        x=exits[0];phase="CLOSED";exit_at=e["boundary"];exit_price=x.get("fill");exit_reason="; ".join(x.get("reasons") or [x.get("reason") or "NATIVE_EXIT"])
                        event="LEGACY_EXIT";reason=exit_reason;done=True
                        tracker.boundary_deferred=None
                    else:need(not any(x["event"]=="ENTRY" for x in events),"COMBINED_OWNER_REPLACED_WITHOUT_EXIT")
                elif kind!="HEARTBEAT":raise ValueError("COMBINED_UNKNOWN_EVENT")
                if not done:
                    if tracker.block_reason:phase="BLOCKED"
                    elif current()["reference_spot"] is not None:phase="OPEN"
                state=current()
                if event is None and old.get("block_reason")!=state.get("block_reason"):event="CONTINUITY_BLOCK";reason=state.get("block_reason")
                if event is None:event=changes(old,state)
                if event:timeline.add(event,at.isoformat(),state,n,exchange=exchange,reason=reason)
                seq=n
        if owner is None:return dict(SAFE,status="NO_COMBINED_POSITION",source="COMBINED_VERIFIED_EVENT_REPLAY",timeline=[])
        return dict(SAFE,status="TRADE_AUDIT_AVAILABLE",source="COMBINED_VERIFIED_EVENT_REPLAY",trade_id=trade_id,side=owner["side"],
                    entry_time=owner["entry_time"],entry_price=owner["entry_price"],configuration=config,state=state,
                    last_sequence=seq,chain_verified=True,modeled_exit_at=exit_at,modeled_exit_price=exit_price,exit_reason=exit_reason,**timeline.result())
    finally:tracker.close()
