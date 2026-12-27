"""Isolated qualification: exact numerical runner, separate caches, no data fetch."""
import importlib.util
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from market_lab.hilega_rsi_two_route_v1 import e08_ohlc_replay as sim
from market_lab.hilega_rsi_two_route_v1.calendar import IST, SPECIAL, required_sessions, session_day
from market_lab.hilega_rsi_two_route_v1.data import bars, ROOTS
from market_lab.hilega_rsi_two_route_v1 import VERSION
# The deployed API mounts the NIFTY router; the HILEGA router can be sealed.
# Stub only its pre-existing history dependency for isolated routing tests.
import types
import importlib
from fastapi import FastAPI
from fastapi.testclient import TestClient
service=types.ModuleType('market_lab.nifty_three_strike_oi_service_v1')
service.ROOT=ROOT
service.History=type('History',(),{})
with patch.dict(sys.modules,{service.__name__:service}):
    api=importlib.import_module('market_lab.nifty_three_strike_oi_api_v1')
spec=importlib.util.spec_from_file_location('qualified_runner',ROOT/'scripts/qualify_hilega_combined_v1_5.py')
baseline=importlib.util.module_from_spec(spec);spec.loader.exec_module(baseline)

DAY=date(2026,12,22)

def rows(day):
    start=datetime.combine(day,time(14,20) if day==SPECIAL else time(9,15),tzinfo=IST)
    values=[]
    for i in range(70 if day==SPECIAL else 375):
        # Variable trend and reversals, deterministic synthetic candles.
        price=25000+(i%90 if (i//90)%2==0 else 90-i%90)*3+(day.day%5)
        close=price+(2 if (i//90)%2==0 else -2)
        values.append(dict(timestamp=(start+timedelta(minutes=i)).isoformat(),open=float(price),high=float(max(price,close)+1),low=float(min(price,close)-1),close=float(close),volume=None))
    return values

class Tests(unittest.TestCase):
    def test_parity_and_cache_isolation(self):
        warm=required_sessions(DAY)
        seed=[b for d in warm for b in bars(rows(d),d)]
        with TemporaryDirectory() as tmp:
            repo=Path(tmp)
            folder=repo/ROOTS[0];folder.mkdir(parents=True)
            for d in [*warm,DAY]:
                (folder/(str(d)+'.json')).write_text(json.dumps(dict(session_date=str(d),underlying='NSE_INDEX|Nifty 50',candles=rows(d))))
            keys=[]
            for path in ('OHLC','OLHC'):
                equity=baseline.Equity()
                routes=baseline.replay_session(DAY,rows(DAY),seed,'20/20',path,equity)
                result=sim.simulate(repo,DAY,path)
                self.assertEqual(result['summary'],dict(equity.report(),entries_by_route=dict(routes)))
                self.assertEqual(len(result['audit']),125)
                self.assertEqual(len(result['trades']),result['summary']['trades'])
                self.assertTrue(result['observation_only'])
                self.assertFalse(result['recorded_live'])
                self.assertFalse(result['execution_enabled'])
                self.assertFalse(result['tick_continuity_verified'])
                with patch.object(sim,'replay_session',side_effect=AssertionError('cache miss')):
                    self.assertEqual(result,sim.simulate(repo,DAY,path))
                app=FastAPI();app.include_router(api.router)
                with patch.object(api,'ROOT',repo):
                    response=TestClient(app).get('/api/live-shadow/hilega-rsi-two-route/e08/ohlc-simulation',params={'session_date':str(DAY),'price_path':path})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json()['cache_key'],result['cache_key'])
                keys.append(result['cache_key'])
            self.assertNotEqual(*keys)
            self.assertFalse((repo/sim.OWN_ROOT/'replay').exists())
            self.assertEqual(len(list((repo/sim.OWN_ROOT/'e08_ohlc_simulation'/VERSION).rglob('*.json'))),2)
            print('QUALIFIED_RUNNER_PATH_PARITY_PASS',result['summary']['trades'])
    def test_missing_invalid_and_route(self):
        app=FastAPI();app.include_router(api.router)
        with TemporaryDirectory() as tmp,patch.object(api,'ROOT',Path(tmp)):
            c=TestClient(app)
            url='/api/live-shadow/hilega-rsi-two-route/e08/ohlc-simulation'
            for params,status,detail in [
                ({'session_date':'bad'},400,'DATE_MUST_BE_YYYY_MM_DD'),
                ({'session_date':str(DAY),'price_path':'NO'},409,'INVALID_PRICE_PATH'),
                ({'session_date':'2026-12-26'},409,'NON_TRADING_SESSION'),
                ({'session_date':str(DAY)},409,'MISSING_OR_INVALID_CANDLES:'+str(DAY))]:
                r=c.get(url,params=params);self.assertEqual(r.status_code,status);self.assertEqual(r.json()['detail'],detail)
            self.assertEqual(list(Path(tmp).iterdir()),[])
    @unittest.skipUnless(os.getenv('HILEGA_REPLAY_QUAL_REPO'),'VM evidence not mounted')
    def test_real_qualified_session(self):
        repo=Path(os.environ['HILEGA_REPLAY_QUAL_REPO'])
        target=sim.load(repo,DAY,source=None)
        warm={d:sim.load(repo,d,source=None) for d in required_sessions(DAY)}
        seed=[b for d,r in warm.items() for b in bars(r,d)]
        with TemporaryDirectory() as tmp,patch.object(sim,'load',side_effect=lambda root,d,source=None:target if d==DAY else warm[d]):
            for path in ('OHLC','OLHC'):
                equity=baseline.Equity()
                routes=baseline.replay_session(DAY,target,seed,'20/20',path,equity)
                result=sim.simulate(Path(tmp),DAY,path)
                self.assertEqual(result['summary'],dict(equity.report(),entries_by_route=dict(routes)))
                print('REAL_SESSION_PARITY_PASS',str(DAY),path,result['summary']['trades'])

    def test_trail_direction_and_open_gap(self):
        for side,sign in [('CE',1),('PE',-1)]:
            t=sim.Trail(side,25000,'20/20')
            self.assertIsNone(t.observe(25000+sign*30))
            self.assertEqual(t.observe(25000+sign*5),25000+sign*10)
            t=sim.Trail(side,25000,'20/20')
            self.assertIsNone(t.observe(25000+sign*30))
            self.assertEqual(t.observe(25000+sign*5,opening=True),25000+sign*5)

if __name__=='__main__':unittest.main()
