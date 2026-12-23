from market_lab.hilega_exclusive_closed_route_v1 import exclusive_source_guard
from datetime import time as _EntryTime
from zoneinfo import ZoneInfo as _EntryZone
"""Verified live strategy journal -> application-owned unsent preparation plans."""
import json
import fcntl
import os
from pathlib import Path
from dotenv import dotenv_values
from . import route,ensure_route,pending
from .pricing_preview import preview as pricing_preview
from .limit_candidate import build_candidate, fresh_plan
from .atomic_binding import source_transaction, bind_disabled_request
from market_lab.hilega_nifty_option_price_grid_v1 import PROFILE
from .evidence import FLAGS,Blocked,need,evaluate,validate,digest,day,aware,readonly
from market_lab.hilega_production_foundation.core import Service,encode
from market_lab.hilega_production_simulator_bridge_v1 import accepted,POLICY,VERSION
from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
from market_lab.hilega_verified_audit_snapshot_v1 import JournalError
from market_lab.hilega_production_bridge_health_v1 import source_timestamp


def configured_evidence():
    """No credentials or network reads unless this explicit route is opted in."""
    from market_lab.hilega_production_account_adapter_v1 import read_pin
    need(route()=='PREPARATION_ONLY','PREPARATION_ROUTE_REQUIRED')
    pin=read_pin(Path(os.getenv('HILEGA_PREPARATION_PIN_FILE',str(Path.home()/'hilega-private/upstox-account-pin.json'))))
    file=os.getenv('HILEGA_PREPARATION_EVIDENCE_FILE')
    if file:
        path=Path(file)
        need(path.is_file() and not path.is_symlink() and path.stat().st_size<=2_000_000,
             'PRIVATE_EVIDENCE_FILE_REQUIRED')
        need(path.stat().st_mode & 0o077 == 0,'EVIDENCE_FILE_MUST_BE_PRIVATE')
        return json.loads(path.read_text()),pin
    need(os.getenv('HILEGA_PREPARATION_CAPTURE_ON_SIGNAL','0')=='1','FRESH_EVIDENCE_PROVIDER_NOT_CONFIGURED')
    config=dotenv_values(Path(os.getenv('HILEGA_PREPARATION_ENV_FILE','.env')))
    def setting(name):
        shell=os.getenv(name);file=config.get(name)
        need(not(shell and file and shell!=file),'SHELL_ENV_FILE_TOKEN_CONFLICT')
        return shell or file
    primary=setting('HILEGA_PRODUCTION_BROKER_READ_TOKEN');secondary=setting('UPSTOX_ACCESS_TOKEN')
    token=(primary or secondary or '').strip()
    need(bool(token),'READ_TOKEN_MISSING')
    from .collect import capture
    return capture(token,pin),pin


def event_digest(event):
    return digest({k:v for k,v in event.items() if k not in {'source_sequence','source_record_hash'}})



def entry_clock_open(value):
    """Preparation entry window only; never an exit restriction."""
    need(value.tzinfo is not None and value.utcoffset() is not None,
         "AWARE_ENTRY_CLOCK_REQUIRED")
    local = value.astimezone(_EntryZone("Asia/Kolkata"))
    return _EntryTime(9, 15) <= local.time() < _EntryTime(14, 55)


