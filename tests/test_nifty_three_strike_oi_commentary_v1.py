"""Deterministic offline tests; no database/Upstox/strategy/worker access."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from market_lab import nifty_three_strike_oi_service_v1 as svc

DAY = datetime(2026,12,23,10,0,tzinfo=svc.IST)


def snap(at=DAY, spot=25420, ce=100000, pe=100000, missing=False, overrides=None):
    catalog,quotes=[],[]
    for strike in range(24800,25901,50):
        for side in ('CE','PE'):
            key=f'{strike}-{side}'
            prev=2000000 if strike in (25300,25400,25450,25500) else 100000
            if strike==25000 and side=='PE':prev=9000000
            chg=(overrides or {}).get((strike,side),ce if side=='CE' else pe)
            catalog.append(dict(key=key,strike=strike,side=side))
            quotes.append(dict(key=key,oi=prev+chg,prev_oi=None if missing and strike==25400 and side=='PE' else prev,volume=5,ltp=100.5))
    return dict(provider='upstox',underlying=svc.UNDERLYING,expiry='2026-12-29',received_at=at.isoformat(),spot=spot,catalog=catalog,quotes=quotes)


def row(at=DAY, history=None, **kwargs):
    return svc.make_row(snap(at,**kwargs),int(at.timestamp()),at,25400,history or [])


class CommentaryTests(unittest.TestCase):
    def test_tactical_and_positional(self):
        x=row()
        self.assertEqual(x['active_support']['strike'],25400)
        self.assertEqual(x['major_support']['strike'],25000)
        self.assertEqual(x['active_resistance']['strike'],25450)
        self.assertEqual(x['major_resistance']['strike'],25500)
        self.assertEqual(x['active_support']['role'],'TACTICAL')

    def test_fallback_and_exact_150(self):
        rows=[dict(strike=25000,put_oi=9000000,put_chg=100),dict(strike=25300,put_oi=1000000,put_chg=100)]
        self.assertEqual(svc.zones(rows,25450,'put')[0]['strike'],25300)
        self.assertEqual(svc.zones(rows,25451,'put')[0]['role'],'FALLBACK')
        self.assertEqual(svc.zones(rows,25451,'put')[0]['strike'],25000)

    def test_cricket_labels_both_directions_and_thresholds(self):
        for sign in (-1,1):
            for values,expected in (([1200000],'1 SIX HIT'),([600000,600000],'2 FOURS HIT'),([200000]*3,'3 SINGLES HIT'),([600000],'1/2 FOUR BUILDING'),([200000,200000],'2/3 SINGLES BUILDING'),([200000],'1/3 SINGLE BUILDING'),([199999],'DOT BALL')):
                self.assertEqual(svc.cricket_hit([sign*v for v in values])['cricket_badge'],expected)
        self.assertEqual(svc.cricket_hit([None])['cricket_badge_type'],'UNAVAILABLE')
        self.assertFalse(svc.cricket_hit([800000,-800000])['signal_hit'])

    def test_breakdown_next_tactical_target_and_candle_truth(self):
        prev=row(); x=row(DAY+timedelta(minutes=3),[prev],spot=25380,ce=600000)
        self.assertEqual(x['break_context']['wall']['strike'],25400)
        self.assertEqual(x['active_support']['strike'],25300)
        self.assertEqual(x['recommendations']['ITM']['target'],25300)
        self.assertEqual(x['recommendations']['ITM']['stop'],25420)
        self.assertEqual(x['market_commentary']['gates_passed_count'],3)
        guide=x['market_commentary']['candle_execution_guide']
        self.assertEqual(guide['stage_badge'],'ENTRY WINDOW OPEN')
        self.assertIn('10:00–10:03',guide['target_candle_window'])
        self.assertFalse(guide['candle_close_verified'])
        self.assertIn('verify completed 3-min candle body close on chart',guide['chart_rule'])
        self.assertNotEqual(x['market_commentary']['recommendation']['strike'],x['market_commentary_atm']['recommendation']['strike'])

    def test_late_breakdown_and_no_chase(self):
        prev=row(); x=row(DAY+timedelta(minutes=3),[prev],spot=25371,ce=600000)
        self.assertEqual(x['break_context']['wall']['strike'],25400)
        self.assertEqual(x['candle_action'],'TRADE NEARING · GET READY')
        self.assertEqual(x['recommendations']['ITM']['action'],'TRADE NEARING · GET READY')
        self.assertNotIn('BUY',x['recommendations']['ITM']['action'])

    def test_bullish_breakout(self):
        prev=row(); x=row(DAY+timedelta(minutes=3),[prev],spot=25455,pe=600000)
        self.assertEqual(x['break_context']['setup'],'Chhat Tooti')
        self.assertEqual(x['recommendations']['ITM']['target'],25500)
        self.assertEqual(x['recommendations']['ITM']['stop'],25430)

    def test_missing_gap_and_early_guardrail(self):
        prev=row(); x=row(DAY+timedelta(minutes=6),[prev],spot=25380,ce=600000)
        self.assertIsNone(x['signal']);self.assertIsNone(x['break_context'])
        missing=row(DAY+timedelta(minutes=3),[prev],spot=25380,ce=600000,missing=True)
        self.assertFalse(missing['market_commentary']['signal_hit'])
        start=DAY.replace(hour=9,minute=15); p=row(start)
        x=row(start+timedelta(minutes=3),[p],spot=25380,ce=600000)
        self.assertIn('EARLY SESSION',x['candle_action'])
        self.assertEqual(x['recommendations']['ITM']['action'],'NO TRADE / WAIT')
        self.assertEqual(x['recommendations']['ITM']['confidence'],'PRE-OPEN')
        self.assertIsNotNone(x['recommendations']['ITM']['strike'])

    def test_backfill_preserves_raw_rows_and_read_does_not_write(self):
        a=row(); b=row(DAY+timedelta(minutes=3),[a],spot=25380,ce=600000)
        remove=('commentary_schema','market_commentary','market_commentary_atm','cricket_score','candle_action','table_note','break_context','active_support','active_resistance','major_support','major_resistance')
        for r in (a,b):
            for k in remove:r.pop(k,None)
        with tempfile.TemporaryDirectory() as tmp:
            h=svc.History(Path(tmp)/'history.json');h.save(dict(date='2026-12-23',base=25400,rows=[a,b]))
            raw=h.path.read_bytes();data=h.data(DAY+timedelta(minutes=3))
            self.assertEqual(h.path.read_bytes(),raw)
            self.assertEqual(len(data['rows']),2);self.assertEqual(data['latest']['cricket_score'],'BEARISH — 1 SIX HIT (-15.0L)')
            for k in ('time','observed_at','observation_id','base','ladder','selected','difference','change','expiry','spot'):
                self.assertEqual(data['latest'][k],b[k])
            with h.locked():h.load(DAY+timedelta(minutes=3),persist_migration=True)
            saved=json.loads(h.path.read_text());self.assertEqual(len(saved['rows']),2)
            self.assertEqual(saved['rows'][1]['commentary_schema'],svc.COMMENTARY_SCHEMA)

    def test_net_gate_does_not_pass_trapped_strengthening_walls(self):
        first=row(spot=25425); x=row(DAY+timedelta(minutes=3),[first],spot=25425,pe=600000)
        # A bullish bounce within 30 pts is valid by specification, so move
        # the two qualifying walls further away before testing midrange.
        x['support'][0]['distance']=45;x['resistance'][0]['distance']=45
        x['break_context']=None
        c=svc.commentary(x,None,svc.cricket_hit([1500000]),'ITM')
        self.assertEqual(c['gate_1_level']['status'],'FAIL')
        self.assertEqual(c['gate_3_oi_reaction']['status'],'NEUTRAL')
        self.assertNotEqual(c['recommendation']['action'],'BUY CALL (CE)')

    def test_bias_warmup_choppy_building_and_breaks(self):
        first=row()
        self.assertEqual(first["market_bias"]["tone"],"WARMUP")
        a=row(DAY+timedelta(minutes=3),[first])
        self.assertEqual(a["market_bias"]["tone"],"CHOPPY")
        bull=row(DAY+timedelta(minutes=3),[first],pe=200000)
        bear=row(DAY+timedelta(minutes=3),[first],ce=200000)
        self.assertEqual(bull["market_bias"]["label"],"BULLISH MOMENTUM BUILDING")
        self.assertIn("failure to break",bull["outlook_ahead"])
        self.assertEqual(bear["market_bias"]["label"],"BEARISH MOMENTUM BUILDING")
        self.assertIn("favors a bounce",bear["outlook_ahead"])
        x=row(DAY+timedelta(minutes=3),[first],spot=25455,pe=600000)
        self.assertEqual(x["market_bias"]["label"],"BULLISH BREAKOUT ACTIVE")
        self.assertIn("25,430",x["outlook_ahead"])
        x=row(DAY+timedelta(minutes=3),[first],spot=25380,ce=600000)
        self.assertEqual(x["market_bias"]["label"],"BEARISH BREAKDOWN ACTIVE")
        self.assertIn("25,420",x["outlook_ahead"])
        self.assertEqual(x["market_commentary"]["outlook_ahead"],x["market_commentary_atm"]["outlook_ahead"])

    def test_bias_sign_flip_and_unwind(self):
        a=row(); b=row(DAY+timedelta(minutes=3),[a],pe=200000)
        x=row(DAY+timedelta(minutes=6),[a,b],ce=200000)
        self.assertEqual(x["market_bias"]["tone"],"CHOPPY")
        x=row(DAY+timedelta(minutes=3),[a],overrides={(25450,"CE"):-100000})
        self.assertEqual(x["market_bias"]["tone"],"BULLISH")
        x=row(DAY+timedelta(minutes=3),[a],overrides={(25400,"PE"):-100000})
        self.assertEqual(x["market_bias"]["tone"],"BEARISH")
        x=row(DAY+timedelta(minutes=3),[a],overrides={(25400,"PE"):-100000,(25450,"CE"):-100000})
        self.assertEqual(x["market_bias"]["tone"],"CHOPPY")

    def test_locked_box_boundaries(self):
        for spot,tone in ((25400,"INSIDE"),(25500,"INSIDE"),(25399.9,"KEEP"),(25599.9,"KEEP"),(25300,"SHIFT"),(25600,"SHIFT")):
            g=svc.base_guidance(25400,spot,[25300,25600])
            self.assertEqual(g["tone"],tone)
        self.assertEqual(svc.base_guidance(25400,25300,[25300])["suggested_base"],25300)
        self.assertFalse(svc.base_guidance(25400,25600,[])["can_shift"])

    def test_archive_rollover_replay_readonly_and_no_overwrite(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            h=svc.History(Path(tmp)/"nifty_three_strike_history.json")
            a=row();b=row(DAY+timedelta(minutes=3),[a])
            state=dict(date="2026-12-23",base=25400,rows=[a,b])
            h.save(state); raw=h.path.read_bytes()
            next_day=DAY+timedelta(days=1)
            replay=h.replay("2026-12-23",next_day)
            self.assertEqual(replay["status"],"REPLAY")
            self.assertEqual(h.path.read_bytes(),raw)
            with patch.object(svc,"read_source",return_value=None):
                h.capture(None,next_day)
            archive=h.archive_path("2026-12-23")
            self.assertEqual(json.loads(archive.read_text()),state)
            archived=archive.read_bytes();current=h.path.read_bytes()
            self.assertEqual(len(h.replay("2026-12-23",next_day)["rows"]),2)
            self.assertEqual(archive.read_bytes(),archived)
            self.assertEqual(h.path.read_bytes(),current)
            self.assertIn("2026-12-23",h.available_dates())
            with self.assertRaises(ValueError):h.replay("../secret",next_day)
            with self.assertRaises(FileNotFoundError):h.replay("2026-12-22",next_day)
            state["base"]=25500;h.save(state)
            with self.assertRaisesRegex(ValueError,"refusing overwrite"):
                with h.locked():h.load(next_day,persist_migration=True)
            self.assertEqual(archive.read_bytes(),archived)

    def test_schema_one_backfill_preserves_existing_trade_rules(self):
        a=row();b=row(DAY+timedelta(minutes=3),[a],spot=25380,ce=600000)
        prior=b["recommendations"].copy()
        for x in (a,b):
            x["commentary_schema"]=1
            x.pop("market_bias");x.pop("outlook_ahead")
        with tempfile.TemporaryDirectory() as tmp:
            h=svc.History(Path(tmp)/"history.json");h.save(dict(date="2026-12-23",base=25400,rows=[a,b]))
            data=h.data(DAY+timedelta(minutes=3))
            self.assertEqual(data["latest"]["recommendations"],prior)
            self.assertIn("market_bias",data["latest"])
            self.assertIn("outlook_ahead",data["latest"])

    def test_http_replay_no_source_or_mutation(self):
        from unittest.mock import patch
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from market_lab.nifty_three_strike_oi_api_v1 import router
        with tempfile.TemporaryDirectory() as tmp:
            h=svc.History(Path(tmp)/"history.json")
            h.save(dict(date="2026-12-23",base=25400,rows=[row()]))
            raw=h.path.read_bytes()
            app=FastAPI();app.state.nifty_three_strike_history=h;app.include_router(router)
            original=svc.clock
            with patch.object(svc,"clock",side_effect=lambda at=None:original(at or DAY+timedelta(days=1))), patch.object(svc,"read_source",side_effect=AssertionError("PCR read")), patch.object(svc,"source_info",side_effect=AssertionError("PCR read")):
                client=TestClient(app)
                url="/api/nifty-three-strike-oi/data"
                response=client.get(url,params={"session_date":"2026-12-23"})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json()["status"],"REPLAY")
                self.assertEqual(client.get(url,params={"session_date":"../secret"}).status_code,422)
                self.assertEqual(client.get(url,params={"session_date":"2026-12-22"}).status_code,404)
                self.assertEqual(client.get(url,params={"session_date":"2026-12-24"}).status_code,422)
            self.assertEqual(h.path.read_bytes(),raw)


if __name__=='__main__':unittest.main()
