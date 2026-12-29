"""Isolated AST extraction of actual publisher methods; no credentials or SDK."""
import ast
from pathlib import Path
from types import SimpleNamespace
from threading import RLock
import unittest

ROOT=Path(__file__).resolve().parents[1]
tree=ast.parse((ROOT/"hilega_policy_live/publisher.py").read_text())
cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="Publisher")
methods={n.name:n for n in cls.body if isinstance(n,ast.FunctionDef)}
UNDERLYING="NSE_INDEX|Nifty 50"
ns={"UNDERLYING":UNDERLYING}
exec(compile(ast.Module(body=[methods["ensure_independent_spot_subscription"]],type_ignores=[]),"<publisher method>","exec"),ns)
ensure=ns["ensure_independent_spot_subscription"]

class Tests(unittest.TestCase):
    def state(self):
        calls=[]
        obj=SimpleNamespace(independent_feed_tap=object(),connected=True,stream_lock=RLock(),
                            subscribed=set(),independent_stream_epoch=1)
        obj.streamer=SimpleNamespace(subscribe=lambda keys,mode:calls.append((keys,mode)))
        return obj,calls
    def test_one_index_subscription_and_dedup(self):
        obj,calls=self.state()
        ensure(obj);ensure(obj)
        self.assertEqual(calls,[([UNDERLYING],"full")])
        self.assertEqual(obj.subscribed,{UNDERLYING})
    def test_preserve_option_subscriptions(self):
        obj,calls=self.state();obj.subscribed.add("option")
        ensure(obj)
        self.assertEqual(obj.subscribed,{"option",UNDERLYING})
    def test_no_capture_or_disconnected_does_not_subscribe(self):
        for patch in ({"independent_feed_tap":None},{"connected":False},{"streamer":None}):
            obj,calls=self.state();vars(obj).update(patch);ensure(obj)
            self.assertEqual(calls,[])
    def test_failed_subscription_not_recorded(self):
        obj,calls=self.state()
        def fail(*a):raise RuntimeError("SDK error")
        obj.streamer.subscribe=fail
        with self.assertRaises(RuntimeError):ensure(obj)
        self.assertEqual(obj.subscribed,set())
    def test_epoch_change_does_not_mark_new_transport_subscribed(self):
        obj,calls=self.state()
        def reopen(*a):obj.independent_stream_epoch+=1;obj.subscribed=set()
        obj.streamer.subscribe=reopen;ensure(obj)
        self.assertEqual(obj.subscribed,set())
    def test_independent_subscription_precedes_policy_and_drain(self):
        # The simple call order in the loop is a deliberate regression pin.
        positions={}
        for node in ast.walk(methods["run"]):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute):
                positions.setdefault(node.func.attr,[]).append(node.lineno)
        sub=positions["ensure_independent_spot_subscription"][0]
        self.assertLess(positions["maintain_stream"][0],sub)
        for name in ("drain","read_audit","prepare_entries","subscribe"):
            self.assertLess(sub,positions[name][0])
    def test_native_quote_logic_remains_present(self):
        # Existing shared subscription still combines contracts and index.
        text=ast.unparse(methods["subscribe"])
        self.assertIn("display_keys(self)",text)
        self.assertIn("keys.add(UNDERLYING)",text)

if __name__=="__main__":unittest.main()
