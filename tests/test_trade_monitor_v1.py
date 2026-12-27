import importlib.util
from pathlib import Path
from datetime import datetime
import sqlite3
import json
import unittest
import tempfile
from unittest.mock import patch

# Load the exact staged candidate even if the VM virtualenv has an editable
# market_lab installation pointing to the running application's source tree.
candidate=Path(__file__).resolve().parents[1]/"backend/market_lab/trade_monitor_v1.py"
spec=importlib.util.spec_from_file_location("staged_trade_monitor_v1",candidate)
assert spec is not None and spec.loader is not None
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
assert Path(m.__file__).resolve()==candidate.resolve()

DAY="2026-12-28"
NOW=datetime.fromisoformat(DAY+"T10:05:00+05:30")
ENTRY=DAY+"T10:00:00+05:30"
MARK=DAY+"T10:04:59+05:30"

def trade(v="E",side="CE"):
    return dict(trade_id=DAY+"-"+v+"-1",variant=v,side=side,strike=25400,expiry="2026-12-29",
        entry_at=ENTRY,entry_ltp=100,entry_spot=25450,stop=25430 if side=="CE" else 25470,
        target=25500 if side=="CE" else 25400,observation_id=1,
        quadrants={"traded":{"quadrant":"SHORT_COVERING","key":"NSE_FO|1","strike":25400,"side":side}})

def snapshot(price=112,spot=25465,stamp=MARK):
    return dict(provider="upstox",underlying="NSE_INDEX|Nifty 50",expiry="2026-12-29",
        received_at=stamp,spot=spot,catalog=[{"strike":25400,"side":"CE","key":"NSE_FO|1"}],
        quotes=[{"key":"NSE_FO|1","ltp":price}])

def state(root,positions,closed):
    p=root/"data/live-observation/nifty-three-strike-oi";p.mkdir(parents=True,exist_ok=True)
    (p/f"row_f_shadow_{DAY}.json").write_text(json.dumps(dict(model="NIFTY_ROW_F_FORWARD_SHADOW_V1",session=DAY,
        observation_only=True,broker_execution_enabled=False,positions=positions,trades=closed)))

def db(root,rows):
    p=root/"data/lab.db";p.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(p) as c:
        c.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,session_date TEXT,snapshot TEXT)")
        c.execute("CREATE INDEX ix_observations_session_date_id ON observations(session_date,id)")
        c.executemany("INSERT INTO observations VALUES(?,?,?)",[(i,DAY,json.dumps(x)) for i,x in rows])

def case_open_close_and_no_duplication(tmp_path):
    t=trade();state(tmp_path,{"E":t,"F":None},[])
    db(tmp_path,[(1,snapshot(100,25450,ENTRY)),(2,snapshot(112,25465))])
    d=m.project(tmp_path,DAY,NOW);a=d["active_trades"][0]
    assert a["unrealized_points"]==12 and a["unrealized_pnl_inr"]==780
    assert a["peak_mfe_pts"]==15 and a["distance_to_sl_pts"]==35 and a["distance_to_target_pts"]==35
    assert a["hold_duration_min"]==5 and a["feed_age_seconds"]==1
    done=dict(t,exit_at=MARK,exit_ltp=110,exit_reason="TARGET")
    state(tmp_path,{"E":t,"F":None},[done,done])
    d=m.project(tmp_path,DAY,NOW)
    assert not d["active_trades"] and len(d["completed_trades"])==1
    assert d["completed_trades"][0]["realized_pnl_inr"]==650
    assert d["daily_summary"]["by_strategy"]["Row E"]["win_rate_pct"]==100

def case_stale_and_historical_no_live_telemetry(tmp_path):
    t=trade();state(tmp_path,{"E":t,"F":None},[])
    db(tmp_path,[(1,snapshot(112,25465,ENTRY))])
    for now in (NOW,datetime.fromisoformat("2026-12-29T10:05:00+05:30")):
        a=m.project(tmp_path,DAY,now)["active_trades"][0]
        assert a["live_ltp"] is None and a["unrealized_pnl_inr"] is None

