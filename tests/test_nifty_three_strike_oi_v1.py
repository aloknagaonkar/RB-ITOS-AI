from datetime import datetime, timedelta
import pytest
from market_lab import nifty_three_strike_oi_service_v1 as svc

DAY = datetime(2026, 12, 22, 10, 0, tzinfo=svc.IST)


def snap(at=DAY, spot=25992, ce=100_000, pe=100_000, changes=None, missing=False, expiry="2026-12-22"):
    catalog, quotes = [], []
    changes = changes or {}
    for strike in range(25400, 26601, 50):
        for side in ("CE", "PE"):
            key = f"{strike}-{side}"
            previous = 2_000_000 if strike in (25900, 25950, 26000, 26050) else 100_000
            chg = changes.get((strike, side), ce if side == "CE" else pe)
            catalog.append(dict(key=key, strike=strike, side=side))
            quotes.append(dict(key=key, oi=previous+chg, prev_oi=None if missing and strike==25950 and side=="PE" else previous, volume=10, ltp=100.5))
    return dict(provider="upstox", underlying=svc.UNDERLYING, expiry=expiry, received_at=at.isoformat(),
                spot=spot, catalog=catalog, quotes=quotes)


@pytest.mark.parametrize("changes,label", [
    ([1_200_000], "BULLISH (6)"), ([-1_200_000],"BEARISH (6)"),
    ([600_000,600_000],"BULLISH (4)"), ([-600_000,-600_000],"BEARISH (4)"),
    ([200_000]*3,"BULLISH (1)"), ([-200_000]*3,"BEARISH (1)"),
    ([199_999,600_000,600_000],None), ([600_000,-600_000],None), ([None,1_200_000],None)])
def test_cricket(changes,label):
    signal=svc.cricket(changes)
    assert (signal["label"] if signal else None)==label


def test_analytics():
    spot, rows=svc.unpack(snap())
    assert spot==25992 and rows[25950]["put_chg"]==100000
    row=svc.make_row(snap(),1,DAY,25900,[])
    assert [r["strike"] for r in row["selected"]]==[25900,25950,26000]
    assert row["support"][0]["strike"]==25950 and row["resistance"][0]["strike"]==26000
    assert row["change"] is None and row["signal"] is None and row["pcr"]==1
    assert all(abs(r["strike"]-spot)<=500 for r in row["ladder"])
    nextrow=svc.make_row(snap(DAY+timedelta(minutes=3),pe=500000),2,DAY+timedelta(minutes=3),25900,[row])
    assert nextrow["change"]==1_200_000 and nextrow["signal"]["score"]==6


def test_missing_oi_and_gap():
    row=svc.make_row(snap(missing=True),1,DAY,25900,[])
    assert row["difference"] is None and row["selected"][1]["put_chg"] is None
    nextrow=svc.make_row(snap(DAY+timedelta(minutes=6),pe=500000),2,DAY+timedelta(minutes=6),25900,[row])
    assert nextrow["signal"] is None and nextrow["change"] is None
    clean=svc.make_row(snap(),1,DAY,25900,[])
    changed=svc.make_row(snap(DAY+timedelta(minutes=3),pe=500000),2,DAY+timedelta(minutes=3),25950,[clean])
    assert changed["signal"] is None and changed["change"] is None


@pytest.mark.parametrize("bull", [True,False])
def test_prior_wall_and_unwinding(bull):
    first=svc.make_row(snap(),1,DAY,25900,[])
    at=DAY+timedelta(minutes=3)
    changes={(26000,"CE"):-100000} if bull else {(25950,"PE"):-100000}
    nextrow=svc.make_row(snap(at,spot=26005 if bull else 25945,ce=100000 if bull else 600000,
                              pe=600000 if bull else 100000,changes=changes),2,at,25900,[first])
    a=nextrow["recommendations"]["ITM"]
    assert a["action"]==("BUY CALL (CE)" if bull else "BUY PUT (PE)")
    assert a["confidence"]=="HIGH CONFIDENCE"
    assert a["stop"]==(25980 if bull else 25970)
    assert (a["target"]>nextrow["spot"]) if bull else (a["target"]<nextrow["spot"])
    assert a["ltp"]==100.5
    assert nextrow["recommendations"]["ATM"]["strike"]==round(nextrow["spot"]/50)*50


