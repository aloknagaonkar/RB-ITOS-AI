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


@router.get("/api/nifty-three-strike-oi/data")
def data(request: Request, session_date: str | None = None):
    try:
        if session_date is not None:
            return history(request).replay(session_date)
        return history(request).data(engine=request.app.state.engine)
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
    return json.loads(path.read_text())
