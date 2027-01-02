#!/usr/bin/env python3
"""Read-only 3 versus 5 strike PCR comparison using pinned native V2 trade ledger.
No service, deployment, broker, or production output writes.
"""
import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

SOURCE = "scripts/generate_nifty_three_strike_backtest_ledger_v2.py"
SERVICE = "backend/market_lab/nifty_three_strike_oi_service_v1.py"
PINS = {SOURCE:"8162ec8a8236cf8b8b59d82fb7801a5da54ce822",
        SERVICE:"e64989dda0cf658d444e5877dc88076e1d6f9df5"}
# Keep earlier V0/V2/V5/V7 IDs for exact comparison to the existing ledger.
# New IDs: 8/9 wall5; 10/11 fixed3/5; 12/13 ATM3/5.
FACTORS = {0:(False,False,False),2:(False,True,False),
           5:(True,False,True),7:(True,True,True),
           8:(False,True,False),9:(True,True,True),
           10:(False,True,False),11:(False,True,False),
           12:(False,True,False),13:(False,True,False)}
PCR_METHOD = {0:("LADDER",0),2:("WALL",3),5:("LADDER",0),7:("WALL",3),
              8:("WALL",5),9:("WALL",5),10:("FIXED",3),11:("FIXED",5),
              12:("ATM",3),13:("ATM",5)}
PAIRS = {"WALL_TACTICAL":(2,8,0),"WALL_HYBRID":(7,9,5),
         "FIXED":(10,11,0),"ATM":(12,13,0)}
SIDES = {"support":("put",1),"resistance":("call",-1)}
BASE = {"native":"baseline","row_e":"finalized_row_e"}
BUY = ("BUY CALL (CE)","BUY PUT (PE)")

def check(ok,msg):
    if not ok: raise RuntimeError(msg)

def blob(p):
    b=p.read_bytes()
    return hashlib.sha1(("blob %d\0"%len(b)).encode()+b).hexdigest()

def replace_once(src,a,b):
    check(src.count(a)==1,"NATIVE_SOURCE_ANCHOR_MISMATCH: "+a[:100])
    return src.replace(a,b,1)

def identity(snap):
    out={}
    for c in snap["catalog"]:
        k=c["strike"];side=c["side"]
        if side in ("CE","PE"):
            d=out.setdefault(k,{})
            d[side]=c["key"] if side not in d else None
    return {k:(v["CE"],v["PE"]) for k,v in out.items()
            if v.get("CE") and v.get("PE")}

def ratio(row,keys,k,width=3):
    check(width in (3,5),"UNSUPPORTED_PCR_WIDTH")
    half=width//2
    ks=tuple(k+50*i for i in range(-half,half+1))
    ladder={x["strike"]:x for x in row["ladder"]}
    if not all(x in ladder and x in keys for x in ks):return None
    ce=[ladder[x]["call_oi"] for x in ks];pe=[ladder[x]["put_oi"] for x in ks]
    if any(v is None for v in ce+pe) or sum(ce)<=0:return None
    return sum(pe)/sum(ce)

def pcr_pass(v,d):
    return v is not None and (v>=.90 if d=="BULLISH" else v<=1.15)

