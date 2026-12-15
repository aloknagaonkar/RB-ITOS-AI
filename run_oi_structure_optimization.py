#!/usr/bin/env python3
"""Phase 13C: structural-only sensitivity; uses frozen Phase 13B dependencies.
Run in RB-ITOS-AI root. No broker calls or production edits.
"""
import ast
import inspect
import json
from datetime import datetime
from decimal import Decimal as D
import run_oi_coverage_optimization as cov
opt=cov.opt; comb=cov.comb; brk=cov.brk; ROOT=cov.ROOT
PRIOR=ROOT/'oi-coverage-optimization-v1-20261213T093312442426'
PACKAGES=(('U01','M01','ATM10','T01'),('U02','M01','ATM9','T01'),('U04','M01','ATM10','T01'),('U06','M01','ATM10','T01'),('U06','M02','ATM10','T05'))
RANGES={'S01':None,'S02':20,'S03':15,'S04':10,'S05':5,'S06':2}
STRENGTH={'L01':500000,'L02':750000,'L03':1000000,'L04':1500000,'L05':2000000,'L06':3000000}

def selected(chain,spot,n):
    if n is None:return chain
    paired={k:v for k,v in chain.items() if 'CE' in v and 'PE' in v}
    if not paired:return {}
    atm=min(paired,key=lambda k:(abs(k-spot),k))
    keys={atm+50*j for j in range(-n,n+1)}
    if not keys<=paired.keys():raise RuntimeError(('incomplete structural window',atm,n))
    return {k:paired[k] for k in keys}

def threshold_function(ns,source):
    """Change only the original 1M threshold in get_levels; fail closed on unknown source."""
    tree=ast.parse(source)
    funcs=[x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='get_levels']
    assert len(funcs)==1,'missing frozen get_levels'
    f=funcs[0]; count=0
    class Patch(ast.NodeTransformer):
        def visit_Compare(self,node):
            nonlocal count
            def change(x):
                nonlocal count
                if isinstance(x,ast.UnaryOp) and isinstance(x.op,ast.USub):
                    x.operand=change(x.operand);return x
                if isinstance(x,ast.Constant) and type(x.value) in (int,float) and abs(x.value)==1000000:
                    count+=1;return ast.copy_location(ast.Name(id='_structure_min_diff',ctx=ast.Load()) if x.value>0 else ast.UnaryOp(op=ast.USub(),operand=ast.Name(id='_structure_min_diff',ctx=ast.Load())),x)
                if isinstance(x,ast.Name) and type(ns.get(x.id)) in (int,float) and abs(ns[x.id])==1000000:
                    count+=1;return ast.copy_location(ast.Name(id='_structure_min_diff',ctx=ast.Load()) if ns[x.id]>0 else ast.UnaryOp(op=ast.USub(),operand=ast.Name(id='_structure_min_diff',ctx=ast.Load())),x)
                return x
            node.left=change(node.left);node.comparators=[change(x) for x in node.comparators]
            return self.generic_visit(node)
    f=Patch().visit(f)
    assert count>=1, 'Unrecognized structural threshold: inspect frozen get_levels; no substitute used'
    f.name='_structure_get_levels';mod=ast.fix_missing_locations(ast.Module(body=[f],type_ignores=[]))
    exec(compile(mod,'<structural threshold patch>','exec'),ns)
    return ns['_structure_get_levels'],count

