"""Live observation adapter for the tested historical alignment + dual-exit policy."""
from copy import deepcopy
from ..hilega_candle_evidence_v1 import input_context, audit_fields
from datetime import datetime, timedelta, time
import json
from .hilega_v2_alignment_replay_v1 import cache_index, candles, aggregate_exact_3m
from .hilega_milega_strategy_v1 import SessionState
from .hilega_milega_bearish_strategy_v1 import BearishSessionState
from ..hilega_wma_gap_live_v2 import HilegaWmaGapLiveCoordinatorV2
from .hilega_v2_alignment_replay_v1 import (
    ExitFirstCanonical, WmaGapGate, dual_exit, direction, ENTRY_TYPES, EXIT_TYPES, decision_checkpoint,
)
from .hilega_milega_strategy_v1 import FiveMinuteBar, StrategyEvent
from ..domain import IST
from .hilega_opening_reference_v1 import capture_opening_reference, confirmation_reference
from .hilega_combined_policy_v1 import RULES, POLICY_ID, VERSION, PriceFrames, make_gate, advance_boundary, reset_pending
from .session import exact_rows, consume_minutes, session_close_price, is_boundary
from .warmup import load_warmup, warmup_bars
STRATEGY_ID = 'HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'


EVENT_CONTRACT_ID = "HILEGA_CONFIRMED_DIRECTIONAL_3M_V1"

def event_audit_detail(event):
    """Copy original event provenance; never infer a missing exit owner."""
    details = event.details or {}
    return dict(event_type=event.event_type,event_time=event.event_time.isoformat(),
        entry_time=event.entry_time.isoformat() if event.entry_time else None,
        entry_price=event.entry_price,price=event.price,points=event.points,
        exit_reason=event.exit_reason,policy_id=POLICY_ID,strategy_version=VERSION,
        qualified_signal_time=details.get('qualified_signal_time'),
        combined_entry=deepcopy(details.get('combined_entry')),
        native_trade_id=details.get('native_trade_id'),route_name=details.get('route_name'),
        exit_policy_owner=details.get('exit_policy_owner'))

def cutoff_audit_context(gate):
    """Snapshot the matching strategy owner before close clears native state."""
    engine = getattr(gate, 'native_engine', None)
    active = getattr(engine, 'active', None)
    if not isinstance(active, dict):return {}
    side = {'BULLISH': 'CE', 'BEARISH': 'PE'}.get(gate.owner)
    if side is None or active.get('side') != side:return {}
    gate_active = gate.active or {}
    if active.get('entry_time') != (gate_active.get('time').isoformat() if gate_active.get('time') else None):return {}
    return deepcopy(dict(native_trade_id=active.get('trade_id'),
        route_name=active.get('route_name'),exit_policy_owner=active.get('exit_policy_owner')))