class Experiment:
    def __init__(self,svc):
        self.svc=svc; self.reset();self.audit=Counter();self.signals=[];self.coverage=Counter();self.exit_missing=[]
    def reset(self):
        self.hist=[];self.prev={};self.locks={};self.day=None
    def established(self,side,only=None):
        leg,sign=SIDES[side];r,keys,bar=self.hist[-1];seq=self.hist[-4:]
        if len(seq)!=4:return []
        choices=[]
        for x in r["ladder"]:
            k=x["strike"]
            if k not in keys or (only is not None and k!=only):continue
            good=True
            for q,ids,b in seq:
                y=next((z for z in q["ladder"] if z["strike"]==k),None)
                if (not b or ids.get(k)!=keys[k] or not y or y[leg+"_oi"] is None or
                    y[leg+"_oi"]<1000000 or sign*(q["spot"]-k)<=0 or sign*(b["close"]-k)<=0):
                    good=False;break
            if good:
                choices.append(dict(strike=k,oi=x[leg+"_oi"],change=x[leg+"_chg"],distance=abs(r["spot"]-k),role="ESTABLISHED_9M"))
        return sorted(choices,key=lambda x:(x["distance"],-x["oi"],x["strike"]))[:1]
    def lock_update(self,mode,prior,q,keys,bar):
        lock=self.locks.get(mode); svc=self.svc
        if not prior or not bar:
            self.locks.pop(mode,None);return None
        p,pk,pb=self.hist[-2]; t=svc.stamp(q["time"])
        if not pb:
            self.locks.pop(mode,None);return None
        if lock:
            k=lock["wall"]["strike"];sign=lock["sign"]
            if (keys.get(k)!=lock["keys"] or sign*(q["spot"]-k)<=0 or sign*(bar["close"]-k)<=0 or
                (t-lock["time"]).total_seconds()>900):
                self.audit["lock_invalidated_or_expired"]+=1;lock=None
            else:
                new="support" if sign==1 else "resistance"
                if t>lock["time"] and sign*(bar["open"]-k)>=0 and 0<=sign*(bar["low" if sign==1 else "high"]-k)<=20 and sign*(bar["close"]-bar["open"])>0:
                    lock["retest"]=True
                # Retest + established opposite-side OI ends the transition.
                if lock.get("retest") and any(x["strike"]==k for x in self.established(new,only=k)):
                    self.audit["lock_confirmed"]+=1;lock=None
                else:
                    self.locks[mode]=lock;return lock
        for old,sign in (("resistance",1),("support",-1)):
            w=svc.wall_at(prior,old)
            if not w:continue
            k=w["strike"]
            if (k in keys and keys[k]==pk.get(k) and sign*(p["spot"]-k)<0 and sign*(pb["close"]-k)<0
                and sign*(q["spot"]-k)>0 and sign*(bar["close"]-k)>0):
                lock=dict(wall=w,sign=sign,time=t,keys=keys[k],retest=False)
                self.audit["lock_created"]+=1;break
        self.locks[mode]=lock
        return lock
    def rows(self,row,snap,bar,day,real_ohlc):
        svc=self.svc
        if self.day!=day or (self.hist and not svc.consecutive(row,self.hist[-1][0])):
            self.reset();self.day=day
        keys=identity(snap)
        self.hist.append((row,keys,bar))
        self.hist=self.hist[-4:]
        self.coverage[(day,"rows")]+=1
        if real_ohlc and bar:self.coverage[(day,"original_ohlc_rows")]+=1
        if bar:self.coverage[(day,"any_ohlc_rows")]+=1
        out={0:row}
        prevraw=self.hist[-2][0] if len(self.hist)>1 else None
        changes=[row["change"] if prevraw else None]
        if prevraw:
            changes.append(prevraw["change"])
            if len(self.hist)>2:changes.append(self.hist[-3][0]["change"])
        hit=svc.cricket_hit(changes);d=hit["direction"]
        check(svc.cricket(changes)==row["signal"],"NATIVE_CRICKET_PARITY")
        check(svc.commentary(row,prevraw,hit,"ITM")["recommendation"]==row["recommendations"]["ITM"],"NATIVE_ADVISORY_PARITY")
        original_level=svc.level_context
        for v,(walls,pcr,lifecycle) in FACTORS.items():
            if v==0:continue
            q=dict(row); prior=self.prev.get(v)
            if walls:
                for side in SIDES:
                    established=self.established(side)
                    if established:q[side]=established
            lock=self.lock_update(v,prior,q,keys,bar) if lifecycle else None
            def level(a,b,direction):
                result=original_level(a,b,direction)
                # Preserve a native bounce/rejection and any native setup.
                # Rescue only a lost break context, never invent a Cricket signal.
                if (result[0] is None and lock and direction==("BULLISH" if lock["sign"]==1 else "BEARISH")
                    and svc.wall_at(a,"support") and svc.wall_at(a,"resistance")):
                    ref=dict(lock["wall"],distance=abs(a["spot"]-lock["wall"]["strike"]))
                    return ("Chhat Tooti" if lock["sign"]==1 else "Farsh Toota",ref,ref["distance"])
                return result
            setup,ref,_=level(q,prior,d)
            ladder=q.get("pcr")
            mode,width=PCR_METHOD[v]
            # Anchor is fixed to the identical definition for both widths.
            # Fixed center is the middle strike of the ORIGINAL Cricket basket.
            anchor=(ref["strike"] if ref else None) if mode in ("WALL","LADDER") else (q["base"]+50 if mode=="FIXED" else math.floor(q["spot"]/50+.5)*50)
            local=ratio(q,keys,anchor,width or 3) if anchor is not None else None
            if pcr and d and ref:
                prefix=f"V{v}_{mode}{width}"
                self.coverage[(day,prefix+"_setup")]+=1
                if local is not None:self.coverage[(day,prefix+"_local_available")]+=1
                if ladder is not None and local is not None:
                    self.coverage[(day,prefix+"_pair_available")]+=1
                    if pcr_pass(ladder,d) and not pcr_pass(local,d):
                        self.coverage[(day,prefix+"_veto")]+=1
            # Conservative PCR confirmation: retain ladder gate, require local
            # agreement only when the native ladder and local evidence exist.
            # Missing local data falls back to native behavior; report coverage.
            if pcr and d and ref:
                if local is None:self.audit["pcr_local_unavailable"]+=1
                elif ladder is None:self.audit["pcr_ladder_unavailable"]+=1
                else:
                    self.audit["pcr_pair_available"]+=1
                    if pcr_pass(ladder,d) and not pcr_pass(local,d):
                        q["pcr"]=local;self.audit["pcr_disagreement_veto"]+=1
            try:
                svc.level_context=level
                ci=svc.commentary(q,prior,hit,"ITM")
                ca=svc.commentary(q,prior,hit,"ATM")
            finally:svc.level_context=original_level
            q["break_context"]=dict(direction=d,setup=setup,wall=ref) if setup in ("Chhat Tooti","Farsh Toota") else None
            q["market_commentary"]=ci;q["market_commentary_atm"]=ca
            q["recommendations"]={"ITM":ci["recommendation"],"ATM":ca["recommendation"]}
            q["research_pcr"]={"ladder":ladder,"local":local,"gate_input":q["pcr"],
                               "method":mode,"width":width,"anchor":anchor,"setup":setup}
            if pcr:
                native=out[5 if walls else 0]["market_commentary"]
                check(all(ci[k]==native[k] for k in ("gate_1_level","gate_2_signal","gate_3_oi_reaction")),"PCR_CHANGED_NATIVE_NONPCR_GATES")
                check(all(ci["recommendation"][k]==native["recommendation"][k] for k in ("strike","side","stop","target","ltp")),"PCR_CHANGED_NATIVE_CONTRACT_OR_EXIT")
                check(ci["recommendation"]["action"] not in BUY or native["recommendation"]["action"] in BUY,"PCR_VETO_CREATED_ADVISORY")
            self.prev[v]=q;out[v]=q
            check(q["signal"]==row["signal"] and q["difference"]==row["difference"],"NON_TARGET_RULE_CHANGED")
        return out

    def signal(self,day,slot,vid,row,ok,ent,open_trade):
        if not row.get("signal"):return
        r=row["recommendations"]["ITM"]
        self.signals.append(dict(day=day,time=slot.isoformat(),variant=vid,
              direction=row["signal"]["direction"],score=row["signal"]["score"],action=r["action"],reason=r["reason"],
              rule_allowed=bool(ok),entered=bool(ent),open_position=bool(open_trade),
              pcr=row.get("research_pcr",{"ladder":row.get("pcr")}),
              support=self.svc.wall_at(row,"support"),resistance=self.svc.wall_at(row,"resistance")))

