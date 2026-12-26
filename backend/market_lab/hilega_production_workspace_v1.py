"""Authenticated simulator controls with separate opt-in GET-only broker evidence."""
from __future__ import annotations
from threading import Lock
from time import monotonic
import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from datetime import datetime,timezone
from pathlib import Path
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from pydantic import BaseModel,ConfigDict,Field
from .hilega_production_foundation.core import Store,SimBroker,Service,Blocked
from . import hilega_production_broker_observation_v1 as broker_observation

MODEL='HILEGA_PRODUCTION_WORKSPACE_V1'
router=APIRouter(prefix='/api/hilega-production',tags=['hilega-production-preparation'])

def mode():
    value=os.getenv('HILEGA_PRODUCTION_WORKSPACE_MODE','DISABLED')
    if value not in {'DISABLED','SIMULATION_ONLY'}:raise HTTPException(503,'UNSUPPORTED_WORKSPACE_MODE')
    return value

def authorize(request:Request):
    expected=os.getenv('HILEGA_PRODUCTION_CONTROL_TOKEN','')
    token_file=os.getenv('HILEGA_PRODUCTION_CONTROL_TOKEN_FILE')
    if token_file:
        try:expected=Path(token_file).read_text().strip()
        except OSError:raise HTTPException(503,'CONTROL_AUTH_NOT_CONFIGURED') from None
    if len(expected)<32:raise HTTPException(503,'CONTROL_AUTH_NOT_CONFIGURED')
    supplied=request.headers.get('authorization','')
    if not supplied.startswith('Bearer ') or not hmac.compare_digest(supplied[7:],expected):
        raise HTTPException(401,'CONTROL_AUTH_REQUIRED')
    # All new routes are same-origin only in the UI. CLI has no Origin header.
    origin=request.headers.get('origin')
    if origin:
        from urllib.parse import urlsplit
        if urlsplit(origin).netloc!=request.headers.get('host'):raise HTTPException(403,'CONTROL_ORIGIN_REJECTED')
    return 'shared-control-credential'

def service():
    if mode()!='SIMULATION_ONLY':raise HTTPException(409,'PRODUCTION_SUBMISSION_DISABLED')
    path=Path(os.getenv('HILEGA_PRODUCTION_SIM_DB','data/research/hilega-production-workspace/sim.sqlite'))
    store=Store(path)
    return Service(store,SimBroker(store),worker_start=False)


def report():
    ready=[dict(check=n,status='NOT_VALIDATED') for n in (
        'PRODUCTION_STATIC_IP','PRODUCTION_AUTHENTICATION','FUNDS_FIELD_MAPPING','PLUS_FEED_ENTITLEMENT',
        'REAL_ORDER_AND_FILL_RECONCILIATION','EXTERNAL_EXIT_ATTRIBUTION','LIVE_QUOTES_AND_PNL',
        'STRATEGY_EVENT_DISPATCH','ALLOCATION_RESERVATION','DAILY_LOSS_LIMIT','CONTROLLED_PILOT')]
    result=dict(model=MODEL,generated_at=datetime.now(timezone.utc).isoformat(),workspace_mode=mode(),
        production_execution_enabled=False,production_orders_sent=False,readiness='NOT_CLEARED_FOR_PRODUCTION',
        policy_id='BULLISH_GAP2_FULL_WMA2',strategy_version='bullish-gap2-full-wma2-2.0.0-wma40-reversal',
        source='SIMULATOR_ONLY' if mode()=='SIMULATION_ONLY' else 'DISABLED',
        configuration=dict(strike_offsets=[0],lots_per_strike=1,allocation_fraction='0.50',daily_loss_limit=None,
            editable=False,note='Agreed initial configuration; live cash and contract mapping not wired'),
        readiness_checks=ready,broker_connected=False,available_cash=None,live_pnl=None,
        positions=[],orders=[],closed_trades=[],events=[],blocked_outcomes=[],
        blocked_outcomes_status='NOT_IMPLEMENTED',control=None,label='PRODUCTION_DISABLED',
        strategy_worker_controlled=False)
    if mode()=='SIMULATION_ONLY':
        s=service();snap=s.status();rows=snap['positions']
        positions=[];closed=[]
        for row in rows:
            if row['side']!='BUY':continue
            exits=[i for i in rows if i.get('parent')==row['id']]
            remaining=row['filled']-sum(i['filled'] for i in exits)
            item=dict(position_id=row['id'],instrument=row['instrument'],filled_quantity=row['filled'],
                remaining_quantity=remaining,average_entry=row.get('average_price'),
                external_observed_quantity=row.get('external_observed_quantity'),ltp=None,unrealised_pnl=None,
                simulation_only=True,exit_pending=any(e['status'] not in {'FILLED','CANCELLED','REJECTED'} for e in exits),
                reconciliation_required='external_observed_quantity' in row)
            if remaining>0 or row.get('cleanup') or item['reconciliation_required']:positions.append(item)
            elif row['filled']>0 and exits:closed.append(item)
        result.update(positions=positions,orders=rows,closed_trades=closed,events=s.store.events()[-200:],
            control=snap['control'],label=snap['label'],durable_execution=snap['durable_execution'],bridge_health=snap['bridge_health'],allocation=snap['allocation'],last_reconciled_at=snap['control'].get('last_reconciled_at'))
    from .hilega_execution_port_v1 import availability
    result['broker_execution_port']=availability()
    from .hilega_preparation_runtime_v1 import summary
    result['application_preparation']=summary(s.store) if mode()=='SIMULATION_ONLY' else None
    if result['application_preparation'] and result['application_preparation']['route']=='PREPARATION_ONLY':
        result['source']='EVIDENCE_PREPARATION_ONLY'
        result['broker_execution_port']['active_execution_route']='APPLICATION_PREPARATION_ONLY'
        result['label']=snap['label']
        result['configuration']['note']='One-lot evidence-bound unsent preparation; pricing policy and real reservation still pending'
    result['broker_observation']=broker_observation.display()
    return result

