"""Combined native engine. Entry route permanently owns its exit policy."""
from copy import deepcopy
from datetime import datetime,timedelta
from .engine_core import Engine as CoreEngine
from .policy import evaluate_entry as current_entry
from . import old_policy_302 as old
from ..hilega_three_minute_v1.hilega_v2_alignment_replay_v1 import ExitFirstCanonical
from ..hilega_three_minute_v1.hilega_milega_strategy_v1 import FiveMinuteBar,SessionState
from ..hilega_three_minute_v1.hilega_milega_bearish_strategy_v1 import BearishSessionState
from ..hilega_three_minute_v1.hilega_opening_reference_v1 import capture_opening_reference,confirmation_reference

ROUTE='Old Hilega in-zone'

def zones(f):
    return [name for name,a,b in (
        ('EMA10_HIGH_EMA30_LOW',f['ema10_high'],f['ema30_low']),
        ('EMA10_LOW_EMA30_HIGH',f['ema10_low'],f['ema30_high'])) if min(a,b)<=f['close']<=max(a,b)]

def bar_object(b):
    return FiveMinuteBar(datetime.fromisoformat(b['start']),b['open'],b['high'],b['low'],b['close'],None)

class OldEntryStream:
    def __init__(self,day,warmup):
        self.c=ExitFirstCanonical();self.tracker=old.PriceFrames();self.gate=old.make_gate(self.tracker.frames,symmetric=True)
        for b in warmup:
            obj=bar_object(b);self.c.on_bar(obj);self.tracker.seed(obj)
        target=datetime.fromisoformat(day).date()
        self.opening=capture_opening_reference(self.c,target) if warmup else None
        self.c.bullish.session=SessionState(session_date=target)
        self.c.bearish.session=BearishSessionState(session_date=target)
        for e in (self.c.bullish,self.c.bearish):e.previous_indicators=None;e.previous_bar=None
        self.c.trade_owner='NONE';self.c.session_date=target
    def clear(self):old.reset_pending(self.gate)
    def step(self,bar,blocked=False):
        at=datetime.fromisoformat(bar['start'])+timedelta(minutes=3)
        self.gate.owner='NONE';self.gate.active=None
        ref=confirmation_reference(self.c.bullish.previous_indicators,self.opening,at-timedelta(minutes=1))
        return old._advance_standard(self.c,self.gate,bar_object(bar),ref,self.tracker,manual_block=blocked)

class Engine(CoreEngine):
    def __init__(self,day,warmup_bars=()):
        warmup_bars=list(warmup_bars)
        super().__init__(day,warmup_bars)
        self.old_warmup=deepcopy(warmup_bars);self.old_history=[];self.zone_frames={}
        self.old_stream=OldEntryStream(day,warmup_bars);self.old_context={};self.offers={}
    def clear_pending(self):
        self.old_stream.clear();self.offers={};self.old_history.append(dict(reset=True))
    def prepare_old(self,bar,frame,entry_block_reason):
        at=(datetime.fromisoformat(bar['start'])+timedelta(minutes=3)).isoformat()
        self.zone_frames[at]=deepcopy(frame)
        # Recovery suppresses entry permission without erasing causal setup history.
        reset_setup=bool(entry_block_reason) and entry_block_reason!='RECOVERY_WITHOUT_AUDITED_ENTRY'
        result=self.old_stream.step(bar,reset_setup)
        self.offers={};notes=[]
        for e in result['entries']:
            side='CE' if old.direction(e)=='BULLISH' else 'PE'
            evidence=deepcopy(e.details.get('combined_entry') or {});setup=evidence.get('signal_time')
            origin=self.zone_frames.get(setup)
            if setup and datetime.fromisoformat(setup)>datetime.fromisoformat(at):raise ValueError('FUTURE_SETUP')
            setup_strength=old.symmetric_strength(side,self.old_stream.tracker.frames.get(datetime.fromisoformat(setup)) if setup else None)
            confirmation_strength=old.symmetric_strength(side,result['frame'])
            eligible=bool(zones(frame) and origin and zones(origin) and setup_strength['passed'] and confirmation_strength['passed']) and not entry_block_reason
            note=dict(side=side,confirmed_at=at,setup_time=setup,entry_zones=zones(frame),setup_zones=zones(origin) if origin else [],eligible_in_zone=eligible,setup_strength=setup_strength,confirmation_strength=confirmation_strength,evidence=evidence)
            notes.append(note)
            if eligible:self.offers[side]=note
        self.old_context=dict(frame=deepcopy(result['frame']),fully_confirmed_old_bullish=any(old.direction(e)=='BULLISH' for e in result['entries']))
        self.old_audit=dict(confirmed_candidates=notes,checks=deepcopy(result['checks']),policy_events=deepcopy(result['policy_events']),old_frame=deepcopy(result['frame']))
        self.old_history.append(dict(bar=deepcopy(bar),frame=deepcopy(frame),blocked=entry_block_reason))
    def evaluate_entry(self,frame,side):
        ev=deepcopy(current_entry(frame,side));inside=zones(frame)
        if not inside:return ev
        offer=self.offers.get(side)
        ev['old_hilega_in_zone']=dict(zones=inside,confirmed=bool(offer),evidence=deepcopy(offer),audit=deepcopy(self.old_audit))
        ev['current_entry_checks_not_applicable']=True
        ev['selected_route']=ROUTE if offer else None
        ev['route_checks']={ROUTE:dict(old_setup_confirmed=bool(offer),entry_inside_zone=True)}
        ev['eligible_routes']={ROUTE:bool(offer)}
        ev['route_blockers']={ROUTE:[] if offer else ['OLD_HILEGA_IN_ZONE_NOT_CONFIRMED']}
        ev['blockers']=[] if offer else ['OLD_HILEGA_IN_ZONE_NOT_CONFIRMED']
        return ev
    def advance(self,bar,minutes,entry_block_reason=None):
        before=self.active.get('exit_policy_owner') if self.active else None
        audit=super().advance(bar,minutes,entry_block_reason)
        audit['old_hilega_audit']=deepcopy(self.old_audit);audit['exit_policy_owner_before']=before
        if self.active:
            t=self.active
            t['exit_policy_owner']='OLD_HILEGA_3_0_2' if t['route_name']==ROUTE else 'CURRENT_RSI_1_1'
            if any(e['event']=='ENTRY' for e in audit['events']) and t['route_name']==ROUTE:
                offer=self.offers[t['side']];origin=self.zone_frames[offer['setup_time']]
                t.update(entry_frame=deepcopy(origin),entry_candle_start=origin['start'],route_id='OLD_HILEGA_IN_ZONE',old_hilega_evidence=deepcopy(offer))
        audit['exit_policy_owner_after']=self.active.get('exit_policy_owner') if self.active else None
        return audit
    def snapshot(self):
        state=super().snapshot()
        state.update(old_warmup=deepcopy(self.old_warmup),old_history=deepcopy(self.old_history))
        return state
    @classmethod
    def restore(cls,state):
        core=CoreEngine.restore(state)
        result=cls(state['day'],state['old_warmup'])
        for item in state['old_history']:
            if item.get('reset'):result.clear_pending()
            else:result.prepare_old(item['bar'],item['frame'],item['blocked'])
        result.tracker=core.tracker;result.active=core.active;result.trades=core.trades;result.audits=core.audits
        return result
