"""Offline eligibility and independent BE30 shadow regressions."""
from datetime import timedelta
import json
from pathlib import Path

import pytest

from market_lab import nifty_oi_row_f_shadow_v1 as sh
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_three_strike_oi_service_v1 as svc
from test_nifty_row_f_v1 import T, row, snap
from test_nifty_three_strike_oi_commentary_v1 import row as market_row


def candidate(side="CE"):
    r=row()
    if side=="PE":
        r.update(signal=dict(direction="BEARISH",score=6),support=[],
                 resistance=[dict(strike=25370,distance=10)])
        r["recommendations"]["ITM"].update(action="BUY PUT (PE)",reason="Chhat Rejection: test",
                side="PE",strike=25350,ltp=100,stop=25390,target=25280)
    else:
        r["recommendations"]["ITM"]["target"]=25440
    return r,dict(open=25350 if side=="CE" else 25370,close=25360)


@pytest.mark.parametrize("side",["CE","PE"])
@pytest.mark.parametrize("distance,allowed",[(0,True),(20,True),(20.01,False),(None,False)])
def test_distance(side,distance,allowed):
    r,body=candidate(side)
    r["support" if side=="CE" else "resistance"][0]["distance"]=distance
    assert sh.eligible(r,body) is allowed
    if not allowed:assert sh.eligibility_reason(r,body)=="wall_distance"


@pytest.mark.parametrize("side",["CE","PE"])
def test_missing_pcr_fail_closed(side):
    r,body=candidate(side)
    r["pcr"]=None
    assert not sh.eligible(r,body)
    assert sh.eligibility_reason(r,body)=="pcr_missing"
    state=sh.new(T.date().isoformat())
    sh.enter(state,r,body,evidence(),T,13)
    assert all(v is None for v in state["positions"].values())
    assert state[sh.BE30]["position"] is None
    assert state["decisions"][-1]["eligibility_reason"]=="pcr_missing"


@pytest.mark.parametrize("hour,minute,second,allowed",[(9,29,59,False),(9,30,0,True),
    (13,57,0,True),(14,0,0,True),(14,0,1,False),(14,3,0,False)])
def test_ist_cutoff(hour,minute,second,allowed):
    r,body=candidate()
    # UTC timestamp exercises conversion.
    r["time"]=T.replace(hour=hour,minute=minute,second=second).astimezone(svc.timezone.utc).isoformat()
    assert sh.eligible(r,body) is allowed
    assert svc.row_e_entry_window(svc.stamp(r["time"])) is allowed


def test_service_missing_pcr_and_zero_touch():
    # Build an actual recommendation at an exact support touch.
    first=market_row(spot=25400)
    current=market_row(at=T+timedelta(minutes=3),history=[first],spot=25400,pe=600000)
    assert current["support"][0]["distance"]==0
    assert current["signal"]["direction"]=="BULLISH"
    assert current["recommendations"]["ITM"]["action"]=="BUY CALL (CE)"
    current["pcr"]=None
    rec=svc.recommendation(current,first)
    assert "BUY" not in rec["action"]
    assert rec["eligibility_reason"]=="pcr_missing"


def evidence(quadrant="SHORT_COVERING",opposing="LONG_BUILDUP"):
    return dict(traded=dict(quadrant=quadrant),opposing_wall=dict(quadrant=opposing))


def opened(side="CE",quadrant="SHORT_COVERING"):
    state=sh.new(T.date().isoformat())
    r,body=candidate(side)
    sh.enter(state,r,body,evidence(quadrant),T,13)
    return state,r,body


def tick(state,i,spot,price=99,*,received=None,expiry="2026-12-29",omit_leg=False):
    at=T+timedelta(seconds=15*i)
    s=snap(received or at,price,800,expiry=expiry)
    s["spot"]=spot
    s["quotes"][1]["ltp"]=price
    if omit_leg:s["quotes"]=[]
    sh.consume(state,13+i,at,s)


@pytest.mark.parametrize("side",["CE","PE"])
@pytest.mark.parametrize("quadrant",["SHORT_COVERING","LONG_UNWINDING"])
def test_be30_threshold_exit_and_baseline_isolation(side,quadrant):
    state,r,body=opened(side,quadrant)
    sign=1 if side=="CE" else -1
    entry=r["spot"]
    overlay=state[sh.BE30]
    baseline_before=json.loads(sh.canonical(state["positions"]))
    tick(state,1,entry+sign*29.9)
    assert not overlay["position"]["be_armed"]
    tick(state,2,entry+sign*30)
    assert overlay["position"]["be_armed"]
    assert overlay["position"]["be_armed_at"]==(T+timedelta(seconds=30)).isoformat()
    assert state["positions"]==baseline_before
    tick(state,3,entry+sign*0.1)
    assert overlay["position"] is not None
    tick(state,4,entry,price=98)
    assert overlay["position"] is None
    trade=overlay["trades"][0]
    assert trade["exit_reason"]=="BREAKEVEN_30PT"
    assert trade["exit_ltp"]==98
    assert trade["itm_pnl"]==(98-r["recommendations"]["ITM"]["ltp"])*65
    assert state["trades"]==[]
    assert state["positions"]==baseline_before
    tick(state,5,r["recommendations"]["ITM"]["target"],price=125)
    assert [x["exit_reason"] for x in state["trades"]]==["TARGET","TARGET"]
    assert state["positions"]=={"E":None,"F":None}
    assert len(overlay["trades"])==1


