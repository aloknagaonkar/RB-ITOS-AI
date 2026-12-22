"""Native gate tests: no services, network, orders or real positions."""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import json

from market_lab.hilega_e08_native_exit_candidate_v1 import NativeE08, handoff_timing
from market_lab.hilega_e08_native_observation_v1 import ENTRY, POLICY, VERSION
from market_lab.hilega_e08_publisher_adapter_v1 import PublisherE08
from market_lab.hilega_rsi_two_route_v1.engine import Engine
from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import NativeGate
from market_lab.hilega_three_minute_v1.hilega_alignment_dual_exit_live_v1 import HilegaAlignmentDualExitLiveCoordinator
from market_lab.hilega_three_minute_v1.hilega_milega_strategy_v1 import StrategyEvent

ENTRY_AT = datetime.fromisoformat("2026-12-16T09:30:00+05:30")
# The old advisory gate would reject this actual acceptance/receipt latency.
BOUND = ENTRY_AT + timedelta(seconds=105)


def owner(side="CE", trade_id="2026-12-16-001"):
    engine = Engine("2026-12-16")
    engine.active = dict(trade_id=trade_id, side=side, entry_time=ENTRY_AT.isoformat(),
                         entry_price=1000., route_name="Normal Route", exit_policy_owner="CURRENT_RSI_1_1")
    engine.audits = [dict(decision_time=ENTRY_AT.isoformat())]
    gate = NativeGate()
    gate.native_engine = engine
    gate.owner = "BULLISH" if side == "CE" else "BEARISH"
    gate.active = dict(time=ENTRY_AT, price=1000., route_name="Normal Route")
    return gate, engine


class NativeExitCandidateTests(unittest.TestCase):
    def setUp(self):
        self.tracker = NativeE08(enabled=True)
        self.addCleanup(self.tracker.close)

    def tick(self, engine, spot, seconds):
        t = BOUND + timedelta(seconds=seconds)
        return self.tracker.tick(engine.active, spot=spot, exchange_at=t, received_at=t)

    def trigger(self, side="CE"):
        gate, engine = owner(side)
        self.assertTrue(self.tracker.bind(engine.active, BOUND))
        ref, favorable, reverse = (1010,1050,1030) if side == "CE" else (990,950,970)
        self.assertIsNone(self.tick(engine, ref, 1))
        self.assertIsNone(self.tick(engine, favorable, 2))
        req = self.tick(engine, reverse, 3)
        self.assertIsNotNone(req)
        return gate, engine, req

    def test_ce_closes_once_with_original_owner_and_intrabar_time(self):
        gate, engine, req = self.trigger()
        self.assertEqual(req.reference_spot, "1010")
        at = BOUND + timedelta(seconds=3)
        closed = gate.accept_e08_candidate(req, now=at, enabled=True)
        self.assertEqual(closed.exit_reason, "E08_SPOT_TRAILING")
        self.assertEqual(closed.event_time, at)
        self.assertEqual(closed.details["native_trade_id"], req.trade_id)
        self.assertEqual(closed.points, 30.)
        self.assertIsNone(engine.active)
        self.assertEqual(gate.owner, "NONE")
        self.assertEqual(len(engine.trades), 1)
        self.assertEqual(engine.trades[0]["exit_fill_basis"], "FRESH_SPOT_TRIGGER_MODELED")
        self.assertIsNone(gate.accept_e08_candidate(req, now=at, enabled=True))
        self.assertEqual(len(engine.trades), 1)

    def test_pe(self):
        gate, engine, req = self.trigger("PE")
        closed = gate.accept_e08_candidate(req, now=BOUND+timedelta(seconds=3), enabled=True)
        self.assertEqual(closed.points, 30.)
        self.assertEqual(engine.trades[0]["exit_reasons"], ["E08_SPOT_TRAILING"])

    def test_disabled_preserves_owner_and_trade_history(self):
        gate, engine, req = self.trigger()
        before = dict(engine.active)
        self.assertIsNone(gate.accept_e08_candidate(req, now=BOUND+timedelta(seconds=3)))
        self.assertEqual(engine.active, before)
        self.assertEqual(engine.trades, [])
        self.assertEqual(gate.owner, "BULLISH")
        off = NativeE08()
        self.addCleanup(off.close)
        self.assertFalse(off.bind(engine.active, BOUND))

    def test_other_exit_or_new_trade_wins(self):
        gate, engine, req = self.trigger()
        # Existing native close has already removed this exact owner.
        at = BOUND+timedelta(seconds=3)
        legacy = StrategyEvent("STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21",at,"Normal Route","ACTIVE","IDLE",exit_reason="LEGACY")
        self.assertIsNotNone(gate.close(legacy,at,1030.))
        self.assertIsNone(engine.active)
        self.assertEqual(gate.owner, "NONE")
        self.assertIsNone(gate.accept_e08_candidate(req, now=at, enabled=True))
        gate, engine = owner(trade_id="2026-12-16-002")
        self.assertIsNone(gate.accept_e08_candidate(req, now=BOUND+timedelta(seconds=3), enabled=True))
        self.assertEqual(engine.active["trade_id"], "2026-12-16-002")
        self.assertEqual(engine.trades, [])

    def test_stale_and_bad_price_requests_are_inert(self):
        gate, engine, req = self.trigger()
        self.assertIsNone(gate.accept_e08_candidate(req, now=BOUND+timedelta(seconds=9), enabled=True))
        self.assertIsNone(gate.accept_e08_candidate(replace(req, spot="1031"), now=BOUND+timedelta(seconds=3), enabled=True))
        self.assertEqual(gate.owner, "BULLISH")
        self.assertEqual(engine.trades, [])

    def test_unprocessed_candle_boundary_blocks_intrabar_close(self):
        gate, engine = owner()
        self.tracker.bind(engine.active, ENTRY_AT+timedelta(seconds=177))
        trigger = None
        for n, v in [(178,1010),(179,1050),(180,1030)]:
            t = ENTRY_AT+timedelta(seconds=n)
            trigger = self.tracker.tick(engine.active, spot=v, exchange_at=t, received_at=t)
        self.assertIsNotNone(trigger)
        self.assertIsNone(gate.accept_e08_candidate(trigger, now=ENTRY_AT+timedelta(seconds=180), enabled=True))
        self.assertEqual(gate.owner, "BULLISH")

    def test_stale_reference_gap_and_duplicate_binding(self):
        gate, engine = owner()
        self.tracker.bind(engine.active, BOUND)
        self.tracker.tick(engine.active, spot=1000, exchange_at=BOUND-timedelta(seconds=1), received_at=BOUND)
        self.assertIsNone(self.tracker.store.get(engine.active["trade_id"]))
        self.tick(engine, 1010, 1)
        self.tick(engine, 1050, 2)
        self.assertFalse(self.tracker.bind(engine.active, BOUND+timedelta(seconds=3)))
        self.assertIsNone(self.tick(engine, 1020, 8))
        self.assertEqual(self.tracker.block_reason, "SPOT_OBSERVATION_GAP")
        self.assertIsNone(self.tick(engine, 1000, 9))
        self.assertEqual(gate.owner, "BULLISH")

    def test_disconnect_and_recovered_entry_remain_blocked(self):
        gate, engine = owner()
        self.assertFalse(self.tracker.bind(engine.active, BOUND, recovered=True))
        self.assertIsNone(self.tick(engine, 1050, 1))
        self.tracker.bind(engine.active, BOUND)
        self.tick(engine, 1010, 1)
        self.tick(engine, 1050, 2)
        self.tracker.block("SPOT_STREAM_DISCONNECTED")
        self.assertIsNone(self.tick(engine, 1030, 3))
        self.assertEqual(gate.owner, "BULLISH")


