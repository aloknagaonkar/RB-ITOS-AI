import importlib.util
from pathlib import Path
import sqlite3
import unittest

path=Path(__file__).resolve().parents[1]/"scripts/deploy_hilega_phase9_a_v1.py"
spec=importlib.util.spec_from_file_location("installer",path)
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class Index(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:",isolation_level=None)
        self.db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY, session_date TEXT, payload TEXT)")
        self.db.execute("CREATE INDEX ix_observations_session_date ON observations(session_date)")
        self.db.executemany("INSERT INTO observations VALUES(?,?,?)",[(i,"2026-12-23","test") for i in range(1,100)])
    def tearDown(self):self.db.close()
    def test_index_idempotence_and_rollback(self):
        before=self.db.execute("SELECT * FROM observations ORDER BY id").fetchall()
        self.db.execute("BEGIN IMMEDIATE")
        report=mod.optimize(self.db)
        self.assertTrue(report["after"]["index_present"])
        self.db.execute("ROLLBACK")
        self.assertFalse(mod.inspect_index(self.db)["index_present"])
        mod.optimize(self.db);mod.optimize(self.db)
        self.assertEqual(before,self.db.execute("SELECT * FROM observations ORDER BY id").fetchall())
        self.assertEqual([99], [r[0] for r in self.db.execute("SELECT id FROM observations WHERE session_date=? ORDER BY id DESC LIMIT 1",("2026-12-23",))])
    def test_conflicting_index_rejected(self):
        self.db.execute("CREATE INDEX "+mod.INDEX+" ON observations(id)")
        with self.assertRaises(RuntimeError):mod.optimize(self.db)
if __name__=="__main__":unittest.main(verbosity=2)
