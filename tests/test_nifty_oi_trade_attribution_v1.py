import unittest,sys,tempfile,sqlite3,json
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from market_lab import nifty_oi_trade_attribution_v1 as a
DAY="2026-12-30";CUT=DAY+"T09:48:00+05:30";ENTRY=DAY+"T09:48:44+05:30"
def p(v="E"):
    return dict(trade_id=f"{DAY}-{v}-90978",variant=v,observation_id=90978,side="CE",entry_at=ENTRY,entry_spot=25468.7,entry_ltp=231.5,stop=25430,target=25500,strike=25400,expiry="2027-01-05",
                body=dict(open=25474.35,close=25480,candle_end=CUT))
def d(v="E"):
    return dict(time=CUT,observation_id=90978,statuses={v:"ENTRY_MODELED"},status="ENTRY_MODELED",eligibility_reason=None)
def row():
    return dict(time=CUT,observed_at=ENTRY,observation_id=90978,spot=25468.7,expiry="2027-01-05",base=25400,
                recommendations={"ITM":dict(side="CE",strike=25400,ltp=231.5,stop=25430,target=25500,reason="Farsh Bounce: 25,450 + BULLISH (4)",action="BUY CALL (CE)")},
                support=[dict(strike=25450,oi=1234567,change=654321)],signal={"label":"BULLISH (4)"},pcr=1.176, difference=18909930)
svc=SimpleNamespace(UNDERLYING="NIFTY",wall_at=lambda r,s:r[s][0],make_row=lambda *args:row())
class Tests(unittest.TestCase):
    def test_exact_and_dynamic_wall(self):
        r=a.legacy_entry(Path("."),DAY,p(),d(),[row()],svc,"E")
        self.assertEqual(r["wall_level"],25450);self.assertEqual(r["source"],"MATCHED_ENTRY_SNAPSHOT");self.assertEqual(r["wall"]["oi"],1234567)
        newer=dict(row(),time=DAY+"T09:51:00+05:30",support=[{"strike":25500}])
        self.assertEqual(r,a.legacy_entry(Path("."),DAY,p(),d(),[row(),newer],svc,"E"))
    def test_rule_derived_and_original_stop(self):
        r=a.legacy_entry(Path("."),DAY,p("row_f_be30_shadow"),d(),[],svc,"row_f_be30_shadow")
        self.assertEqual(r["source"],"RULE_DERIVED_FROM_RECORDED_ENTRY");self.assertIsNone(r["wall"]);self.assertEqual(r["wall_level"],25450)
    def test_reject_wrong_identity_or_admission(self):
        self.assertIsNone(a.legacy_entry(Path("."),DAY,p(),dict(d(),observation_id=11),[],svc,"E"))
        self.assertIsNone(a.legacy_entry(Path("."),DAY,p(),dict(d(),statuses={"E":"WAIT"}),[],svc,"E"))
    def test_retry_db_readonly(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"data").mkdir();dbp=root/"data/lab.db"
            with sqlite3.connect(dbp) as db:
                db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,recorded_at TEXT,snapshot TEXT,session_date TEXT)")
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(90978,ENTRY,json.dumps(dict(provider="upstox",underlying="NIFTY",expiry="2027-01-05",received_at=ENTRY)),DAY))
            before=dbp.read_bytes()
            orig=dict(row(),observation_id=90970,observed_at=CUT)
            r=a.legacy_entry(root,DAY,p(),d(),[orig],svc,"E")
            self.assertEqual(r["source"],"RECONSTRUCTED_EXACT_RETRY");self.assertEqual(dbp.read_bytes(),before)
    def test_cec_recorded_wall_and_trigger(self):
        pos=dict(pattern="OIP-002A",modeled=True,variant="CEC-T60",side="CE",entry_observation_id=90978,entry_time=ENTRY,signal_time=CUT,entry_spot=25468.7,entry_ltp=100,expiry="2027-01-05",strike=25400,wall=25500)
        dec=dict(time=CUT,observation_id=90978,admission={"CEC-T60":"ENTRY_MODELED"},spot=25468.7,wall={"strike":25500,"oi":10000},previous={"high":25460},setups={})
        r=a.forward_entry(DAY,pos,dec,"CEC-T60",True)
        self.assertEqual(r["wall_level"],25500);self.assertEqual(r["trigger_level"],25460);self.assertEqual(r["target"],25528.7)
        self.assertIsNone(a.forward_entry(DAY,pos,dict(dec,admission={}),"CEC-T60",True))
    def test_fec_wall_distinct_from_break_trigger(self):
        pos=dict(pattern="OIP-001",modeled=True,model="OIP-001",side="PE",observation_id=90978,entry_time=ENTRY,signal_time=CUT,entry_spot=25468.7,entry_ltp=100,expiry="2027-01-05",strike=25500,context_wall_strike=25450,trigger_level=25475,stop=25500)
        dec=dict(time=CUT,observation_id=90978,admission={"OIP-001":"ENTRY_MODELED"},spot=25468.7,quadrants={"PE":{"previous_wall_strike":25450}})
        r=a.forward_entry(DAY,pos,dec,"OIP-001",False)
        self.assertEqual(r["wall_level"],25450);self.assertEqual(r["trigger_level"],25475)
if __name__=="__main__":unittest.main()
