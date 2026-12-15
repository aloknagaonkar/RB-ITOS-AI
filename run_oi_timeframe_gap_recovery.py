#!/usr/bin/env python3
"""Phase 14B: isolated stale-boundary recovery; research only."""
import json
from datetime import datetime
from decimal import Decimal as D
from collections import Counter
import run_oi_timeframe_comparison as tf
opt,st,comb=tf.opt,tf.st,tf.comb
OLD=tf.ROOT/'oi-timeframe-v1-20261213T094409297125'
DATE='2026-12-10'
GAP=DATE+'T10:04:00+05:30'

def segments(rows,audit):
    assert len(rows)==len(audit)
    result=[]; current=[]
    for r,a in zip(rows,audit):
        assert r['time']==a['time']
        if a['valid']: current.append(r)
        elif current: result.append(current);current=[]
    if current:result.append(current)
    return result

def main():
    daily=opt.read(OLD/'timeframe_daily.csv');trades=opt.read(OLD/'timeframe_trades.csv');decisions=opt.read(OLD/'timeframe_decisions.csv');skipped=opt.read(OLD/'timeframe_skipped.csv')
    assert len(daily)==138 and len(skipped)==12
    assert all(r['date']==DATE and r['timeframe']=='1' and r['reason']=='INVALID_OI_BOUNDARY' for r in skipped)
    out=tf.ROOT/('oi-timeframe-gap-recovery-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();folder=out/DATE;folder.mkdir()
    print('Output:',out,flush=True)
    ns=opt.load_engine(DATE,folder);source=(folder/'frozen_engine_prefix.py').read_text();original_get=ns['get_levels'];patched,_=st.threshold_function(ns,source)
    start,minutes=tf.read_minutes(ns,DATE);snaps=tf.snapshots(ns,DATE);recovered=[];newtrades=[];newdecisions=[];audit=[]
    for style in ('COUNT','ELAPSED'):
        for combo,mode,c,p,l in tf.PACKAGES:
            tags=dict(date=DATE,timeframe=1,persistence=style,combination=combo,mode=mode,coverage=c,profile=p,strength=l,structure='S01')
            assert sum(all(str(v)==r[k] for k,v in tags.items()) for r in skipped)==1
            ns['get_levels']=original_get
            rows,aa=tf.aligned(ns,start,minutes,snaps,1,c,p,style)
            bad=[a for a in aa if not a['valid']];assert len(bad)==1 and bad[0]['time']==GAP and bad[0]['snapshot_age']>30,bad
            parts=segments(rows,aa);assert len(parts)==2 and sum(map(len,parts))==374
            assert parts[1][0]['momentum_3m_lakh'] is None and parts[1][0]['oi_confirmation']=='WAIT'
            ns['bars']=rows;tf.install_indicators(ns,source,1)
            ns['_structure_min_diff']=st.STRENGTH[l];ns['get_levels']=patched
            # Rebuild entry pattern state separately for each contiguous valid block.
            # The original generator's last-bar exclusion is retained at block ends.
            ss=[]
            for part in parts:
                ns['bars']=part
                ss.extend(tf.candidates(ns,1,combo,mode))
            ns['bars']=rows;ns['signal_bar_by_time']={b['at']:b for b in rows}
            assert all(s['signal_time']!=GAP for s in ss)
            # A single full-session replay retains position lock and all quote-based exits.
            ts,rs,ds=comb.replay(ns,ss,mode)
            first=min((t['entry_time'] for t in ts),default='')
            r=dict(**tags,signals=len(ss),rejected=json.dumps(dict(rs)),first_entry=first,**opt.metrics(ts));recovered.append(r);opt.dump(r)
            newtrades.extend(dict(**tags,**t,entry_delay_seconds=(opt.dt(t['entry_time'])-opt.dt(t['available_at'])).total_seconds()) for t in ts)
            newdecisions.extend(dict(**tags,**d) for d in ds);audit.extend(dict(**tags,**a) for a in aa)
    assert len(recovered)==12
    daily+=recovered;trades+=newtrades;decisions+=newdecisions
    assert len(daily)==150 and len(trades)==sum(int(r['trades']) for r in daily)
    ranked=[]
    for interval,style in tf.CASES:
        for combo,mode,c,p,l in tf.PACKAGES:
            tags=dict(timeframe=interval,persistence=style,combination=combo,mode=mode,coverage=c,profile=p,strength=l,structure='S01')
            def match(r):return all(str(r[k])==str(v) for k,v in tags.items())
            dd=[r for r in daily if match(r)];assert len(dd)==5 and len({r['date'] for r in dd})==5
            tt=sorted([r for r in trades if match(r)],key=lambda t:opt.dt(t['exit_time']));m=opt.metrics(tt);peak=D(m['peak_pnl']);m['peak_retention_pct']=str(round(100*D(m['gross_pnl'])/peak,2)) if peak>0 else 'N/A';m['net_win_rate_pct']=round(100*m['net_wins']/m['trades'],2) if m['trades'] else 0
            ranked.append(dict(**tags,sessions=5,profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dd),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dd),no_trade_days=sum(int(r['trades'])==0 for r in dd),**m))
    assert len(ranked)==30
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    for name,rr in [('daily',daily),('trades',trades),('decisions',decisions),('recovered_daily',recovered),('recovery_audit',audit),('ranked',ranked)]:opt.write(out/f'timeframe_{name}.csv',rr)
    (out/'research_rules.json').write_text(json.dumps(dict(source=str(OLD),gap=GAP,policy='No stale OI or interpolation; split entry candidate state on invalid boundary; last valid bar of pre-gap segment excluded by original generator; retain full-session price indicators and single shared execution lifecycle. Original 138 cases copied, not rerun. Historical quote and provenance limitations retained.',cost=100),indent=2))
    for r in ranked:opt.dump(r)
    print('PHASE 14B COMPLETE: 12 gap-aware tests; 150 total; 30 aggregates; original 138 retained; research only.',out)
if __name__=='__main__':main()