class Source:
    """Consumes confirmed ENTRY only; no simulator or real order calls exist here."""
    def __init__(self,service,*,run_id,provider=None):
        need(type(service) is Service,'INSTALLED_CONTROLLER_SERVICE_REQUIRED')
        self.s=service;self.run_id=run_id;self.provider=provider or configured_evidence
        self.checkpoint=lambda stage:None
        self._audit_reader=VerifiedAuditReaderV22()
        self._verified_source_at=None
        with self.s.store.lock():
            need(route()=='PREPARATION_ONLY','PREPARATION_ROUTE_REQUIRED')
            ensure_route(self.s.store)
            with self.s.store.db() as db:
                db.executescript('''
                CREATE TABLE IF NOT EXISTS preparation_source(id INTEGER PRIMARY KEY,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_consumed(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_evidence(digest TEXT PRIMARY KEY,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_plans(id TEXT PRIMARY KEY,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_shadow_holds(id TEXT PRIMARY KEY,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_outbox(id TEXT PRIMARY KEY,data TEXT NOT NULL);
                ''')

    def _cursor(self,db,cursor):
        db.execute('INSERT OR REPLACE INTO preparation_source VALUES(1,?)',(encode(cursor),))

    def _audit(self,db,status,reasons,*,events=()):
        references = [
            dict(
                signal_id=event["id"],
                signal_at=event["event_at"],
                direction=event["direction"],
                source_sequence=event["source_sequence"],
                source_record_hash=event["source_record_hash"],
                event_fingerprint=event_digest(event),
            )
            for event in events
        ]
        db.execute(
            "INSERT INTO preparation_events(data) VALUES(?)",
            (encode(dict(
                status=status,reasons=sorted(set(reasons)),
                at=self.s.now().isoformat(),
                source_event_references=references,
                **FLAGS,
            )),),
        )

    def _block_record(self,events,cursor,reason):
        with self.s.store.lock(),self.s.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for event in events:
                fp=event_digest(event)
                old=db.execute('SELECT fingerprint FROM preparation_consumed WHERE id=?',(event['id'],)).fetchone()
                need(old is None or old[0]==fp,'CONFIRMED_EVENT_CONFLICT')
                db.execute('INSERT OR IGNORE INTO preparation_consumed VALUES(?,?)',(event['id'],fp))
            self._pause_in_transaction(db)
            self._audit(db,'BLOCKED',[reason],events=events);self._cursor(db,cursor)

    def _entry(self,event,cursor):
        with self.s.store.lock():
            ensure_route(self.s.store);c=self.s._session()
            fp=event_digest(event)
            with self.s.store.db() as db:
                old=db.execute('SELECT fingerprint FROM preparation_consumed WHERE id=?',(event['id'],)).fetchone()
            if old:
                need(old[0]==fp,'CONFIRMED_EVENT_CONFLICT')
                with self.s.store.db() as db:self._cursor(db,cursor)
                return
            now=self.s.now();signal=aware(event['event_at'])
            if c['mode']!='ARMED' or self.s.store.stop_state()['pending']:
                self._block_record_unlocked(event,cursor,'CONTROLLER_PAUSED_OR_STOP_PENDING');return
            if day(signal)!=day(now) or not 0<=(now-signal).total_seconds()<=60 or not c.get('resumed_at') or signal<=aware(c['resumed_at']):
                self._block_record_unlocked(event,cursor,'SIGNAL_STALE_FUTURE_OR_PRE_RESUME');return
            if not (entry_clock_open(now) and entry_clock_open(signal)):
                self._block_record_unlocked(
                    event,cursor,'ENTRY_CLOCK_WINDOW_CLOSED');return
            if pending(self.s.store):
                self._block_record_unlocked(event,cursor,'UNRESOLVED_PREPARATION');return
        # Slow GET evidence collection does not hold the controller flock; Pause
        # can be queued/applied while it runs. Admission is rechecked afterward.
        try:
            bundle,pin=self.provider()
        except Exception:
            self._block_record([event],cursor,'EVIDENCE_PROVIDER_UNAVAILABLE');return
        with self.s.store.lock():
            ensure_route(self.s.store)
            current=self.s._session()

            # PREPARATION_ONLY reconciliation is a local baseline, not broker proof.
            # Refresh only an expired, valid same-session baseline while the
            # original Resume remains authoritative. Every evidence gate below
            # still runs against the fresh signal and signed account snapshot.
            checked_at=self.s.now()
            if not entry_clock_open(checked_at):
                self._record_result_unlocked(
                    event,cursor,["ENTRY_CLOCK_WINDOW_CLOSED"])
                return
            previous=current.get("last_reconciled_at")
            if (current["mode"]=="ARMED" and current["version"]==c["version"]
                    and current.get("reconciled") is True and previous
                    and day(aware(previous))==day(checked_at)
                    and (checked_at-aware(previous)).total_seconds()>30):
                if not self.s._reconcile():
                    self._record_result_unlocked(
                        event,cursor,["PREPARATION_LOCAL_BASELINE_REFRESH_FAILED"])
                    return
                current=self.s._session()
            adapter_path=Path(os.getenv('HILEGA_PREPARATION_ADAPTER_DB','data/research/hilega-broker-adapter-closed/adapter.sqlite'))
            result=evaluate(bundle,pin,direction=event['direction'],as_of=self.s.now().isoformat(),
                controller_db=self.s.store.path,adapter_db=adapter_path,
                expected_version=c['version'],bridge_run_id=self.run_id,signal_at=event['event_at'])
            if result['status']!='READ_ONLY_PREFLIGHT_CHECKS_PASS':
                self._record_result_unlocked(event,cursor,result['reasons']);return
            priced=pricing_preview(bundle,pin,as_of=self.s.now().isoformat(),profile=PROFILE)
            plan=next(p for p in priced['plans'] if p['direction']==event['direction'])
            if not plan['evidence_checks_passed']:
                self._record_result_unlocked(event,cursor,plan['reasons']);return
            self.checkpoint('BEFORE_TRANSACTION')
            # Keep a read transaction on the local closed adapter through the
            # controller commit. This is not atomicity with the remote broker.
            with source_transaction(self.s.store,adapter_path) as (adapter,db):
                meta=adapter.execute('SELECT data FROM meta WHERE id=1').fetchone()
                need(meta is not None and json.loads(meta[0])==dict(scope=pin['scope'],mode='LIVE_CLOSED'),'ADAPTER_SCOPE_CHANGED_BEFORE_COMMIT')
                need(not any(adapter.execute('SELECT 1 FROM '+t+' LIMIT 1').fetchone() for t in ('requests','attempts','receipts')),'ADAPTER_ACTIVITY_CHANGED_BEFORE_COMMIT')
                latest=json.loads(db.execute('SELECT data FROM control WHERE id=1').fetchone()[0])
                stop=db.execute('SELECT generation,handled FROM sim_stop_state WHERE id=1').fetchone()
                need(latest==current and latest['version']==c['version'] and latest['mode']=='ARMED' and stop[0]==stop[1],
                     'CONTROL_CHANGED_OR_STOP_PENDING')
                need(not db.execute('SELECT 1 FROM preparation_plans LIMIT 1').fetchone(),'UNRESOLVED_PREPARATION')
                # Independently recheck all signed input freshness after DB waits.
                again=next(p for p in pricing_preview(bundle,pin,as_of=self.s.now().isoformat(),profile=PROFILE)['plans'] if p['direction']==event['direction'])
                need(again['evidence_checks_passed'] and all(again[k]==plan[k] for k in (
                    'bundle_fingerprint','cash_capture_fingerprint','contract_fingerprint','quote_fingerprint',
                    'instrument','quantity','proposed_cost_cents')), 'EVIDENCE_CHANGED_OR_STALE_BEFORE_COMMIT')
                plan=again
                now=self.s.now();self.s._check_fresh(latest)
                need(entry_clock_open(now),
                     "ENTRY_CLOCK_WINDOW_CLOSED_BEFORE_COMMIT")
                need(day(now)==latest['session_date'] and 0<=(now-signal).total_seconds()<=60,'SIGNAL_OR_SESSION_CHANGED_BEFORE_COMMIT')
                # Mutable local bridge evidence shares this transaction/DB.
                from market_lab.hilega_production_bridge_health_v1 import effective
                health=db.execute('SELECT data FROM sim_bridge_health WHERE id=1').fetchone()
                health=json.loads(health[0]) if health else None
                need(health is not None and health.get('run_id')==self.run_id and effective(health,now)['healthy'],
                     'BRIDGE_EVIDENCE_CHANGED_BEFORE_COMMIT')
                bound=dict(id=event['id'],signal_at=event['event_at'],direction=event['direction'],
                    source_sequence=event['source_sequence'],source_record_hash=event['source_record_hash'],
                    instrument=plan['instrument'],quantity=plan['quantity'],status='EVIDENCE_LINKED_UNSENT',
                    evidence=plan,account_scope=pin['scope'],created_at=now.isoformat(),**FLAGS)
                hold=dict(id=event['id'],held_cents=plan['proposed_cost_cents'],
                    evidence_mode='REAL_CASH_OBSERVED_SHADOW_ONLY',real_cash_reserved=False,**FLAGS)
                outbox=dict(id=event['id'],reservation_reference=event['id'],
                    bundle_fingerprint=plan['bundle_fingerprint'],instrument=plan['instrument'],quantity=plan['quantity'],
                    status='NON_EXECUTABLE_PRICING_POLICY_PENDING',request_body=None,**FLAGS)
                outbox["disabled_request_candidate"]=build_candidate(
                    bound,hold,outbox,bundle,pin,now=self.s.now(),
                    session_date=latest["session_date"],
                    fee_buffer_cents=10_000,profile=PROFILE)
                old_bundle=db.execute('SELECT data FROM preparation_evidence WHERE digest=?',(plan['bundle_fingerprint'],)).fetchone()
                need(old_bundle is None or json.loads(old_bundle[0])==bundle,'PERSISTED_EVIDENCE_CONFLICT')
                db.execute('INSERT OR IGNORE INTO preparation_evidence VALUES(?,?)',(plan['bundle_fingerprint'],encode(bundle)))
                db.execute('INSERT INTO preparation_plans VALUES(?,?)',(event['id'],encode(bound)))
                self.checkpoint('AFTER_PLAN_INSERT')
                db.execute('INSERT INTO preparation_shadow_holds VALUES(?,?)',(event['id'],encode(hold)))
                db.execute('INSERT INTO preparation_outbox VALUES(?,?)',(event['id'],encode(outbox)))
                if bind_disabled_request(db,bound,hold,outbox,bundle,pin,now=self.s.now()):
                    self.checkpoint('AFTER_ADAPTER_REQUEST_INSERT')
                db.execute('INSERT INTO preparation_consumed VALUES(?,?)',(event['id'],fp))
                latest.update(mode='PAUSED',version=latest['version']+1,reconciled=False,reason='APPLICATION_UNSENT_PREPARATION_REQUIRES_REVIEW')
                db.execute('UPDATE control SET data=? WHERE id=1',(encode(latest),))
                self._audit(db,'EVIDENCE_LINKED_UNSENT',['PRICING_POLICY_AND_REAL_RESERVATION_PENDING'],events=[event])
                self._cursor(db,cursor);self.checkpoint('BEFORE_COMMIT')
                final_now=self.s.now()
                need(entry_clock_open(final_now),
                     "ENTRY_CLOCK_WINDOW_CLOSED_BEFORE_COMMIT")
                final=fresh_plan(bundle,pin,event["direction"],final_now,PROFILE)
                need(all(final[k]==plan[k] for k in (
                    "bundle_fingerprint","cash_capture_fingerprint",
                    "contract_fingerprint","quote_fingerprint",
                    "instrument","quantity","proposed_cost_cents")),
                    "CANDIDATE_EVIDENCE_CHANGED_BEFORE_COMMIT")
                request_at=aware(outbox["disabled_request_candidate"]["draft"]["created_at"])
                need(0<=(final_now-request_at).total_seconds()<=10,
                     "CANDIDATE_STALE_BEFORE_COMMIT")
            self.checkpoint('AFTER_COMMIT')

    def _pause_in_transaction(self,db):
        c=json.loads(db.execute('SELECT data FROM control WHERE id=1').fetchone()[0])
        if c['mode']=='ARMED':
            c.update(mode='PAUSED',version=c['version']+1,reconciled=False,reason='APPLICATION_PREPARATION_BLOCKED_REQUIRES_EXPLICIT_RESUME')
            db.execute('UPDATE control SET data=? WHERE id=1',(encode(c),))

    def _block_record_unlocked(self,event,cursor,reason):
        self._record_result_unlocked(event,cursor,[reason])

    def _record_result_unlocked(self,event,cursor,reasons):
        with self.s.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT fingerprint FROM preparation_consumed WHERE id=?',(event['id'],)).fetchone()
            fp=event_digest(event);need(old is None or old[0]==fp,'CONFIRMED_EVENT_CONFLICT')
            db.execute('INSERT OR IGNORE INTO preparation_consumed VALUES(?,?)',(event['id'],fp))
            self._pause_in_transaction(db)
            self._audit(db,'BLOCKED',reasons,events=[event]);self._cursor(db,cursor)

    @exclusive_source_guard
    def run_source_once(self,path):
        fd=os.open(str(self.s.store.path)+'.preparation-source.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            try:return self._run_source_once(path)
            except Exception:
                with self.s.store.lock():self.s._block('APPLICATION_PREPARATION_SOURCE_REJECTED')
                raise
            finally:fcntl.flock(lock,fcntl.LOCK_UN)

    def _run_source_once(self,path):
        source=str(Path(path).resolve())
        reader=self._audit_reader
        try:
            batch=reader.scan(source)
        except JournalError as exc:
            raise Blocked(str(exc)) from None
        try:
            source_at=source_timestamp(batch.records,POLICY,VERSION)
            if self._verified_source_at is not None and (
                source_at is None or aware(source_at)<=aware(self._verified_source_at)
            ):
                source_at=self._verified_source_at
            result=self._consume_verified(batch,reader.cursor,source,source_at)
            # Do not acknowledge until the existing SQLite checkpoint has
            # successfully exited its transaction and matches the verified tip.
            with self.s.store.lock(),self.s.store.db() as db:
                saved=db.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()
                need(saved is not None and json.loads(saved[0])==dict(
                    path=source,sequence=batch.cursor.sequence,hash=batch.cursor.record_hash),
                    'SOURCE_DURABLE_CHECKPOINT_MISMATCH')
            reader.commit(batch)
            self._verified_source_at=source_at
            return result
        except BaseException:
            reader.discard(batch)
            raise

    def _consume_verified(self,batch,acknowledged,source,source_at):
        records=batch.records
        offset=acknowledged.sequence if acknowledged else 0
        with self.s.store.lock(),self.s.store.db() as db:
            previous=db.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()
            previous=json.loads(previous[0]) if previous else None
            if previous is None:
                need(acknowledged is None,'SOURCE_DURABLE_CHECKPOINT_MISSING')
                self._cursor(db,dict(path=source,sequence=batch.cursor.sequence,hash=batch.cursor.record_hash))
                return dict(status='BASELINED_WAIT_NEXT_CONFIRMED_SIGNAL',source_at=source_at,**FLAGS)
        need(previous['path']==source and offset<=previous['sequence']<=batch.cursor.sequence,
             'SOURCE_CHANGED_OR_TRUNCATED')
        if previous['sequence']==offset:
            expected=acknowledged.record_hash if acknowledged else None
        else:
            expected=records[previous['sequence']-offset-1]['record_hash']
        need(previous['hash']==expected,'SOURCE_PREFIX_REPLACED')
        for row in records[previous['sequence']-offset:]:
            cursor=dict(path=source,sequence=row['sequence'],hash=row['record_hash'])
            p=row.get('payload') or {};at=p.get('decision_timestamp') or p.get('cutoff_timestamp')
            relevant=p.get('policy_id')==POLICY and at and day(aware(at))==day(self.s.now())
            if relevant:
                need(p.get('strategy_version')==VERSION,'SOURCE_POLICY_OR_VERSION_MISMATCH')
                events=accepted(row)
            else:events=[]
            if any(e['role']=='EXIT' for e in events):
                from .exit_dispatch import dispatch_closed
                dispatch_closed(self,events,cursor,fingerprint=event_digest)
            elif events:self._entry(events[0],cursor)
            else:
                with self.s.store.lock(),self.s.store.db() as db:self._cursor(db,cursor)
        return dict(status='APPLICATION_PREPARATION_SOURCE_PROCESSED',source_at=source_at,**FLAGS)

    def poll(self):
        return dict(status='PREPARATION_ONLY_NO_BROKER_RECONCILIATION',**FLAGS)


