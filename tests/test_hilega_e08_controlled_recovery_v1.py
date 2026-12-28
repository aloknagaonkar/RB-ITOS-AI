import unittest, sys
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import qualify_hilega_e08_controlled_recovery_v1 as q
import hilega_e08_lifecycle_v1 as life

class Gate(unittest.TestCase):
    def setUp(self):
        self.at=datetime(2026,12,28,10,0,tzinfo=ZoneInfo("Asia/Kolkata"))
        self.pointer={"session":"2026-12-23"}
        self.units=set()
        self.lifecycle={"observation_only":True,"broker_execution_enabled":False}
        self.native={"execution_enabled":False,"current_session_ready":True,"current":{"trade_owner":"NONE"}}
        self.health={"status":"ok","execution":"not_enabled"}
        self.collector={"observation_only":True,"execution_enabled":False}
    def assess(self,trading=True):
        return q.assessment(life,self.at,trading,self.pointer,self.units,self.lifecycle,self.native,self.health,self.collector)
    def test_flat_native_not_permission_for_late_launch(self):
        self.assertEqual(self.assess(),"MISSED_PREOPEN_LATE_LIVE_ACTIVATION_BLOCKED")
        self.assertEqual(life.decision(self.at,True,False,False,None),"LATE_OR_INTERRUPTED_SESSION_REQUIRES_REVIEW")
    def test_next_preopen(self):
        self.at=self.at.replace(day=29,hour=9,minute=6)
        self.assertEqual(self.assess(),"PREOPEN_LIFECYCLE_MAY_PROCEED")
    def test_deadline(self):
        self.at=self.at.replace(hour=9,minute=14,second=20)
        self.assertEqual(self.assess(),"MISSED_PREOPEN_LATE_LIVE_ACTIVATION_BLOCKED")
    def test_sandbox_safety(self):
        self.collector["execution_enabled"]=True
        self.assertEqual(self.assess(),"EXECUTION_SAFETY_NOT_PROVEN")
    def test_unmanaged_units(self):
        self.units={life.CAP_PREFIX+"foreign.service"}
        self.assertEqual(self.assess(),"UNMANAGED_OR_INTERRUPTED_E08_UNITS")
    def test_existing_pair_only_monitor(self):
        self.pointer["session"]="2026-12-28"
        self.units={life.CAP_PREFIX+"a.service",life.VAL_PREFIX+"a.service"}
        self.assertEqual(self.assess(),"MONITOR_EXISTING_ONLY")
    def test_existing_duplicate_blocks(self):
        self.pointer["session"]="2026-12-28"
        self.units={life.CAP_PREFIX+"a.service",life.CAP_PREFIX+"b.service",life.VAL_PREFIX+"a.service"}
        self.assertEqual(self.assess(),"DUPLICATE_OR_INCOMPLETE_E08_UNITS")
    def test_closed(self):
        self.at=self.at.replace(hour=15,minute=35)
        self.assertEqual(self.assess(),"SESSION_CLOSED_NEXT_PREOPEN_ONLY")
    def test_holiday(self):
        self.assertEqual(self.assess(False),"NON_TRADING_DAY")
    def test_future_pointer(self):
        self.pointer["session"]="2026-12-29"
        self.assertEqual(self.assess(),"FUTURE_POINTER_REVIEW")
if __name__=="__main__":unittest.main()
