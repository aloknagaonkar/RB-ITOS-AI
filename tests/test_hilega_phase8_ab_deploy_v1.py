"""Hermetic installer recovery tests: no real services or external HTTP."""
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("installer",ROOT/"scripts/deploy_hilega_phase8_ab_v1.py")
d=importlib.util.module_from_spec(spec);spec.loader.exec_module(d)

class Response:
    status=200
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def read(self):return b'{"status":"ok","execution":"not_enabled"}'

class Tests(unittest.TestCase):
    def test_transient_http_recovers_without_service_calls(self):
        errors=[HTTPError("http://localhost",503,"warmup",{},io.BytesIO()),URLError("connection refused"),Response()]
        with patch.object(d.OPENER,"open",side_effect=errors),patch.object(d.time,"sleep"),patch.object(d,"system") as ctl:
            self.assertEqual(d.request("/api/health")["status"],"ok")
            ctl.assert_not_called()

    def test_nonretryable_http(self):
        with patch.object(d.OPENER,"open",side_effect=HTTPError("http://localhost",403,"denied",{},io.BytesIO())) as call:
            with self.assertRaisesRegex(RuntimeError,"NON_RETRYABLE_HTTP"):d.request("/api/health")
            self.assertEqual(call.call_count,1)

    def test_scope_rejects_protected_service(self):
        with patch.object(d,"show",return_value={"RequiredBy":"hilega-worker.service"}):
            with self.assertRaisesRegex(RuntimeError,"UNREVIEWED_PROPAGATION"):d.stop_scope()

    def test_ledger_prefix_and_duplicate_check(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t);rel="would-submit.jsonl";p=r/rel
            one=b'{"intent_id":"one"}\n';p.write_bytes(one)
            d.ledger_check(r,{rel:one})
            p.write_bytes(one+one)
            with self.assertRaisesRegex(RuntimeError,"DUPLICATE_INTENT_ID"):d.ledger_check(r,{rel:one})
            p.write_bytes(b'{"intent_id":"two"}\n')
            with self.assertRaisesRegex(RuntimeError,"LEDGER_PREFIX_CHANGED"):d.ledger_check(r,{rel:one})

    def rehearsal(self,fail):
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as t,ExitStack() as stack:
            r=Path(t);old=b"old";new=b"new";payload={}
            for u in d.TARGETS:
                p=r/u;p.write_bytes(old);payload[u]=(p,old,new,0o600)
            info={u:dict(pid=1,invocation=u+"-old",restarts="0",unit_hashes={}) for u in d.TARGETS}
            newinfo={u:{**info[u],"pid":2,"invocation":u+"-new"} for u in d.TARGETS}
            calls=[];n=0
            def smoke():
                nonlocal n
                n+=1
                if fail=="api" and n==2:raise RuntimeError("injected API failure")
            def heartbeat(i,*a,**kw):
                if fail=="sandbox" and i["invocation"]==d.SANDBOX+"-new":raise RuntimeError("injected sandbox failure")
            mocks={"files_check":lambda *_:payload,"inspect":lambda u,*_:info[u],
                   "protected":lambda:{}, "check_protected":lambda *_:None,"stop_scope":lambda:None,
                   "sandbox_state":lambda *a,**kw:{}, "smoke":smoke,"heartbeat":heartbeat,
                   "sample":lambda *a:{}, "ledger_anchor":lambda *_:{}, "ledger_check":lambda *_:None,
                   "start":lambda u,*_:calls.append(("start",u)) or newinfo[u],
                   "stop":lambda u:calls.append(("stop",u)),
                   "system":lambda verb,u:calls.append((verb,u)),
                   "show":lambda *_:{"ActiveState":"inactive","MainPID":"0"},
                   "request":lambda *_:{"status":"ok","execution":"not_enabled"},
                   "pid_identity":lambda u:{"InvocationID":newinfo[u]["invocation"]}}
            for name,fn in mocks.items():stack.enter_context(patch.object(d,name,side_effect=fn))
            stack.enter_context(patch.object(d.Path,"home",return_value=r))
            if fail:
                with self.assertRaisesRegex(RuntimeError,"injected"):d.deploy(r,r,True)
            else:d.deploy(r,r,True)
            for u,(p,*_) in payload.items():self.assertEqual(p.read_bytes(),old if fail else new)
            self.assertTrue(all(u in d.TARGETS for _,u in calls))
            if fail=="api":self.assertFalse(any(u==d.SANDBOX for _,u in calls))
            if not fail:self.assertEqual(calls,[("stop",d.API),("start",d.API),("stop",d.SANDBOX),("start",d.SANDBOX)])

    def test_success(self):self.rehearsal(None)
    def test_api_failure_restores_only_api(self):self.rehearsal("api")
    def test_sandbox_failure_restores_both(self):self.rehearsal("sandbox")

if __name__=="__main__":unittest.main()
