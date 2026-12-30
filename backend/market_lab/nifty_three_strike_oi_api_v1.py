"""Isolated API; no calls to collector controls or broker routes."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from .nifty_three_strike_oi_service_v1 import History, ROOT

router = APIRouter(tags=["NIFTY three-strike OI"])


class BaseStrike(BaseModel):
    base: int = Field(gt=0, strict=True)


def history(request):
    return getattr(request.app.state, "nifty_three_strike_history", History())


def shadow_view(view):
    from .nifty_oi_row_f_shadow_v1 import read_state
    state=read_state(view["date"])
    if state and all(k in state for k in ("session","positions","trades","decisions","observation_only")):
        view["row_f_shadow"]={k:state[k] for k in ("session","positions","trades","decisions","observation_only")}
    return view


@router.get("/api/nifty-three-strike-oi/data")
def data(request: Request, session_date: str | None = None):
    try:
        if session_date is not None:
            view=history(request).replay(session_date)
            return shadow_view(view)
        return shadow_view(history(request).data(engine=request.app.state.engine))
    except ValueError:
        if session_date is not None:
            raise HTTPException(422, "Invalid previous IST session date") from None
        raise HTTPException(503, "Three-strike history unavailable") from None
    except FileNotFoundError:
        raise HTTPException(404, "Session history not available") from None
    except Exception:
        raise HTTPException(503, "Three-strike history unavailable") from None


@router.post("/api/nifty-three-strike-oi/refresh")
def refresh(request: Request):
    try:
        return history(request).capture(request.app.state.engine)
    except Exception:
        raise HTTPException(503, "Three-strike refresh unavailable") from None


@router.post("/api/nifty-three-strike-oi/base-strike")
def base_strike(request: Request, payload: BaseStrike):
    try:
        return history(request).capture(request.app.state.engine, base=payload.base)
    except ValueError:
        raise HTTPException(422, "Invalid or unavailable base strike") from None
    except Exception:
        raise HTTPException(503, "Three-strike base selection unavailable") from None


@router.get("/nifty-three-strike-oi", include_in_schema=False)
def page():
    index = ROOT / "frontend" / "dist" / "index.html"
    if not index.is_file():
        raise HTTPException(404, "Frontend build unavailable")
    return FileResponse(index)


@router.get("/api/nifty-three-strike-oi/backtest-ledger")
def backtest_ledger():
    import json
    path = ROOT / "data/live-observation/nifty-three-strike-oi/backtest_trade_ledger_v2.json"
    if not path.is_file():
        raise HTTPException(404, "Backtest ledger not generated yet")
    import hashlib
    raw = path.read_bytes()
    result = json.loads(raw)
    artifact = path.with_name("row_f_qualified_v1.json")
    if artifact.is_file() and not artifact.is_symlink():
        try:
            f = json.loads(artifact.read_text())
            if (f.get("model") == "NIFTY_ROW_F_QUALIFIED_V1"
                    and f.get("reference_sha256") == hashlib.sha256(raw).hexdigest()
                    and f.get("sessions_count") == result.get("sessions_count")):
                result["variant_summaries"] += f["variant_summaries"]
                result["trades_by_variant"].update(f["trades_by_variant"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return result


# Register both read-only aliases on the same mounted application router.
# The sealed HILEGA source router may not load the live package's api.py.
@router.get("/api/live-shadow/hilega-rsi-two-route/trades")
@router.get("/api/nifty-three-strike-oi/trades")
def trade_monitor(session_date: str | None = None):
    from .trade_monitor_v1 import get_trades
    try:
        return get_trades(ROOT, session_date)
    except ValueError:
        raise HTTPException(422, "Invalid IST session date") from None


# This router is mounted in the running application even when its HILEGA
# router is imported from a sealed release. Do not rely on a second mount.
@router.get("/api/live-shadow/hilega-rsi-two-route/e08/ohlc-simulation")
def hilega_e08_ohlc_simulation(session_date: str, price_path: str = "OHLC"):
    from .hilega_v15_e08_ohlc_api_v1 import simulation_response
    return simulation_response(ROOT, session_date, price_path)


@router.get("/api/nifty-three-strike-oi/continuation")
def continuation(session_date: str | None = None):
    from .nifty_row_g8_forward_ui_v1 import view
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(view(ROOT, session_date), headers={"Cache-Control": "no-store"})
    except ValueError:
        raise HTTPException(422, "Invalid IST session date") from None


@router.get("/api/nifty-three-strike-oi/fec")
def fec(session_date: str | None = None):
    from .nifty_oi_fec_forward_ui_v1 import view
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(view(ROOT, session_date), headers={"Cache-Control": "no-store"})
    except ValueError:
        raise HTTPException(422, "Invalid IST session date") from None


@router.get("/api/nifty-three-strike-oi/cec")
def cec(session_date: str | None = None):
    from .nifty_oi_cec_forward_ui_v1 import view
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(view(ROOT, session_date), headers={"Cache-Control": "no-store"})
    except ValueError:
        raise HTTPException(422, "Invalid IST session date") from None


@router.get("/api/nifty-three-strike-oi/entry-attribution")
def entry_attribution(session_date: str | None = None):
    from .nifty_oi_trade_attribution_v1 import view
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(view(ROOT, session_date), headers={"Cache-Control": "no-store"})
    except ValueError:
        raise HTTPException(422, "Invalid IST session date") from None
