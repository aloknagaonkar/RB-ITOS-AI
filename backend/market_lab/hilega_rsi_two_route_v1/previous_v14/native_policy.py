"""Frozen 1.4.0 replay presentation; no live adapter or execution."""
from copy import deepcopy
from datetime import datetime,timedelta
POLICY_ID='RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'
VERSION='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
RULES=dict(version=VERSION,policy_id=POLICY_ID,decision_interval_minutes=3,indicator_timeframe='3m',
    session_end_IST='15:30',cutoff_IST='15:30',same_candle_exit_first=True,
    setup='Normal Route: directional candle colour and close beyond EMA30 High/Low; any 2 of RSI5/9/14/21/28 above55 CE / below45 PE; WMA21(RSI9) above50 CE / below50 PE. WMA_bypass: all5 RSI; WMA available but threshold bypassed.',
    exit='Any: standalone RSI5/RSI9 opposite50; confirmed original signal range midpoint breach AND RSI5/RSI9 opposite50; original ALL_THREE momentum/WMA/EMA30 exit; fully qualified opposite entry; session close15:30.',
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
    old_route='Native in-zone setup and directional confirmation; close-vs-signal-close/midpoint waived. Native colour/RSI, setup evidence, CE gap/full-WMA, EMA10-touch retention and zone eligibility retained.',
    old_price_confirmation_required=False,bypass_enabled=False)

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