class HandoffTests(unittest.TestCase):
    def row(self):
        name = next(n for n,s in ENTRY.items() if s=="PE")
        return dict(stage="DIRECTIONAL_DECISION",status="PROCESSED",payload=dict(
            strategy_version=VERSION,policy_id=POLICY,reconstructed=False,
            decision_timestamp=ENTRY_AT.isoformat(),accepted_events=[name],
            native_publish_started_at=(ENTRY_AT+timedelta(seconds=96)).isoformat(),
            event_details=[dict(event_type=name,event_time=ENTRY_AT.isoformat(),
                entry_time=ENTRY_AT.isoformat(),entry_price=1000,native_trade_id="2026-12-16-001")]))

    def test_producer_stamps_wall_clock_without_changing_causal_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            coord=HilegaAlignmentDualExitLiveCoordinator(market_sources=SimpleNamespace(),
                option_expiry=None,step_audit_path=Path(td)/"audit.jsonl",health_path=Path(td)/"health")
            payload=self.row()["payload"]
            coord._audit(ENTRY_AT,"DIRECTIONAL_DECISION","PROCESSED",payload,checkpoint=ENTRY_AT)
            rec=coord.step_audit.read_all()[0]
            self.assertEqual(rec["event_time"],ENTRY_AT.isoformat())
            self.assertEqual(rec["payload"]["decision_timestamp"],ENTRY_AT.isoformat())
            self.assertNotEqual(rec["payload"]["native_publish_started_at"],payload["native_publish_started_at"])
            self.assertTrue(coord.step_audit.verify_chain()[0])

    def test_latency_split_not_confused_with_candle_timestamp(self):
        data = handoff_timing(self.row(), BOUND, BOUND+timedelta(seconds=2))[0]
        self.assertEqual(data["signal_to_publish_start_seconds"],96)
        self.assertEqual(data["publish_start_to_receipt_seconds"],9)
        self.assertEqual(data["publisher_routing_seconds"],2)
        self.assertEqual(data["signal_to_receipt_seconds"],105)
        self.assertTrue(data["clock_order_valid"])

    def test_advisory_guard_unchanged_and_timing_written_even_on_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            p = PublisherE08(td)
            try:
                self.assertEqual(p.audit(self.row(), BOUND, BOUND)[0]["event"], "ENTRY_REJECTED")
                rows = [json.loads(r) for r in (Path(td)/"capture-events.jsonl").read_text().splitlines()]
                self.assertEqual([r["event"] for r in rows], ["ENTRY_HANDOFF_TIMING","ENTRY_REJECTED"])
                self.assertEqual(rows[0]["native_trade_id"],"2026-12-16-001")
                self.assertEqual(rows[1]["reason"],"NATIVE_SIGNAL_TOO_OLD")
            finally:
                p.close()

    def test_historical_records_do_not_invent_publication_timestamp(self):
        row = self.row()
        del row["payload"]["native_publish_started_at"]
        data = handoff_timing(row, BOUND)[0]
        self.assertIsNone(data["signal_to_publish_start_seconds"])
        self.assertIsNone(data["publish_start_to_receipt_seconds"])
        row["payload"]["reconstructed"] = True
        self.assertEqual(handoff_timing(row, BOUND), [])


if __name__ == "__main__":
    unittest.main()