def patch_native(src,out,reference):
    src=replace_once(src,'OUT_DIR = ROOT / "data/live-observation/nifty-three-strike-oi"',f'OUT_DIR = Path({str(out)!r})')
    src=replace_once(src,'JSON_OUT = OUT_DIR / "backtest_trade_ledger_v2.json"', 'JSON_OUT = OUT_DIR / '+repr("native_reference.json" if reference else "factorial_ledger.json"))
    src=replace_once(src,'OHLC_MAP = load_ohlc_map()', 'OHLC_MAP = load_ohlc_map()\nORIGINAL_OHLC_DAYS = set(OHLC_MAP)')
    # Align the legacy ledger's Row E eligibility predicates with the reviewed
    # deployed service. Apply identically to the reference and factorial passes.
    src=replace_once(src,'d_ok = bool(w_ref and (w_ref.get("distance") or 999) <= 20.0)',
       'd_ok = bool(w_ref and svc.row_e_wall_distance(w_ref.get("distance")) <= svc.ROW_E_MAX_WALL_DISTANCE)')
    src=replace_once(src,'p_ok = True if p_v is None else ((p_v >= 0.90) if s_dir == "BULLISH" else (p_v <= 1.15))',
       'p_ok = svc.row_e_pcr_reason(p_v, s_dir == "BULLISH") is None')
    src=replace_once(src,'(sname in ("Farsh Bounce", "Chhat Rejection")) and (s_sc in (1, 4, 6)) and (n_ist <= time(14, 0)) and b_ok and d_ok and p_ok',
       '(sname in ("Farsh Bounce", "Chhat Rejection")) and (s_sc in (1, 4, 6)) and svc.row_e_entry_window(slot) and b_ok and d_ok and p_ok')
    # Separate deployed-rule reference pass from the augmented pass.
    addition='\nVARIANTS = [v for v in VARIANTS if v[0] in ("baseline","finalized_row_e")]\n'
    if not reference:
        addition+='VARIANTS += [(f"{p}_V{v}",f"{p} V{v}","Factorial research") for p in ("native","row_e") for v in (2,5,7,8,9,10,11,12,13)]\n'
    src=replace_once(src,'def allow_variant(',addition+'\ndef allow_variant(')
    src=replace_once(src,'    cur = conn.cursor()', '    conn.execute("PRAGMA query_only=ON")\n    cur = conn.cursor()')
    src=replace_once(src,'        for se in act_s: se.pop("_dt", None)','        for se in act_s: se.pop("_dt", None)\n        for vid, ot in open_t.items():\n            if ot: UNCLOSED.append((day_str,vid,ot["entry_time"]))')
    # Flag the native exit's missing-quote substitution instead of silently treating it as evidence.
    src=replace_once(src,'        i_ex = get_option_ltp(obs_snap, ot["itm_strike"], ot["side"]) or ot["itm_entry_ltp"]',
       '        raw_i = get_option_ltp(obs_snap, ot["itm_strike"], ot["side"])\n        ot["missing_itm_exit_quote"] = not bool(raw_i)\n        i_ex = raw_i or ot["itm_entry_ltp"]')
    if reference:return src
    src=replace_once(src,'    for day_str in dates:\n        d = date.fromisoformat(day_str)',
       '    dates, all_trades, t_cnt, signals, s_cnt, sess_cnt = RESUME.restore(dates, all_trades, t_cnt, signals, s_cnt, sess_cnt, UNCLOSED)\n    for day_str in dates:\n        print("FACTORIAL_SESSION_START",day_str,flush=True)\n        d = date.fromisoformat(day_str)')
    src=replace_once(src,'        if not raw: continue',
       '        if not raw:\n            RESUME.save(day_str,all_trades,t_cnt,signals,s_cnt,sess_cnt,UNCLOSED)\n            continue')
    src=replace_once(src,'    conn.close()','        RESUME.save(day_str,all_trades,t_cnt,signals,s_cnt,sess_cnt,UNCLOSED)\n    conn.close()')
    src=replace_once(src,'                rows.append(row)\n                spot, n_ist', '                rows.append(row)\n                native_row = row\n                bar = OHLC_MAP.get(day_str, {}).get((slot-timedelta(minutes=3)).strftime("%H:%M"))\n                variants = EXP.rows(row,best[2],bar,day_str,day_str in ORIGINAL_OHLC_DAYS)\n                spot, n_ist')
    src=replace_once(src,'                    for vid, _, _ in VARIANTS:\n                        if vid == "finalized_row_e":',
       '                    for vid, _, _ in VARIANTS:\n                        row = variants[int(vid.rsplit("V",1)[1])] if "_V" in vid else native_row\n                        ri, ra = row["recommendations"]["ITM"], row["recommendations"]["ATM"]\n                        sname = ri["reason"].split(":")[0].strip()\n                        if vid == "finalized_row_e" or vid.startswith("row_e_V"):')
    src=replace_once(src,'                        tid = None\n                        if ent:', '                        EXP.signal(day_str,slot,vid,row,ok,ent,open_t[vid] is not None)\n                        tid = None\n                        if ent:')
    return src

