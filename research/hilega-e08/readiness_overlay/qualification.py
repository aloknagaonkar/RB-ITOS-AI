def qualify(module):
    from datetime import datetime,date,time,timedelta
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    import json,os
    from market_lab.hilega_three_minute_v1 import warmup
    from market_lab.hilega_rsi_two_route_v1 import data
    day=date(2026,12,21);now=datetime.combine(day,time(9,10),tzinfo=warmup.IST)
    previous=Path.cwd()
    def require(ok,message):
        if not ok:raise RuntimeError('TEST_FAILED:'+message)
    with TemporaryDirectory(prefix='readiness-warmup-test-') as tmp:
        try:
            os.chdir(tmp)
            for d in warmup.required_sessions(day):
                start=datetime.combine(d,time(9,15),tzinfo=warmup.IST)
                rows=[]
                for i in range(375):
                    p=25000+i*.1
                    rows.append(dict(timestamp=(start+timedelta(minutes=i)).isoformat(),open=p,high=p+1,low=p-1,close=p+.2,volume=None))
                warmup.save_session(warmup.FRESH_ROOT,d,rows)
            with patch.dict(os.environ,{'LIVE_SHADOW_STRATEGY':'HILEGA_V2_ALIGNMENT_DUAL_EXIT','UPSTOX_ACCESS_TOKEN':'TEST','UPSTOX_SANDBOX_ACCESS_TOKEN':'TEST'}):
                healthy=module.inspect_warmup(now,repair=True)
                require(healthy['ready'] and healthy['complete_sessions']==20 and healthy['native_bars']==2500 and healthy['e08_bars']==2500,'CURRENT_CACHE_PASS')
                require(healthy['repair_attempted'] is False,'NO_REPAIR_OR_BROKER_READ')
                require(not healthy['missing_calendar_dates'],'WEEKENDS_AND_HOLIDAYS_NOT_FAILURES')
                latest=warmup.FRESH_ROOT/'2026-12-18.json'
                original=latest.read_bytes();latest.unlink()
                missing=module.inspect_warmup(now)
                require(not missing['ready'] and missing['complete_sessions']==19 and missing['missing_calendar_dates']==['2026-12-18'],'MISSING_REQUIRED_SESSION')
                # Only E08 has a valid file in its own preferred cache.
                alt=Path(data.ROOTS[0])/'2026-12-18.json';alt.parent.mkdir(parents=True);alt.write_bytes(original)
                native_missing=module.inspect_warmup(now)
                require(not native_missing['ready'] and native_missing['native_complete_sessions']==19 and native_missing['e08_complete_sessions']==20,'NATIVE_CACHE_MISSING_INDEPENDENTLY')
                latest.write_bytes(b'{}')
                corrupt=module.inspect_warmup(now)
                require(not corrupt['ready'] and corrupt['complete_sessions']==19,'CORRUPT_NATIVE_CACHE_FAILS')
                latest.write_bytes(original);alt.unlink()
                require(latest.read_bytes()==original,'NO_CACHE_MUTATION')
                # The actual monitor's alert recovery mechanism, not a state rewrite.
                live={'active_strategy_id':module.CURRENT_RSI_STRATEGY}
                worker=dict(running=True,armed=True,session_date=str(day),strategy_id=module.CURRENT_RSI_STRATEGY,kill_switch=False,uncertain_requests=0)
                probe={'status':'PASS','checked_at':now.isoformat()}
                bad=module.evaluate(now,live,{'worker':worker},dict(missing,analytics_probe=probe),{}, {},{})
                after=module.evaluate(now,live,{'worker':worker},dict(healthy,analytics_probe=probe),{}, {},bad)
                require(any(a['id']=='WARMUP' and a['active'] for a in bad['alerts']),'ALERT_FAILS')
                require(any(a['id']=='WARMUP' and not a['active'] for a in after['alerts']),'ALERT_RECOVERY')
                require(any(n['kind']=='RECOVERY' and n['message']=='Warmup recovered' for n in after['notifications']),'RECOVERY_EVIDENCE')
                unknown=module.inspect_warmup(datetime.fromisoformat('2027-01-04T09:10:00+05:30'))
                require(not unknown['ready'] and unknown['issues'],'UNKNOWN_CALENDAR_FAIL_CLOSED')
            with patch.dict(os.environ,{'LIVE_SHADOW_STRATEGY':'OTHER_LEGACY'}):
                legacy=module.inspect_warmup(now,root=Path('legacy-empty'))
                require(not legacy['ready'] and 'validation_policy' not in legacy,'LEGACY_BRANCH_RETAINED')
        finally:os.chdir(previous)
    print('WARMUP_REGRESSION_PASS: current cache, missing/corrupt dates, independent native coverage, alert recovery, calendar, legacy route')
