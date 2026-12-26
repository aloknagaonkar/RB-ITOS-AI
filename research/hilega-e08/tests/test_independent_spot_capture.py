"""Isolated AF_UNIX and continuity tests. No broker/network/service calls."""
import ast
from copy import deepcopy
from datetime import timedelta,datetime,timezone
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch

import e08_independent_feed_tap as t

DAY="2026-12-18"
OPEN=t.stamp("2026-12-18T09:15:00+05:30")


def frame(seq,at,*,kind="SPOT",price=25000.,delay=0,epoch=1,connected=True,**overrides):
    r=dict(model=t.MODEL,run_id="a"*32,pid=os.getpid(),seq=seq,kind=kind,
           publisher_at=at.isoformat(),epoch=epoch,connected=connected,queue_drops=0,
           source_skips=0,send_failures=0)
    if kind=="SPOT":
        r.update(instrument=t.INSTRUMENT,spot=price,exchange_at=(at-timedelta(seconds=delay)).isoformat(),
                 received_at=at.isoformat())
    r.update(overrides)
    return r


class SocketTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.sock=self.root/"sock"/"tap.sock"
    def receiver(self):
        c=t.Capture(self.root/"output",DAY,self.root,destination=self.sock,test_pid=os.getpid())
        self.addCleanup(c.close);return c
    def sender(self):
        f=t.FeedTap(self.sock);self.addCleanup(f.close);return f

    def test_actual_unix_socket_and_credentialled_spot(self):
        c=self.receiver();f=self.sender()
        at=OPEN+timedelta(seconds=1)
        self.assertTrue(f.spot({"ltpc":{"ltp":25000.25,"ltt":int(at.timestamp()*1000)}},
                               at,at,1,1,True,0))
        with patch.object(t,"now",return_value=at):
            self.assertTrue(c.receive())
        c.report("CAPTURING")
        row=json.loads((c.output/"spot-tape.jsonl").read_text())
        self.assertEqual(row["frame"]["spot"],25000.25)
        self.assertEqual(row["frame"]["received_at"],at.isoformat())
        self.assertEqual(row["receiver_received_at"],at.isoformat())
        self.assertEqual(c.last["pid"],os.getpid())
        self.assertEqual(t.verify_tape(c.output/"spot-tape.jsonl",DAY)["records"],1)

    def test_receiver_absent_nonfatal_and_sequence_loss_reported(self):
        f=self.sender()
        self.assertFalse(f._send("STATUS",OPEN,1,True,0))
        self.assertEqual(f.send_failures,1)
        c=self.receiver()
        self.assertTrue(f._send("STATUS",OPEN,1,True,0))
        with patch.object(t,"now",return_value=OPEN):self.assertTrue(c.receive())
        self.assertEqual(c.last["send_failures"],1)
        self.assertEqual(c.last["sequence"],2)

    def test_backpressure_nonblocking(self):
        c=self.receiver();f=self.sender()
        for i in range(1500):f._send("STATUS",OPEN,1,True,0)
        self.assertGreater(f.send_failures,0)
        self.assertEqual(f.seq,1500)
        self.assertFalse(f.sock.getblocking())
        self.assertIsNone(c.last) # capture need not drain for producer to finish

    def test_stale_epoch_does_not_emit_and_counter_reported(self):
        c=self.receiver();f=self.sender()
        at=OPEN
        self.assertFalse(f.spot({"ltpc":{"ltp":25000,"ltt":int(at.timestamp()*1000)}},at,at,1,2,True,0))
        self.assertEqual(f.source_skips,1)
        self.assertTrue(f._send("STATUS",at,2,True,0))
        with patch.object(t,"now",return_value=at):c.receive()
        self.assertEqual(c.last["source_skips"],1)

    def test_foreign_or_malformed_packet_rejected(self):
        c=self.receiver();f=self.sender()
        forged=frame(1,OPEN,pid=os.getpid()+1)
        f.sock.sendto(t.canonical(forged),str(self.sock))
        self.assertFalse(c.receive())
        self.assertEqual(c.invalid,1)
        self.assertIsNone(c.last)

    def test_refuses_existing_socket_and_tape(self):
        c=self.receiver()
        with self.assertRaisesRegex(ValueError,"CAPTURE_SOCKET_ALREADY_EXISTS"):
            self.receiver()
        c.close()
        with self.assertRaisesRegex(ValueError,"CAPTURE_TAPE_ALREADY_EXISTS"):
            self.receiver()

    def test_marks_tape_corruption(self):
        c=self.receiver();f=self.sender()
        f._send("STATUS",OPEN,1,True,0)
        with patch.object(t,"now",return_value=OPEN):c.receive()
        c.report("CAPTURING")
        p=c.output/"spot-tape.jsonl"
        r=json.loads(p.read_text());r["record_hash"]="bad"
        p.write_text(json.dumps(r)+"\n")
        with self.assertRaisesRegex(ValueError,"CAPTURE_CHAIN_INVALID"):
            t.verify_tape(p,DAY)

    def test_receiver_complete_requires_final_status(self):
        c=self.receiver();f=self.sender()
        f._send("STATUS",OPEN,1,True,0)
        with patch.object(t,"now",return_value=OPEN):c.receive()
        c.report("CAPTURING")
        self.assertFalse(t.verify_tape(c.output/"spot-tape.jsonl",DAY)["qualified_for_continuous_replay"])
        c.report("SESSION_CAPTURE_COMPLETE")
        r=t.verify_tape(c.output/"spot-tape.jsonl",DAY)
        self.assertTrue(r["capture_status_matches"])
        self.assertFalse(r["qualified_for_continuous_replay"])

    def test_capture_expiry_and_marker(self):
        at=t.stamp("2026-12-17T23:40:00+05:30")
        raw=(t.MARKER+"\n"+DAY+"\n").encode()
        self.assertEqual(t.marker_session(raw,at),DAY)
        self.assertIsNone(t.marker_session(raw,t.stamp(DAY+"T15:32:00+05:30")))
        with self.assertRaises(ValueError):t.marker_session(b"wrong",at)
        f=t.FeedTap(self.sock,session=DAY);self.addCleanup(f.close)
        self.assertFalse(f._send("STATUS",t.stamp(DAY+"T15:32:00+05:30"),1,True,0))
        self.assertTrue(f.closed);self.assertEqual(f.seq,0)