class HilegaAlignmentDualExitLiveCoordinator(HilegaWmaGapLiveCoordinatorV2):
    strategy_id = STRATEGY_ID
    decision_interval_minutes = 3
    _exact_rows = staticmethod(exact_rows)
    canonical_factory = ExitFirstCanonical
    gate_factory = WmaGapGate

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._reset_policy_session()

    def _consume(self, intraday, now, *, recovered):
        with input_context(self, intraday):
            from ..hilega_rsi_two_route_v1.native_inputs import consume
            return consume(self, intraday, now, recovered=recovered)

    def _audit(self, now, stage, status, payload=None, **kwargs):
        if stage in {
            "DIRECTIONAL_DECISION", "DIRECTIONAL_SESSION_CUTOFF",
            "COMBINED_PRICE_OBSERVATION", "COMBINED_THREE_MINUTE_EVALUATION",
        }:
            fields = audit_fields(self)
            if fields:
                payload = {**(payload or {}), **fields}
            payload = {**(payload or {}), 'event_contract_id': EVENT_CONTRACT_ID}
            if (stage == 'DIRECTIONAL_DECISION' and status == 'PROCESSED'
                    and not payload.get('reconstructed')
                    and any(name in ENTRY_TYPES for name in payload.get('accepted_events', ()))):
                # now is the modeled candle boundary, not wall-clock publication.
                payload['native_publish_started_at'] = datetime.now(IST).isoformat()
        return super()._audit(now, stage, status, payload, **kwargs)

    def _reset_policy_session(self):
        self.episode = {'BULLISH': False, 'BEARISH': False}
        self.warning_time = None
        self._manual_exit_seen = set()
        if not hasattr(self,'price_frames'):
            self.price_frames=PriceFrames();self.gate=make_gate(self.price_frames.frames)

    def _safe(self):
        return {**super()._safe(), 'model':'HILEGA_ALIGNMENT_DUAL_EXIT_LIVE_V1',
                'strategy_id':STRATEGY_ID, 'strategy_version':RULES['version'],
                'decision_interval_minutes':3,'indicator_timeframe':'3m','policy_id':POLICY_ID, 'entry_policy':RULES['setup'],
                'exit_policy':RULES['exit'], 'same_candle_exit_entry_enabled':True,
                'strategy_rules':RULES}

    def bootstrap(self, now):
        now=now.astimezone(IST)
        if self._bootstrapped_date==now.date():return {'status':'ALREADY_BOOTSTRAPPED'}
        # Verify recent exchange-session coverage before replaying any current minutes.
        # Recovery reads only historical candles into a dedicated verified cache.
        self.canonical=self.canonical_factory();self.price_frames=PriceFrames();self.gate=make_gate(self.price_frames.frames)
        self._last_minute=None;self._last_bar_ts=None;self._cutoff_done_date=None
        self._ce_last_update=self._pe_last_update=None
        from ..hilega_milega_option_shadow_lifecycle_v1 import HilegaMilegaOptionShadowLifecycleV1
        from ..hilega_milega_pe_option_shadow_lifecycle_v1 import HilegaMilegaPEOptionShadowLifecycleV1
        self.ce_shadow=HilegaMilegaOptionShadowLifecycleV1();self.pe_shadow=HilegaMilegaPEOptionShadowLifecycleV1()
        for store in (self._pending_ce_exits,self._pending_pe_exits,self._pending_ce_entries,self._pending_pe_entries,self._pending_ce_entry_exits,self._pending_pe_entry_exits):store.clear()
        warmup, coverage = load_warmup(cache_index(), now.date(), source=self.sources)
        warmup_sessions = len(warmup)
        from datetime import date
        for day, rows in warmup:
            for bar in warmup_bars(rows, date.fromisoformat(day)):
                self.canonical.on_bar(bar)
                self.price_frames.seed(bar)
        if not self.canonical.bullish.previous_indicators or not self.canonical.bullish.previous_indicators.ready:
            raise ValueError('ALIGNMENT_LIVE_LOCAL_WARMUP_NOT_READY')
        self._opening_reference = capture_opening_reference(self.canonical, now.date())
        self.canonical.bullish.session=SessionState(session_date=now.date())
        self.canonical.bearish.session=BearishSessionState(session_date=now.date())
        for engine in (self.canonical.bullish,self.canonical.bearish):
            engine.previous_indicators=None;engine.previous_bar=None
        self.canonical.trade_owner='NONE';self.canonical.session_date=now.date()
        self._reset_policy_session()
        self._consume(self.sources.nifty_intraday_1m(now=now),now,recovered=True)
        self._sync_view()
        restore=self._restore_audited_option_state(now=now,session_date=now.date())
        from ..hilega_manual_exit_strategy_v1 import after_bootstrap
        after_bootstrap(self,now)
        self._bootstrapped_date=now.date()
        self._audit(now,'DIRECTIONAL_LIVE_BOOTSTRAP','PASS',{
            'session_date':now.date().isoformat(),'trade_owner':self.gate.owner,
            'bullish_state':self.directional.bullish.session.name,'bearish_state':self.directional.bearish.session.name,
            'last_completed_bar':self._last_bar_ts.isoformat() if self._last_bar_ts else None,
            'reconstructed':True,'option_restore':restore,'warmup_sessions':warmup_sessions,
            'opening_reference_timestamp':self._opening_reference.bar_timestamp.isoformat() if self._opening_reference else None,
            'opening_reference_policy':'PRIOR_SESSION_FIRST_CANDLE_ONLY',
            'warmup_policy':coverage['policy'],'warmup_coverage':coverage})
        return {'status':'BOOTSTRAPPED'}

    def _audited_option_restore_plan(self, session_date):
        original=self.step_audit.read_all
        self.step_audit.read_all=lambda:[r for r in original() if (r.get('payload') or {}).get('strategy_version')==VERSION]
        try:return super()._audited_option_restore_plan(session_date)
        finally:self.step_audit.read_all=original

    def _advance(self, minute, bars, *, recovered):
        t=minute.timestamp.astimezone(IST);available=t+timedelta(minutes=1)
        from ..hilega_manual_exit_strategy_v1 import apply_manual_control
        manual_block=apply_manual_control(self,available,recovered=recovered)
        before=self.gate.owner
        bar=bars.get(t-timedelta(minutes=2)) if is_boundary(available) else None
        if bar is None:
            if not recovered:self._audit(available,'COMBINED_PRICE_OBSERVATION','PROCESSED',dict(decision_timestamp=available.isoformat(),nifty_close=float(minute.close),policy_id=POLICY_ID,strategy_version=VERSION,accepted_events=[]),checkpoint=t)
            self._last_minute=t
            return self._decision(available,before,[],'COMBINED_WAIT_COMPLETED_3M')
        reference=confirmation_reference(self.canonical.bullish.previous_indicators,getattr(self,'_opening_reference',None),t)
        result=advance_boundary(self.canonical,self.gate,bar,reference,self.price_frames,manual_block)
        canonical_decision=result['decision'];latest=result['current']
        entries=result['entries'];events=result['exits']+entries;checks=result['checks']
        setups=result['setups'];exit_validation=result['exit_validation'];pending_switches=result['pending_switches']
        self._last_bar_ts=bar.ts
        if exit_validation and exit_validation['rsi_opposite'] and self.warning_time is None:self.warning_time=available.isoformat()
        if entries:self.warning_time=None
        decision=self._decision(available,before,events,POLICY_ID)
        status='RECOVERED' if recovered else 'PROCESSED'
        if True:
            for check in checks:self._audit(available,'COMBINED_THREE_MINUTE_EVALUATION',status,check,checkpoint=t)
            self._audit(available,'DIRECTIONAL_DECISION',status,{
                **self._directional_decision_payload(bar or FiveMinuteBar(t,float(minute.open),float(minute.high),float(minute.low),float(minute.close),None),decision),
                'bar_timestamp':self._last_bar_ts.isoformat() if self._last_bar_ts else None,
                'minute_timestamp':t.isoformat(),'decision_timestamp':available.isoformat(),
                'minute_ohlcv':dict(open=float(minute.open),high=float(minute.high),low=float(minute.low),close=float(minute.close),volume=getattr(minute,'volume',None)),
                'nifty_close':float(minute.close),'wma_gap_checks':checks,'reconstructed':recovered,
                'policy_id':POLICY_ID,'strategy_version':VERSION,'strategy_rules':RULES,'decision_interval_minutes':3,'indicator_timeframe':'3m',
                'policy_events':result['policy_events'],'price_ema_frame':result['frame'],
                'pending_candidates':{k:v['available'].isoformat() for k,v in self.gate.pending.items()},
                'followup_reference':{k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in getattr(self.gate,'followup_signal',{}).items()} if getattr(self.gate,'followup_signal',None) else None,
                'opposite_confirmation':result.get('opposite_confirmation'),
                'setup_attempts':setups,'pending_switches':pending_switches,'exit_validation':exit_validation,'exit_warning_time':self.warning_time,
                'completed_5m_indicators':dict(rsi9=latest.rsi9,ema3=latest.ema3_rsi,wma21=latest.wma21_rsi) if latest else None,
                'five_minute_changes':dict(rsi9=latest.rsi9-reference.rsi9,ema3=latest.ema3_rsi-reference.ema3_rsi,wma21=latest.wma21_rsi-reference.wma21_rsi) if latest and reference else None,
                'canonical_setup_events':[e.event_type for e in canonical_decision.accepted_events] if canonical_decision else [],
                'canonical_suppressed_events':[e.event_type for e in canonical_decision.suppressed_events] if canonical_decision else [],
                'canonical_owner':self.gate.owner,
                'canonical_bullish_conditions':checks[0],
                'canonical_bearish_conditions':checks[1],
                'event_contract_id':EVENT_CONTRACT_ID,
                'event_details':[event_audit_detail(e) for e in events],
            },checkpoint=t)
        if not recovered:
            for event in events:
                if event.event_type in EXIT_TYPES:
                    self._close_option(direction=direction(event),now=available,exit_boundary=available,
                        exit_reason=event.exit_reason or event.event_type,audit=True)
            for event in entries:
                label=datetime.fromisoformat(event.details['wma_gap']['signal_timestamp'])
                qualified=event.details.get('qualified_signal_time')
                signal_bar=bars.get(datetime.fromisoformat(qualified)-timedelta(minutes=3)) if qualified else None
                signal_bar=signal_bar or bars.get(label) or (bars.get(self._last_bar_ts) if self._last_bar_ts else None)
                if signal_bar is None:raise ValueError('ENTRY_REFERENCE_BAR_UNAVAILABLE')
                self._start_option(direction=direction(event),now=available,bar=signal_bar,event=event,audit=True)
        self._last_minute=t
        return decision

    def process_cutoff(self, now, *, intraday):
        with input_context(self, intraday):
            return self._process_cutoff_from_rows(now, intraday=intraday)

    def _process_cutoff_from_rows(self, now, *, intraday):
        at=datetime.combine(now.date(),time(15,30),tzinfo=IST)
        if now<at or self._cutoff_done_date==now.date():return None
        price=session_close_price(intraday,at)
        if price is None:
            self._audit(now,'DIRECTIONAL_SESSION_CUTOFF','WAITING',dict(cutoff_timestamp=at.isoformat(),reason='EXACT_1529_CLOSE_UNAVAILABLE'))
            return None
        before=self.gate.owner;events=[]
        self._session_close_retry = None
        if before!='NONE':
            event=StrategyEvent('STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21' if before=='BULLISH'
                else 'STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21',at,None,'ACTIVE','IDLE',exit_reason='SESSION_END_1530',
                details=cutoff_audit_context(self.gate))
            closed=self.gate.close(event,at,price)
            if closed:events.append(closed)
        self.canonical.on_session_cutoff(at,price)
        self.gate.locked=True;reset_pending(self.gate)
        decision=self._decision(at,before,events,'SESSION_CUTOFF_NO_REENTRY')
        for event in events:self._close_option(direction=direction(event),now=now,exit_boundary=at,exit_reason=event.exit_reason,audit=True)
        self._audit(now,'DIRECTIONAL_SESSION_CUTOFF','PROCESSED',{
            'cutoff_timestamp':at.isoformat(),'decision_timestamp':at.isoformat(),
            'accepted_events':[e.event_type for e in events],
            'policy_id':POLICY_ID,'strategy_version':VERSION,
            'event_contract_id':EVENT_CONTRACT_ID,
            'event_details':[event_audit_detail(e) for e in events],
            'trade_owner_before':before,'trade_owner_after':self.gate.owner,'session_date':now.date().isoformat(),
            'bullish_state':self.directional.bullish.session.name,'bearish_state':self.directional.bearish.session.name,
            'bullish_armed':False,'bearish_armed':False,'last_completed_bar':self._last_bar_ts.isoformat() if self._last_bar_ts else None,
        })
        self._cutoff_done_date=now.date()
        return decision
