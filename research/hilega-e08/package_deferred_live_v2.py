"""Build the pinned standalone VM release from the prior reviewed artifacts."""
import hashlib,runpy
from pathlib import Path
def sha(b):return hashlib.sha256(b).hexdigest()
root=Path(__file__).resolve().parents[2];r=root/"research/hilega-e08";d=root.parent/"deliverables"
old=runpy.run_path(str(d/"deploy_hilega_live_shadow_20_20_v1.py"),run_name="profile_payload")
audit=runpy.run_path(str(d/"deploy_hilega_e08_trade_audit_v1.py"),run_name="audit_payload")
prior={**old["INSTALL_PAYLOAD"],**audit["INSTALL_PAYLOAD"]}
paths=["backend/market_lab/"+n+".py" for n in ("hilega_e08_spot_trailing_v1","hilega_e08_native_exit_candidate_v1",
        "hilega_e08_native_shadow_ledger_v1","hilega_e08_trade_audit_v1","hilega_e08_shadow_api_v1")]
paths+=["hilega_policy_live/publisher.py","frontend/src/hilegaE08Workspace.tsx","frontend/src/hilegaE08TradeAudit.tsx"]
install={p:dict(before=prior[p]["after"],after=sha((root/p).read_bytes()),bytes=(root/p).read_bytes()) for p in paths}
front={p.removeprefix("frontend/src/"):record["after"] for p,record in prior.items() if p.startswith("frontend/src/")}
stage={}
for n in ("hilega_e08_spot_trailing_v1","hilega_e08_native_exit_candidate_v1","hilega_e08_native_observation_v1",
          "hilega_e08_native_shadow_ledger_v1","hilega_e08_independent_combined_v1","hilega_e08_trade_audit_v1","hilega_e08_shadow_api_v1"):
    stage[n+".py"]=(root/"backend/market_lab"/(n+".py")).read_bytes()
stage["hilega_combined_policy_v1.py"]=(root/"backend/market_lab/hilega_three_minute_v1/hilega_combined_policy_v1.py").read_bytes()
for n in ("publisher.py","e08_independent_feed_tap.py"):stage[n]=(root/"hilega_policy_live"/n).read_bytes()
for n in ("live_profile_validation.py","validate_dec18_live_session.py","qualify_dec18_feed_audit_repair.py","replay.py","warmup_evidence_recovery.py"):
    stage[n]=(r/n).read_bytes()
for p in (r/"tests").glob("test_*.py"):stage[p.name]=p.read_bytes()
# Reuse the previously qualified source-only restart with narrow date/publisher
# changes. The new observer is restarted just once by the actual cutover.
recovery=(d/"recover_hilega_premarket_20261218_v2.py").read_text()
def replace(old,new):
    global recovery
    assert recovery.count(old)==1,old
    recovery=recovery.replace(old,new,1)
replace('DAY="2026-12-18"\nPREVIOUS="2026-12-17"','DAY="2026-12-21"\nPREVIOUS="2026-12-18"')
replace('and not capture.exists() and not capture.is_symlink()','and regular(capture)==b"E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\\n2026-12-18\\n"')
replace('bf28a572ac89d1a9a1b93954019228c8923286b4a337476aadb2b057d4f2bfd3',prior["hilega_policy_live/publisher.py"]["after"])
replace('row["session_date"] in {DAY,PREVIOUS}','PREVIOUS<=row["session_date"]<=DAY')
replace('rollover=row["session_date"]==PREVIOUS','rollover=row["session_date"]!=DAY')
start=recovery.index('        if current["stream_connected"] is False:\n');end=recovery.index('        save(report,"TRANSACTION.json",result);',start)
recovery=recovery[:start]+'''        final=observer_identity(repo,python)
        need(final["pid"]==obs["pid"],"OBSERVER_CHANGED_DURING_SOURCE_RECOVERY")
        check("final",new_pid,False);pins();supervise();protect();journals()
        result=dict(phase="PREMARKET_SOURCE_ONLY_RECOVERY_PASS",source_pid=new_pid,observer_pid=final["pid"],
                    source_restarted=rollover,stream_connected=final["stream_connected"],controller_mode="PAUSED",
                    execution_route="PREPARATION_ONLY",protected_services_unchanged=True,broker_execution_enabled=False,
                    observer_restarted=False)
'''+recovery[end:]
# Explicit source-only operation description.
recovery=recovery.replace("two narrowly guarded restarts","the narrowly guarded source restart only")
sources=dict(helpers=(r/"deploy_e08_trade_audit.py").read_bytes(),historical_verifier=(r/"validate_dec18_live_session.py").read_bytes(),
             source_rollover=recovery.encode())
pinned={"backend/market_lab/hilega_three_minute_v1/hilega_combined_policy_v1.py":"c81515bc78ebc5d21d60c90611da2cb83e8e68f72eef8f060b9fb5487a8a0f48",
        "backend/market_lab/hilega_e08_native_observation_v1.py":"fce82c02b6e3ceab4bbe5a83c0ad753541557be7f78b0fc49505ee4b18815693",
        "hilega_policy_live/e08_independent_feed_tap.py":"d3ade1644999a46dd0bfc0e1c89d07ed2b585ce3eb8ee7f7d91b027741296a23"}
for path,h in pinned.items():assert sha((root/path).read_bytes())==h,path
for n,b in stage.items():compile(b,n,"exec")
for n,b in sources.items():compile(b,n,"exec")
payload={"SOURCES":sources,"STAGE":stage,"STAGE_HASHES":{n:sha(b) for n,b in stage.items()},"INSTALL":install,"FRONTEND_BEFORE":front,"PINNED_RUNTIME":pinned}
code=(r/"deploy_deferred_live_v2.py").read_text()
needle="# Embedded payload assembled from reviewed local source."
assert code.count(needle)==1
out=d/"deploy_hilega_e08_deferred_live_v2.py"
assert not out.exists()
out.write_text(code.replace(needle,"\n".join(k+" = "+repr(v) for k,v in payload.items())))
compile(out.read_bytes(),str(out),"exec")
print(out,out.stat().st_size,sha(out.read_bytes()))
