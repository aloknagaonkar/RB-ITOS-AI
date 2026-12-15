"""HILEGA research only: unified 12-exit replay; run from RB-ITOS-AI root."""
import ast,csv,json,shutil,subprocess,sys
from pathlib import Path
from datetime import datetime
from decimal import Decimal as D
from collections import defaultdict
ROOT=Path('data/research/hilega-oi-v1')
BASE=ROOT/'entry-combinations-v1-20261213T063258918703'
REC=ROOT/'exit-optimization-v1-recovered-a-20261213T064131059443'
TD=REC/'2026-12-08'
TEMPLATE=(TD/'run_exit_recovered.py').read_text()
OUT=ROOT/('exit-optimization-v1-unified-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'))
MAN={r['date']:r for r in json.loads((ROOT/'session_manifest.json').read_text())}
PREV=dict(zip([f'2026-12-{d:02}' for d in range(7,12)],['2026-12-04','2026-12-07','2026-12-08','2026-12-09','2026-12-10']))
GROUP={'ALL':'C01','OI-01_SUPPORT_REVERSAL':'C12','OI-02_RESISTANCE_REJECTION':'C13','OI-03_BREAKOUT_RETEST':'C14','OI-04_SUPPORT_BREAKDOWN':'C15'}
POL={'2':'E01','3':'E02',**{f'E{i:02}':f'E{i:02}' for i in range(3,13)}}
def read(p):
    with p.open(newline='') as f:return list(csv.DictReader(f))
def write(p,rows):
    if rows:
        with p.open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def canon(rows):return sorted(json.dumps(r,sort_keys=True) for r in rows)
def patch(s,a,b):
    if s.count(a)!=1:raise RuntimeError('Nonunique source match: '+repr(a))
    return s.replace(a,b,1)
WARMUP='''
from datetime import timedelta
import importlib.util
spec = importlib.util.spec_from_file_location("oi_rsi_reference", Path("backend/market_lab/hilega_rsi_two_route_v1/reference.py"))
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)
evidence = Path("data/live-observation/hilega-directional-market-evidence-v1") / f"{DATE}.jsonl"
warm = {}
with evidence.open() as f:
    for line in f:
        record = json.loads(line)
        if record.get("kind") != "warmup" or record.get("status") != "OK": continue
        response = record.get("response")
        if not isinstance(response,list): continue
        acquired = dt(record["acquired_utc"])
        for c in response:
            if not isinstance(c,dict) or c.get("instrument_key") != "NSE_INDEX|Nifty 50": continue
            t = dt(c["timestamp"])
            if t.date().isoformat() != PREV_DATE or t.second or t.microsecond: continue
            if acquired < t+timedelta(minutes=1): continue
            o,h,l,v = [number(c.get(k)) for k in ("open","high","low","close")]
            if any(x is None for x in (o,h,l,v)) or not 0<l<=min(o,v)<=max(o,v)<=h: continue
            if t not in warm or acquired < warm[t]["available"]:
                warm[t] = dict(open=o,high=h,low=l,close=v,available=acquired)
start = dt(PREV_DATE+"T09:15:00+05:30")
expected = [start+timedelta(minutes=i) for i in range(375)]
missing = [t.isoformat() for t in expected if t not in warm]
if missing: raise RuntimeError(f"Incomplete warmup {DATE}: {len(missing)} missing; {missing[:10]}")
tracker = reference.Indicators()
ema9 = None
def update_ema9(previous,close): return close if previous is None else 0.2*close+0.8*previous
for i in range(0,375,3):
    g=[warm[t] for t in expected[i:i+3]]
    frame=dict(open=g[0]["open"],high=max(r["high"] for r in g),low=min(r["low"] for r in g),close=g[-1]["close"])
    tracker.update(frame)
    ema9=update_ema9(ema9,frame["close"])
ready=max(warm[t]["available"] for t in expected)
print("WARMUP PASS:", DATE, PREV_DATE, "375 minutes / 125 bars", ready.isoformat())
audit=[]
for r in bars:
    frame={k:r["candle_"+k] for k in ("open","high","low","close")}
    ready=max(ready,r["available"])
    v=tracker.update(frame)
    ema9=update_ema9(ema9,frame["close"])
    r.update(ema9=ema9,rsi5=v["rsi5"],rsi9=v["rsi9"],indicator_available=ready)
    assert r["rsi5"] is not None and r["rsi9"] is not None
    audit.append(dict(time=r["at"].isoformat(),actual_available=r["available"].isoformat(),indicator_available=ready.isoformat(),close=frame["close"],ema9=ema9,rsi5=r["rsi5"],rsi9=r["rsi9"]))
signal_bar_by_time={r["at"]:r for r in bars}
write_csv(out/"indicator_audit.csv",audit)
'''
EXITS='''                    if rr in ("E05", "E06", "E11"):
                        assert x["indicator_available"] <= m["time"], "INDICATOR_LOOKAHEAD"
                        momentum = (x["rsi5"] < 50 and x["rsi9"] < 50) if side == "CE" else (x["rsi5"] > 50 and x["rsi9"] > 50)
                        if rr == "E05" and prev_x is not None:
                            cross = (prev_x["candle_close"] >= prev_x["ema9"] and x["candle_close"] < x["ema9"]) if side == "CE" else (prev_x["candle_close"] <= prev_x["ema9"] and x["candle_close"] > x["ema9"])
                            if cross: pending_exit_reason = "E05_EMA9_CROSS"
                        elif rr == "E06" and momentum:
                            pending_exit_reason = "E06_RSI5_RSI9_OPPOSITE50"
                        elif rr == "E11" and momentum:
                            signal_bar = signal_bar_by_time[entry_signal_at]
                            midpoint = (signal_bar["candle_high"]+signal_bar["candle_low"])/2
                            breach = x["candle_close"] < midpoint if side == "CE" else x["candle_close"] > midpoint
                            if breach: pending_exit_reason = "E11_MIDPOINT_RSI_CONFIRMED"

'''
def prepare(date,target):
    s=patch(TEMPLATE,"DATE = '2026-12-08'",f'DATE = {date!r}\nPREV_DATE = {PREV[date]!r}')
    s=patch(s,"EXPECTED_EXPIRY = '2026-12-08'",f'EXPECTED_EXPIRY = {next(iter(MAN[date]["expiries"]))!r}')
    nodes=[n for n in ast.walk(ast.parse(s)) if isinstance(n,ast.Constant) and n.value==str(TD)]
    assert len(nodes)==1
    s=patch(s,ast.get_source_segment(s,nodes[0]),repr(str(target)))
    marker='print("===== LOADING HISTORICAL QUOTES =====")'
    s=patch(s,marker,WARMUP+'\n'+marker)
    s=patch(s,'"E09", "E10", "E12"','"E09", "E10", "E12", "E05", "E06", "E11"')
    for spaces,clock in [(20,'m'),(12,'entry')]:
        a=' '*spaces
        old=a+'and bars[exit_bar_index]["available"]\n'+a+'    <= '+clock+'["time"]'
        new=a+'and bars[exit_bar_index]["indicator_available" if rr in ("E05", "E06", "E11") else "available"]\n'+a+'    <= '+clock+'["time"]'
        s=patch(s,old,new)
    marker='                    if rr == "E03" and opposite:'
    s=patch(s,marker,EXITS+marker)
    compile(s,'run_exit_unified_session.py','exec');return s

