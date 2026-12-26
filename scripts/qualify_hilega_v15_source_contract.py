"""Offline V1.5 producer-to-sealed-registry qualification. No live writes/orders."""
import argparse
import ast
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PIN='06b4b97fc13b30332ec0d171ecfd4495aaa28f7294365787d7d70226ea48e99b'

def need(ok,why):
    if not ok:raise RuntimeError(why)

def generated_records():
    sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'tests'),str(ROOT/'research/hilega-e08/tests')]
    from market_lab.hilega_three_minute_v1 import hilega_combined_policy_v1 as g
    from market_lab.hilega_three_minute_v1.hilega_v2_alignment_replay_v1 import ExitFirstCanonical
    from market_lab.hilega_three_minute_v1.hilega_milega_strategy_v1 import FiveMinuteBar
    from test_hilega_v15_e08_integration import trend, warm, boundary
    # Extract only the actual pure serialization function and constants. Do not
    # instantiate the live coordinator, transport or broker adapter.
    source=ROOT/'backend/market_lab/hilega_three_minute_v1/hilega_alignment_dual_exit_live_v1.py'
    tree=ast.parse(source.read_text())
    constants={}
    for node in tree.body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id in ('STRATEGY_ID','EVENT_CONTRACT_ID'):
            constants[node.targets[0].id]=ast.literal_eval(node.value)
    need(constants==dict(STRATEGY_ID='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT',EVENT_CONTRACT_ID='HILEGA_CONFIRMED_DIRECTIONAL_3M_V1'),'PRODUCER_CONTRACT_CHANGED')
    ns=dict(deepcopy=deepcopy,POLICY_ID=g.POLICY_ID,VERSION=g.VERSION)
    f=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='event_audit_detail')
    exec(compile(ast.Module(body=[f],type_ignores=[]),str(source),'exec'),ns)
    records=[];directions=set();roles=set()
    for side in ('CE','PE'):
        c=ExitFirstCanonical();tracker=g.PriceFrames();gate=g.make_gate(tracker.frames)
        for r in warm(side):
            tracker.seed(FiveMinuteBar(datetime.fromisoformat(r['start']),r['open'],r['high'],r['low'],r['close']))
        rows=trend(side,reverse=18)
        for n in range(1,13):
            inp=boundary(rows,n);tracker.minute_rows=inp['minutes'];r=rows[3*n-3:3*n]
            bar=FiveMinuteBar(datetime.fromisoformat(r[0]['timestamp']),r[0]['open'],max(x['high'] for x in r),min(x['low'] for x in r),r[-1]['close'])
            before=gate.owner;out=g.advance_boundary(c,gate,bar,None,tracker)
            events=out['exits']+out['entries'];at=bar.ts+timedelta(minutes=3)
            if not events:continue
            details=[ns['event_audit_detail'](e) for e in events]
            for e in out['entries']:
                need('09:30'<=e.event_time.strftime('%H:%M')<'14:00','ENTRY_WINDOW_VIOLATION')
                directions.add(g.SIDE[side] if e.event_type==g.ENTRY[side] else g.SIDE['PE' if side=='CE' else 'CE']);roles.add('ENTRY')
            if out['exits']:roles.add('EXIT')
            records.append(dict(stage='DIRECTIONAL_DECISION',status='PROCESSED',sequence=len(records)+1,payload=dict(strategy_id=constants['STRATEGY_ID'],strategy_version=g.VERSION,event_contract_id=constants['EVENT_CONTRACT_ID'],policy_id=g.POLICY_ID,decision_timestamp=at.isoformat(),bar_timestamp=bar.ts.isoformat(),minute_timestamp=(at-timedelta(minutes=1)).isoformat(),nifty_close=bar.close,decision_interval_minutes=3,indicator_timeframe='3m',accepted_events=[e.event_type for e in events],event_details=details,trade_owner_before=before,trade_owner_after=gate.owner,reconstructed=False)))
    need(directions=={'BULLISH','BEARISH'} and roles=={'ENTRY','EXIT'},'PRODUCER_FIXTURE_COVERAGE_INCOMPLETE')
    return records

def main():
    p=argparse.ArgumentParser();p.add_argument('--release',type=Path);a=p.parse_args()
    records=generated_records();print('V15_PRODUCER_RECORDS_PASS',len(records),flush=True)
    if a.release is None:return
    release=a.release.resolve(strict=True)
    need(release.name==PIN and hashlib.sha256((release/'RELEASE-MANIFEST.json').read_bytes()).hexdigest()==PIN,'SOURCE_RELEASE_PIN_MISMATCH')
    deps=json.loads((release/'backend/market_lab/hilega_preparation_runtime_v1/dependencies.json').read_bytes())
    for name in ('hilega_event_contract_registry_v1.py','hilega_event_contract_validator_v1.py'):
        rel='backend/market_lab/'+name
        need(hashlib.sha256((release/rel).read_bytes()).hexdigest()==deps[rel],'SOURCE_CONTRACT_PIN_MISMATCH:'+name)
    code='''import json,sys,copy
from pathlib import Path
r=Path(sys.argv[1]);sys.path[:0]=[str(r/'backend'),str(r/'runtime')]
from market_lab.hilega_event_contract_registry_v1 import accepted,source_timestamp
rows=json.load(sys.stdin);roles=set();count=0
for row in rows:
    events=accepted(row)
    assert len(events)==len(row['payload']['accepted_events']), 'SOURCE_EVENT_COUNT_MISMATCH'
    for e in events:
        assert e['execution_permission'] is False and e['strategy_version']==row['payload']['strategy_version']
        roles.add(e['role']);count+=1
    reconstructed=copy.deepcopy(row);reconstructed['payload']['reconstructed']=True
    assert accepted(reconstructed)==[]
    for bad in ('missing','unsupported'):
        x=copy.deepcopy(row)
        if bad=='missing':x['payload'].pop('event_contract_id')
        else:x['payload']['event_contract_id']='UNREVIEWED_CONTRACT'
        try:accepted(x)
        except ValueError:pass
        else:raise AssertionError('BAD_CONTRACT_ACCEPTED:'+bad)
assert roles=={'ENTRY','EXIT'} and source_timestamp(rows)==max(row['payload']['decision_timestamp'] for row in rows)
print('V15_SEALED_SOURCE_CONTRACT_PASS',count)
'''
    subprocess.run([sys.executable,'-I','-B','-c',code,str(release)],input=json.dumps(records),text=True,check=True)

if __name__=='__main__':main()
