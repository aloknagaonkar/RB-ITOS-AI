import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from test_independent_combined_review import DAY, START, warm, minutes, boundary
from live_profile_validation import Compare, Tail, Candles, sha, ZERO, MARKET
import e08_independent_feed_tap as tap
from test_independent_spot_capture import frame

class LiveValidation(unittest.TestCase):
    def test_separate_live_owners_and_recorded_spot_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=Compare(DAY,Path(tmp),warm())
            try:
                def feed(seq,sec,price,**kw):
                    at=START+timedelta(minutes=3,seconds=sec)
                    f=frame(seq,at,price=price,**kw)
                    # Independently reconstruct continuity in capture producer.
                    flags=producer.observe(f,at)
                    c.frame(dict(frame=f,receiver_received_at=at.isoformat(),continuity_flags=flags,record_hash="a"*64),at)
                producer=tap.Continuity(DAY)
                feed(1,0,25030)
                self.assertTrue(c.ready(START+timedelta(minutes=3,seconds=1)))
                c.emit(boundary(minutes()))
                feed(2,2,25030);feed(3,3,25065);feed(4,4,25045)
                s=c.status()
                self.assertIsNone(s["combined-20-20"]["active_trade"])
                self.assertEqual(s["combined-20-20"]["e08_exits"],1)
                self.assertEqual(s["legacy"]["owner"],"BULLISH")
                self.assertEqual(s["combined-40-20"]["owner"],"BULLISH")
            finally:c.close()
    def test_partial_row_and_chain(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"tape.jsonl"
            at=START+timedelta(minutes=1)
            body=dict(model=MARKET,sequence=1,previous_hash=ZERO,acquired_utc=at.isoformat())
            raw=json.dumps(dict(body,record_hash=sha(body))).encode()
            p.write_bytes(raw)
            t=Tail(p,MARKET,"acquired_utc",1024**2)
            try:
                self.assertEqual(t.read(at),[])
                with p.open("ab") as f:f.write(b"\n")
                self.assertEqual(len(t.read(at)),1)
                self.assertTrue(t.caught_up())
                with p.open("ab") as f:f.write(raw+b"\n")
                with self.assertRaisesRegex(ValueError,"SOURCE_CHAIN_INVALID"):t.read(at)
            finally:t.close()
    def test_causal_next_open_and_reference_resolution(self):
        db=sqlite3.connect(":memory:")
        c=Candles(DAY,db)
        try:
            at=START+timedelta(minutes=3,seconds=1)
            rows=minutes(count=4)
            row=dict(kind="underlying",status="OK",args={"now":at.isoformat()},acquired_utc=at.isoformat(),
                     sequence=1,record_hash="a"*64,response=rows)
            events=c.ingest(row,at,True)
            self.assertEqual(len(events),1)
            self.assertEqual(set(events[0]["minutes"][-1]),{"timestamp","open"})
            row.pop("response");row["response_ref"]=sha(rows)
            self.assertEqual(c.ingest(row,at,True),[])
        finally:db.close()

    def test_same_timestamp_price_changes_do_not_close_or_block_sampled_owner(self):
        for side,sign in (("CE",1),("PE",-1)):
            with self.subTest(side=side),tempfile.TemporaryDirectory() as tmp:
                c=Compare(DAY,Path(tmp),warm(side))
                producer=tap.Continuity(DAY)
                def feed(seq,sec,price,exchange=None,**kw):
                    at=START+timedelta(minutes=3,seconds=sec)
                    f=frame(seq,at,price=price,**kw)
                    if exchange is not None:f["exchange_at"]=(START+timedelta(minutes=3,seconds=exchange)).isoformat()
                    flags=producer.observe(f,at)
                    c.frame(dict(frame=f,receiver_received_at=at.isoformat(),continuity_flags=flags,record_hash=str(seq)*64),at)
                try:
                    ref=25000+sign*30
                    feed(1,0,ref)
                    c.emit(boundary(minutes(side)))
                    feed(2,2,ref);feed(3,2.1,ref+sign*100,exchange=2)
                    self.assertIsNone(c.models["combined-20-20"].model.tracker.block_reason)
                    feed(4,3,ref+sign*35);feed(5,3.1,ref-sign*100,exchange=3)
                    self.assertEqual(c.status()["combined-20-20"]["e08_exits"],0)
                    feed(6,4,ref+sign*15)
                    self.assertEqual(c.status()["combined-20-20"]["e08_exits"],1)
                    self.assertEqual(c.status()["combined-40-20"]["e08_exits"],0)
                    self.assertEqual(c.coalesced_price_changes,2)
                    self.assertEqual(c.faults,0)
                finally:c.close()

    def test_same_timestamp_with_sequence_loss_still_blocks_no_rearm(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=Compare(DAY,Path(tmp),warm());producer=tap.Continuity(DAY)
            def feed(seq,sec,price,exchange=None):
                at=START+timedelta(minutes=3,seconds=sec)
                f=frame(seq,at,price=price)
                if exchange is not None:f["exchange_at"]=(START+timedelta(minutes=3,seconds=exchange)).isoformat()
                flags=producer.observe(f,at)
                c.frame(dict(frame=f,receiver_received_at=at.isoformat(),continuity_flags=flags,record_hash="a"*64),at)
            try:
                feed(1,0,25030);c.emit(boundary(minutes()))
                feed(2,2,25030);feed(4,2.1,25031,exchange=2)
                self.assertEqual(c.models["combined-20-20"].model.tracker.block_reason,"SPOT_STREAM_DISCONNECTED")
                feed(5,2.2,25032,exchange=2)
                self.assertFalse(c.ready(START+timedelta(minutes=3,seconds=2.2)))
                feed(6,3,25070)
                self.assertTrue(c.ready(START+timedelta(minutes=3,seconds=3)))
                self.assertEqual(c.models["combined-20-20"].model.tracker.block_reason,"SPOT_STREAM_DISCONNECTED")
                self.assertEqual(c.faults,1)
            finally:c.close()

    def test_repeated_faults_do_not_expand_ledgers(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=Compare(DAY,Path(tmp),warm())
            try:
                at=START+timedelta(minutes=3,seconds=1)
                c.connected=True;c.emit(boundary(minutes()))
                before=c.models["combined-20-20"].sequence
                for _ in range(100):c.fault(at)
                self.assertEqual(c.models["combined-20-20"].sequence,before+1)
                self.assertEqual(c.fault_observations,100)
                self.assertEqual(c.faults,1)
            finally:c.close()

    def test_offline_receiver_clock_replay_uses_only_distinct_samples(self):
        import hashlib
        import live_profile_validation as V
        import validate_dec18_live_session as prior
        import qualify_dec18_feed_audit_repair as candidate
        from market_lab import hilega_e08_independent_combined_v1 as M
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"spot-tape.jsonl";producer=tap.Continuity(DAY)
            previous="0"*64
            rows=[]
            for seq,(sec,ex,price) in enumerate([(0,0,25030),(2,2,25030),(2.1,2,25130),
                                                (3,3,25065),(3.1,3,24900),(4,4,25045)],1):
                at=START+timedelta(minutes=3,seconds=sec)
                f=frame(seq,at,price=price)
                f["exchange_at"]=(START+timedelta(minutes=3,seconds=ex)).isoformat()
                r=dict(model=tap.MODEL,sequence=seq,previous_hash=previous,
                       receiver_received_at=at.isoformat(),frame=f,continuity_flags=producer.observe(f,at))
                previous=hashlib.sha256(tap.canonical(r)).hexdigest()
                rows.append(dict(r,record_hash=previous))
            path.write_bytes(b"".join(tap.canonical(r)+b"\n" for r in rows))
            from unittest.mock import patch
            with patch.object(prior,"DAY",DAY):
                samples,models,legacy=candidate.replay(V,prior,M,tap,warm(),[boundary(minutes())],path,previous,len(rows))
            self.assertEqual(samples["coalesced_price_changes"],2)
            self.assertEqual(samples["accepted_distinct_samples"],4)
            self.assertEqual(models["combined-20-20"]["e08_exits"],1)
            self.assertEqual(models["legacy"]["e08_exits"],0)
            self.assertEqual(models["combined-20-20"]["lifecycle_totals"]["armed"],1)