def test_early_session():
    at=DAY.replace(hour=9,minute=15)
    first=svc.make_row(snap(at),1,at,25900,[])
    nxt=at+timedelta(minutes=3)
    row=svc.make_row(snap(nxt,spot=26005,pe=600000,changes={(26000,"CE"):-100000}),2,nxt,25900,[first])
    assert row["recommendations"]["ITM"]["action"]=="NO TRADE / WAIT"
    assert row["recommendations"]["ITM"]["strike"] is not None
    assert "EARLY SESSION" in row["recommendations"]["ITM"]["reason"]
    assert row["recommendations"]["ITM"]["strike"] == 25950


def test_history_duplicate_range_lock_reset(monkeypatch,tmp_path):
    history=svc.History(tmp_path/"history.json")
    monkeypatch.setattr(svc,"read_source",lambda engine,at:(int(at.timestamp()),snap(at,spot=25992 if at==DAY else 26005)))
    first=history.capture(None,DAY)
    assert first["base"]==25900
    same=history.capture(None,DAY+timedelta(seconds=10))
    assert len(same["rows"])==1 and same["base"]==25900
    nextrow=history.capture(None,DAY+timedelta(minutes=3))
    assert len(nextrow["rows"])==2 and nextrow["outside_range"]
    changed=history.capture(None,DAY+timedelta(minutes=3),base=26000)
    assert changed["base"]==26000 and len(changed["rows"])==2 and changed["latest"]["change"] is None
    tomorrow=history.data(DAY+timedelta(days=1))
    assert tomorrow["rows"]==[] and tomorrow["base"] is None


def test_fail_closed(monkeypatch,tmp_path):
    history=svc.History(tmp_path/"history.json")
    monkeypatch.setattr(svc,"read_source",lambda engine,at:None)
    assert history.capture(None,DAY)["status"]=="STALE_OR_MISSING_PCR_DATA"
    assert history.capture(None,DAY.replace(hour=16))["status"]=="MARKET_CLOSED"
    assert not history.path.exists()


def test_read_only_database(tmp_path):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session
    from market_lab.storage import Observation
    engine=create_engine(f"sqlite:///{tmp_path/'pcr.db'}")
    Observation.__table__.create(engine)
    with Session(engine) as db, db.begin():
        db.add(Observation(config_id=1,recorded_at=DAY.astimezone(svc.timezone.utc).isoformat(),
                           session_date=DAY.date().isoformat(),snapshot=snap(),evaluation={}))
    commands=[]
    @event.listens_for(engine,"before_cursor_execute")
    def observe(conn,cursor,statement,parameters,context,executemany):
        commands.append(statement.strip().split()[0].upper())
    source=svc.read_source(engine,DAY)
    assert source and source[1]["spot"]==25992
    assert svc.read_source(engine,DAY+timedelta(minutes=3)) is None
    assert svc.source_info(engine,DAY)["expiry"]=="2026-12-22"
    assert commands and set(commands)=={"SELECT"}


def test_api_namespace():
    from market_lab.nifty_three_strike_oi_api_v1 import router
    assert {route.path for route in router.routes}=={
        "/api/nifty-three-strike-oi/data","/api/nifty-three-strike-oi/refresh","/api/nifty-three-strike-oi/base-strike","/api/nifty-three-strike-oi/backtest-ledger","/nifty-three-strike-oi"}