def run():
    out=ROOT/('oi-structure-optimization-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('Output:',out,flush=True)
    oldd=opt.read(PRIOR/'coverage_daily.csv');oldt=opt.read(PRIOR/'coverage_trades.csv')
    rules=dict(packages=PACKAGES,structural_ranges=RANGES,strength_provider_units=STRENGTH,anchor='snapshot spot, nearest paired 50-point strike; ties lower; selected before structural 50/100 interval filtering',momentum='frozen per package; computed from full unmodified chain',cost=100,limitations='In-sample only; frozen simulator; structural windows require complete paired strikes; strict original comparison semantics retained. OI05 has no direct structural level requirement.')
    (out/'research_rules.json').write_text(json.dumps(rules,indent=2))
    daily=[];trades=[];decisions=[];audit=[];checks=0
    for date in opt.DATES:
        folder=out/date;folder.mkdir();ns=opt.load_engine(date,folder)
        original=[dict(b) for b in ns['bars']];full=ns['levels'];original_get=ns['get_levels']
        patched,count=threshold_function(ns,(folder/'frozen_engine_prefix.py').read_text())
        print('STRUCTURAL PATCH',date,'threshold operands',count,flush=True)
        # Audit original vs patched at unchanged settings on every bar and interval.
        ns['_structure_min_diff']=1000000
        for b in original:
            for interval in (50,100):
                assert patched(b,interval)==original_get(b,interval),(date,b['time'],interval,'level parity')
        for coverage,profile in dict.fromkeys((p[2],p[3]) for p in PACKAGES):
            ns['levels']=full;ns['get_levels']=original_get
            a=cov.recalc(ns,original,coverage,{},cov.PROFILES[profile])
            assert all(r['panel_resolved'] for r in a if r['full_momentum'] is not None)
            opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
            for sid,n in RANGES.items():
                scoped=dict(full)
                for b in ns['bars']:
                    oid=b.get('observation_id','')
                    if not str(oid).isdigit() or int(oid) not in full:continue
                    oid=int(oid); scoped[oid]=selected(full[oid],float(b['spot']),n)
                ns['levels']=scoped;ns['get_levels']=patched
                for lid,threshold in STRENGTH.items():
                    ns['_structure_min_diff']=threshold
                    orig,b50,b100,_=cov.candidates(ns)
                    for b in ns['bars']:
                        for interval in (50,100):
                            audit.append(dict(date=date,coverage=coverage,profile=profile,structure=sid,strength=lid,time=b['time'],interval=interval,levels=repr(patched(b,interval))))
                    for combo,mode,c,p in PACKAGES:
                        if (c,p)!=(coverage,profile):continue
                        add=comb.COMBOS[combo];ss=[s for s in orig if comb.family(s) in (('01','02','03') if '01' in add else ('02','03'))]
                        if '04' in add:ss.extend(b50['OI-04C'] if mode=='M01' else b100['OI-04D'])
                        if '05' in add:ss.extend(opening)
                        ts,rs,ds=comb.replay(ns,ss,mode)
                        base=dict(date=date,coverage=c,profile=p,combination=combo,mode=mode)
                        if (sid,lid)==('S01','L03'):
                            match=lambda r:all(r[k]==v for k,v in base.items())
                            ref=[r for r in oldd if match(r)];assert len(ref)==1
                            assert int(ref[0]['signals'])==len(ss) and json.loads(ref[0]['rejected'])==dict(rs),(base,'summary parity')
                            assert opt.canonical([dict(**base,**t) for t in ts])==opt.canonical([t for t in oldt if match(t)]),(base,'trade parity')
                            checks+=1
                        tags=dict(**base,structure=sid,strength=lid)
                        daily.append(dict(**tags,signals=len(ss),rejected=json.dumps(dict(rs)),**opt.metrics(ts)))
                        trades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**d) for d in ds)
                ns['levels']=full
        print('SESSION PASS',date,'cumulative tests',len(daily),'parity',checks,flush=True)
        del ns
    assert len(daily)==900 and checks==25,(len(daily),checks)
    ranked=[]
    for combo,mode,c,p in PACKAGES:
        for sid in RANGES:
            for lid in STRENGTH:
                tags=dict(combination=combo,mode=mode,coverage=c,profile=p,structure=sid,strength=lid)
                match=lambda r:all(r[k]==v for k,v in tags.items())
                dd=[r for r in daily if match(r)];assert len(dd)==5
                tt=sorted([r for r in trades if match(r)],key=lambda t:opt.dt(t['exit_time']))
                r=dict(**tags,sessions=5,signals=sum(x['signals'] for x in dd),profitable_days=sum(D(x['modelled_net_pnl'])>0 for x in dd),losing_days=sum(D(x['modelled_net_pnl'])<0 for x in dd),no_trade_days=sum(x['trades']==0 for x in dd),**opt.metrics(tt))
                peak=D(r['peak_pnl']);r['peak_retention_pct']=str(round(100*D(r['gross_pnl'])/peak,2)) if peak>0 else 'N/A'
                ranked.append(r)
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('audit',audit),('ranked',ranked)]:opt.write(out/f'structure_{name}.csv',rows)
    print('===== TOP 20 (NET PNL, NOT RISK RANK) =====');[opt.dump(r) for r in ranked[:20]]
    print('===== BASELINES =====');[opt.dump(r) for r in ranked if (r['structure'],r['strength'])==('S01','L03')]
    print('===== BEST PER PACKAGE =====')
    for combo,mode,c,p in PACKAGES:opt.dump(next(r for r in ranked if (r['combination'],r['mode'])==(combo,mode)))
    print('PHASE 13C COMPLETE',len(daily),'day tests;',len(ranked),'aggregates;',checks,'Phase 13B parity PASS; output:',out)
    print('Research only. Production unchanged.')

if __name__=='__main__':run()
