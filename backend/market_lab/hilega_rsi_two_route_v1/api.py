"""Strategy-specific read model and offline replay endpoints."""
from datetime import date, datetime
from pathlib import Path
import csv
import io
import json
import os
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response
from . import STRATEGY_ID, VERSION
from .calendar import IST
from .data import registry, replay
from .live import Store

router=APIRouter(prefix='/api/live-shadow/hilega-rsi-two-route',tags=['RSI Two Route simulation'])

def repo():return Path(os.getenv('HILEGA_RSI_REPO_ROOT',os.getcwd())).resolve()

def checked_day(value):
    try:return date.fromisoformat(value)
    except (ValueError,TypeError):raise HTTPException(400,'DATE_MUST_BE_YYYY_MM_DD') from None

RULES=dict(strategy_id=STRATEGY_ID,strategy_version=VERSION,timeframe='COMPLETED_3_MINUTES',
    warmup_sessions=20,execution_mode='SIMULATION_ONLY',entry_window='09:30 inclusive to 14:00 exclusive IST; existing positions managed until 15:30',
    routes={
        'Normal Route':{'CE':'green AND close > EMA30 High AND at least 2 of RSI5/9/14/21/28 > 55 AND WMA21(RSI9) > 50',
                        'PE':'red AND close < EMA30 Low AND at least 2 of RSI5/9/14/21/28 < 45 AND WMA21(RSI9) < 50'},
        'WMA_bypass':{'CE':'green AND close > EMA30 High AND all 5 RSI > 55; WMA must be available',
                      'PE':'red AND close < EMA30 Low AND all 5 RSI < 45; WMA must be available'}},
    exits={'rsi_momentum':{'CE':'RSI5 <50 AND RSI9 <50','PE':'RSI5 >50 AND RSI9 >50'},'midpoint':{'CE':'close < original signal (High+Low)/2 AND RSI5 < 50 AND RSI9 < 50',
                       'PE':'close > original signal (High+Low)/2 AND RSI5 > 50 AND RSI9 > 50'},
           'all_three':{'CE':'RSI5 < 50 AND RSI9 < 50 AND WMA21(RSI9) < 50 AND close < EMA30 Low',
                        'PE':'RSI5 > 50 AND RSI9 > 50 AND WMA21(RSI9) > 50 AND close > EMA30 High'},
           'opposite':'fully qualified opposite entry closes existing owner; opens opposite only during entry window',
           'session':'15:30 exact 15:29 close modeled mark'},
    priority=['SESSION_END','QUALIFIED_OPPOSITE_ENTRY','CONFIRMED_MIDPOINT','ALL_THREE','RSI5_RSI9_MOMENTUM'],
    candle_strength_filter=True,
    ema_zone_filter='New entries outside both inclusive EMA10 High/EMA30 Low and EMA10 Low/EMA30 High intervals',
    entry_strength='Body >=50%; each wick <=body; CE upper / PE lower wick <=20% range',followup_filter=False,first_last_15min_filter=False,
    fill_model='NEXT_1M_OPEN_MODELED; SESSION_END_EXACT_1529_CLOSE',
    costs_included=False,option_premiums_tested=False)

RULES['routes']['Old Hilega in-zone']={'scope':'Both original setup and confirmed entry closes inside an EMA zone','policy':'Frozen BULLISH_GAP2_FULL_WMA2 version3.0.2 with original follow-up and exit rules'}
RULES.update(current_exits_scope='CURRENT_RSI_1_1',old_route_followup_required=True,current_route_clearance_followup_required=False,display_name='Combined Hilega — Route-owned exits',execution_mode='EXISTING_CONFIGURED_HILEGA_PIPELINE',
    ema_zone_filter='Outside both zones: current RSI routes. Inside either: old Hilega 3.0.2 setup/follow-up.',
    entry_strength='Moderate body/wick checks on current routes; original checks on old route',
    exit_ownership='Fixed by entry route, never changed by zone movement',
    old_route_exits={'CE':'RSI9 AND EMA3(RSI9) below WMA21(RSI9)',
        'PE':'RSI9 AND EMA3(RSI9) above WMA21 AND WMA21>40; original fully confirmed old bullish exception',
        'session':'15:30'},mandatory_zone_clearance_followup=False)

RULES.update(strategy_version=VERSION,display_name='Normal BODY60 + zone follow-up + old Hilega directional confirmation',
    entry_strength='Normal signal body>=60%, each wick<=body, adverse wick<=20%; native old route has no added strength filter',
    followup_filter=True,current_route_clearance_followup_required=True,mandatory_zone_clearance_followup=True,
    old_price_confirmation_required=False,bypass_enabled=False,
    old_route_followup='Directional colour/RSI required; signal-close/midpoint comparison waived; other native rules retained')
RULES['routes'].pop('WMA_bypass',None)
RULES['routes']['Old Hilega in-zone']['policy']='Native old directional confirmation derived from3.0.2; both directions require directional EMA3-WMA gap >=2 and completed-bar WMA slope >=1.5 at setup and confirmation; original exits retained'
RULES['ema_zone_filter']='Normal Route outside both zones; native old route inside either; new entries only'


@router.get('/previous-session')
def previous_session(session_date:str):
    try:
        from .previous_v1.native_replay import build_session
        from .data import load
        from .calendar import required_sessions,session_day
        from ..hilega_v2_replay_presentation_v1 import project_session
        day=checked_day(session_date)
        if not session_day(day):raise ValueError('NON_TRADING_SESSION')
        rows=load(repo(),day)
        warm=[(str(d),load(repo(),d)) for d in required_sessions(day)]
        return project_session(build_session(str(day),rows,warm,{'input_basis':'LOCAL CANDLE CACHE','warmup_sessions':20,'replay_kind':'PREVIOUS_STRATEGY'}))
    except ValueError as exc:raise HTTPException(409,str(exc)) from None

