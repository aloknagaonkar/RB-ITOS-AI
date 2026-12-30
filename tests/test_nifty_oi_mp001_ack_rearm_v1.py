"""Synthetic policy tests for the preserved inline ACK replay; no database opened."""
import ast
import unittest
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "scripts/research_nifty_oi_mp001_ack_rearm_v1.py"
TREE = ast.parse(SOURCE.read_text(), filename=str(SOURCE))
NAMES = {"MIN_OI", "WALL_PERSIST_BARS", "RETEST_TOL_PTS", "VARIANTS"}
nodes = [
    n for n in TREE.body
    if (isinstance(n, ast.FunctionDef) and n.name == "run_variant")
    or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in NAMES for t in n.targets))
]
ns = {"defaultdict": defaultdict}
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), ns)
run = ns["run_variant"]
IST = timezone(timedelta(hours=5, minutes=30))


def fixture(prices, start="09:18", retest_idx=None):
    t0 = datetime.fromisoformat("2026-12-30T" + start + ":00").replace(tzinfo=IST)
    times = [t0 + timedelta(minutes=3*i) for i in range(len(prices))]
    bars, oi = {}, {}
    for i, (t, p) in enumerate(zip(times, prices)):
        bars[t] = {"open": p, "high": p, "low": p, "close": p, "pcr": 1.0}
        oi[t] = {k: (2_000_000 + i*100_000, 2_000_000) for k in (80, 100, 150)}
    if retest_idx is not None:
        bars[times[retest_idx]].update(open=75, high=79)
    return ("2026-12-30", times, bars, oi)


FAIL = [90, 90, 90, 110, 95, 105, 110]
SUCCESS = [90, 90, 90, 110, 95, 90, 65, 65, 60]


class PolicyTests(unittest.TestCase):
    def test_exact_matrix(self):
        self.assertEqual(ns["VARIANTS"], [
            ("V1_BASELINE", 1, None), ("V2A_UNLIM", None, None),
            ("V2B_MAX2", 2, None), ("V2C_CUT1330", None, 810),
            ("V2D_MAX2_CUT", 2, 810),
        ])

    def test_one_shot_vs_rearm(self):
        f = fixture(FAIL + SUCCESS, retest_idx=14)
        a, b = run(*f, 1, None), run(*f, 2, None)
        self.assertEqual(a["max_stage"], 3)
        self.assertTrue(a["halted"])
        self.assertEqual(b["max_stage"], 5)
        self.assertEqual(b["invalidations"], 1)
        self.assertEqual(b["stage_attempt"][5], 2)
        self.assertEqual([x[3] for x in b["acks"] if x[3].startswith("INVALIDATED")], ["INVALIDATED_REARM"])
        self.assertEqual([x[1] for x in b["acks"] if x[0] == 2], [1, 2, 3, 4, 5])

    def test_attempt_limit(self):
        f = fixture(FAIL + FAIL + SUCCESS, retest_idx=21)
        a, b = run(*f, 2, None), run(*f, None, None)
        self.assertEqual(a["invalidations"], 2)
        self.assertTrue(a["halted"])
        self.assertEqual(a["max_stage"], 3)
        self.assertEqual(b["stage_attempt"][5], 3)
        self.assertEqual(b["max_stage"], 5)

    def test_cutoff_blocks_new_attempt(self):
        f = fixture(FAIL + SUCCESS, start="13:03", retest_idx=14)
        self.assertEqual(run(*f, None, None)["max_stage"], 5)
        self.assertEqual(run(*f, None, 810)["max_stage"], 3)
        self.assertEqual(run(*f, 2, 810)["max_stage"], 3)

    def test_cutoff_inclusive_and_does_not_stop_ongoing(self):
        f = fixture(FAIL + SUCCESS, start="13:00", retest_idx=14)
        r = run(*f, 2, 810)
        self.assertEqual(r["max_stage"], 5)
        self.assertEqual([x[2] for x in r["acks"] if x[0] == 2 and x[1] == 1], ["13:30"])
        self.assertEqual(r["stage_attempt"][5], 2)

    def test_first_ack_remaining_move_not_best_attempt(self):
        f = fixture(FAIL + SUCCESS, retest_idx=14)
        r = run(*f, 2, None)
        self.assertEqual(r["stage_attempt"][2], 1)
        self.assertEqual(r["rem_moves"][2], 35)
        self.assertEqual(r["rem_moves"][5], 5)

    def test_read_only_connection_in_source(self):
        connects = [n for n in ast.walk(TREE) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute) and n.func.attr == "connect"]
        self.assertEqual(len(connects), 1)
        self.assertIn("?mode=ro", ast.unparse(connects[0]))
        self.assertTrue(any(k.arg == "uri" and isinstance(k.value, ast.Constant)
                            and k.value.value is True for k in connects[0].keywords))


if __name__ == "__main__":
    unittest.main()