def case_missing_exit_never_zero_fill(tmp_path):
    t=trade("F","PE");state(tmp_path,{"E":None,"F":None},[dict(t,exit_at=MARK,exit_ltp=None,exit_reason="STOP_LOSS")])
    d=m.project(tmp_path,DAY,NOW)
    assert d["completed_trades"][0]["points_earned"] is None
    assert d["daily_summary"]["by_strategy"]["Row F"]["unpriced_count"]==1
    assert d["daily_summary"]["by_strategy"]["Row F"]["net_pnl_inr"] is None

def case_hilega_pe_direction_and_profile(tmp_path):
    t=dict(trade_id=DAY+"-E08C-001",side="PE",route_name="Old Hilega in-zone",entry_time=ENTRY,entry_price=25450)
    model=dict(active_trade=t,trailing_state=dict(position_id=t["trade_id"],last_at=MARK,current_spot="25425",lowest="25420",active=True,trail="25440"),trailing_block_reason=None,trades=[],unpriced_exits=[])
    report=dict(status="VALIDATING_ACTIVE_MODEL_EXITS",timestamp=MARK,spot_ready=True)
    with patch.object(m,"hilega_state",lambda *args:(report,model)):

        a=m.project(tmp_path,DAY,NOW)["active_trades"][0]
        assert a["strategy_route"]=="HILEGA Old In-Zone" and a["unrealized_points"]==25 and a["unrealized_pnl_inr"]==1625
        assert a["distance_to_sl_pts"]==15 and a["peak_mfe_pts"]==30
        model["trailing_block_reason"]="SPOT_STREAM_DISCONNECTED"
        assert m.project(tmp_path,DAY,NOW)["active_trades"][0]["live_ltp"] is None
        model["active_trade"]=None;model["trades"]=[dict(t,exit_time=MARK,exit_price=25440,points=10,exit_reasons=["E08_SPOT_TRAILING"])]
        d=m.project(tmp_path,DAY,NOW)
        assert d["completed_trades"][0]["realized_pnl_inr"]==650
        assert d["daily_summary"]["net_pnl_inr"] is None

