"""Native Hilega policy; existing option lifecycle/dispatch contracts are retained."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime,timedelta,time
from types import SimpleNamespace
from ..hilega_rsi_two_route_v1.engine import Engine
from ..hilega_rsi_two_route_v1.policy import Indicators
from .hilega_v2_alignment_replay_v1 import WmaGapGate, direction, ENTRY_TYPES, EXIT_TYPES
from .hilega_milega_strategy_v1 import StrategyEvent

POLICY_ID='RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'
from ..hilega_rsi_two_route_v1 import VERSION
RULES=dict(version=VERSION,policy_id=POLICY_ID,decision_interval_minutes=3,indicator_timeframe='3m',
    session_end_IST='15:30',cutoff_IST='14:00',new_entry_start_IST='09:30',same_candle_exit_first=True,
    setup='Normal Route: directional candle colour and close beyond EMA30 High/Low; any 2 of RSI5/9/14/21/28 above55 CE / below45 PE; WMA21(RSI9) above50 CE / below50 PE. WMA_bypass: all5 RSI; WMA available but threshold bypassed.',
    exit='Any: standalone RSI5/RSI9 opposite50; confirmed original signal range midpoint breach AND RSI5/RSI9 opposite50; original ALL_THREE momentum/WMA/EMA30 exit; fully qualified opposite setup exits (new reversal entry only inside 09:30–14:00 exclusive); session close15:30.',
    candle_strength_filter=True,followup_filter=False,first_last_15min_filter=False,
    configuration='COMBINED_ROUTE_OWNED_EXITS',
    ema_zone_filter='Outside both inclusive intervals: current routes; inside either: old Hilega 3.0.2 route; new entries only',
    entry_strength='Current-route entries only: body >=50% range; each wick <=body; CE upper wick <=20% range / PE lower wick <=20% range',
    rsi_momentum_exit=True,
    old_route='Inside either zone: frozen Hilega 3.0.2 setup and confirmation; both original and confirmation closes in-zone',
    exit_ownership='Immutable at entry: OLD_HILEGA_3_0_2 or CURRENT_RSI_1_1',
    old_route_exits='CE: RSI9 AND EMA3 below WMA21; PE: both above WMA21 AND WMA21>40, or fully confirmed old bullish exception; 15:30 session end',
    entry_fill_basis='NEXT_MINUTE_OPEN_REFERENCE',option_execution='EXISTING_CONFIGURED_HILEGA_PIPELINE')

RULES.update(configuration='NORMAL_BODY60_ZONE_FOLLOWUP_OLD_DIRECTIONAL',
    setup='Normal Route only outside zones: directional colour; close beyond EMA30 High/Low; at least2 RSI >55 CE / <45 PE; WMA21(RSI9)>50 CE / <50 PE. WMA bypass disabled.',
    entry_strength='Normal signal body>=60%, each wick<=body, CE upper/PE lower wick<=20% range. Old route has no added body/wick filter.',
    followup_filter=True,mandatory_zone_clearance_followup=True,
    normal_followup='After qualified touching/crossing clearance only: immediately next3m green CE closes>signal high with upper wick<=body, red PE closes<signal low with lower wick<=body. No body% minimum; opposite wick unrestricted; Normal gates/outside zones remain.',
    old_route='Native in-zone setup and directional confirmation; close-vs-signal-close/midpoint waived. Native colour/RSI, setup evidence, symmetric directional EMA3-WMA gap >=2 and one-bar WMA slope >=1.5 at setup and confirmation, EMA10-touch retention and zone eligibility retained.',
    old_price_confirmation_required=False,bypass_enabled=False)

def bar_dict(bar):
    return dict(start=bar.ts.isoformat(),open=float(bar.open),high=float(bar.high),low=float(bar.low),close=float(bar.close))

class PriceFrames:
    def __init__(self):
        self.frames={};self.tracker=Indicators();self.count=0;self.engine=None
        self.minute_rows=[];self.sequence=0;self.entry_block_reason=None;self.warmup_bars=[]
    def seed(self,bar):
        self.tracker.update(bar_dict(bar));self.count+=1;self.warmup_bars.append(bar_dict(bar))

class NativeGate(WmaGapGate):
    def __init__(self):
        super().__init__(opposite_switch=False)
        self.policy_events=[];self.native_engine=None;reset_pending(self)
    def close(self,event,at,price):
        closed=super().close(event,at,price)
        if closed and self.native_engine:
            self.native_engine.active=None;self.native_engine.clear_pending()
        return closed

    def accept_e08_candidate(self, request, *, now, enabled=False, profile='40/20'):
        """Owner-scoped MODELED intrabar close for a reviewed caller only.

        Not invoked by the live worker: durable intrabar audit/recovery and
        consumers must be integrated before any activation. Existing candle
        exits win when the owner has already closed, or a boundary is due.
        This method neither sends orders nor mutates option lifecycles.
        """
        from ..hilega_e08_native_exit_candidate_v1 import ExitRequest, IST
        from ..hilega_e08_spot_trailing_v1 import REASON, positive, stamp, profile_config
        if enabled is not True or not isinstance(request, ExitRequest) or request.reason != REASON:
            return None
        engine = self.native_engine
        active = engine.active if engine else None
        if (not active or self.locked or not self.active or not engine.audits
                or active['trade_id'] != request.trade_id or active['side'] != request.side
                or self.owner != SIDE[request.side]):
            return None
        entry = stamp(active['entry_time'])
        at = stamp(now)
        trigger = stamp(request.trigger_at)
        exchange = stamp(request.exchange_at)
        bound = stamp(request.bound_at)
        ref = stamp(request.reference_at)
        boundary = stamp(engine.audits[-1]['decision_time'])
        if not (entry == stamp(request.entry_at) == stamp(self.active['time'])
                and positive(self.active['price']) == positive(active['entry_price'])
                and entry <= bound <= ref < exchange <= trigger <= at
                and (trigger-exchange).total_seconds() <= 5
                and (at-exchange).total_seconds() <= 5
                and boundary <= exchange and at < boundary+timedelta(minutes=3)
                and time(9,15) <= at.astimezone(IST).time() < time(15,30)
                and entry.astimezone(IST).date() == at.astimezone(IST).date()):
            return None
        price, highest, lowest, reference, trail = map(positive, (
            request.spot, request.highest, request.lowest, request.reference_spot, request.trail))
        if not lowest <= min(price, reference) <= max(price, reference) <= highest:
            return None
        bull = request.side == 'CE'
        cfg = profile_config(profile)
        activation, distance = positive(cfg.activation), positive(cfg.distance)
        if not (highest-reference >= activation and price <= trail == highest-distance if bull
                else reference-lowest >= activation and price >= trail == lowest+distance):
            return None
        side = request.side
        fill = float(price)
        sign = 1 if bull else -1
        entry_price = float(active['entry_price'])
        points = sign*(fill-entry_price)
        peak = max(0., sign*(float(highest if bull else lowest)-entry_price))
        adverse = min(0., sign*(float(lowest if bull else highest)-entry_price))
        local_trigger = trigger.astimezone(IST)
        event = StrategyEvent(EXIT[side],local_trigger,active['route_name'],'ACTIVE','IDLE',
            exit_reason=REASON,details=dict(policy_id=POLICY_ID,strategy_version=VERSION,
                native_trade_id=request.trade_id,route_name=active['route_name'],
                exit_policy_owner=active.get('exit_policy_owner'),
                exit_fill_basis='FRESH_SPOT_TRIGGER_MODELED',spot_exchange_at=exchange.isoformat(),
                reference_at=ref.isoformat(),reference_spot=float(reference)))
        trade = dict(active,exit_signal_time=local_trigger.isoformat(),exit_time=local_trigger.isoformat(),
            exit_price=fill,points=points,exit_reasons=[REASON],exit_frame=None,
            exit_checks=dict(e08_spot_trailing=True),exit_fill_basis='FRESH_SPOT_TRIGGER_MODELED',
            peak_positive_points=peak,giveback_points=peak-points,worst_unrealized_points=adverse,
            excursion_basis='OBSERVED_SPOT_SINCE_REFERENCE_ONLY',e08=vars(request).copy())
        if profile != '40/20':
            trade.update(e08_profile=profile, e08_activation_points=int(cfg.activation),
                         e08_trailing_distance_points=int(cfg.distance))
        # The gate performs the same single-owner close; do not use the manual
        # reset override (which would clear pending native entry confirmations).
        closed = super().close(event,local_trigger,fill)
        if closed is None:
            return None
        engine.trades.append(trade)
        engine.active = None
        return closed

def make_gate(frames):return NativeGate()

def reset_pending(gate):
    gate.pending.clear();gate.followup_signal=None;gate.followup_price_permission=None
    gate.followup_failed_at=None;gate.watch_side=None;gate.watch_at=None;gate._bullish_exit_monitor=None

ENTRY={'CE':'ENTRY_PATH1_ROUTE_A_CROSS_RSI50_ABOVE_WMA21','PE':'ENTRY_BEARISH_ROUTE_B_STRUCTURAL'}
EXIT={'CE':'STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21','PE':'STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21'}
SIDE={'CE':'BULLISH','PE':'BEARISH'}

def check_payload(a,side):
    ev=a['entry_evaluation'][side];f=a['frame'];at=a['decision_time']
    clearance=(ev.get('policy_zone_followup') or {}).get('setup_start')
    setup=((ev.get('old_hilega_in_zone') or {}).get('evidence') or {}).get('setup_time') or ((datetime.fromisoformat(clearance)+timedelta(minutes=3)).isoformat() if clearance else at)
    label=(datetime.fromisoformat(setup)-timedelta(minutes=3)).isoformat()
    return dict(ev,direction=SIDE[side],side=side,policy_name=POLICY_ID,policy_id=POLICY_ID,strategy_version=VERSION,
        confirmation_interval_minutes=3,signal_timestamp=label,signal_available_at=setup,
        minute_timestamp=(datetime.fromisoformat(at)-timedelta(minutes=1)).isoformat(),decision_timestamp=at,
        status=ev['status'],reasons=ev['blockers'],route_name=ev['selected_route'],passed=ev['status']=='ENTRY',
        frame=deepcopy(f),current_rsi9=f['rsi9'],current_wma21=f['wma21_rsi9'])

def advance_boundary(c,g,bar,reference,tracker,manual_block=False):
    at=bar.ts+timedelta(minutes=3)
    if tracker.engine is None:
        tracker.engine=Engine(str(at.date()),tracker.warmup_bars);tracker.engine.tracker=tracker.tracker
    e=tracker.engine;g.native_engine=e
    # Existing manual reset clears the gate owner. Retire the matching model
    # owner without fabricating a market fill or changing option ledgers.
    if g.owner=='NONE' and e.active is not None:
        e.active=None;e.clear_pending()
    indexed={r['timestamp']:r for r in tracker.minute_rows}
    mark=indexed[(at-timedelta(minutes=1)).isoformat()]['close'] if at.time()==time(15,30) else indexed[at.isoformat()]['open']
    from math import isfinite
    if not isfinite(float(mark)) or float(mark)<=0:raise ValueError('INVALID_REFERENCE_MARK')
    dec=c.on_bar(bar)
    a=e.advance(bar_dict(bar),tracker.minute_rows,
        entry_block_reason='MANUAL_EXIT_OR_SESSION_ENTRY_BLOCK' if manual_block else tracker.entry_block_reason)
    tracker.count+=1;frame=a['frame'];frame.update(available_at=at.isoformat(),candle_label=bar.ts.isoformat(),rsi_available_at=at.isoformat(),seeded_bar_count=tracker.count)
    tracker.frames[at]=frame
    checks=[check_payload(a,s) for s in ('CE','PE')];events=[];entries=[]
    for event in a['events']:
        side=event['side'];bull=side=='CE'
        if event['event']=='EXIT':
            trade=e.trades[-1]
            ev=StrategyEvent(EXIT[side],at,trade['route_name'],'ACTIVE','IDLE',price=event['fill'],
                entry_time=datetime.fromisoformat(trade['entry_time']),entry_price=trade['entry_price'],
                exit_reason='; '.join(event['reasons']),points=trade['points'],
                details=dict(policy_id=POLICY_ID,strategy_version=VERSION,native_trade_id=trade['trade_id'],exit_policy_owner=trade.get('exit_policy_owner'),route_name=trade['route_name']))
            events.append(ev)
        else:
            tracker.sequence+=1
            native_id=str(at.date())+'-'+str(tracker.sequence).zfill(3)
            e.active['trade_id']=native_id;event['trade_id']=native_id
            evidence=checks[0 if bull else 1]
            ev=StrategyEvent(ENTRY[side],at,event['route_name'],'IDLE','ACTIVE',price=event['fill'],
                entry_time=at,entry_price=event['fill'],details=dict(policy_id=POLICY_ID,strategy_version=VERSION,
                    native_trade_id=native_id,route_name=event['route_name'],exit_policy_owner=e.active.get('exit_policy_owner'),qualified_signal_time=(datetime.fromisoformat(e.active['entry_candle_start'])+timedelta(minutes=3)).isoformat(),
                    wma_gap=deepcopy(evidence),combined_entry=deepcopy(evidence)))
            entries.append(ev)
    g.owner=SIDE[e.active['side']] if e.active else 'NONE'
    g.active=dict(time=datetime.fromisoformat(e.active['entry_time']),price=e.active['entry_price'],route_name=e.active['route_name'],exit_policy_owner=e.active.get('exit_policy_owner')) if e.active else None
    if at.time()>=time(15,30):g.locked=True
    reset_pending(g)
    policy_events=[dict(event='RSI_TWO_ROUTE_CHECK',time=at.isoformat(),direction=v['direction'],
        passed=v['passed'],reasons=v['reasons'],route_name=v['route_name'],signal_time=v['signal_available_at'],policy_id=POLICY_ID,strategy_version=VERSION) for v in checks]
    g.policy_events.extend(deepcopy(policy_events))
    exit_validation=a['exit_evaluation']
    if exit_validation is not None:
        exit_validation=dict(exit_validation,direction=SIDE[a['owner_before']],policy_id=POLICY_ID,
            strategy_version=VERSION,decision_interval_minutes=3,session_end_IST='15:30',
            rsi9=frame['rsi9'],rsi5=frame['rsi5'],wma21=frame['wma21_rsi9'],
            rsi_opposite=exit_validation['momentum_exit'],normal_exit_pass=bool(events),
            action='EXIT_AND_REVERSE' if events and entries else 'EXIT' if events else 'HOLD')
    old=c.bullish.previous_indicators
    current=SimpleNamespace(rsi9=frame['rsi9'],wma21_rsi=frame['wma21_rsi9'],ema3_rsi=old.ema3_rsi,
        ready=all(frame.get(k) is not None for k in ('rsi5','rsi9','rsi14','rsi21','rsi28','wma21_rsi9')))
    return dict(decision=replace(dec,accepted_events=tuple(events+entries),suppressed_events=(),trade_owner_after=g.owner),
        current=current,entries=entries,exits=events,checks=checks,
        setups=[dict(time=at.isoformat(),direction=v['direction'],source=v['route_name']) for v in checks if v['selected_route']],
        signals=[],exit_validation=exit_validation,policy_events=policy_events,frame=frame,pending_switches=[],
        opposite_confirmation=None,native_audit=a)