@pytest.mark.parametrize("quadrant",["LONG_BUILDUP","SHORT_BUILDUP","FLAT","UNAVAILABLE"])
def test_be30_uses_same_itm_gate(quadrant):
    state,*_=opened(quadrant=quadrant)
    assert state["positions"]["E"] is not None
    assert state["positions"]["F"] is None
    assert state[sh.BE30]["position"] is None


def test_stale_duplicate_wrong_expiry_and_restart(tmp_path):
    state,r,_=opened()
    entry=r["spot"]
    tick(state,1,entry+30,received=T-timedelta(seconds=200))
    tick(state,2,entry+30,expiry="2026-12-30")
    assert not state[sh.BE30]["position"]["be_armed"]
    tick(state,3,entry+30)
    path=tmp_path/f"row_f_shadow_{state['session']}.json"
    sh.atomic(path,state)
    state=sh.read_state(state["session"],tmp_path)
    assert state[sh.BE30]["position"]["be_armed"]
    # Same received_at cannot trigger a second price observation.
    tick(state,4,entry,received=T+timedelta(seconds=45))
    assert state[sh.BE30]["position"] is not None
    tick(state,5,entry,omit_leg=True)
    assert state[sh.BE30]["trades"][0]["itm_pnl"] is None
    assert state["positions"]["F"] is not None


def test_unarmed_stop_and_independent_reentry():
    state,r,body=opened()
    tick(state,1,r["recommendations"]["ITM"]["stop"])
    assert [t["exit_reason"] for t in state["trades"]]==["STOP_LOSS","STOP_LOSS"]
    assert state[sh.BE30]["trades"][0]["exit_reason"]=="STOP_LOSS"
    # Legacy state can be loaded without adopting an existing F position.
    old,r,body=opened()
    del old[sh.BE30]
    tick(old,1,r["spot"]+30)
    assert old[sh.BE30]["position"] is None
    assert old["positions"]["F"] is not None
    # A new fresh slot may open BE30 independently while F is still occupied.
    r["time"]=(T+timedelta(minutes=3)).isoformat()
    sh.enter(old,r,body,evidence(),T+timedelta(minutes=3),20)
    assert old[sh.BE30]["position"]["observation_id"]==20
    assert old["positions"]["F"]["observation_id"]==13


@pytest.mark.parametrize("side,pcr,allowed",[
    ("CE",0.90,True),("CE",0.899,False),("CE",1.5,True),
    ("PE",1.15,True),("PE",1.151,False),("PE",0.8,True),
    ("CE",float("nan"),False),("PE",float("inf"),False)])
def test_pcr_directionality(side,pcr,allowed):
    r,body=candidate(side)
    r["pcr"]=pcr
    assert sh.eligible(r,body) is allowed


def test_be30_end_of_day_and_no_assumed_option_fill():
    state,r,_=opened()
    at=T.replace(hour=15,minute=15)
    s=snap(at,95,800)
    s["quotes"][0]["oi"]=None
    sh.consume(state,14,at,s)
    assert [t["exit_reason"] for t in state["trades"]]==["EOD_1515","EOD_1515"]
    t=state[sh.BE30]["trades"][0]
    assert t["exit_reason"]=="EOD_1515" and t["exit_ltp"]==95
    assert t["itm_pnl"]==(95-r["recommendations"]["ITM"]["ltp"])*65


def test_be30_gap_through_original_stop():
    state,r,_=opened()
    tick(state,1,r["spot"]+30)
    tick(state,2,r["recommendations"]["ITM"]["stop"]-1,price=80)
    assert [t["exit_reason"] for t in state["trades"]]==["STOP_LOSS","STOP_LOSS"]
    t=state[sh.BE30]["trades"][0]
    assert t["exit_reason"]=="BREAKEVEN_30PT"
    assert t["itm_pnl"]==(80-r["recommendations"]["ITM"]["ltp"])*65


def test_overlay_only_invalid_snapshot_does_not_stall_baselines():
    state,r,_=opened()
    state["positions"]={"E":None,"F":None}
    # Missing spot should not poison the shared forward cursor.
    at=T+timedelta(seconds=15)
    s=snap(at,101,800)
    s["spot"]=None
    sh.consume(state,14,at,s)
    assert state["cursor"]==14
    assert state["positions"]=={"E":None,"F":None}
    assert state[sh.BE30]["position"] is not None
    assert not state[sh.BE30]["position"]["be_armed"]