def test_watchlist_and_missing_walls():
    first=svc.make_row(snap(),1,DAY,25900,[])
    at=DAY+timedelta(minutes=3)
    row=svc.make_row(snap(at,pe=500000),2,at,25900,[first])
    assert row["recommendations"]["ITM"]["action"]=="TRADE NEARING · GET READY"
    row["resistance"]=[]
    assert svc.recommendation(row,first)["action"]=="NO TRADE / WAIT"


def test_source_freshness_separate_from_snapshot(monkeypatch,tmp_path):
    h=svc.History(tmp_path/"history.json")
    monkeypatch.setattr(svc,"read_source",lambda engine,at:(1,snap(at)))
    h.capture(None,DAY)
    monkeypatch.setattr(svc,"source_info",lambda engine,at:{"id":2,"received_at":at.isoformat(),"expiry":"2026-12-22"})
    assert h.data(DAY+timedelta(seconds=150),engine=object())["status"]=="AVAILABLE"
    assert h.data(DAY+timedelta(seconds=200),engine=object())["status"]=="SCHEDULER_BEHIND"
    monkeypatch.setattr(svc,"source_info",lambda engine,at:None)
    assert h.data(DAY+timedelta(seconds=150),engine=object())["status"]=="STALE_OR_MISSING_PCR_DATA"


def test_http_api_isolated(monkeypatch,tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from market_lab.nifty_three_strike_oi_api_v1 import router
    original_clock=svc.clock
    monkeypatch.setattr(svc,"clock",lambda now=None:original_clock(now or DAY))
    monkeypatch.setattr(svc,"read_source",lambda engine,at:(1,snap(at)))
    monkeypatch.setattr(svc,"source_info",lambda engine,at:{"id":1,"received_at":at.isoformat(),"expiry":"2026-12-22"})
    app=FastAPI()
    app.state.engine=object()
    app.state.nifty_three_strike_history=svc.History(tmp_path/"history.json")
    app.include_router(router)
    client=TestClient(app)
    assert client.get("/api/nifty-three-strike-oi/data").json()["status"]=="SCHEDULER_BEHIND"
    assert client.post("/api/nifty-three-strike-oi/refresh").json()["base"]==25900
    assert client.post("/api/nifty-three-strike-oi/base-strike",json={"base":25925}).status_code==422
    assert client.post("/api/nifty-three-strike-oi/base-strike",json={"base":25950}).json()["base"]==25950
    assert client.get("/api/nifty-three-strike-oi/data").json()["status"]=="AVAILABLE"
    assert client.get("/api/state").status_code==404


def test_three_stage_and_1400_cutoff():
    # 1. Score 1 (3 Singles) at wall -> Stage 2 TRADE NEARING with proposed strike
    first = svc.make_row(snap(), 1, DAY, 25900, [])
    t2 = DAY + timedelta(minutes=3)
    row_s1 = svc.make_row(snap(t2, spot=26005, pe=250000, changes={(26000, "CE"): -50000}), 2, t2, 25900, [first])
    assert row_s1["recommendations"]["ITM"]["action"] == "TRADE NEARING · GET READY"
    assert row_s1["recommendations"]["ITM"]["strike"] is not None
    # 2. Score 6 (1 Six) at wall before 14:00 -> Stage 3 BUY CALL (CE)
    t3 = DAY + timedelta(minutes=6)
    row_s6 = svc.make_row(snap(t3, spot=26005, pe=600000, changes={(26000, "CE"): -1400000}), 3, t3, 25900, [first, row_s1])
    assert row_s6["recommendations"]["ITM"]["action"] == "BUY CALL (CE)"
    # 3. After 14:00 IST -> Stage 1 NO TRADE / WAIT with proposed strike
    t_late = DAY.replace(hour=14, minute=6)
    row_late = svc.make_row(snap(t_late, spot=26005, pe=600000, changes={(26000, "CE"): -1400000}), 4, t_late, 25900, [first, row_s1, row_s6])
    assert row_late["recommendations"]["ITM"]["action"] == "NO TRADE / WAIT"
    assert row_late["recommendations"]["ITM"]["strike"] is not None
