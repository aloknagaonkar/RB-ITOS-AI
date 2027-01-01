"""Discovery-only wall break/retest vs fixed-opening-basket net OI sign.
Reads existing detailed audit JSON only. No broker, database, workers or state writes.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
from math import isfinite
from pathlib import Path
from statistics import median

MODEL = "WALL_NET_SIGN_CONFLICT_DISCOVERY_V1"
STEP = timedelta(minutes=3)
BREAKS = {"CHHAT_TOOTA": (1, "CHHAT", "FARSH"),
          "FARSH_TOOTA": (-1, "FARSH", "CHHAT")}
RETESTS = {k+"_RETEST": k for k in BREAKS}
HORIZONS = (3, 9, 15, 30)

def stamp(x):
    t = datetime.fromisoformat(x)
    if t.utcoffset() is None:
        raise ValueError("NAIVE_TIMESTAMP")
    return t

def num(x):
    return type(x) in (int, float) and isfinite(x)

def sign_state(net, direction):
    if not num(net): return "UNAVAILABLE"
    if net == 0: return "NEUTRAL"
    return "OPPOSED" if net * direction < 0 else "ALIGNED"

def joined(timeline, events):
    """Check causal timestamps, source identity and ordered grid before replay."""
    rows = {}
    grouped = defaultdict(list)
    last = None
    last_at = None
    last_id = None
    for r in timeline:
        t, at = stamp(r["time"]), stamp(r["available_at"])
        ident = r["observation_id"]
        if (not t <= at <= t+timedelta(seconds=60)
                or (last is not None and (t <= last or at <= last_at or ident <= last_id))
                or not num(r["spot"])):
            raise ValueError("INVALID_TIMELINE")
        rows[t] = r
        last, last_at, last_id = t, at, ident
    prev = None
    for e in events:
        t = stamp(e["time"])
        r = rows.get(t)
        if (r is None or (prev is not None and t < prev)
                or any(e[k] != r[k] for k in ("available_at","observation_id","expiry","spot"))
                or e.get("net_oi_lakh") != r.get("net_oi_lakh")
                or not num(e["wall"])):
            raise ValueError("EVENT_SOURCE_IDENTITY_MISMATCH")
        grouped[t].append(e)
        prev = t
    return rows, grouped

def forward(rows, t, expiry, spot, direction, minutes):
    """Later sampled spot excursion ONLY; no fill, no intrabar or P&L inference."""
    values = []
    for i in range(1, minutes//3+1):
        r = rows.get(t+i*STEP)
        if r is None or r["expiry"] != expiry:
            return {"status":"INCOMPLETE", "samples":len(values)}
        values.append(direction*(r["spot"]-spot))
    return {"status":"COMPLETE", "samples":len(values),
            "mfe":round(max(0,*values),4), "mae":round(max(0,*(-x for x in values)),4),
            "terminal":round(values[-1],4)}

def active_stage(models, t):
    result = {}
    for name, m in models.items():
        es = [e for e in m.get("events",[]) if stamp(e["time"]) <= t]
        e = es[-1] if es else {}
        result[name] = e.get("stage",0) if e.get("event") == "ACK" else 0
    return result

def replay(timeline, events, mp1=None, mp2=None):
    rows, grouped = joined(timeline, events)
    active = {}
    all_breaks = []
    previous = None
    for t,r in rows.items():
        if previous and (t-previous != STEP or r["expiry"] != rows[previous]["expiry"]):
            for a in active.values(): a["terminal_status"] = "EVIDENCE_GAP"
            active.clear()
        previous = t
        for key,a in list(active.items()):
            if t-stamp(a["break_time"]) > timedelta(minutes=30):
                a["terminal_status"] = "OBSERVATION_WINDOW_END"
                active.pop(key)
        for e in grouped.get(t,[]):
            key=(e["expiry"],e["wall"])
            kind=e["kind"]
            if kind in BREAKS:
                if key in active: active[key]["terminal_status"]="REPLACED_BY_NEW_BREAK"
                direction, old, new = BREAKS[kind]
                n=e.get("net_oi_lakh")
                a={"expiry":e["expiry"],"wall":e["wall"],"direction":direction,
                   "break_kind":kind,"break_time":e["time"],"break_available_at":e["available_at"],
                   "break_id":e["observation_id"],"break_spot":e["spot"],"break_net_lakh":n,
                   "break_sign_state":sign_state(n,direction),"from_role":old,"to_role":new,
                   "retest":None,"role_flip":None,"terminal_status":"OPEN"}
                active[key]=a
                all_breaks.append(a)
                continue
            a=active.get(key)
            if not a: continue
            if kind in ("FAILED_ROLE_REVERSAL","RETEST_EXPIRED") and e.get("break_at")==a["break_time"]:
                a["terminal_status"]=kind
                active.pop(key)
                continue
            if (kind in RETESTS and RETESTS[kind]==a["break_kind"] and
                e.get("break_at")==a["break_time"] and a["retest"] is None):
                n=e.get("net_oi_lakh"); start=a["break_net_lakh"]; direction=a["direction"]
                a["retest"]={"time":e["time"],"available_at":e["available_at"],
                    "observation_id":e["observation_id"],"spot":e["spot"],
                    "net_lakh":n,"sign_state":sign_state(n,direction),
                    "directional_net_change_lakh":round(direction*(n-start),4) if num(n) and num(start) else None,
                    "matched_ladder_3m_deltas_lakh":e.get("matched_ladder_3m_deltas_lakh"),
                    "existing_mp001_stage":active_stage(mp1 or {},t),
                    "existing_mp002_stage":active_stage(mp2 or {},t)}
            if (kind=="ROLE_FLIP_ESTABLISHED" and a["retest"] and a["role_flip"] is None and
                e.get("from_role")==a["from_role"] and e.get("to_role")==a["to_role"]):
                a["role_flip"]={"time":e["time"],"available_at":e["available_at"],"observation_id":e["observation_id"]}
                a["terminal_status"]="ROLE_FLIP_CONFIRMED"
                active.pop(key)
    for a in active.values(): a["terminal_status"]="END_OF_EVIDENCE"
    # Strict separation: excursions are evaluated only after causal detection.
    for a in all_breaks:
        r=a["retest"]
        if r:
            t=stamp(r["time"])
            r["forward_sampled_spot"]={str(m):forward(rows,t,a["expiry"],r["spot"],a["direction"],m) for m in HORIZONS}
    summary={}
    for sign in ("OPPOSED","ALIGNED","NEUTRAL","UNAVAILABLE"):
        xs=[a for a in all_breaks if a["break_sign_state"]==sign]
        rs=[a for a in xs if a["retest"]]
        summary[sign]={"breaks":len(xs),"retests":len(rs),"role_flips_after_retest":sum(bool(a["role_flip"]) for a in rs),
                       "terminal_counts":dict(Counter(a["terminal_status"] for a in xs)),"horizons":{}}
        for h in HORIZONS:
            ys=[a["retest"]["forward_sampled_spot"][str(h)] for a in rs]
            zs=[v for v in ys if v["status"]=="COMPLETE"]
            summary[sign]["horizons"][str(h)]={"complete":len(zs),"incomplete":len(ys)-len(zs),
                **{f"median_{k}":median(z[k] for z in zs) if zs else None for k in ("mfe","mae","terminal")}}
    return {"paired_boundaries":len(rows),"summary":summary,"sequences":all_breaks}

def load_runs(path):
    d=json.loads(path.read_text())
    if d.get("discovery_only") is not True:
        raise ValueError("EXPECTED_DISCOVERY_AUDIT")
    if "all_latency_runs" in d:
        if d.get("live_candle_availability_verified") is not False:
            raise ValueError("EXPECTED_RECOVERED_EVIDENCE")
        for delay,r in sorted(d["all_latency_runs"].items(),key=lambda x:int(x[0])):
            yield f'{d["day"]}|RECOVERED_{delay}s',r
    else:
        yield f'{d["day"]}|CONTEMPORANEOUS',d

def self_test():
    t=datetime.fromisoformat("2026-12-31T10:00:00+05:30")
    rows=[dict(time=(t+i*STEP).isoformat(),available_at=(t+i*STEP+timedelta(seconds=35)).isoformat(),
               observation_id=100+i,expiry="2027-01-05",spot=100-2*i,net_oi_lakh=10-i) for i in range(12)]
    def event(i,kind,**extra): return dict(rows[i],wall=100,kind=kind,**extra)
    es=[event(0,"FARSH_TOOTA"),event(1,"FARSH_TOOTA_RETEST",break_at=rows[0]["time"]),
        event(2,"ROLE_FLIP_ESTABLISHED",from_role="FARSH",to_role="CHHAT")]
    r=replay(rows,es)
    a=r["sequences"][0]
    assert a["break_sign_state"]=="OPPOSED" and a["role_flip"]
    assert a["retest"]["forward_sampled_spot"]["15"]["mfe"]==10
    assert a["retest"]["forward_sampled_spot"]["15"]["mae"]==0
    assert a["retest"]["forward_sampled_spot"]["15"]["terminal"]==10
    # Detection is invariant to future samples; no look-ahead stage admission.
    p=replay(rows[:2],es[:2])["sequences"][0]
    assert p["retest"]["time"]==a["retest"]["time"] and p["role_flip"] is None
    # Invalid/mismatched break references and resets cannot produce a retest.
    bad=event(1,"FARSH_TOOTA_RETEST",break_at=rows[1]["time"])
    assert replay(rows,[es[0],bad])["sequences"][0]["retest"] is None
    gap=event(2,"FARSH_TOOTA_RETEST",break_at=rows[0]["time"])
    assert replay([rows[0]]+rows[2:],[es[0],gap])["sequences"][0]["retest"] is None
    fail=event(1,"FAILED_ROLE_REVERSAL",break_at=rows[0]["time"])
    assert replay(rows,[es[0],fail,gap])["sequences"][0]["retest"] is None
    assert not replay(rows,[event(1,"CHHAT_TOOTA_RETEST",break_at=rows[0]["time"])])["sequences"]
    assert replay(rows,[es[0],es[1]])["sequences"][0]["role_flip"] is None
    assert sign_state(None,1)=="UNAVAILABLE" and sign_state(0,-1)=="NEUTRAL"
    try: replay(rows,[dict(es[0],observation_id=999)])
    except ValueError: pass
    else: raise AssertionError("SOURCE_IDENTITY_NOT_ENFORCED")
    print("WALL_NET_SIGN_CONFLICT_SELF_TEST_PASS")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--report",type=Path,action="append",default=[])
    a=p.parse_args()
    self_test()
    if not a.report:
        if not a.self_test: p.error("--report required")
        return
    seen=set()
    for path in a.report:
        for label,r in load_runs(path):
            if label in seen: raise ValueError("DUPLICATE_COHORT:"+label)
            seen.add(label)
            out=replay(r["timeline"],r["wall_events"],r.get("mp001"),r.get("mp002",r.get("mp002_exploratory_mirror")))
            print("COHORT",label,json.dumps({k:v for k,v in out.items() if k!="sequences"},allow_nan=False))
            for x in out["sequences"]:
                print("SEQUENCE",label,json.dumps(x,allow_nan=False))
    print("DISCOVERY_COMPLETE_NO_ENGINE_CHANGES_NO_EXECUTION")

if __name__=="__main__": main()
