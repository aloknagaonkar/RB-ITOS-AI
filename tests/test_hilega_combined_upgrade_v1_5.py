"""Candidate-only policy and 1m-path tests; no live data and no IO."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from market_lab.hilega_rsi_two_route_v1 import VERSION
from market_lab.hilega_rsi_two_route_v1.engine_core import Engine as Core, entry_window_open, ENTRY_WINDOW_REASON
from market_lab.hilega_rsi_two_route_v1.engine import Engine
from market_lab.hilega_rsi_two_route_v1.previous_v14 import VERSION as V14
from market_lab.hilega_rsi_two_route_v1.previous_v14.engine import Engine as FrozenEngine
from market_lab.hilega_rsi_two_route_v1.old_policy_302 import symmetric_strength
from market_lab.hilega_rsi_two_route_v1.data import bars
from market_lab.hilega_rsi_two_route_v1.calendar import session_day
from market_lab.hilega_e08_spot_trailing_v1 import Store, Config
spec=importlib.util.spec_from_file_location('upgrade_replay',ROOT/'scripts/qualify_hilega_combined_v1_5.py')
replay=importlib.util.module_from_spec(spec);spec.loader.exec_module(replay)

DAY='2026-12-23'
START=datetime.fromisoformat(DAY+'T09:15:00+05:30')


def check_entry_window(at,expected):
    assert entry_window_open(datetime.fromisoformat(DAY+'T'+at+':00+05:30')) is expected


def check_symmetric_thresholds(side,sign):
    f=dict(wma21_rsi=50,ema3_rsi=50+sign*2,previous_wma21_rsi=50-sign*1.5)
    assert symmetric_strength(side,f)['passed']
    assert not symmetric_strength(side,dict(f,ema3_rsi=50+sign*1.999))['passed']
    assert not symmetric_strength(side,dict(f,previous_wma21_rsi=50-sign*1.499))['passed']
    assert not symmetric_strength(side,dict(f,previous_wma21_rsi=None))['passed']
    assert not symmetric_strength(side,dict(f,ema3_rsi=float('nan')))['passed']
    assert not symmetric_strength(side,dict(f,ema3_rsi=True))['passed']

class Stub(Core):
    def __init__(self,route,side):
        super().__init__(DAY)
        self.route,self.side=route,side
        self.old_context={}
        self.tracker=SimpleNamespace(update=lambda b:dict(rsi5=60,rsi9=60,wma21_rsi9=60,ema30_low=100,ema30_high=200))
    def prepare_old(self,*args): pass
    def evaluate_entry(self,frame,side):
        qualified=self.side==side
        return dict(checks={},selected_route=self.route if qualified else None,
            rsi_pass_count=5,candle_strength={},eligible_routes={self.route:qualified},
            route_checks={self.route:{}},route_blockers={self.route:[]},blockers=[])

def advance(engine,at):
    boundary=datetime.fromisoformat(DAY+'T'+at+':00+05:30')
    engine.audits=[{}]*int((boundary-START).total_seconds()/180-1)
    bar=dict(start=(boundary-timedelta(minutes=3)).isoformat(),open=150,high=152,low=149,close=151)
    minutes=[dict(timestamp=(boundary-timedelta(minutes=1)).isoformat(),open=150,high=152,low=149,close=151),
             dict(timestamp=boundary.isoformat(),open=151)]
    return engine.advance(bar,minutes)



def check_cutoff_enforced_at_final_entry_for_both_routes(route,side):
    for at in ('09:27','14:00','15:27'):
        e=Stub(route,side)
        a=advance(e,at)
        assert e.active is None and not a['events']
        assert ENTRY_WINDOW_REASON in a['entry_evaluation'][side]['blockers']
        assert a['entry_evaluation'][side]['selected_route'] is None
    for at in ('09:30','13:57'):
        e=Stub(route,side)
        assert advance(e,at)['events'][0]['event']=='ENTRY'

def check_reverse_exit_after_cutoff_without_reverse_entry():
    e=Stub('Normal Route','CE');advance(e,'13:57')
    e.side='PE';a=advance(e,'14:00')
    assert [x['event'] for x in a['events']]==['EXIT']
    assert e.active is None
    assert a['events'][0]['reasons']==['QUALIFIED_OPPOSITE_ENTRY']

def check_session_close_survives_cutoff():
    e=Stub('Normal Route','CE');advance(e,'13:57')
    a=advance(e,'15:30')
    assert [x['event'] for x in a['events']]==['EXIT']
    assert a['events'][0]['reasons']==['SESSION_END_1530']
    assert e.active is None



def check_e08_path_matches_existing_trailing_thresholds_and_gap(side,sign,profile):
    arm,dist=replay.PROFILES[profile]
    trail=replay.Trail(side,1000,profile)
    assert trail.observe(1000+sign*(arm-1)) is None
    assert trail.observe(1000+sign*(arm+5)) is None
    # Exact stop crossing modeled between OHLC points.
    stop=1000+sign*(arm+5-dist)
    assert trail.observe(stop-sign*3)==Decimal(str(stop))
    gap=replay.Trail(side,1000,profile)
    gap.observe(1000+sign*(arm+5))
    assert gap.observe(stop-sign*3,opening=True)==Decimal(str(stop-sign*3))
    # Cross-check the existing pure E08 state machine at exact stop.
    store=Store(':memory:')
    try:
        t=START
        store.open('a',side,1000,t,t,t,Config(True,'C',str(arm),str(dist)))
        for i,price in enumerate((1000+sign*(arm-1),1000+sign*(arm+5),stop),1):
            at=t+timedelta(seconds=i)
            outcome=store.evaluate('a',now=at,spot=price,spot_at=at)
            assert bool(outcome['intent'])==(i==3)
    finally:store.close()

def synthetic(day,side='CE'):
    start=datetime.fromisoformat(day+'T09:15:00+05:30')
    sign=1 if side=='CE' else -1
    p=25000.
    rows=[]
    for i in range(375):
        c=p+sign*1.1
        rows.append(dict(timestamp=(start+timedelta(minutes=i)).isoformat(),open=p,high=max(p,c)+.1,low=min(p,c)-.1,close=c,volume=None))
        p=c
    return rows


def check_real_engine_and_frozen_replay_not_same_identity(side):
    d=date.fromisoformat(DAY)
    rows=synthetic(DAY,side);seed=bars(synthetic('2026-12-22',side),date(2026,12,22))
    for cls,version in ((Engine,VERSION),(FrozenEngine,V14)):
        engine=cls(DAY,seed)
        for bar in bars(rows,d):
            engine.advance(bar,rows)
        assert engine.active is None and len(engine.audits)==125
        assert engine.snapshot()['strategy_version']==version
        if cls is Engine:
            assert all(entry_window_open(datetime.fromisoformat(t['entry_time'])) for t in engine.trades)
            assert all(not a['events'] or all(x['event']!='ENTRY' for x in a['events'])
                       for a in engine.audits if not entry_window_open(datetime.fromisoformat(a['decision_time'])))
        else:
            assert version.startswith('rsi-two-route-1.4.0')
    assert VERSION.startswith('rsi-two-route-1.5.0') and VERSION!=V14


def check_replay_end_to_end(path):
    day=date.fromisoformat(DAY)
    rows=synthetic(DAY);seed=bars(synthetic('2026-12-22'),date(2026,12,22))
    equity=replay.Equity()
    entries=replay.replay_session(day,rows,seed,'20/20',path,equity)
    assert sum(entries.values()) == equity.report()['trades']
    assert equity.report()['max_drawdown_intrabar_inr']>=equity.report()['max_drawdown_closed_trade_inr']

def check_metrics_and_special_calendar():
    e=replay.Equity();e.mark(10);e.close(8,['a']);e.mark(-4);e.close(-4,['b'])
    r=e.report()
    assert (r['profit_factor'],r['win_rate_pct'],r['modeled_net_inr_lot65'],r['max_drawdown_intrabar_inr'])==(2,50,260,390)
    assert r['max_drawdown_closed_trade_inr']==260
    days=[date(2026,11,1)+timedelta(days=i) for i in range(54)]
    assert sum(session_day(d) for d in days)==38

class UpgradeTests(unittest.TestCase):
    def test_entry_window_1(self):
        check_entry_window(*('09:27', False))
    def test_entry_window_2(self):
        check_entry_window(*('09:30', True))
    def test_entry_window_3(self):
        check_entry_window(*('13:57', True))
    def test_entry_window_4(self):
        check_entry_window(*('14:00', False))
    def test_entry_window_5(self):
        check_entry_window(*('15:27', False))
    def test_entry_window_6(self):
        check_entry_window(*('15:30', False))
    def test_symmetric_thresholds_1(self):
        check_symmetric_thresholds(*('CE', 1))
    def test_symmetric_thresholds_2(self):
        check_symmetric_thresholds(*('PE', -1))
    def test_gapwatch_opposite_override_symmetric(self):
        from market_lab.hilega_rsi_two_route_v1.old_policy_302 import make_gate
        at=START+timedelta(minutes=15)
        for direction,sign in (('BULLISH',1),('BEARISH',-1)):
            frame=dict(available_at=at.isoformat(),rsi_available_at=at.isoformat(),
                open=100,high=104,low=96,close=100+sign*3,ema10=100+sign,
                previous_ema10=100,rsi9=50+sign*6,previous_rsi9=50,
                wma21_rsi=50,previous_wma21_rsi=50-sign*1.5,ema3_rsi=50+sign*2,
                previous_ema3_rsi=50-sign*.5)
            self.assertTrue(make_gate({at:frame},symmetric=True).qualifies(direction,at))
            weak=dict(frame,previous_wma21_rsi=50-sign*1.49)
            self.assertFalse(make_gate({at:weak},symmetric=True).qualifies(direction,at))

    def test_profile_adapter_candidate_identity(self):
        import inspect
        path=ROOT/'research/hilega-e08/upgrade_v15_stage/hilega_combined_policy_v1.py'
        name='market_lab.hilega_three_minute_v1._candidate_adapter'
        spec=importlib.util.spec_from_file_location(name,path)
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        self.assertEqual(mod.VERSION,VERSION)
        self.assertIn('profile',inspect.signature(mod.NativeGate.accept_e08_candidate).parameters)

    def test_legacy_cache_pointer_untouched(self):
        import tempfile
        from unittest.mock import patch
        from market_lab.hilega_rsi_two_route_v1 import data
        day=date.fromisoformat(DAY)
        rows=synthetic(DAY)
        warm=bars(synthetic('2026-12-22'),date(2026,12,22))
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); legacy=root/data.OWN_ROOT/'replay'/DAY/'latest.json'
            legacy.parent.mkdir(parents=True);legacy.write_text('old-v14-pointer')
            with patch.object(data,'load',return_value=rows), patch.object(data,'seed',return_value=(warm,{})):
                result=data.replay(root,day)
            self.assertEqual(legacy.read_text(),'old-v14-pointer')
            target=root/data.OWN_ROOT/'replay'/VERSION/DAY/(result['cache_key']+'.json')
            self.assertTrue(target.is_file())
            self.assertEqual(result['strategy_version'],VERSION)

    def test_special_session_no_entry(self):
        day=date(2026,11,8)
        rows=[];start=datetime.fromisoformat('2026-11-08T14:20:00+05:30')
        for i in range(70):
            p=25000+i
            rows.append(dict(timestamp=(start+timedelta(minutes=i)).isoformat(),open=p,high=p+1.1,low=p-.1,close=p+1,volume=None))
        seed=bars(synthetic('2026-11-06'),date(2026,11,6))
        equity=replay.Equity()
        self.assertEqual(sum(replay.replay_session(day,rows,seed,'20/20','OHLC',equity).values()),0)

    def test_cutoff_enforced_at_final_entry_for_both_routes_1(self):
        check_cutoff_enforced_at_final_entry_for_both_routes(*('Normal Route', 'CE'))
    def test_cutoff_enforced_at_final_entry_for_both_routes_2(self):
        check_cutoff_enforced_at_final_entry_for_both_routes(*('Normal Route', 'PE'))
    def test_cutoff_enforced_at_final_entry_for_both_routes_3(self):
        check_cutoff_enforced_at_final_entry_for_both_routes(*('Old Hilega in-zone', 'CE'))
    def test_cutoff_enforced_at_final_entry_for_both_routes_4(self):
        check_cutoff_enforced_at_final_entry_for_both_routes(*('Old Hilega in-zone', 'PE'))
    def test_reverse_exit_after_cutoff_without_reverse_entry(self):
        check_reverse_exit_after_cutoff_without_reverse_entry(*())
    def test_session_close_survives_cutoff(self):
        check_session_close_survives_cutoff(*())
    def test_e08_path_matches_existing_trailing_thresholds_and_gap_1(self):
        check_e08_path_matches_existing_trailing_thresholds_and_gap(*('CE', 1, '20/20'))
    def test_e08_path_matches_existing_trailing_thresholds_and_gap_2(self):
        check_e08_path_matches_existing_trailing_thresholds_and_gap(*('CE', 1, '15/15'))
    def test_e08_path_matches_existing_trailing_thresholds_and_gap_3(self):
        check_e08_path_matches_existing_trailing_thresholds_and_gap(*('CE', 1, '20/12'))
    def test_e08_path_matches_existing_trailing_thresholds_and_gap_4(self):
        check_e08_path_matches_existing_trailing_thresholds_and_gap(*('PE', -1, '20/20'))
    def test_e08_path_matches_existing_trailing_thresholds_and_gap_5(self):
        check_e08_path_matches_existing_trailing_thresholds_and_gap(*('PE', -1, '15/15'))
    def test_e08_path_matches_existing_trailing_thresholds_and_gap_6(self):
        check_e08_path_matches_existing_trailing_thresholds_and_gap(*('PE', -1, '20/12'))
    def test_real_engine_and_frozen_replay_not_same_identity_1(self):
        check_real_engine_and_frozen_replay_not_same_identity(*('CE',))
    def test_real_engine_and_frozen_replay_not_same_identity_2(self):
        check_real_engine_and_frozen_replay_not_same_identity(*('PE',))
    def test_replay_end_to_end_1(self):
        check_replay_end_to_end(*('OHLC',))
    def test_replay_end_to_end_2(self):
        check_replay_end_to_end(*('OLHC',))
    def test_metrics_and_special_calendar(self):
        check_metrics_and_special_calendar(*())

if __name__ == '__main__':
    unittest.main()