def atomic_json(p,obj):
    tmp=p.with_suffix(p.suffix+".tmp")
    with tmp.open("w") as f:
        json.dump(obj,f,separators=(",",":"))
        f.flush();os.fsync(f.fileno())
    tmp.replace(p)

class Resume:
    def __init__(self,out,exp,identity):
        self.out=out;self.exp=exp;self.identity=identity
        self.checkpoint=out/"checkpoint.json"
    def restore(self,dates,trades,counts,signals,sc,sess,unclosed):
        self.dates=dates
        if not self.checkpoint.exists():
            print("FACTORIAL_TOTAL_SESSIONS",len(dates),flush=True)
            return dates,trades,counts,signals,sc,sess
        c=json.loads(self.checkpoint.read_text())
        check(c["identity"]==self.identity and c["dates"]==dates,"CHECKPOINT_INPUT_MISMATCH")
        check(c["last"] in dates,"CHECKPOINT_DATE_INVALID")
        self.exp.signals=c["attribution"];self.exp.audit=Counter(c["audit"])
        self.exp.coverage=Counter({(d,k):n for d,k,n in c["coverage"]})
        unclosed.extend(c["unclosed"])
        pending=dates[dates.index(c["last"])+1:]
        print("CHECKPOINT_RESUMED",c["last"],"remaining",len(pending),"of",len(dates),flush=True)
        return pending,c["trades"],c["counts"],c["signals"],c["sc"],c["sess"]
    def save(self,day,trades,counts,signals,sc,sess,unclosed):
        c=dict(identity=self.identity,dates=self.dates,last=day,trades=trades,counts=counts,
               signals=signals,sc=sc,sess=sess,unclosed=unclosed,attribution=self.exp.signals,
               audit=dict(self.exp.audit),coverage=[[d,k,n] for (d,k),n in self.exp.coverage.items()])
        atomic_json(self.checkpoint,c)
        print("FACTORIAL_SESSION_COMPLETE",day,f'{self.dates.index(day)+1}/{len(self.dates)}',flush=True)


