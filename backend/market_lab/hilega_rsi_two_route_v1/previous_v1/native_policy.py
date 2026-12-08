from copy import deepcopy
from datetime import datetime,timedelta
POLICY_ID='RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'

VERSION='rsi-two-route-1.1.0-3m-rsi-exit-ema-zones-moderate'

RULES=dict(version=VERSION,policy_id=POLICY_ID,decision_interval_minutes=3,indicator_timeframe='3m',
    session_end_IST='15:30',cutoff_IST='15:30',same_candle_exit_first=True,
    setup='Normal Route: directional candle colour and close beyond EMA30 High/Low; any 2 of RSI5/9/14/21/28 above55 CE / below45 PE; WMA21(RSI9) above50 CE / below50 PE. WMA_bypass: all5 RSI; WMA available but threshold bypassed.',
    exit='Any: standalone RSI5/RSI9 opposite50; confirmed original signal range midpoint breach AND RSI5/RSI9 opposite50; original ALL_THREE momentum/WMA/EMA30 exit; fully qualified opposite entry; session close15:30.',
    candle_strength_filter=True,followup_filter=False,first_last_15min_filter=False,
    configuration='RSI_EXIT_EMA_ZONES__MODERATE_EVERY_ENTRY',
    ema_zone_filter='Close outside BOTH inclusive intervals: EMA10 High/EMA30 Low and EMA10 Low/EMA30 High; new entries only',
    entry_strength='Every entry: body >=50% range; each wick <=body; CE upper wick <=20% range / PE lower wick <=20% range',
    rsi_momentum_exit=True,
    entry_fill_basis='NEXT_MINUTE_OPEN_REFERENCE',option_execution='EXISTING_CONFIGURED_HILEGA_PIPELINE')

SIDE={'CE':'BULLISH','PE':'BEARISH'}

def check_payload(a,side):
    ev=a['entry_evaluation'][side];f=a['frame'];at=a['decision_time']
    return dict(ev,direction=SIDE[side],side=side,policy_name=POLICY_ID,policy_id=POLICY_ID,strategy_version=VERSION,
        confirmation_interval_minutes=3,signal_timestamp=f['start'],signal_available_at=at,
        minute_timestamp=(datetime.fromisoformat(at)-timedelta(minutes=1)).isoformat(),decision_timestamp=at,
        status=ev['status'],reasons=ev['blockers'],route_name=ev['selected_route'],passed=ev['status']=='ENTRY',
        frame=deepcopy(f),current_rsi9=f['rsi9'],current_wma21=f['wma21_rsi9'])
