import tempfile, unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from market_lab.hilega_e08_spot_trailing_v1 import Store,Config,REASON
T=datetime(2026,12,15,4,tzinfo=timezone.utc)
class TestE08(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/"state.db"; self.s=Store(self.path)
    def tearDown(self): self.s.close(); self.tmp.cleanup()
    def start(self,side="CE",mode="C"):
        self.s.open("p",side,1000,T,T,T,Config(mode!="A",mode))
    def tick(self,p,i,**kw):
        t=T+timedelta(seconds=i);return self.s.evaluate("p",now=t,spot=p,spot_at=t,**kw)
    def test_ce(self):
        self.start(); self.tick(1039,1);self.assertFalse(self.s.get("p")["active"])
        self.tick(1040,2);self.assertEqual(self.s.get("p")["trail"],"1020")
        self.assertIsNone(self.tick(1021,3)["intent"]);self.assertEqual(self.tick(1020,4)["intent"]["reason"],REASON)
    def test_pe(self):
        self.start("PE");self.tick(960,1);self.assertEqual(self.s.get("p")["trail"],"980")
        self.assertIsNone(self.tick(979,2)["intent"]);self.assertEqual(self.tick(980,3)["intent"]["reason"],REASON)
    def test_ratchet_gap(self):
        self.start();self.tick(1050,1);self.tick(1045,2);self.assertEqual(self.s.get("p")["trail"],"1030")
        self.assertEqual(self.tick(1005,3)["intent"]["trigger_spot"],"1005")
    def test_stale_invalid_order(self):
        self.start(); self.tick(1040,2)
        for p,t,now in [(2000,T+timedelta(seconds=1),T+timedelta(seconds=3)),(2000,T+timedelta(seconds=3),T+timedelta(seconds=20)),(2000,T+timedelta(seconds=9),T+timedelta(seconds=4)),(float("nan"),T+timedelta(seconds=4),T+timedelta(seconds=4))]:
            self.assertIsNone(self.s.evaluate("p",now=now,spot=p,spot_at=t)["intent"])
        self.assertEqual(self.s.get("p")["highest"],"1040")
    def test_restart(self):
        self.start();self.tick(1050,1);self.s.close();self.s=Store(self.path)
        self.start();self.assertEqual(self.s.get("p")["trail"],"1030");self.assertEqual(self.tick(1030,2)["intent"]["reason"],REASON)
        self.s.close();self.s=Store(self.path);self.assertIsNone(self.tick(1020,3)["intent"])
    def test_simultaneous(self):
        self.start();self.tick(1040,1);i=self.tick(1020,2,existing=["RSI_EXIT"],safety=["MANUAL_EXIT"])["intent"]
        self.assertEqual(i["reason"],"MANUAL_EXIT");self.assertIn(REASON,i["all_reasons"]);self.assertIsNone(self.tick(1010,3)["intent"])
    def test_manual_confirm_reset(self):
        self.start();self.tick(1060,1);self.s.evaluate("p",now=T+timedelta(seconds=2),safety=["MANUAL_EXIT"])
        with self.assertRaises(ValueError):self.s.confirm_closed("p",T+timedelta(seconds=3),remaining_quantity=1,confirmation_id="fill")
        self.s.confirm_closed("p",T+timedelta(seconds=3),remaining_quantity=0,confirmation_id="fill")
        self.assertEqual(self.s.get("p")["mfe"],"60");self.assertIsNone(self.tick(1000,4)["intent"])
        t=T+timedelta(seconds=5);self.s.open("new","PE",1000,t,t,t,Config(True,"C"));self.assertEqual(self.s.get("new")["mfe"],"0")
    def test_modes(self):
        self.start(mode="A");self.tick(1040,1);self.assertIsNone(self.tick(1020,2)["intent"]);self.assertEqual(self.tick(1010,3,existing=["RSI"])["intent"]["reason"],"RSI")
    def test_B(self):
        self.start(mode="B");self.assertIsNone(self.tick(1001,1,existing=["RSI"])["intent"]); self.assertEqual(self.tick(990,2,safety=["INITIAL_STOP"])["intent"]["reason"],"INITIAL_STOP")
    def test_safety_no_spot(self):
        self.start();self.assertEqual(self.s.evaluate("p",now=T+timedelta(seconds=1),safety=["SESSION_CLOSE"])["intent"]["reason"],"SESSION_CLOSE")
    def test_dashboard(self):
        self.start();self.tick(980,1);self.tick(1040,2);self.s.mark_option_pnl("p",500,T+timedelta(seconds=2),T+timedelta(seconds=2));self.s.mark_option_pnl("p",300,T+timedelta(seconds=3),T+timedelta(seconds=3))
        d=self.s.dashboard("p");self.assertEqual((d["mae"],d["protected_nifty_points"],d["profit_giveback"]),("20","20","200"))
    def test_initial_stop_after_activation(self):
        self.start();self.tick(1040,1);self.assertEqual(self.tick(950,2,safety=["INITIAL_STOP"])["intent"]["reason"],"INITIAL_STOP")
    def test_config_off(self):
        self.assertFalse(Config().enabled)
        with self.assertRaises(ValueError):Config(False,"C")
    def test_entry_freshness(self):
        with self.assertRaises(ValueError):self.s.open("p","CE",1000,T,T-timedelta(seconds=6),T)
if __name__=="__main__":unittest.main()
