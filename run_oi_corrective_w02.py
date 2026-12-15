#!/usr/bin/env python3
"""Research-only W02; reuse W01 cutoff, trim actual prior inputs after original validation."""
import inspect, json
from datetime import datetime, timedelta
from decimal import Decimal as D
import run_oi_corrective_w01 as w
p,h,t,r=w.p,w.h,w.t,w.r
FIX=p.ROOT/'corrected-warmup-v1-20261213T130817356092'
BASE=p.ROOT/'corrective-w01-v1-20261213T131836618016'
original_warm=p.warmup

def trim(rows):
    run=longest=0; prev=None
    for x in rows:
        at=p.dt(x['timestamp']); v=[D(str(x[k])) for k in p.FIELDS]
        if at.strftime('%H:%M')<'15:15': continue
        run=(run+1 if prev and at-prev[0]==timedelta(minutes=1) and v[0]==prev[1] else 1) if len(set(v))==1 else 0
        longest=max(longest,run); prev=(at,v[3])
    if longest<3:return rows
    kept=[x for x in rows if p.dt(x['timestamp']).strftime('%H:%M')<'15:15']
    assert len(rows)-len(kept)==15
    return kept

def warm(folder,m):
    rows,ready,tag=original_warm(folder,m)
    if m['date'] in w.VALIDATION:
        fixed=trim(rows)
        print('W02_ONE_SESSION',m['date'],len(rows),len(fixed),tag,flush=True)
        rows=fixed
    return rows,ready,tag

def prior_bars(rows,day,enabled):
    # Input already validated by original full-session validator. No padding.
    if not enabled:return r.native_bars(rows,day)
    fixed=trim(rows)
    if len(fixed)==len(rows):return r.native_bars(rows,day)
    from market_lab.hilega_rsi_two_route_v1.data import aggregate
    aligned=fixed[1:] if len(rows)==70 else fixed
    assert len(aligned)%3==0 and len(aligned) in (54,360)
    return aggregate(aligned)

def patch(fn,old,new,module):
    src=w.replace_once(inspect.getsource(fn),old,new)
    module.__dict__['_w02_prior_bars']=prior_bars
    module.__dict__['_w02_trim']=trim
    exec(compile(src,'<W02 '+fn.__name__+'>','exec'),vars(module))

def main():
    # Verify prepared native prefixes and audit hashes; actual common/recorded sources
    # remain those selected by W01, then independently screen and trim them.
    audit=json.loads((FIX/'warmup_audit.json').read_text()); count=0
    for a in audit:
        if a['source']!='NATIVE':continue
        day=a['target_date']; wd=a['warmup_date']
        orig=next(x['rows'] for x in json.loads((p.DATA/day/'native_warmup.json').read_text()) if x['date']==wd)
        fixed=next(x['rows'] for x in json.loads((FIX/day/'native_warmup.json').read_text()) if x['date']==wd)
        assert p.ds.digest(orig)==a['original_digest'] and p.ds.digest(fixed)==a['corrected_digest'] and fixed==trim(orig)
        count+=1
    assert count==500
    p.warmup=warm
    patch(h.frames_for,'for b in native_bars(rows,date.fromisoformat(d)):tracker.update(b)','for b in _w02_prior_bars(rows,date.fromisoformat(d),day in ds.VALIDATION):tracker.update(b)',h)
    patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    # Modify RSI main once, preserving original source for W01 orchestrator's inspect call.
    src=w.replace_once(inspect.getsource(r.main),'seed.extend(native_bars(rr,wd))','seed.extend(_w02_prior_bars(rr,wd,not control))')
    r._w02_prior_bars=prior_bars
    # W01 orchestrator obtains source via inspect; register modified function in linecache.
    import linecache
    filename='<W02 RSI main>'; linecache.cache[filename]=(len(src),None,src.splitlines(True),filename)
    exec(compile(src,filename,'exec'),vars(r))
    w.OUT=p.ROOT/('corrective-w02-v1-'+w.STAMP)
    src=inspect.getsource(w.main).replace('corrective-w01-v1-','corrective-w02-v1-').replace('W01_OUTPUT','W02_OUTPUT').replace('W01_STAGE_COMPLETE','W02_STAGE_COMPLETE').replace('W01_DIFFERENCE','W02_CHANGE').replace('W01_RANK','W02_RANK').replace('W01_COMPLETE','W02_COMPLETE').replace("stage='W01',warmup='ORIGINAL'","stage='W02',warmup='SHORTENED_VALIDATION_ONLY'").replace('warmup uncorrected.','suspect late warmup rows excluded on validation only; not recovered prices.').replace('sensitivity_matches','unchanged_vs_W01')
    # Preserve cutoff reason names for compatibility with W01 metrics.
    exec(compile(src,'<W02 orchestration>','exec'),vars(w));w.main()
if __name__=='__main__':main()
