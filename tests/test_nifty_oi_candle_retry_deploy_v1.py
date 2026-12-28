import unittest,sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import deploy_nifty_oi_candle_retry_v1 as d

class Guard(unittest.TestCase):
    def state(self):
        return dict(session="2026-12-28",model="NIFTY_ROW_F_FORWARD_SHADOW_V1",
                    observation_only=True,broker_execution_enabled=False,
                    positions={"E":None,"F":None},
                    row_f_be30_shadow={"position":None,"observation_only":True,"broker_execution_enabled":False})
    def test_flat(self):d.require_flat(self.state(),"2026-12-28")
    def test_all_open_variants_rejected(self):
        for variant in ("E","F","BE30"):
            s=self.state()
            if variant=="BE30":s["row_f_be30_shadow"]["position"]={"x":1}
            else:s["positions"][variant]={"x":1}
            with self.assertRaisesRegex(RuntimeError,"ACTIVE_SHADOW_POSITION_ABORT"):d.require_flat(s,"2026-12-28")
    def test_missing_overlay_rejected(self):
        s=self.state();del s["row_f_be30_shadow"]
        with self.assertRaisesRegex(RuntimeError,"BE30_STATE_SAFETY_NOT_PROVEN"):d.require_flat(s,"2026-12-28")
    def test_broker_safety(self):
        s=self.state();s["broker_execution_enabled"]=True
        with self.assertRaisesRegex(RuntimeError,"SHADOW_STATE_SAFETY_NOT_PROVEN"):d.require_flat(s,"2026-12-28")
    def test_explicit_intraday(self):
        now=datetime(2026,12,28,10,0,tzinfo=d.IST)
        with self.assertRaisesRegex(RuntimeError,"INTRADAY_OVERRIDE_REQUIRED"):d.require_window(now,False)
        d.require_window(now,True);d.require_window(now.replace(hour=15,minute=35),False)
if __name__=="__main__":unittest.main()