def main():
    OUT.mkdir(parents=True,exist_ok=False)
    print('Output:',OUT,flush=True)
    daily=[];trades=[];diff=[]
    for date in ['2026-12-11',*list(PREV)[:4]]:
        original=BASE/date;previous=REC/date;target=OUT/date
        target.mkdir();shutil.copy2(original/'oi_price_aligned_3m.csv',target/'oi_price_aligned_3m.csv')
        script=target/'run_exit_unified_session.py';script.write_text(prepare(date,target))
        print('RUNNING:',date,flush=True)
        log=target/'execution.log'
        with log.open('w') as f:
            result=subprocess.run([sys.executable,'-u',str(script)],stdout=f,stderr=subprocess.STDOUT,timeout=1800)
        if result.returncode:
            print(log.read_text()[-8000:]);raise RuntimeError('Session failed: '+date)
        ss=read(target/'oi_backtest_summary_v1.csv');tt=read(target/'oi_backtest_trades_v1.csv')
        assert len(ss)==360 and len(tt)==sum(int(r['trades']) for r in ss)
        for name,rows in [('summary',ss),('trades',tt)]:
            assert canon(r for r in rows if r['rr'] in ('2','3'))==canon(read(original/f'oi_backtest_{name}_v1.csv')), 'CONTROL PARITY FAILED '+date+' '+name
        def key(r):return (r['interval'],r['setup'],r['rr'])
        idx={key(r):r for r in ss};ot=defaultdict(list);nt=defaultdict(list)
        for rows,g in [(read(previous/'oi_backtest_trades_v1.csv'),ot),(tt,nt)]:
            for t in rows:g[t['interval'],t['test_group'],t['rr']].append(t)
        count=0
        for r in read(previous/'oi_backtest_summary_v1.csv'):
            k=key(r);n=idx[k];sc=r!=n;tc=canon(ot[k])!=canon(nt[k])
            if sc or tc:
                count+=1;diff.append(dict(date=date,interval=k[0],setup=k[1],exit_policy=POL[k[2]],summary_changed=sc,trades_changed=tc,old_gross=r['gross_pnl'],new_gross=n['gross_pnl'],gross_delta=str(D(n['gross_pnl'])-D(r['gross_pnl']))))
        daily.extend(dict(date=date,combination=GROUP.get(r['setup'],r['setup']),exit_policy=POL[r['rr']],**r) for r in ss)
        trades.extend(dict(date=date,combination=GROUP.get(t['test_group'],t['test_group']),exit_policy=POL[t['rr']],**t) for t in tt)
        for line in log.read_text().splitlines():
            if line.startswith('WARMUP PASS:'):print(line)
        print('SESSION PASS:',date,'360 tests; control parity PASS; changed Batch A variants:',count,flush=True)
    assert len(daily)==1800
    write(OUT/'unified_daily_summary.csv',daily);write(OUT/'unified_all_trades.csv',trades);write(OUT/'batch_a_parity_differences.csv',diff)
    def gkey(r):return (r['combination'],r['interval'],r['exit_policy'])
    groups=defaultdict(list);tg=defaultdict(list)
    for r in daily:groups[gkey(r)].append(r)
    for r in trades:tg[gkey(r)].append(r)
    ranked=[];cost=D(100)
    def dd(vs):
        equity=high=drawdown=D(0)
        for v in vs:equity+=v;high=max(high,equity);drawdown=max(drawdown,high-equity)
        return drawdown
    for k,days in groups.items():
        assert len(days)==5
        ts=sorted(tg[k],key=lambda t:datetime.fromisoformat(t['exit_time']));v=[D(t['gross_pnl']) for t in ts];gross=sum(v,D(0));net=gross-cost*len(v)
        profit=sum((x for x in v if x>0),D(0));loss=-sum((x for x in v if x<0),D(0));wins=sum(x>0 for x in v)
        ranked.append(dict(combination=k[0],interval=k[1],exit_policy=k[2],sessions=5,signals=sum(int(r['signals']) for r in days),trades=len(v),wins=wins,losses=sum(x<0 for x in v),win_rate_pct=round(100*wins/len(v),2) if v else 0,gross_pnl=str(gross),modelled_net_pnl=str(net),profit_factor=str(round(profit/loss,3)) if loss else 'INF' if profit else 'N/A',closed_trade_drawdown=str(dd(v)),modelled_net_drawdown=str(dd([x-cost for x in v])),sum_peak_pnl=str(sum((D(t['peak_pnl']) for t in ts),D(0))),giveback=str(sum((D(t['giveback']) for t in ts),D(0))),nifty_points=str(sum((D(r['nifty_points']) for r in days),D(0))),profitable_days=sum(D(r['gross_pnl'])>0 for r in days),losing_days=sum(D(r['gross_pnl'])<0 for r in days),no_trade_days=sum(int(r['trades'])==0 for r in days),quality_flagged_trades=sum(int(r['quality_flagged_trades']) for r in days)))
    assert len(ranked)==360
    controls={(r['combination'],r['interval']):D(r['modelled_net_pnl']) for r in ranked if r['exit_policy']=='E02'}
    for r in ranked:r['net_change_vs_E02']=str(D(r['modelled_net_pnl'])-controls[r['combination'],r['interval']])
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True);write(OUT/'unified_ranked_summary.csv',ranked)
    print('===== TOP 25 UNIFIED RESULTS =====')
    for i,r in enumerate(ranked[:25],1):print(i,json.dumps(r))
    print('===== BEST PER EXIT POLICY =====')
    for p in POL.values():print(json.dumps(next(r for r in ranked if r['exit_policy']==p)))
    for combo in ['C02','C09']:
        print('===== '+combo+' 50-POINT EXIT COMPARISON =====')
        for r in ranked:
            if r['combination']==combo and r['interval']=='50':print(json.dumps(r))
    print('===== BATCH A DIFFERENCES =====',len(diff))
    for r in diff[:30]:print(json.dumps(r))
    print('===== TOP FIVE DAILY RESULTS =====')
    for r in ranked[:5]:
        print(gkey(r))
        for d in sorted(groups[gkey(r)],key=lambda x:x['date']):print(d['date'],d['trades'],d['wins'],d['gross_pnl'])
    print('===== PHASE 6 UNIFIED COMPLETE =====')
    print('Day-wise tests:',len(daily),'Aggregate variants:',len(ranked),'Original 300-test parity: PASS')
    print('Output:',OUT,'\nResearch only; assumed INR 100 per trade. No live orders or production changes.')
if __name__=='__main__':main()