@router.get('/current-session')
def current_session(session_date:str):
    """Run the installed current policy on local historical candles, without orders."""
    try:
        from .native_replay import build_session
        from .data import load
        from .calendar import required_sessions,session_day
        from ..hilega_v2_replay_presentation_v1 import project_session
        day=checked_day(session_date)
        if not session_day(day):raise ValueError('NON_TRADING_SESSION')
        rows=load(repo(),day)
        warm=[(str(d),load(repo(),d)) for d in required_sessions(day)]
        result=project_session(build_session(str(day),rows,warm,{'input_basis':'LOCAL CANDLE CACHE','warmup_sessions':20,'replay_kind':'CURRENT_STRATEGY_REPLAY'}))
        result['replay_kind']='CURRENT_STRATEGY_REPLAY'
        result['recorded_live']=False
        result['warning']='Backtest of the current combined strategy on the selected date. NIFTY reference points; fees and slippage excluded. No live records changed or orders submitted.'
        return result
    except ValueError as exc:raise HTTPException(409,str(exc)) from None

@router.get('/rules')
def rules():return RULES

@router.get('/sessions')
def sessions(start:str='2026-10-01',end:str|None=None):
    try:return dict(strategy_id=STRATEGY_ID,strategy_version=VERSION,
        sessions=registry(repo(),checked_day(start),checked_day(end or str(datetime.now(IST).date()))))
    except ValueError as exc:raise HTTPException(409,str(exc)) from None

@router.post('/replay')
def run_replay(session_date:str):
    try:return replay(repo(),checked_day(session_date))
    except ValueError as exc:raise HTTPException(409,str(exc)) from None

@router.get('/live')
def live(session_date:str|None=None):
    return Store(repo()).view(checked_day(session_date or str(datetime.now(IST).date())))

@router.get('/export.csv')
def export_csv(session_date:str):
    result=run_replay(session_date)
    stream=io.StringIO();writer=csv.writer(stream)
    fields=['route_name','side','entry_signal_time','entry_time','exit_time','entry_price','exit_price','points','peak_positive_points','giveback_points','exit_reasons']
    writer.writerow(fields)
    for t in result['trades']:writer.writerow([t[k] for k in fields])
    return Response(stream.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="rsi-two-route-{checked_day(session_date)}.csv"'})

@router.get('/workspace',response_class=HTMLResponse)
def workspace():return (Path(__file__).with_name('workspace.html')).read_text()

@router.get('/previous-combined-session')
def previous_combined_session(session_date:str,version:str="1.4.0"):
    try:
        if version == '1.4.0':
            from .previous_v14.native_replay import build_session
            kind='FROZEN_COMBINED_1_4'
        elif version == '1.3.0':
            from .previous_v13.native_replay import build_session
            kind='FROZEN_COMBINED_1_3'
        else:
            raise ValueError('UNKNOWN_PREVIOUS_COMBINED_VERSION')
        from .data import load
        from .calendar import required_sessions,session_day
        from ..hilega_v2_replay_presentation_v1 import project_session
        day=checked_day(session_date)
        if not session_day(day):raise ValueError('NON_TRADING_SESSION')
        result=project_session(build_session(str(day),load(repo(),day),[(str(d),load(repo(),d)) for d in required_sessions(day)],{'input_basis':'LOCAL CANDLE CACHE','warmup_sessions':20,'replay_kind':kind}))
        result.update(recorded_live=False,replay_kind=kind)
        return result
    except ValueError as exc:raise HTTPException(409,str(exc)) from None

@router.get('/configuration-session')
def configuration_session(session_date:str,configuration:str):
    try:
        from .engine import engine_for
        from .native_replay import build_session
        from .data import load
        from .calendar import required_sessions,session_day
        from ..hilega_v2_replay_presentation_v1 import project_session
        engine_for(configuration)
        day=checked_day(session_date)
        if not session_day(day):raise ValueError('NON_TRADING_SESSION')
        result=project_session(build_session(str(day),load(repo(),day),[(str(d),load(repo(),d)) for d in required_sessions(day)],{'input_basis':'LOCAL CANDLE CACHE','warmup_sessions':20,'replay_kind':'CONFIGURATION_REPLAY','configuration':configuration},configuration=configuration))
        result.update(recorded_live=False,replay_kind='CONFIGURATION_REPLAY',configuration=configuration)
        return result
    except ValueError as exc:raise HTTPException(409,str(exc)) from None

# E08 observation-only endpoints; existing replay routes unchanged.
from ..hilega_e08_shadow_api_v1 import router as e08_router
router.include_router(e08_router)

@router.get('/e08/ohlc-simulation')
def e08_ohlc_simulation(session_date:str,price_path:str='OHLC'):
    from .e08_ohlc_replay import simulate, _BUSY
    day=checked_day(session_date)
    if day.isoformat()!=session_date:raise HTTPException(400,'DATE_MUST_BE_YYYY_MM_DD')
    if not _BUSY.acquire(blocking=False):raise HTTPException(429,'E08_OHLC_SIMULATION_BUSY')
    try:return simulate(repo(),day,price_path)
    except ValueError as exc:raise HTTPException(409,str(exc)) from None
    finally:_BUSY.release()