class ContinuityTests(unittest.TestCase):
    def test_complete_synthetic_session(self):
        c=t.Continuity(DAY);seq=1
        for i in range(-4,22505,4):
            at=OPEN+timedelta(seconds=i)
            f=frame(seq,at,kind="SPOT" if 0<=i<=22500 else "STATUS")
            c.observe(f,at);seq+=1
        r=c.result()
        self.assertTrue(r["strict_full_session_continuity"])
        self.assertEqual(r["max_spot_gap_seconds"],4)
        self.assertEqual(r["unique_spots"],5626)

    def test_gap_disconnect_restart_drop_and_stale_are_visible(self):
        c=t.Continuity(DAY)
        c.observe(frame(1,OPEN),OPEN)
        at=OPEN+timedelta(seconds=8)
        c.observe(frame(3,at,epoch=2,connected=False,queue_drops=1,source_skips=2,send_failures=1),at)
        at+=timedelta(seconds=1)
        c.observe(frame(1,at,delay=8,run_id="b"*32),at)
        s=c.result()
        self.assertEqual(s["run_changes"],1);self.assertEqual(s["sequence_gaps"],1)
        self.assertEqual(s["queue_drops"],1);self.assertEqual(s["source_skips"],2)
        self.assertEqual(s["send_failures"],1);self.assertEqual(s["epoch_changes"],1)
        self.assertEqual(s["disconnected_frames"],1);self.assertEqual(s["stale_spots"],1)

    def test_duplicate_conflict_not_new_tick(self):
        c=t.Continuity(DAY)
        c.observe(frame(1,OPEN),OPEN)
        c.observe(frame(2,OPEN,price=25001),OPEN)
        self.assertEqual(c.stats["unique_spots"],1)
        self.assertEqual(c.stats["conflicting_duplicates"],1)

    def test_only_exact_instrument_can_be_received(self):
        with self.assertRaises(ValueError):
            t.validate(t.canonical(frame(1,OPEN,instrument="OTHER")),os.getpid(),os.getuid())


class PublisherIsolationTests(unittest.TestCase):
    def test_drain_keeps_original_calls_on_tap_failure(self):
        # Extract the actual method bodies; avoid initializing SDK, REST,
        # filelock, database or publisher service in this unit test.
        import os
        p=Path(os.environ.get("E08_TAP_PUBLISHER_TEST_FILE","hilega_policy_live/publisher.py"))
        tree=ast.parse(p.read_text())
        cls=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=="Publisher")
        methods=[x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name in ("drain","independent_tap_call")]
        container=ast.ClassDef(name="Probe",bases=[],keywords=[],body=methods,decorator_list=[])
        module=ast.fix_missing_locations(ast.Module(body=[container],type_ignores=[]))
        env=dict(queue=queue,json=json,datetime=datetime,timezone=timezone,now=lambda:OPEN,
                 timedelta=timedelta,UNDERLYING=t.INSTRUMENT,stamp=t.stamp,feed_body=lambda _:None)
        exec(compile(module,"<publisher isolation test>","exec"),env)
        msg=dict(currentTs=int(OPEN.timestamp()*1000),type="live_feed",
                 feeds={t.INSTRUMENT:{"ltpc":{"ltp":25000,"ltt":int(OPEN.timestamp()*1000)}}})
        class Broken:
            def status(self,*args):raise RuntimeError("test")
            def spot(self,*args):raise RuntimeError("test")
        outputs=[]
        for enabled in (False,True):
            o=env["Probe"]();o.independent_feed_tap=Broken() if enabled else None
            o.independent_feed_error=None;o.independent_stream_epoch=1;o.connected=True
            o.drops=0;o.e08_seen_drops=0;o.e08_disconnect=threading.Event()
            o.messages=queue.Queue();o.cache={}
            o.messages.put((deepcopy(msg),OPEN,1) if enabled else (deepcopy(msg),OPEN))
            calls=[];o.e08_call=lambda *a:calls.append(("old",a))
            o.native_e08_call=lambda *a:calls.append(("native",a))
            o.drain();outputs.append(calls)
            if enabled:self.assertEqual(o.independent_feed_error,"RuntimeError")
        self.assertEqual(outputs[0],outputs[1])


if __name__=="__main__":unittest.main()
