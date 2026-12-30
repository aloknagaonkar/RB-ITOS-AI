"""Pure causal fixed-wall classification; no market access or execution."""
from datetime import datetime, timedelta
import math

TOLERANCES=(5,10,15)
PERSISTENCE=(3,6,9,15)
LOOKBACK_MIN=30
MAX_RETEST_AGE=9

def num(x):
    return type(x) in (float,int) and math.isfinite(x)

def stamp(x):
    t=x if isinstance(x,datetime) else datetime.fromisoformat(x)
    if t.utcoffset() is None:raise ValueError("NAIVE_TIMESTAMP")
    return t

def role(row,wall,side):
    if not isinstance(row,dict):return "UNKNOWN"
    def at(key):
        values=row.get(key)
        if not isinstance(values,list) or not values:return None
        return values[0].get("strike") if isinstance(values[0],dict) else None
    same=at("support" if side=="CE" else "resistance")
    opposite=at("resistance" if side=="CE" else "support")
    if same==wall and opposite==wall:return "UNKNOWN"
    if same==wall:return "SAME"
    if opposite==wall:return "OPPOSITE"
    return "NEITHER" if num(same) and num(opposite) else "UNKNOWN"

def chain(prior,cut,asof,expiry,wall,side):
    """A continuous prefix of the last available scheduled anchors; no postdecision rows."""
    by={}
    for r in prior:
        try:
            k=stamp(r["time"]);received=stamp(r["observed_at"])
            if not cut-timedelta(minutes=LOOKBACK_MIN)<=k<cut:continue
            if not k<=received<=min(asof,k+timedelta(seconds=60)):continue
            if r.get("expiry")!=expiry:continue
            by.setdefault(k,[]).append(r)
        except (ValueError,TypeError,KeyError,AttributeError):continue
    result=[]
    for i in range(3,LOOKBACK_MIN+1,3):
        k=cut-timedelta(minutes=i)
        if len(by.get(k,[]))!=1:break
        r=by[k][0];v=role(r,wall,side)
        if v=="UNKNOWN":break
        result.append(dict(time=k.isoformat(),role=v,observed_at=r["observed_at"],spot=r.get("spot")))
    return result

def classify(side,wall,expiry,cut,asof,prior,candles):
    """Reclaim is a witnessed opposing tactical role before current role streak.
    Retest is nonpenetrating contact after a prior same-role anchor, with
    all subsequent verified candles holding that fixed wall. A green/red
    confirmation is supplied separately by the original Row E/F gate.
    """
    if side not in ("CE","PE") or not num(wall):raise ValueError("INVALID_WALL")
    cut,asof=stamp(cut),stamp(asof)
    if not cut<=asof<=cut+timedelta(seconds=60):raise ValueError("INVALID_DECISION_WINDOW")
    history=chain(prior,cut,asof,expiry,wall,side)
    streak=0
    for r in history:
        if r["role"]!="SAME":break
        streak+=1
    # The current retry has observed SAME. Role age is a lower bound, not exact creation time.
    age=streak*3
    other=next((r for r in history[streak:] if r["role"] in ("SAME","OPPOSITE")),None)
    formation=("RECLAIM" if other and other["role"]=="OPPOSITE" else
               "NO_FLIP_OBSERVED" if streak and (len(history)>=3 or other) else "UNKNOWN_FORMATION")
    sense=1 if side=="CE" else -1
    results={}
    for tol in TOLERANCES:
        retest=None;penetrations=[];checked=[];missing=False
        # 0 means current signal candle. Require earlier same-side OI evidence
        # before each tested candle (the crossing candle itself cannot count).
        for offset in range(0,min(MAX_RETEST_AGE,age-3)+1,3):
            boundary=cut-timedelta(minutes=offset)
            b=candles.get(boundary)
            if not b or not all(num(b.get(k)) for k in ("open","high","low","close")):
                missing=True;break
            try:
                if stamp(b["candle_end"])!=boundary or not boundary<=stamp(b["acquired_at"])<=asof:
                    missing=True;break
            except (ValueError,TypeError,KeyError,AttributeError):
                missing=True;break
            if not b["low"]<=min(b["open"],b["close"])<=max(b["open"],b["close"])<=b["high"]:
                missing=True;break
            near=sense*((b["low"] if side=="CE" else b["high"])-wall)
            op=sense*(b["open"]-wall);cl=sense*(b["close"]-wall)
            checked.append(dict(time=boundary.isoformat(),distance=round(near,4),open=b["open"],high=b["high"],low=b["low"],close=b["close"]))
            if near<0 or cl<=0 or op<0:
                penetrations.append(boundary.isoformat());break
            if near<=tol:
                retest=dict(time=boundary.isoformat(),age_minutes=offset,distance_points=round(near,4))
                break
        status="RETEST" if retest else "MISSING_EVIDENCE" if missing else "PENETRATED_OR_FAILED_HOLD" if penetrations else "NO_RETEST"
        results[str(tol)]=dict(status=status,retest=retest,checked=checked,penetrations=penetrations,
                           category=formation+"_"+status)
    return dict(formation=formation,wall_age_minutes_lower_bound=age,prior_role=other,history=history,
                lookback_minutes=LOOKBACK_MIN,max_retest_age_minutes=MAX_RETEST_AGE,tolerances=results)

def admit(context,tolerance,persistence):
    return (context["formation"]!="UNKNOWN_FORMATION" and
            context["wall_age_minutes_lower_bound"]>=persistence and
            context["tolerances"][str(tolerance)]["status"]=="RETEST")
