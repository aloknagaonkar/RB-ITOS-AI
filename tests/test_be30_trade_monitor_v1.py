import unittest
from unittest.mock import patch
import tempfile
import json
from pathlib import Path
from datetime import datetime
from test_trade_monitor_v1 import m, DAY, NOW, ENTRY, MARK, trade, snapshot, state, db

ARM=DAY+"T10:02:00+05:30"

def be_trade(armed=False):
    t=trade(m.BE30)
    return dict(t,be_armed=armed,be_armed_at=ARM if armed else None,last_spot_at=MARK,contract_key="NSE_FO|1")

def overlay(root,t=None,closed=(),**kw):
    p=root/"data/live-observation/nifty-three-strike-oi"/f"row_f_shadow_{DAY}.json"
    s=json.loads(p.read_text())
    s[m.BE30]=dict(variant=m.BE30,observation_only=True,broker_execution_enabled=False,
                   position=t,trades=list(closed),decisions=[dict(time=ENTRY,status="ENTRY_MODELED")])
    s[m.BE30].update(kw)
    p.write_text(json.dumps(s))
    return p

class BE30Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        state(self.root,{"E":None,"F":trade("F")},[])
        db(self.root,[(1,snapshot(100,25450,ENTRY)),(2,snapshot(112,25465))])

    def test_legacy_no_fabricated_be30(self):
        d=m.project(self.root,DAY,NOW)
        self.assertEqual(d["sources"]["row_f_be30"],"NOT_RECORDED")
        self.assertEqual([t["strategy_route"] for t in d["active_trades"]],["Row F"])

    def test_unarmed_then_armed(self):
        for armed in (False,True):
            overlay(self.root,be_trade(armed))
            d=m.project(self.root,DAY,NOW)
            self.assertEqual(len(d["active_trades"]),2)
            baseline,be=d["active_trades"]
            self.assertEqual(baseline["sl_or_trail_level"],25430)
            self.assertEqual(be["sl_or_trail_level"],25450 if armed else 25430)
            self.assertEqual(be["trail_armed"],armed)
            self.assertEqual(be["be_armed_at"],ARM if armed else None)
            self.assertEqual(be["unrealized_pnl_inr"],780)
            self.assertEqual(be["distance_to_sl_pts"],15 if armed else 35)
            self.assertEqual(d["daily_summary"]["by_strategy"][m.BE30_ROUTE]["active_count"],1)

    def test_real_premium_exit_independent(self):
        t=be_trade(True)
        done=dict(t,exit_at=MARK,exit_ltp=98,exit_reason="BREAKEVEN_30PT",exit_spot=25450)
        overlay(self.root,t,[done,done])
        d=m.project(self.root,DAY,NOW)
        self.assertEqual([x["strategy_route"] for x in d["active_trades"]],["Row F"])
        self.assertEqual(len(d["completed_trades"]),1)
        self.assertEqual(d["completed_trades"][0]["realized_pnl_inr"],-130)
        self.assertEqual(d["daily_summary"]["by_strategy"][m.BE30_ROUTE]["net_pnl_inr"],-130)
        self.assertIsNone(d["daily_summary"]["net_pnl_inr"])

    def test_missing_premium_and_historical(self):
        t=be_trade(True)
        overlay(self.root,t)
        d=m.project(self.root,DAY,datetime.fromisoformat("2026-12-29T10:05:00+05:30"))
        self.assertIsNone(d["active_trades"][-1]["live_ltp"])
        overlay(self.root,None,[dict(t,exit_at=MARK,exit_ltp=None,exit_reason="BREAKEVEN_30PT")])
        self.assertIsNone(m.project(self.root,DAY,NOW)["completed_trades"][0]["realized_pnl_inr"])

    def test_overlay_fail_closed_baseline_preserved(self):
        for kw in ({"broker_execution_enabled":True},{"position":{"variant":"F"}},{"trades":[trade("F")]}):
            overlay(self.root,be_trade(),**{k:v for k,v in kw.items() if k!="position"})
            if "position" in kw:
                p=overlay(self.root,t=kw["position"])
            d=m.project(self.root,DAY,NOW)
            self.assertEqual(d["sources"]["row_f_be30"],"SOURCE_UNAVAILABLE")
            self.assertEqual([x["strategy_route"] for x in d["active_trades"]],["Row F"])

    def test_exact_contract_key(self):
        t=be_trade();t["contract_key"]="NSE_FO|WRONG"
        overlay(self.root,t)
        self.assertIsNone(m.project(self.root,DAY,NOW)["active_trades"][-1]["live_ltp"])

    def test_pe_armed_stop_distance(self):
        t=be_trade(True);t.update(side="PE",stop=25470,target=25400)
        overlay(self.root,t)
        d=m.project(self.root,DAY,NOW)
        b=d["active_trades"][-1]
        self.assertEqual(b["sl_or_trail_level"],25450)
        self.assertEqual(b["distance_to_sl_pts"],-15)

if __name__=="__main__":unittest.main()