class Command(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:Literal['pause','resume','reconcile','exit','flatten']
    request_id:UUID
    expected_version:int|None=None
    session_date:str|None=None
    position_id:str|None=None
    confirmation:str

_preview_verification_lock = Lock()
_preview_verification = None
_preview_reader = None
_preview_reader_path = None


def _manual_preview_chain_verified(path):
    from .hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22

    global _preview_verification, _preview_reader, _preview_reader_path
    with _preview_verification_lock:
        started = monotonic()
        if _preview_verification is not None:
            cached_path, cached_started, verified = _preview_verification
            if path == cached_path and started - cached_started < 15:
                return verified
        try:
            if _preview_reader is None or _preview_reader_path != path:
                _preview_reader = VerifiedAuditReaderV22()
                _preview_reader_path = path
            # The preview only needs a verified/not-verified answer. Keep the
            # cursor but never retain the decoded historical records.
            batch = _preview_reader.scan(path, collect=False)
            _preview_reader.commit(batch)
            verified = True
        except (OSError, ValueError):
            verified = False
        _preview_verification = (path, started, verified)
        return verified


@router.get('/manual-trade-preview')
def manual_trade_preview(actor=Depends(authorize), signal_only: bool = False):
    return _manual_trade_preview(actor, signal_only=signal_only)


def _manual_trade_preview(actor, *, signal_only=False, sandbox_only=False):
    import httpx
    from .hilega_directional_live_shadow_ui_v1 import STEP_AUDIT_PATH, status as directional_status, trade_dashboard
    from .hilega_manual_trade_preview_v1 import ladder, select_trade, timestamp
    from .hilega_manual_buy_v1 import enabled as manual_buy_enabled, sandbox_enabled

    now = datetime.now(timezone.utc)
    wait = dict(action='WAIT', sandbox_action='WAIT', side=None, rows=[], execution_enabled=False)
    if mode() != 'SIMULATION_ONLY':
        return wait
    wait['manual_buy_enabled'] = not sandbox_only and manual_buy_enabled()
    wait['sandbox_buy_enabled'] = sandbox_enabled()
    state = directional_status(fast=True)
    version = state.get('strategy_version')
    if (not state.get('directional_mode_active') or not version
            or (not sandbox_only and not _manual_preview_chain_verified(STEP_AUDIT_PATH))):
        return wait
    trades = [row for row in trade_dashboard().get('trades', [])
              if row.get('strategy_version') == version]
    trade = select_trade(trades, now)
    if trade is None:
        return wait
    token = os.getenv('UPSTOX_ACCESS_TOKEN', '')
    try:
        rows = ladder(trade, token, now) if token and not signal_only else []
    except (ValueError, RuntimeError, KeyError, TypeError, httpx.HTTPError):
        rows = []
    payload = (state.get('latest_accepted_record') or {}).get('payload') or {}
    signal = timestamp(payload.get('decision_timestamp'))
    events = payload.get('accepted_events') or []
    atm = next((row for row in rows if row['offset'] == 0), {})
    action = sandbox_action = 'WAIT'
    if (signal and payload.get('reconstructed') is not True
            and payload.get('strategy_version') == version
            and payload.get('strategy_id') == state.get('active_strategy_id')):
        age = (datetime.now(timezone.utc) - signal).total_seconds()
        exit_time = timestamp(trade.get('pending_exit_boundary'))
        if exit_time is None:
            exit_time = next((timestamp(leg.get('exit_timestamp')) for leg in trade.get('legs', [])
                              if leg.get('relation_to_atm') == 0), None)
        if 0 <= age <= 120 and signal == exit_time and atm.get('bid') and any('EXIT' in event for event in events):
            action = sandbox_action = 'SELL TO CLOSE'
        elif (age >= 0 and signal == timestamp(trade['signal_boundary']) and trade['status'] == 'ACTIVE'
              and any(event.startswith('ENTRY_') for event in events)):
            action = sandbox_action = 'BUY ' + trade['option_side']
    return dict(wait, action=action, sandbox_action=sandbox_action, side=trade['option_side'], expiry=trade['expiry'],
                strategy_version=version, signal_at=trade['signal_boundary'],
                action_at=signal.isoformat() if signal else None,
                rows=rows)


class ManualBuyReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    signal_at: str = Field(max_length=64)
    offset: int = Field(ge=-5, le=5, strict=True)
    lots: int = Field(default=1, ge=1, le=2, strict=True)


class ManualBuyConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: UUID
    confirmation: Literal["CONFIRM_BUY"]


def require_manual_workspace():
    from .hilega_preparation_runtime_v1 import summary
    workspace = service()
    snap = workspace.status()
    stop = snap["durable_execution"]
    if (snap["control"]["mode"] != "PAUSED" or snap["pending_entry_orders"]
            or snap["ledger_remaining_quantity"] or stop["stop_requested"]
            or stop["stop_generation"] != stop["handled_generation"]
            or summary(workspace.store)["unresolved_preparation_count"]):
        raise HTTPException(409, "PAUSED_AND_FLAT_WORKSPACE_REQUIRED")


def manual_buy_call(operation):
    import httpx
    from .hilega_manual_buy_v1 import ManualBuyBlocked
    try:
        return operation()
    except ManualBuyBlocked as exc:
        raise HTTPException(409, str(exc)) from None
    except (ValueError, KeyError, TypeError, OSError, httpx.HTTPError):
        raise HTTPException(503, "MANUAL_BUY_CHECK_UNAVAILABLE") from None


class ManualBuyLadderReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    signal_at: str = Field(max_length=64)
    lots: int = Field(default=1, ge=1, le=2, strict=True)


@router.post("/manual-buy/review-ladder")
def manual_buy_review_ladder(command: ManualBuyLadderReview, actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import review_live_ladder
    return manual_buy_call(lambda: review_live_ladder(
        lambda: manual_trade_preview(actor), command.signal_at, command.lots, require_manual_workspace))


@router.post("/manual-buy/review")
def manual_buy_review(command: ManualBuyReview, actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import review
    require_manual_workspace()
    return manual_buy_call(lambda: review(manual_trade_preview(actor), command.signal_at, command.offset, command.lots))


@router.post("/manual-buy/confirm")
def manual_buy_confirm(command: ManualBuyConfirmation, actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import confirm
    return manual_buy_call(lambda: confirm(command.ticket_id.hex,
        lambda: manual_trade_preview(actor), require_manual_workspace))


class SandboxBuyConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: UUID
    confirmation: Literal["CONFIRM_SANDBOX_BUY"]


@router.post("/manual-sandbox-buy/review-ladder")
def manual_sandbox_buy_review_ladder(command: ManualBuyLadderReview, actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import review_ladder
    return manual_buy_call(lambda: review_ladder(
        lambda: _manual_trade_preview(actor, sandbox_only=True), command.signal_at, command.lots, sandbox=True))


@router.post("/manual-sandbox-buy/review")
def manual_sandbox_buy_review(command: ManualBuyReview, actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import review
    return manual_buy_call(lambda: review(_manual_trade_preview(actor, sandbox_only=True),
        command.signal_at, command.offset, command.lots, sandbox=True))


@router.post("/manual-sandbox-buy/confirm")
def manual_sandbox_buy_confirm(command: SandboxBuyConfirmation, actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import confirm_sandbox
    return manual_buy_call(lambda: confirm_sandbox(command.ticket_id.hex, lambda: _manual_trade_preview(actor, sandbox_only=True)))


@router.get("/manual-sandbox-buy/orders")
def manual_sandbox_buy_orders(actor=Depends(authorize)):
    from .hilega_manual_buy_v1 import sandbox_order_report
    return manual_buy_call(sandbox_order_report)


class SandboxExitReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trade_id: UUID


class SandboxExitConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: UUID
    confirmation: Literal["CONFIRM_SANDBOX_SELL"]


@router.get("/manual-sandbox-sell/trades")
def manual_sandbox_trades(actor=Depends(authorize)):
    from .hilega_manual_sandbox_exit_v1 import trade_report
    return manual_buy_call(trade_report)


@router.post("/manual-sandbox-sell/review")
def manual_sandbox_sell_review(command: SandboxExitReview, actor=Depends(authorize)):
    from .hilega_manual_sandbox_exit_v1 import review_exit
    return manual_buy_call(lambda: review_exit(command.trade_id.hex))


@router.post("/manual-sandbox-sell/confirm")
def manual_sandbox_sell_confirm(command: SandboxExitConfirmation, actor=Depends(authorize)):
    from .hilega_manual_sandbox_exit_v1 import confirm_exit
    return manual_buy_call(lambda: confirm_exit(command.ticket_id.hex))


@router.get('/execution-preparation/pricing')
def execution_preparation_pricing(actor=Depends(authorize)):
    if mode()!='SIMULATION_ONLY':
        raise HTTPException(409,'PRODUCTION_SUBMISSION_DISABLED')
    try:
        from .hilega_preparation_runtime_v1.pricing_state import pricing_state
        path=Path(os.getenv('HILEGA_PRODUCTION_SIM_DB','data/research/hilega-production-workspace/sim.sqlite'))
        return pricing_state(path)
    except HTTPException:raise
    except Exception:
        raise HTTPException(503,'PREPARATION_PRICING_UNAVAILABLE') from None

@router.get('/execution-preparation')
def execution_preparation(actor=Depends(authorize)):
    try:
        from .hilega_preparation_runtime_v1 import summary
        return summary(service().store)
    except HTTPException:raise
    except Exception:raise HTTPException(503,'PREPARATION_STATE_UNAVAILABLE') from None

@router.get('/status')
def status(actor=Depends(authorize)):
    try:return report()
    except HTTPException:raise
    except Exception:raise HTTPException(503,'WORKSPACE_STATE_UNAVAILABLE') from None

@router.post('/commands')
def command(body:Command,actor=Depends(authorize)):
    if body.confirmation!='SIMULATION_ONLY':raise HTTPException(400,'SIMULATION_CONFIRMATION_REQUIRED')
    s=service()
    try:
        answer=s.command(body.action,request_id=str(body.request_id),expected_version=body.expected_version,
            session_date=body.session_date,actor=actor,position_id=body.position_id)
        return dict(result=answer,snapshot=report())
    except Blocked as exc:raise HTTPException(409,str(exc)) from None
    except Exception:raise HTTPException(503,'COMMAND_OUTCOME_UNCONFIRMED_REFRESH_STATE') from None

@asynccontextmanager
async def workspace_lifespan():
    task=None
    broker_task=None
    if os.getenv('HILEGA_PRODUCTION_WORKSPACE_MODE','DISABLED')=='SIMULATION_ONLY':
        s=service()
        # Startup block is durable. Broker checks run even with no browser connected.
        with s.store.lock():s._block('API_START_RECONCILIATION_REQUIRED')
        async def monitor():
            while True:
                def poll():
                    with s.store.lock():s._session();s._reconcile();s._watch_bridge_locked()
                try:await asyncio.to_thread(poll)
                except Exception:
                    # Unavailable state cannot permit entries; exceptions are not printed.
                    pass
                await asyncio.sleep(5)
        task=asyncio.create_task(monitor())
    if broker_observation.enabled() and mode()=='SIMULATION_ONLY':
        broker_task=asyncio.create_task(broker_observation.monitor())
    try:yield
    finally:
        if broker_task:
            broker_task.cancel()
            try:await broker_task
            except asyncio.CancelledError:pass
        if task:
            task.cancel()
            try:await task
            except asyncio.CancelledError:pass
