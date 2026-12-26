"""Replay a completed, hash-verified E08 20/20 input ledger in an isolated process.
Never read broker credentials or modify a recorded or live trading database.
This endpoint intentionally does not estimate intrabar triggers from candles.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta, time
from zoneinfo import ZoneInfo

PRIMARY_MODE="HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
POLICY="DEFER_AND_RECHECK_FRESH_SPOT_V2"
MODEL="HILEGA_E08_COMBINED_LIVE_VIEW_V1"
IST=ZoneInfo("Asia/Kolkata")
STAGE_PINS = {'hilega_e08_spot_trailing_v1.py': '68a3d025f1186e82274cdf4b9cbd847c9d36f04f7285adafa7e218516c3c7bc9', 'hilega_e08_native_exit_candidate_v1.py': '66084a845988a1f48a4abc08d0ce1718fc9b39d8ff0ebb53b93b06fababe11b7', 'hilega_e08_native_observation_v1.py': 'fce82c02b6e3ceab4bbe5a83c0ad753541557be7f78b0fc49505ee4b18815693', 'hilega_e08_native_shadow_ledger_v1.py': 'f6e540eb6450838c95017c35697ebbc9b4733d5f3cfd0f0ad8ae9a2d9a822ae9', 'hilega_e08_independent_combined_v1.py': '2caab4572c670ec98f0df0056ef33f33e1502792ce10b1b14d211790748d4419', 'hilega_e08_trade_audit_v1.py': '3824b6f7f323316b16f4858b95d94a1def3faec676bdaaf6bff0842a38c736ff', 'hilega_e08_shadow_api_v1.py': '3012e5511475df388f91bb984848159cdd40e24f6b013d7bf51fe6d28976cc9b', 'hilega_combined_policy_v1.py': 'c81515bc78ebc5d21d60c90611da2cb83e8e68f72eef8f060b9fb5487a8a0f48', 'publisher.py': '16f8f8a5e12e7e3c815adf9b471f86a15867307ee6d6a320674df8b7579167a6', 'e08_independent_feed_tap.py': 'd3ade1644999a46dd0bfc0e1c89d07ed2b585ce3eb8ee7f7d91b027741296a23', 'live_profile_validation.py': '3dfc7558e8bdc276d641acdfb3811feee7dc4d29cef8b41d3a85dcad2a1dfa72', 'validate_dec18_live_session.py': 'e5d29d03e91c2e461f49bcb7156c189b844ce707224440522f7eccde10a57fb1', 'qualify_dec18_feed_audit_repair.py': '7a3b5201c7abe4f1c6ade2fc6c635644226da549a76205d09be8e3180f622128', 'replay.py': '8695001a3aadd7f6df7ae366a2c08840cd99fb0067ae700cde4dce60ec479a30', 'warmup_evidence_recovery.py': '192d300b4e708ff84550180f1c9a4704e0e4367132dfe75167bc616defb20c0e', 'test_native_exit_candidate.py': 'd9908ba5751c4b78fbb56c021357c0bc9c3acaef5b2f1a8d09cedf631343f718', 'test_warmup_evidence_recovery.py': '76fa8b0573334966f08625aa780634c9047e5f049318b0e703d92a51b36d54e3', 'test_independent_spot_capture.py': 'edb010ca952a31cd24af12a4372f6b6704d0d76e67c75ca530fade85d65845cf', 'test_e08.py': '8d81b28546b588517f4df2e494ed00f369958669ec65130436ebc0977f9af14c', 'test_trade_audit_view.py': '0bb0ba7b7cc3237558466110f357385783f440d999b1021f1801c5df89e3fb0e', 'test_boundary_deferred_recheck.py': '028c3a78bfe012edcee99cf0916d5e99c59fb2f1a83daa457481f1e462e9057a', 'test_native_e08.py': '02a0302c86ef601b1142cff4a1c6697b904d519d22c430f0686cf858bfc6372f', 'test_combined_live_view.py': 'dde3456e01357d2eea9857adcf6f068fe0cfbba0f5d1081cab1b8c09b24cc530', 'test_independent_combined_review.py': '199df2c93b2863c0a580f3db3ab21aeb62b81a44d98046ba9c15595e0491749c', 'test_validation_profiles.py': '1778f6a0d397748bbbe3c69cbdfef41c576d90fcf05cce75bab8a1105ebeb6b0', 'test_live_profile_validation.py': '3411009056f68fa809a061c738741ef3c0537bde0c6b11aba6818578d6ef4869', 'test_replay.py': '5ce0bf59a917d361aba08f3d2c510ac5e639533b3addf730611293a6af43970a', 'test_native_shadow_ledger.py': '15ff5537a3e70a7b470ca05b562a6d701b1bc7ac9af748f8662b05a6bd0b5d38', 'qualify_independent_combined.py': 'a47e1a36b7bf79fa3f3172663501d962827e10bc9f962b6dc1ca61e97761f290', 'run_primary_live_shadow.py': '8a0b1a3e196f8eeddbea0cdb4737b0f12b3eb6eb182a90080d6309d1b25c1e59', 'test_primary_live_shadow.py': 'd9c9e5fbf4e60c2344c711cd84d3b944e48ec9176565e37bdcf1635e0df9bd73', 'primary_stage_loader.py': '040dbff587d43a4d564de3edef215eb0071ebcef9c71bc664dbbb90e8ea4fc85', 'test_primary_overnight.py': '763939107d86626439d3ee2318c8888897770ec07d84af3021850fa128b4cb09'}
V14_VERSION="rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional"
V15_VERSION="rsi-two-route-1.5.0-3m-entry-window-symmetric-old"
V2_VALIDATOR_SHA="5bdef6f2dd104a18502cd3ab57db0da0c63bc0f2452b7722c1a77729600c3d44"
V15_POLICY_SHA="9f976c61e524f3b8ddcabf8f44f97b9427b16c8d99c253e25dfe1f6e0ffcb13b"
_BUSY=threading.BoundedSemaphore(1)

class ReplayUnavailable(ValueError):
    def __init__(self,reason,status=409):
        super().__init__(reason);self.http_status=status

def need(v,reason):
    if not v:raise ReplayUnavailable(reason)

def raw(path,limit):
    need(path.is_absolute() and not any(p.is_symlink() for p in (path,*path.parents))
         and path.is_file() and path.stat().st_size<=limit,"REPLAY_FILE_INVALID")
    data=path.read_bytes()
    need(len(data)<=limit,"REPLAY_FILE_LIMIT")
    return data

def obj(path,limit=4*1024**2):
    return json.loads(raw(path,limit))

def private(p):
    need(p.is_absolute() and p.parent==Path.home() and p.name.startswith("e08-20-20-live-validation.")
        and not any(x.is_symlink() for x in (p,*p.parents)),"REPLAY_REPORT_PATH_INVALID")
    s=p.stat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)&0o077==0,"REPLAY_REPORT_NOT_PRIVATE")
    return p

def pointer(root,day,*,recorded=False):
    need(date.fromisoformat(day).isoformat()==day,"INVALID_SESSION_DATE")
    active=obj(root/"config/hilega-e08-combined-live-view.json",4096)
    need(active.get("model")==MODEL and active.get("profile")=="20/20","REPLAY_ACTIVE_POINTER_INVALID")
    p=active
    if active.get("session")!=day:
        path=root/"config"/("hilega-e08-combined-live-view-"+day+".json")
        if not path.exists():
            raise ReplayUnavailable("NO_PRIMARY_RECORDED_SESSION" if recorded else "NO_MATCHING_E08_20_20_LEDGER",404 if recorded else 409)
        p=obj(path,4096)
    need(p.get("model")==MODEL and p.get("profile")=="20/20" and p.get("session")==day
         and p.get("strategy_mode") in (None,PRIMARY_MODE),"REPLAY_SESSION_POINTER_INVALID")
    if recorded and p.get("strategy_mode")!=PRIMARY_MODE:
        raise ReplayUnavailable("NO_PRIMARY_RECORDED_SESSION",404)
    return p,private(Path(p["report_directory"])),private(Path(active["report_directory"]))

def stage_pins(version):
    need(version in (V14_VERSION,V15_VERSION),"REPLAY_ENGINE_VERSION_UNSUPPORTED")
    if version==V15_VERSION:
        return {**STAGE_PINS,"live_profile_validation.py":V2_VALIDATOR_SHA,
                "hilega_combined_policy_v1.py":V15_POLICY_SHA}
    return STAGE_PINS

def verify_stage(code,version):
    pins=stage_pins(version)
    need(all(hashlib.sha256(raw(code/name,4*1024**2)).hexdigest()==pin for name,pin in pins.items()),"REPLAY_ENGINE_PIN_MISMATCH")
    return pins

def choose_stage(root,report,active,version,primary):
    # Primary ledgers must use their own exact recorded module graph, never the
    # currently active graph. Older comparator reports may lack that graph.
    if primary:
        verify_stage(report,version)
        return report
    for code in (report,active):
        try:
            verify_stage(code,version)
            return code
        except (ReplayUnavailable,OSError):
            pass
    # Legacy comparator replays can use a known, exact archived primary graph.
    # No unverified manifest or arbitrary user-supplied module is imported.
    for path in sorted((root/"config").glob("hilega-e08-combined-live-view-????-??-??.json"),reverse=True):
        try:
            p=obj(path,4096)
            month_day=path.stem.removeprefix("hilega-e08-combined-live-view-")
            if (p.get("model")!=MODEL or p.get("profile")!="20/20" or
                p.get("strategy_mode")!=PRIMARY_MODE or p.get("session")!=month_day):continue
            code=private(Path(p["report_directory"]))
            verify_stage(code,version)
            return code
        except (ReplayUnavailable,OSError,ValueError,KeyError,TypeError):
            continue
    raise ReplayUnavailable("REPLAY_ENGINE_PIN_MISMATCH")

def load_engine(root,code,version):
    pins=verify_stage(code,version)
    sys.path[:0]=[str(code),str(root/"backend"),str(root),str(root/"hilega_policy_live")]
    with contextlib.redirect_stdout(sys.stderr):
        from primary_stage_loader import load_primary_modules
        need(Path(sys.modules["primary_stage_loader"].__file__).resolve()==code/"primary_stage_loader.py","REPLAY_LOADER_ORIGIN_MISMATCH")
        load_primary_modules(code,pins)
    from market_lab import hilega_e08_independent_combined_v1 as M
    # The pinned recorded-stage adapter is version 1.4.0. Loading a 1.5
    # engine under that identity would invalidate every archived decision hash.
    from market_lab.hilega_rsi_two_route_v1.previous_v14.engine import Engine as FrozenEngine
    from market_lab.hilega_rsi_two_route_v1.previous_v14 import VERSION as frozen_version
    from market_lab.hilega_three_minute_v1 import hilega_combined_policy_v1 as native
    need(native.VERSION == M.VERSION == version, "REPLAY_ENGINE_VERSION_MISMATCH")
    if version==frozen_version:
        M.Engine = FrozenEngine
        native.Engine = FrozenEngine
    else:
        from market_lab.hilega_rsi_two_route_v1 import VERSION as current_version
        from market_lab.hilega_rsi_two_route_v1.engine import Engine
        need(version==current_version and M.Engine is Engine and native.Engine is Engine,
             "REPLAY_ENGINE_VERSION_MISMATCH")
    return M

def replay(root,day,mode):
    need(mode in ("CURRENT","RECORDED"),"INVALID_REPLAY_MODE")
    p,report,code=pointer(root,day,recorded=mode=="RECORDED")
    s=obj(report/"STATUS.json")
    primary=p.get("strategy_mode")==PRIMARY_MODE
    need(s.get("session")==day and s.get("status")=="SESSION_REVIEW_COMPLETE"
         and s.get("all_boundaries_observed") is True and s.get("observation_only") is True
         and s.get("validation_only") is True and s.get("broker_execution_enabled") is False
         and s.get("native_owner_mutation") is False,"E08_SESSION_NOT_COMPLETE_OR_UNSAFE")
    need(set(s["models"])==({"combined-20-20"} if primary else {"legacy","combined-40-20","combined-20-20"}),"E08_REPLAY_PROFILE_SET_INVALID")
    version=s.get("strategy_version") if primary else V14_VERSION
    code=choose_stage(root,report,code,version,primary)
    M=load_engine(root,code,version)
    from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import POLICY_ID,VERSION
    from market_lab.hilega_three_minute_v1.warmup import required_sessions
    if primary:
        need(s.get("strategy_mode")==PRIMARY_MODE and s.get("strategy_id")==POLICY_ID and s.get("strategy_version")==VERSION
            and s.get("primary_profile")=="20/20" and s.get("entry_policy_unchanged") is True and s.get("legacy_exits_retained") is True,"PRIMARY_REPLAY_CONTRACT_CHANGED")
    else:
        need(s.get("strategy_mode") is None,"COMPARISON_REPLAY_CONTRACT_CHANGED")
    proof=s.get("capture_proof") or {}
    need(proof.get("capture_status_matches") is True and proof.get("invalid_frames")==0 and proof.get("execution_enabled") is False
         and proof.get("session")==day and s.get("sample_policy",{}).get("policy")=="FIRST_FRESH_SPOT_PER_DISTINCT_EXCHANGE_TIMESTAMP_V2","E08_REPLAY_CAPTURE_PROOF_UNAVAILABLE")
    seed_raw=raw(report/"warmup.json",4*1024**2)
    plan=obj(report/"PLAN.json")
    seed=json.loads(seed_raw)
    need(hashlib.sha256(seed_raw).hexdigest()==plan.get("seed_hash") and len(seed)==2500,"E08_REPLAY_WARMUP_INVALID")
    days=required_sessions(date.fromisoformat(day))
    need(len(days)==20,"E08_REPLAY_WARMUP_SESSION_COUNT")
    for i,d in enumerate(days):
        start=datetime.combine(d,time(9,15),IST)
        need(all(M.local(b["start"])==start+timedelta(minutes=3*j)
              for j,b in enumerate(seed[i*125:(i+1)*125])),"E08_REPLAY_WARMUP_GRID_INVALID")
    dbpath=report/"combined-20-20"/M.LEDGER_NAME
    need(not any(x.is_symlink() for x in (dbpath,*dbpath.parents)) and dbpath.is_file()
         and dbpath.stat().st_size<=1024**3,"E08_REPLAY_LEDGER_INVALID")
    old=s["models"]["combined-20-20"]
    with contextlib.closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        need(db.execute("PRAGMA application_id").fetchone()[0]==M.APPLICATION_ID,"E08_REPLAY_LEDGER_ID_INVALID")
        need({x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}=={"review_meta","review_events"},"E08_REPLAY_LEDGER_SCHEMA_INVALID")
        meta=json.loads(db.execute("SELECT value FROM review_meta WHERE id=1").fetchone()[0])
        need(meta==dict(model=M.MODEL,version=M.VERSION,session=day,warmup=seed,trailing_enabled=True,
                        e08_profile="20/20",boundary_policy=POLICY),"E08_REPLAY_POLICY_OR_WARMUP_MISMATCH")
        model=M.CombinedModel(day,seed,trailing_enabled=True,profile="20/20",boundary_policy=POLICY)
        prev=M.digest(meta);seq=0;size=0;boundaries=0
        try:
            for n,body,h in db.execute("SELECT seq,body,hash FROM review_events ORDER BY seq"):
                size+=len(body)
                need(n==seq+1 and n<=250000 and size<=768*1024**2,"E08_REPLAY_EVENT_LIMIT_OR_SEQUENCE")
                row=json.loads(body)
                need(row["seq"]==n and row["previous_hash"]==prev and M.digest(row)==h,"E08_REPLAY_CHAIN_INVALID")
                outcome=model.apply(row["input"])
                need(M.encode(outcome)==M.encode(row["output"]),"E08_REPLAY_DECISION_DIVERGENCE")
                if row["input"]["kind"]=="BOUNDARY":boundaries+=1
                seq=n;prev=h
            final=model.status()
            need(boundaries==125 and M.local(final["last_boundary"])==datetime.combine(date.fromisoformat(day),time(15,30),IST)
                 and final["owner"]=="NONE" and final["active_trade"] is None,"E08_REPLAY_SESSION_NOT_FLAT_COMPLETE")
            need(seq==old["ledger_sequence"] and prev==old["ledger_hash"]
                 and all(k in old and M.encode(v)==M.encode(old[k]) for k,v in final.items()),"E08_REPLAY_RECORDED_STATE_DIVERGENCE")
            final.update(ledger_sequence=seq,ledger_hash=prev,closed_trades=len(final["trades"]),
                net_modeled_nifty_points=round(sum(x["points"] for x in final["trades"]),2),
                e08_exits=sum("E08_SPOT_TRAILING" in x["exit_reasons"] for x in final["trades"]),
                decision_candles=[dict(checkpoint=a["decision_time"],open=a["frame"]["open"],close=a["frame"]["close"],owner_after=a["owner_after"]) for a in model.engine.audits],
                decision_candle_audits=list(model.engine.audits))
            for k in ("closed_trades","net_modeled_nifty_points","e08_exits"):
                need(final[k]==old[k],"E08_REPLAY_METRICS_DIVERGENCE")
            if primary:
                need(final["decision_candles"]==old["decision_candles"],"E08_REPLAY_CANDLE_DIVERGENCE")
            need(len(final["decision_candles"])==125,"E08_REPLAY_CANDLE_COUNT")
        finally:model.close()
    return dict(model=MODEL,observation_only=True,execution_enabled=False,shared_native_owner_mutation=False,
        enabled=False,active_profile="20/20",status="SESSION_REVIEW_COMPLETE",session=day,timestamp=s["timestamp"],
        strategy_mode=PRIMARY_MODE,strategy_id=POLICY_ID,strategy_version=VERSION,entry_policy_unchanged=True,
        legacy_exits_retained=True,selected=final,comparators={},full_session_verified=s.get("spot_tape_continuity_verified") is True,
        source="RECORDED_PRIMARY_E08" if mode=="RECORDED" else "REPLAY_VERIFIED_E08_20_20_LEDGER",
        historical_replay=True,recorded_primary=primary,replay_input_basis="RECORDED_CAUSAL_LEDGER_INPUTS",
        chain_verified=True,decision_parity=True,all_boundaries_observed=True,broker_orders_sent=False)

def run(root,day,mode):
    need(mode in ("CURRENT","RECORDED"),"INVALID_REPLAY_MODE")
    # Resolve before acquiring the worker slot, including old native-only
    # historical dates. Those may still load the ordinary Live Recorded view.
    pointer(root,day,recorded=mode=="RECORDED")
    if not _BUSY.acquire(blocking=False):raise ReplayUnavailable("E08_REPLAY_BUSY",429)
    try:
        result=subprocess.run(["nice","-n","10",sys.executable,"-I","-B",str(Path(__file__).resolve()),str(root),day,mode],
            capture_output=True,timeout=90)
        body=json.loads(result.stdout)
        if result.returncode:
            raise ReplayUnavailable(body.get("error","E08_REPLAY_FAILED"),body.get("http_status",409))
        need(body.get("chain_verified") is True and body.get("decision_parity") is True and body.get("execution_enabled") is False
             and body.get("session")==day,"E08_REPLAY_RESULT_INVALID")
        return body
    except subprocess.TimeoutExpired:raise ReplayUnavailable("E08_REPLAY_TIMED_OUT") from None
    finally:_BUSY.release()

if __name__=="__main__":
    try:
        root,day,mode=sys.argv[1:]
        print(json.dumps(replay(Path(root),day,mode),allow_nan=False,separators=(",",":")))
    except ReplayUnavailable as e:
        print(json.dumps(dict(error=str(e),http_status=e.http_status)));raise SystemExit(1)
    except Exception:
        print(json.dumps(dict(error="E08_REPLAY_EVIDENCE_UNAVAILABLE_OR_INVALID",http_status=409)));raise SystemExit(1)