def summary(trades):
    good=[t for t in trades if not t.get("missing_itm_exit_quote")]
    pnl=[t["itm_pnl"] for t in good]; wins=sum(p>0 for p in pnl)
    gain=sum(p for p in pnl if p>0);loss=-sum(p for p in pnl if p<0)
    equity=peak=dd=0
    for p in pnl:
        equity+=p;peak=max(peak,equity);dd=max(dd,peak-equity)
    return dict(trades=len(trades),priced_trades=len(good),missing_exit=len(trades)-len(good),wins=wins,
                win_rate=round(100*wins/len(pnl),2) if pnl else None,
                profit_factor=round(gain/loss,3) if loss else None,
                net_itm_gross=round(sum(pnl),2),max_closed_trade_drawdown=round(dd,2),
                net_spot_points=round(sum(t["spot_pts"] for t in good),2))

def main():
    a=argparse.ArgumentParser();a.add_argument("--repo",type=Path,required=True);a.add_argument("--out",type=Path,required=True)
    a.add_argument("--self-test",action="store_true");a.add_argument("--cached-baseline",type=Path);a.add_argument("--cached-factorial",type=Path);args=a.parse_args()
    repo=args.repo.resolve();out=args.out.resolve()
    check(not out.is_relative_to(repo),"OUTPUT_MUST_BE_OUTSIDE_REPO")
    for f,pin in PINS.items():check(blob(repo/f)==pin,"SOURCE_PIN_MISMATCH "+f)
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    # Verify reviewed policy semantics explicitly before the native replay.
    from datetime import datetime
    check(svc.row_e_wall_distance(0)==0 and svc.row_e_wall_distance(None)==999,"ZERO_DISTANCE_POLICY")
    check(svc.row_e_pcr_reason(None,True)=="pcr_missing" and svc.row_e_pcr_reason(float("nan"),False)=="pcr_invalid","PCR_MISSING_INVALID_POLICY")
    check(svc.row_e_pcr_reason(.90,True) is None and svc.row_e_pcr_reason(1.15,False) is None,"PCR_THRESHOLD_POLICY")
    for t,expected in (("09:27",False),("09:30",True),("14:00",True),("14:03",False)):
        check(svc.row_e_entry_window(datetime.fromisoformat("2027-01-01T"+t+":00+05:30"))==expected,"ENTRY_BOUNDARY_POLICY "+t)
    print("DEPLOYED_ROW_E_POLICY_PASS",flush=True)
    sample={"ladder":[dict(strike=k,call_oi=100,put_oi=200 if abs(k-25000)<=50 else 50) for k in range(24900,25101,50)]}
    keys={x["strike"]:("ce","pe") for x in sample["ladder"]}
    check(ratio(sample,keys,25000,3)==2.0 and ratio(sample,keys,25000,5)==1.4,"PCR_BASKET_ARITHMETIC")
    del keys[24900]
    check(ratio(sample,keys,25000,3)==2.0 and ratio(sample,keys,25000,5) is None,"PCR_BASKET_MISSING_GUARD")
    print("PCR_3_5_BASKET_SELF_TEST_PASS",flush=True)
    src=(repo/SOURCE).read_text()
    for reference in (True,False):compile(patch_native(src,out,reference),SOURCE,"exec")
    print("NATIVE_SOURCE_PINS_AND_PATCH_ANCHORS_PASS",flush=True)
    if args.self_test:return
    check(args.cached_baseline is not None,"CACHED_BASELINE_REQUIRED")
    baseline=args.cached_baseline.resolve()
    check(baseline.is_file(),"CACHED_BASELINE_NOT_FOUND")
    baseline_bytes=baseline.read_bytes();ref=json.loads(baseline_bytes)
    check(ref.get("model")=="NIFTY_THREE_STRIKE_OI_BACKTEST_LEDGER_V2" and set(ref["trades_by_variant"])==set(BASE.values()),"CACHED_BASELINE_SCHEMA")
    check(args.cached_factorial is not None and args.cached_factorial.is_file(),"CACHED_FACTORIAL_REQUIRED")
    prior_bytes=args.cached_factorial.read_bytes();prior=json.loads(prior_bytes)
    check(prior.get("model")==ref["model"] and prior["sessions_count"]==ref["sessions_count"],"CACHED_FACTORIAL_SCHEMA")
    key=dict(repo=str(repo),source_pins=PINS,baseline_sha256=hashlib.sha256(baseline_bytes).hexdigest(),
             prior_factorial_sha256=hashlib.sha256(prior_bytes).hexdigest(),
             runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    manifest=out/"run_manifest.json"
    if out.exists():
        check(manifest.is_file() and json.loads(manifest.read_text())==key,"RESUME_MANIFEST_MISMATCH")
    else:
        out.mkdir(mode=0o700,parents=True);atomic_json(manifest,key)
    print("CACHED_NATIVE_REFERENCE_LOADED",ref["sessions_count"],key["baseline_sha256"],flush=True)
    exp=Experiment(svc);unclosed=[]
    ctx={"__file__":str(repo/SOURCE),"__name__":"research_native","EXP":exp,"UNCLOSED":unclosed,"RESUME":Resume(out,exp,key)}
    exec(compile(patch_native(src,out,False),str(repo/SOURCE),"exec"),ctx)
    print("RUNNING FACTORIAL",flush=True)
    res=ctx["run_backtest"]()
    check(ref["sessions_count"]==res["sessions_count"],"BASELINE_SESSION_COUNT_PARITY_FAILED")
    for v in BASE.values():
        check(ref["trades_by_variant"][v]==res["trades_by_variant"][v],"BASELINE_TRADE_PARITY_FAILED "+v)
    check(ref["signals"]==res["signals"],"BASELINE_SIGNAL_LEDGER_PARITY_FAILED")
    print("NATIVE_AND_ROW_E_BASELINE_TRADE_PARITY_PASS",flush=True)
    for profile,b in BASE.items():
        for v in (0,2,5,7):
            vid=b if v==0 else f"{profile}_V{v}"
            check(prior["trades_by_variant"][vid]==res["trades_by_variant"][vid],"PRIOR_FACTORIAL_TRADE_PARITY_FAILED "+vid)
    check(prior["signals"]==res["signals"],"PRIOR_FACTORIAL_SIGNAL_PARITY_FAILED")
    print("PRIOR_V0_V2_V5_V7_TRADE_PARITY_PASS",flush=True)
    print("REFERENCE_UNCLOSED_PARITY_UNAVAILABLE_CACHED_V2",flush=True)
    trades=res["trades_by_variant"]
    days=sorted({d for d,k in exp.coverage})
    groups={"ALL":days,"THROUGH_2026_12_30":[d for d in days if d<="2026-12-30"],
            "DEC31_JAN01":[d for d in days if d in ("2026-12-31","2027-01-01")]}
    report={"model":"PCR_BASKET_WIDTH_RESEARCH_V1","baseline_parity":True,"reference_unclosed_parity":False,"source_pins":PINS,"cached_baseline_sha256":key["baseline_sha256"],"prior_factorial_sha256":key["prior_factorial_sha256"],"prior_comparator_trade_parity":True,
            "pcr_methods":{f"V{k}":list(v) for k,v in PCR_METHOD.items()},
            "row_e_reference":"legacy ledger with deployed zero-distance, fail-closed PCR and inclusive 09:30–14:00 eligibility predicates; same for all variants",
            "policy":"Only PCR anchor and width vary within each matched pair; ladder gate retained; complete local basket required, unavailable falls back to ladder; same 3-strike Cricket, native rules and exits; gross sampled premiums, not fills",
            "coverage":{d:{k:n for (day,k),n in exp.coverage.items() if day==d} for d in days},
            "audit":dict(exp.audit),"unclosed":unclosed,"groups":{}}
    for group,ds in groups.items():
        report["groups"][group]={}
        for profile,b in BASE.items():
            stats={}
            for v in FACTORS:
                vid=b if v==0 else f"{profile}_V{v}"
                selected=[t for t in trades[vid] if t["session_date"] in ds]
                s=summary(selected);s["advisory_buys"]=sum(x["action"] in BUY for x in exp.signals if x["variant"]==vid and x["day"] in ds)
                s["entries"]=sum(x["entered"] for x in exp.signals if x["variant"]==vid and x["day"] in ds)
                stats[f"V{v}"]=s
            for s in stats.values():s["delta_gross_vs_v0"]=round(s["net_itm_gross"]-stats["V0"]["net_itm_gross"],2)
            report["groups"][group][profile]=stats
    report["pair_comparisons"]={}
    # Compare observation availability directly, so missing five-strike quotes
    # cannot masquerade as a better directional filter.
    for group,ds in groups.items():
        report["pair_comparisons"][group]={}
        cohort=set(ds)
        for profile,b in BASE.items():
            matched={}
            by_variant={}
            for x in exp.signals:
                if x["day"] in cohort and x["variant"].startswith(profile+"_V"):
                    by_variant.setdefault(x["variant"],{})[(x["day"],x["time"],x["direction"])]=x
            for name,(v3,v5,v0) in PAIRS.items():
                a=by_variant.get(f"{profile}_V{v3}",{})
                z=by_variant.get(f"{profile}_V{v5}",{})
                check(set(a)==set(z),"PCR_PAIR_SIGNAL_IDENTITY "+name)
                cnt=Counter()
                for k,x in a.items():
                    y=z[k];p=x["pcr"];q=y["pcr"]
                    check(p["anchor"]==q["anchor"] and p["setup"]==q["setup"],"PCR_PAIR_ANCHOR_OR_SETUP_CHANGED "+name)
                    if not p["setup"]:continue
                    cnt["setup_signals"]+=1
                    x3=p["local"];x5=q["local"];d=x["direction"]
                    cnt["3_available"]+=int(x3 is not None)
                    cnt["5_available"]+=int(x5 is not None)
                    if x3 is not None and x5 is not None:
                        cnt["both_available"]+=1
                        aok=pcr_pass(x3,d);zok=pcr_pass(x5,d)
                        cnt[f"both_available_3_{'pass' if aok else 'fail'}_5_{'pass' if zok else 'fail'}"]+=1
                        cnt["both_available_5_only_buy"]+=int(y["action"] in BUY and x["action"] not in BUY)
                        cnt["both_available_3_only_buy"]+=int(x["action"] in BUY and y["action"] not in BUY)
                    elif x3 is not None:cnt["3_only_available"]+=1
                    elif x5 is not None:cnt["5_only_available"]+=1
                    else:cnt["neither_available"]+=1
                    if y["entered"] and not x["entered"]:cnt["5_only_entry"]+=1
                    if x["entered"] and not y["entered"]:cnt["3_only_entry"]+=1
                st=report["groups"][group][profile]
                matched[name]=dict(three=f"V{v3}",five=f"V{v5}",ladder=f"V{v0}",
                    five_minus_three=round(st[f"V{v5}"]["net_itm_gross"]-st[f"V{v3}"]["net_itm_gross"],2),
                    five_minus_ladder=round(st[f"V{v5}"]["net_itm_gross"]-st[f"V{v0}"]["net_itm_gross"],2),
                    coverage=dict(cnt))
            report["pair_comparisons"][group][profile]=matched
    report["daily"]={}
    for day in days:
        report["daily"][day]={}
        for profile,b in BASE.items():
            baseline={x["time"] for x in exp.signals if x["day"]==day and x["variant"]==b and x["entered"]}
            daily={}
            for v in FACTORS:
                vid=b if v==0 else f"{profile}_V{v}"
                entries={x["time"] for x in exp.signals if x["day"]==day and x["variant"]==vid and x["entered"]}
                daily[f"V{v}"]=dict(summary([t for t in trades[vid] if t["session_date"]==day]),
                                    added_entry_times=sorted(entries-baseline),removed_entry_times=sorted(baseline-entries))
            report["daily"][day][profile]=daily
    windows=(("2026-12-31","12:15","13:15"),("2027-01-01","09:30","10:15"))
    report["focus_windows"]=[dict(day=day,start=start,end=end,
         signals=[x for x in exp.signals if x["day"]==day and start<=x["time"][11:16]<=end])
         for day,start,end in windows]
    (out/"signal_attribution.json").write_text(json.dumps(exp.signals,indent=2))
    (out/"summary.json").write_text(json.dumps(report,indent=2))
    for group,profiles in report["groups"].items():
        print("\n",group)
        for profile,stats in profiles.items():
            for v,s in stats.items():print(profile,v,json.dumps(s,separators=(",",":")))
    for group,profiles in report["pair_comparisons"].items():
        for profile,pairs in profiles.items():
            for name,data in pairs.items():print("PCR_PAIR",group,profile,name,json.dumps(data,separators=(",",":")),flush=True)
    print("PCR_BASKET_WIDTH_COMPLETE",out,flush=True)

if __name__=="__main__":main()