def case_actual_private_report_version_gate(tmp_path):
    with patch.object(Path,"home",lambda:tmp_path):
        report=tmp_path/"e08-20-20-live-validation.test";report.mkdir(mode=0o700)
        cfg=tmp_path/"config";cfg.mkdir()
        (cfg/"hilega-e08-combined-live-view.json").write_text(json.dumps(dict(session=DAY,report_directory=str(report),profile="20/20",model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",strategy_mode=m.PRIMARY)))
        body=dict(session=DAY,observation_only=True,validation_only=True,broker_execution_enabled=False,native_owner_mutation=False,
            strategy_mode=m.PRIMARY,strategy_version=m.VERSION,strategy_id="RSI_TWO_ROUTE_CONFIRMED_MIDPOINT",primary_profile="20/20",
            entry_policy_unchanged=True,legacy_exits_retained=True,models={"combined-20-20":dict(session_date=DAY,execution_enabled=False,
            broker_orders_sent=False,trailing_enabled=True,e08_configuration=dict(activation_points=20,trailing_distance_points=20),trades=[])})
        p=report/"STATUS.json";p.write_text(json.dumps(body))
        assert m.hilega_state(tmp_path,DAY,NOW)
        body["strategy_version"]="1.4.0";p.write_text(json.dumps(body))
        assert m.hilega_state(tmp_path,DAY,NOW) is None

def case_ws_existing_subscription_exact_contract(tmp_path):
    p=tmp_path/"data/live-observation/hilega-strike-observation-v1";p.mkdir(parents=True)
    body=dict(observation_only=True,orders_enabled=False,stream_connected=True,generated_at=MARK,quotes={"NSE_FO|1":dict(instrument_key="NSE_FO|1",ltp=115,expiry="2026-12-29",feed_timestamp=MARK,timestamp_basis="UPSTOX_FEED_MESSAGE_TIME")})
    f=p/"active-live-quotes.json";f.write_text(json.dumps(body))
    assert m.cached_option_marks(tmp_path,[trade()],NOW)[trade()["trade_id"]]==(115,MARK)
    body["quotes"]["NSE_FO|1"]["expiry"]="2026-12-30";f.write_text(json.dumps(body))
    assert not m.cached_option_marks(tmp_path,[trade()],NOW)

def case_invalid_date(tmp_path):
    for day in ("../../etc/passwd","20261228","9999-12-31"):
        try:m.get_trades(tmp_path,day)
        except ValueError:pass
        else:raise AssertionError(day)

def case_bounded_mfe_catchup(tmp_path):
    state(tmp_path,{"E":trade(),"F":None},[])
    db(tmp_path,[(i,snapshot(112,25450+i)) for i in range(1,101)])
    first=m.project(tmp_path,DAY,NOW)["active_trades"][0]
    second=m.project(tmp_path,DAY,NOW)["active_trades"][0]
    assert not first["mfe_complete"] and second["mfe_complete"] and second["peak_mfe_pts"]==100


def case_mounted_aliases(tmp_path):
    """Mount only the candidate NIFTY router, as on the existing VM.
    Isolate the router import from editable installed market_lab packages.
    Stub only the pre-existing history-service dependency, not the new routes.
    """
    import sys
    import types
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    name="_trade_monitor_route_test"
    package=types.ModuleType(name)
    package.__path__=[str(candidate.parent)]
    service=types.ModuleType(name+".nifty_three_strike_oi_service_v1")
    service.ROOT=tmp_path
    service.History=type("History",(),{})
    with patch.dict(sys.modules,{name:package,service.__name__:service,name+".trade_monitor_v1":m}):
        router_path=candidate.with_name("nifty_three_strike_oi_api_v1.py")
        route_spec=importlib.util.spec_from_file_location(name+".nifty_three_strike_oi_api_v1",router_path)
        assert route_spec is not None and route_spec.loader is not None
        router=importlib.util.module_from_spec(route_spec)
        sys.modules[router.__name__]=router
        route_spec.loader.exec_module(router)
        app=FastAPI()
        app.include_router(router.router)
        with TestClient(app) as client:
            paths=("/api/nifty-three-strike-oi/trades","/api/live-shadow/hilega-rsi-two-route/trades")
            versions=[]
            for path in paths:
                response=client.get(path,params={"session_date":"2026-01-01"})
                assert response.status_code==200,response.text
                body=response.json()
                assert body["observation_only"] is True and body["execution_enabled"] is False
                assert body["session_date"]=="2026-01-01"
                assert body["active_trades"]==[] and body["completed_trades"]==[]
                assert client.get(path,params={"session_date":"9999-12-31"}).status_code==422
                versions.append(body)
            assert versions[0]==versions[1]


class TradeMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
    def test_open_close(self):case_open_close_and_no_duplication(self.path)
    def test_stale(self):case_stale_and_historical_no_live_telemetry(self.path)
    def test_unpriced(self):case_missing_exit_never_zero_fill(self.path)
    def test_hilega(self):case_hilega_pe_direction_and_profile(self.path)
    def test_private_report(self):case_actual_private_report_version_gate(self.path)
    def test_ws_cache(self):case_ws_existing_subscription_exact_contract(self.path)
    def test_bad_date(self):case_invalid_date(self.path)
    def test_mfe(self):case_bounded_mfe_catchup(self.path)
    def test_mounted_aliases(self):case_mounted_aliases(self.path)

if __name__=="__main__":unittest.main()
