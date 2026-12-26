"""Display-subscription publisher; no broker calls, strategy evaluation or orders."""
import argparse
import json
import os
import signal
import sys
import tempfile
import time
from datetime import datetime, timezone, date
from pathlib import Path
from zoneinfo import ZoneInfo

IST=ZoneInfo('Asia/Kolkata')

def active_keys(dashboard,current):
    day=current.astimezone(IST).date().isoformat()
    keys=set()
    if not isinstance(dashboard,dict) or not isinstance(dashboard.get('trades'),list):
        raise ValueError('INVALID_TRADE_READ_MODEL')
    for trade in dashboard['trades']:
        if not isinstance(trade,dict) or trade.get('status')!='ACTIVE':continue
        if str(trade.get('signal_boundary') or trade.get('signal_bar') or '')[:10]!=day:continue
        expiry=str(trade.get('expiry') or '')[:10]
        try:expiry_day=date.fromisoformat(expiry)
        except ValueError:raise ValueError('ACTIVE_TRADE_EXPIRY_UNVERIFIED') from None
        if expiry_day<date.fromisoformat(day):raise ValueError('ACTIVE_TRADE_EXPIRED')
        for leg in trade.get('legs') or []:
            key=leg.get('instrument_key') if isinstance(leg,dict) else None
            if isinstance(key,str) and key.startswith('NSE_FO|') and 7<len(key)<80:keys.add(key)
    if len(keys)>20:raise ValueError('DISPLAY_SUBSCRIPTION_LIMIT_EXCEEDED')
    return sorted(keys)

def atomic(path,body):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_symlink() or any(p.is_symlink() for p in path.absolute().parents):
        raise ValueError('REGULAR_OBSERVATION_PATH_REQUIRED')
    with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False) as f:
        temporary=Path(f.name);json.dump(body,f,allow_nan=False);f.flush();os.fsync(f.fileno())
    try:os.chmod(temporary,0o600);os.replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)

REQUEST_REFRESH_SECONDS=8

def publish_request(path,keys,current,force=False):
    # Compare the actual shared on-disk request, not a private cache: the API
    # can also publish it. Keep the request comfortably inside its 30s TTL.
    if not force and not path.is_symlink():
        try:
            if path.stat().st_size>65536:raise ValueError("REQUEST_TOO_LARGE")
            previous=json.loads(path.read_text())
            stamp=datetime.fromisoformat(previous['requested_at'])
            age=(current-stamp).total_seconds()
            if previous['instrument_keys']==keys and 0<=age<REQUEST_REFRESH_SECONDS:
                return False
        except (OSError,ValueError,KeyError,TypeError):pass
    atomic(path,dict(requested_at=current.isoformat(),instrument_keys=keys))
    return True

def tick(root,read_dashboard,current=None):
    current=current or datetime.now(timezone.utc)
    if current.tzinfo is None:raise ValueError('AWARE_PUBLISHER_CLOCK_REQUIRED')
    journal=root/'data/live-observation/hilega-directional-v1/step-audit.jsonl'
    output=root/'data/live-observation/hilega-strike-observation-v1'
    try:
        keys=active_keys(read_dashboard(journal),current);status='SUBSCRIPTIONS_CURRENT';error=None
    except Exception as exc:
        keys=[];status='TRADE_READ_MODEL_UNAVAILABLE';error=type(exc).__name__
    # Empty/unavailable active state must not retain yesterday's subscriptions.
    publish_request(output/'active-mark-requests.json',keys,current)
    report=dict(model='HILEGA_SERVER_DISPLAY_SUBSCRIPTIONS_V1',generated_at=current.isoformat(),
                status=status,error_type=error,instrument_count=len(keys),browser_required=False,
                strategy_evaluated=False,orders_enabled=False)
    atomic(output/'display-subscription-status.json',report)
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--probe',action='store_true')
    args=parser.parse_args();root=args.repo.resolve();sys.path.insert(0,str(root/'backend'))
    os.environ['LIVE_SHADOW_STRATEGY']='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'
    from market_lab.hilega_display_subscription_reader_v1 import CompactDisplayReader
    from market_lab.hilega_combined_policy_v1 import VERSION
    read_dashboard=CompactDisplayReader(VERSION).read_dashboard
    if args.probe:
        until=time.monotonic()+10
        while True:
            try:
                keys=active_keys(read_dashboard(root/'data/live-observation/hilega-directional-v1/step-audit.jsonl'),datetime.now(timezone.utc))
                print(json.dumps(dict(status='READ_ONLY_MODEL_PROBE_PASS',active_instrument_count=len(keys),files_written=False)))
                return
            except Exception:
                if time.monotonic()>=until:raise SystemExit('READ_ONLY_MODEL_PROBE_FAILED')
                time.sleep(.25)
    stop=False
    def halt(*unused):
        nonlocal stop
        stop=True
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,halt)
    while not stop:
        try:tick(root,read_dashboard)
        except Exception:pass  # No credentials or SDK exception text in logs.
        for _ in range(20):
            if stop:break
            time.sleep(.1)

if __name__=='__main__':main()
