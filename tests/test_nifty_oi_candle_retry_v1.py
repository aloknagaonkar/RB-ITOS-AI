import copy, hashlib, tempfile, unittest
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
from market_lab import nifty_oi_row_f_shadow_v1 as sh
from market_lab import nifty_oi_quadrant_v1 as q
from test_nifty_row_f_v1 import T, row, records, snap

def sec(n):return T+timedelta(seconds=n)
def body():
    return dict(open=25350,close=25360,acquired_at=sec(7).isoformat())
def original():
    r=row();r.update(base=25300,observed_at=sec(-7).isoformat())
    r["quadrants"]=q.evidence(records(),row(),T)
    return r

class EvidenceFixture:
    def body(self,cut,asof): return body() if cut==T and asof>=sec(7) else None

class Retry(unittest.TestCase):
    def setUp(self):
        self.s=sh.new(T.date().isoformat());self.s["cursor"]=13
        self.shadow=sh.Shadow();self.shadow.attached_at=sec(-100)
        self.shadow.evidence=EvidenceFixture()
        self.r=original()
        self.view=dict(status="AVAILABLE",latest=self.r,rows=[self.r])
        self.saved=copy.deepcopy(self.view)
        self.engine=object();self.query=object()
    def confirm(self,n,caught=True):
        self.shadow.confirm_slot(self.s,self.engine,self.query,self.view,sec(n),caught)
    def pending(self):
        with patch.object(sh.svc,"read_source",return_value=(13,snap(sec(-7),101,900))):
            self.confirm(1)
        self.assertIsNotNone(self.shadow.pending)
        self.assertFalse(self.s["decisions"])
    def finish(self,*,when=20,observed=15,quadrant="SHORT_COVERING",pcr=1.0):
        self.s["cursor"]=14
        fresh=snap(sec(observed),110,800)
        re=row();re.update(observation_id=14,observed_at=sec(observed).isoformat(),base=25300,pcr=pcr)
        re["recommendations"]["ITM"]["ltp"]=110
        ev=copy.deepcopy(self.r["quadrants"]);ev["traded"]["quadrant"]=quadrant
        with patch.object(sh.svc,"read_source",return_value=(14,fresh)), \
             patch.object(sh.svc,"make_row",return_value=re) as make, \
             patch.object(q,"records",return_value=[]),patch.object(q,"evidence",return_value=ev):
            self.confirm(when)
        return make
    def test_retry_fresh_quote_all_models_one_decision(self):
        self.pending()
        self.finish().assert_called_once()
        self.assertEqual(self.view,self.saved)
        for t in [*self.s["positions"].values(),self.s[sh.BE30]["position"]]:
            self.assertEqual(t["entry_at"],sec(15).isoformat())
            self.assertEqual(t["entry_ltp"],110)
            self.assertEqual(t["observation_id"],14)
        self.confirm(30)
        self.assertEqual(len(self.s["decisions"]),1)
    def test_recomputes_pcr(self):
        self.pending();self.finish(pcr=.8)
        self.assertEqual(self.s["decisions"][0]["eligibility_reason"],"pcr_directional_threshold")
        self.assertFalse(any(self.s["positions"].values()))
    def test_f_gate_unchanged(self):
        self.pending();self.finish(quadrant="LONG_BUILDUP")
        self.assertIsNotNone(self.s["positions"]["E"])
        self.assertIsNone(self.s["positions"]["F"])
        self.assertIsNone(self.s[sh.BE30]["position"])
    def test_quote_before_candle_not_used(self):
        self.pending();self.finish(observed=5).assert_not_called()
        self.assertFalse(self.s["decisions"])
    def test_expired_never_enters(self):
        self.pending();self.finish(when=61).assert_not_called()
        self.assertEqual(len(self.s["decisions"]),1)
        self.assertIsNone(self.s["decisions"][0]["body"])
        self.assertFalse(any(self.s["positions"].values()))
    def test_pair_later_than_old_window_but_within_new_window(self):
        self.pending();self.finish(when=55,observed=49).assert_called_once()
        d=self.s["decisions"][0]
        t=d["confirmation_timing"]
        self.assertEqual(t["window_seconds"],60)
        self.assertEqual(t["outcome"],"BODY_VERIFIED")
        self.assertEqual(t["worker_tick_at"],sec(55).isoformat())
        self.assertEqual(t["decision_evaluated_at"],sec(55).isoformat())
        self.assertEqual(t["quote_received_at"],sec(49).isoformat())
        self.assertEqual(t["pending_since"],sec(1).isoformat())
        self.assertEqual(t["attempts"],2)
        self.assertEqual(self.s["positions"]["E"]["entry_at"],sec(49).isoformat())
    def test_exact_sixty_seconds_inclusive(self):
        self.pending();self.finish(when=60,observed=49).assert_called_once()
        self.assertIsNotNone(self.s["positions"]["E"])
    def test_live_clock_expiry_after_recompute(self):
        self.pending()
        times=iter([sec(55),sec(61)])
        self.shadow.decision_clock=lambda:next(times)
        self.finish(when=55,observed=49).assert_called_once()
        d=self.s["decisions"][0]
        self.assertIsNone(d["body"])
        self.assertEqual(d["confirmation_timing"]["outcome"],"DEADLINE_EXPIRED")
        self.assertEqual(d["confirmation_timing"]["decision_evaluated_at"],sec(61).isoformat())
        self.assertFalse(any(self.s["positions"].values()))
    def test_expiry_records_timing_and_never_retries(self):
        self.pending();self.finish(when=61).assert_not_called()
        self.assertEqual(self.s["decisions"][0]["confirmation_timing"]["outcome"],"DEADLINE_EXPIRED")
        self.confirm(62)
        self.assertEqual(len(self.s["decisions"]),1)
    def test_backlog_blocks_entry(self):
        self.pending();self.s["cursor"]=14
        with patch.object(sh.svc,"read_source") as read:
            self.confirm(20,caught=False);read.assert_not_called()
        self.assertFalse(self.s["decisions"])
    def test_restart_cannot_use_preattachment_observation(self):
        self.shadow.attached_at=sec(10)
        with patch.object(sh.svc,"read_source") as read:
            self.confirm(20);read.assert_not_called()
        self.assertFalse(self.s["decisions"])
    def test_cursor_advanced_before_first_tick_still_retries(self):
        self.s["cursor"]=14
        with patch.object(sh.svc,"read_source",return_value=(14,snap(sec(5),110,800))):
            self.confirm(6)
        self.assertIsNotNone(self.shadow.pending)
        self.finish()
        self.assertEqual(self.s["positions"]["E"]["observation_id"],14)
    def test_original_body_already_valid(self):
        self.r["observed_at"]=sec(10).isoformat()
        with patch.object(sh.svc,"read_source") as read:
            self.confirm(11);read.assert_not_called()
        self.assertEqual(self.s["positions"]["E"]["observation_id"],13)
    def test_nearest_expiry_change_cannot_retry(self):
        self.pending();self.s["cursor"]=14
        with patch.object(sh.svc,"read_source",return_value=(14,snap(sec(15),110,800,expiry="2026-12-30"))), patch.object(sh.svc,"make_row") as make:
            self.confirm(20);make.assert_not_called()
        self.assertFalse(self.s["decisions"])

class CausalEvidence(unittest.TestCase):
    def test_newer_record_does_not_mask_causal_record(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"e.jsonl"
            bars=[dict(timestamp=(T-timedelta(minutes=i)).isoformat(),open=100,high=103,low=99,close=102) for i in (3,2,1)]
            prev="0"*64
            with p.open("wb") as f:
                for seq,n in enumerate((7,22),1):
                    r=dict(model="HILEGA_MARKET_EVIDENCE_V1",sequence=seq,previous_hash=prev,kind="underlying",status="OK",acquired_utc=sec(n).isoformat(),args={"now":sec(n-1).isoformat()},response=bars)
                    prev=hashlib.sha256(sh.canonical(r)).hexdigest();r["record_hash"]=prev
                    f.write(sh.canonical(r)+b"\n")
            e=sh.Evidence(p);e.refresh()
            self.assertEqual(e.body(T,sec(15))["acquired_at"],sec(7).isoformat())
            self.assertIsNone(e.body(T,sec(5)))

if __name__=="__main__":unittest.main()
