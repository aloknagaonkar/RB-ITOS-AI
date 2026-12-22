import unittest
from datetime import timedelta
from test_independent_combined_review import START, minutes, DAY
from warmup_evidence_recovery import extract_complete

class Recovery(unittest.TestCase):
    def fixture(self):
        rows=minutes()
        return [dict(kind="underlying",status="OK",args={"now":(START+timedelta(minutes=375,seconds=1)).isoformat()},
                     acquired_utc=(START+timedelta(minutes=375,seconds=2)).isoformat(),sequence=1,
                     record_hash="a"*64,response=rows)]
    def test_exact_completed_session(self):
        rows,source=extract_complete(self.fixture(),DAY)
        self.assertEqual(len(rows),375)
        self.assertEqual(source["record_hash"],"a"*64)
        self.assertTrue(rows[-1]["timestamp"].endswith("15:29:00+05:30"))
    def test_missing_final_minute_fails(self):
        records=self.fixture();records[0]["response"].pop()
        with self.assertRaisesRegex(ValueError,"FINAL_COMPLETED_SESSION_MISSING"):extract_complete(records,DAY)
    def test_forming_candle_not_recovered_as_complete(self):
        records=self.fixture()
        records[0]["args"]["now"]=(START+timedelta(minutes=374,seconds=30)).isoformat()
        with self.assertRaisesRegex(ValueError,"FINAL_COMPLETED_SESSION_MISSING"):extract_complete(records,DAY)
