import hashlib,json,os,sqlite3,sys,tempfile,unittest
from datetime import datetime,date,time,timedelta
from pathlib import Path
from unittest.mock import patch
import hilega_e08_historical_primary_v1 as H

REPO=Path(os.environ["E08_HISTORY_TEST_REPO"])
STAGE=Path(os.environ["E08_HISTORY_TEST_STAGE"])
DAY="2026-12-21"

def dump(path,body):path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(body))

class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.home=Path(cls.tmp.name)
        cls.repo=cls.home/"repo";(cls.repo/"config").mkdir(parents=True)
        (cls.repo/"backend").symlink_to(REPO/"backend")
        cls.code=cls.home/"e08-20-20-live-validation.code";cls.code.mkdir(mode=0o700)
        for name in H.STAGE_PINS:(cls.code/name).write_bytes((STAGE/name).read_bytes())
        cls.report=cls.home/"e08-20-20-live-validation.completed";cls.report.mkdir(mode=0o700)
        M=H.load_engine(cls.repo,cls.code)
        cls.M=M
        from market_lab.hilega_three_minute_v1.warmup import required_sessions
        from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import POLICY_ID,VERSION
        seed=[]
        for d in required_sessions(date.fromisoformat(DAY)):
            start=datetime.combine(d,time(9,15),H.IST)
            for i in range(125):
                p=25000-100+i*.5;c=p+.9
                seed.append(dict(start=(start+timedelta(minutes=3*i)).isoformat(),open=p,high=c+.1,low=p-.1,close=c))
        dump(cls.report/"warmup.json",seed);dump(cls.report/"PLAN.json",dict(seed_hash=hashlib.sha256((cls.report/"warmup.json").read_bytes()).hexdigest()))
        start=datetime.fromisoformat(DAY+"T09:15:00+05:30")
        ledger=M.ReviewLedger(cls.report/"combined-20-20"/M.LEDGER_NAME,DAY,seed,trailing_enabled=True,profile="20/20",boundary_policy=H.POLICY)
        rows=[];p=25000.
        for i in range(375):
            c=p+10.;rows.append(dict(timestamp=(start+timedelta(minutes=i)).isoformat(),open=p,high=c+.1,low=p-.1,close=c));p=c
        try:
            for i in range(1,126):
                b=start+timedelta(minutes=3*i);at=b+timedelta(seconds=1)
                used=rows[:3*i]+([dict(timestamp=rows[3*i]["timestamp"],open=rows[3*i]["open"])] if i<125 else [])
                ledger.append(dict(kind="BOUNDARY",boundary=b.isoformat(),source_as_of=at.isoformat(),acquired_at=at.isoformat(),processed_at=at.isoformat(),recovered=False,feed_ready=True,minutes=used))
                if i==1 and ledger.model.engine.active is not None:
                    ref=ledger.model.engine.active["entry_price"];side=ledger.model.engine.active["side"];sign=1 if side=="CE" else -1
                    for j,value in enumerate((ref,ref+sign*35,ref+sign*15),2):
                        t=(b+timedelta(seconds=j)).isoformat()
                        ledger.append(dict(kind="SPOT",instrument="NSE_INDEX|Nifty 50",spot=value,exchange_at=t,received_at=t,processed_at=t,capture_record_hash="a"*64))
            m=ledger.status();m.update(closed_trades=len(m["trades"]),net_modeled_nifty_points=round(sum(t["points"] for t in m["trades"]),2),
                     e08_exits=sum("E08_SPOT_TRAILING" in t["exit_reasons"] for t in m["trades"]))
            cls.candles=[dict(checkpoint=a["decision_time"],open=a["frame"]["open"],close=a["frame"]["close"],owner_after=a["owner_after"]) for a in ledger.model.engine.audits]
        finally:ledger.close()
        assert m["owner"]=="NONE" and m["e08_exits"]>0,m["e08_exits"]
        cls.saved=m
        cls.status=dict(session=DAY,status="SESSION_REVIEW_COMPLETE",all_boundaries_observed=True,observation_only=True,validation_only=True,
            broker_execution_enabled=False,native_owner_mutation=False,spot_tape_continuity_verified=False,timestamp=DAY+"T15:35:00+05:30",
            capture_proof=dict(session=DAY,capture_status_matches=True,invalid_frames=0,execution_enabled=False),
            sample_policy=dict(policy="FIRST_FRESH_SPOT_PER_DISTINCT_EXCHANGE_TIMESTAMP_V2"),
            models={k:m for k in ("legacy","combined-40-20","combined-20-20")})
        cls.pointer=dict(model=H.MODEL,profile="20/20",session=DAY,report_directory=str(cls.report))
        cls.active=dict(model=H.MODEL,profile="20/20",session="2026-12-22",report_directory=str(cls.code),strategy_mode=H.PRIMARY_MODE)
        cls.policy_id=POLICY_ID;cls.version=VERSION

    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def setUp(self):
        dump(self.repo/"config/hilega-e08-combined-live-view.json",self.active)
        dump(self.repo/f"config/hilega-e08-combined-live-view-{DAY}.json",self.pointer)
        dump(self.report/"STATUS.json",self.status)
        self.home_patch=patch("pathlib.Path.home",return_value=self.home);self.home_patch.start();self.addCleanup(self.home_patch.stop)

    def test_current_replays_intrabar_and_original_candles_without_writes(self):
        db=self.report/"combined-20-20"/self.M.LEDGER_NAME
        before=hashlib.sha256(db.read_bytes()).hexdigest()
        r=H.replay(self.repo,DAY,"CURRENT")
        self.assertTrue(r["chain_verified"]);self.assertTrue(r["decision_parity"])
        self.assertFalse(r["execution_enabled"]);self.assertFalse(r["recorded_primary"])
        self.assertFalse(r["full_session_verified"])
        self.assertEqual(r["selected"]["trades"],self.saved["trades"])
        self.assertEqual(r["selected"]["decision_candles"],self.candles)
        self.assertEqual(len(r["selected"]["decision_candle_audits"]),125)
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(),before)
        self.assertEqual(r["selected"]["e08_exits"],self.saved["e08_exits"])
        self.assertGreater(r["selected"]["e08_exits"],0)
        if os.getenv("E08_HISTORY_PROJECTION_FIXTURE"):dump(Path(os.environ["E08_HISTORY_PROJECTION_FIXTURE"]),r)
    def test_native_recorded_falls_back_not_relabels_comparison(self):
        with self.assertRaises(H.ReplayUnavailable) as err:H.pointer(self.repo,DAY,recorded=True)
        self.assertEqual(err.exception.http_status,404)
    def test_primary_recorded_session_keeps_same_owner_and_evidence(self):
        dump(self.repo/f"config/hilega-e08-combined-live-view-{DAY}.json",dict(self.pointer,strategy_mode=H.PRIMARY_MODE))
        m=dict(self.saved,decision_candles=self.candles)
        dump(self.report/"STATUS.json",dict(self.status,models={"combined-20-20":m},strategy_mode=H.PRIMARY_MODE,strategy_id=self.policy_id,strategy_version=self.version,
                                          primary_profile="20/20",entry_policy_unchanged=True,legacy_exits_retained=True))
        r=H.replay(self.repo,DAY,"RECORDED")
        self.assertEqual(r["source"],"RECORDED_PRIMARY_E08");self.assertTrue(r["recorded_primary"])
    def test_incomplete_wrong_policy_missing_or_mismatched_state_block(self):
        for change in (dict(status="VALIDATING_ACTIVE_MODEL_EXITS"),dict(all_boundaries_observed=False),dict(broker_execution_enabled=True)):
            dump(self.report/"STATUS.json",dict(self.status,**change))
            with self.assertRaises(H.ReplayUnavailable):H.replay(self.repo,DAY,"CURRENT")
        dump(self.report/"STATUS.json",dict(self.status,models={**self.status["models"],"combined-20-20":dict(self.saved,owner="BULLISH")}))
        with self.assertRaisesRegex(H.ReplayUnavailable,"RECORDED_STATE_DIVERGENCE"):H.replay(self.repo,DAY,"CURRENT")
        with self.assertRaisesRegex(H.ReplayUnavailable,"NO_MATCHING_E08"):H.pointer(self.repo,"2026-12-17")
    def test_chain_tamper_rejected_before_returning_replay(self):
        db=self.report/"combined-20-20"/self.M.LEDGER_NAME
        with sqlite3.connect(db) as c:
            old=c.execute("SELECT hash FROM review_events WHERE seq=1").fetchone()[0];c.execute("UPDATE review_events SET hash=? WHERE seq=1",("0"*64,))
        try:
            with self.assertRaisesRegex(H.ReplayUnavailable,"CHAIN_INVALID"):H.replay(self.repo,DAY,"CURRENT")
        finally:
            with sqlite3.connect(db) as c:c.execute("UPDATE review_events SET hash=? WHERE seq=1",(old,))
if __name__=="__main__":unittest.main()
