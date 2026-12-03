"""Read-only timing samples; no service, credential, order or database changes."""
import argparse,ast,concurrent.futures,hashlib,json,os,sqlite3,subprocess,time
from datetime import datetime,timezone
from pathlib import Path

UNITS=('hilega-observation-analytics.service','hilega-production-source-worker.service')
RELEASE='97a4b34e51870b196afadfa8b48296c31cac09de04d1e46c5c210186fc8dc701'
def safe(path):
    assert not any(p.is_symlink() for p in (path,*path.parents)),'SYMLINK_REJECTED'
    return path

def age(value):
    if not value:return None
    at=datetime.fromisoformat(value);assert at.tzinfo is not None,'AWARE_TIME_REQUIRED'
    return round((datetime.now(timezone.utc)-at).total_seconds(),2)

def process(unit):
    env=dict(os.environ);env.setdefault('XDG_RUNTIME_DIR','/run/user/'+str(os.getuid()));env.setdefault('DBUS_SESSION_BUS_ADDRESS','unix:path='+env['XDG_RUNTIME_DIR']+'/bus')
    result=subprocess.run(['systemctl','--user','--no-pager','show',unit,'--property=ActiveState,SubState,MainPID'],env=env,capture_output=True,text=True,timeout=15)
    out={'unit':unit}
    if result.returncode:out['unit_query_failed']=True;return out
    out.update(dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line));pid=int(out.get('MainPID','0'))
    if pid:
        try:
            fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split();out['cpu_seconds']=(int(fields[11])+int(fields[12]))/os.sysconf('SC_CLK_TCK')
            io=dict(line.split(':',1) for line in (Path('/proc')/str(pid)/'io').read_text().splitlines());out['read_character_bytes']=int(io['rchar'])
        except (OSError,ValueError,IndexError,KeyError):out['process_counters_unavailable']=True
    return out

def state(repo):
    path=safe(repo/'data/research/hilega-production-workspace/sim.sqlite')
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5) as db:
        db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        values={}
        for table in ('control','preparation_source','sim_bridge_health'):
            row=db.execute('SELECT data FROM '+table+' WHERE id=1').fetchone();values[table]=json.loads(row[0]) if row else {}
    c,s,h=(values[k] for k in ('control','preparation_source','sim_bridge_health'))
    return dict(controller_mode=c.get('mode'),production_execution_enabled=c.get('production_execution_enabled'),cursor_sequence=s.get('sequence'),worker_pid=h.get('pid'),phase=h.get('phase'),problem=h.get('problem'),heartbeat_age_seconds=age(h.get('heartbeat_at')),source_at=h.get('source_at'),source_age_seconds=age(h.get('source_at')))

def tail(repo):
    path=safe(repo/'data/live-observation/hilega-directional-v1/step-audit.jsonl')
    with path.open('rb') as stream:
        size=stream.seek(0,2);offset=max(0,size-2*1024*1024);stream.seek(offset)
        if offset:stream.readline(size-offset)
        end=stream.read(max(0,size-stream.tell()))
    rows=[]
    for line in end.splitlines():
        try:row=json.loads(line)
        except (ValueError,UnicodeDecodeError):continue
        if isinstance(row,dict):rows.append(row)
    processed=[]
    for row in rows:
        p=row.get('payload') or {}
        if row.get('status')=='PROCESSED' and row.get('stage') in {'DIRECTIONAL_DECISION','COMBINED_PRICE_OBSERVATION','DIRECTIONAL_SESSION_CUTOFF'} and p.get('policy_id')=='RSI_TWO_ROUTE_CONFIRMED_MIDPOINT' and p.get('reconstructed') is not True:
            at=p.get('decision_timestamp') or p.get('cutoff_timestamp')
            if at:processed.append(dict(sequence=row.get('sequence'),stage=row.get('stage'),source_at=at,source_age_seconds=age(at)))
    return dict(journal_mib=round(size/1024**2,2),observed_tail_sequence=rows[-1].get('sequence') if rows else None,latest_observed_processed=processed[-1] if processed else None,tail_chain_reverified=False)

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);args=p.parse_args();repo=args.repo.resolve();previous={};then=None;samples=[]
    for attempt in range(1,4):
        started=time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:units=list(pool.map(process,UNITS))
        now=time.monotonic();status=state(repo);journal=tail(repo)
        for unit in units:
            old=previous.get(unit['unit'])
            if then is not None and old and old.get('MainPID')==unit.get('MainPID') and 'cpu_seconds' in old and 'cpu_seconds' in unit:
                unit['interval_cpu_percent_one_core_100']=round(100*(unit['cpu_seconds']-old['cpu_seconds'])/(now-then),1)
                if 'read_character_bytes' in old and 'read_character_bytes' in unit:unit['interval_read_characters_mib']=round((unit['read_character_bytes']-old['read_character_bytes'])/1024**2,2)
        sample=dict(attempt=attempt,checked_at=datetime.now(timezone.utc).isoformat(),state=status,journal=journal,processes=units,sample_elapsed_seconds=round(time.monotonic()-started,2))
        if journal['observed_tail_sequence'] is not None and status['cursor_sequence'] is not None:sample['observed_cursor_backlog_records']=journal['observed_tail_sequence']-status['cursor_sequence']
        print(json.dumps(sample,indent=2),flush=True);samples.append(sample);previous={v['unit']:dict(v) for v in units};then=now
        if attempt<3:time.sleep(15)
    root=repo/'data/runtime/hilega-closed-releases'/RELEASE
    manifest=safe(root/'RELEASE-MANIFEST.json').read_bytes();assert hashlib.sha256(manifest).hexdigest()==RELEASE,'RELEASE_MANIFEST_CHANGED'
    code={}
    for rel,function in (('backend/market_lab/hilega_production_simulator_bridge_v1.py','verified_records'),('runtime/worker_binding.py','poll_with_journal_health')):
        path=safe(root/rel);source=path.read_text();expected=json.loads(manifest)['files'][rel];assert hashlib.sha256(path.read_bytes()).hexdigest()==expected,'RELEASE_SOURCE_CHANGED'
        tree=ast.parse(source);node=next(n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==function);code[rel]=ast.get_source_segment(source,node)
    print(json.dumps(dict(status='READ_ONLY_LATENCY_SAMPLING_COMPLETE',source_implementations=code,services_changed=False,live_database_modified=False,credentials_opened=False,production_execution_enabled_observed=samples[-1]['state']['production_execution_enabled']),indent=2))
if __name__=='__main__':
    try:main()
    except Exception as exc:
        print(json.dumps({'status':'LATENCY_CHECK_BLOCKED','error_type':type(exc).__name__,'reason':str(exc) if isinstance(exc,AssertionError) else None}));raise SystemExit(2)
