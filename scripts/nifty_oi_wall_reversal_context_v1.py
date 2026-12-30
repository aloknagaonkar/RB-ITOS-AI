"""Pure fixed-wall role and price-path classifier for descriptive research."""
from datetime import timedelta
from nifty_oi_wall_role_classifier_v1 import chain, num, stamp

def inspect(side, wall, expiry, cut, asof, prior, body, previous, spot):
    cut,asof=stamp(cut),stamp(asof)
    if side not in ("CE","PE") or not num(wall) or not cut<=asof<=cut+timedelta(seconds=60):
        raise ValueError("INVALID_CONTEXT")
    h=chain(prior,cut,asof,expiry,wall,side)
    streak=0
    for x in h:
        if x["role"]!="SAME":break
        streak+=1
    flip=next((x for x in h if x["role"]=="OPPOSITE"),None)
    if not h:role="UNKNOWN"
    elif flip:role="OPPOSITE_ROLE_OBSERVED"
    elif len(h)==10 and streak>=3:role="ESTABLISHED_30M_NO_FLIP"
    elif streak>=3:role="STABLE_9M_HISTORY_INCOMPLETE_OR_SHORT"
    else:role="NEW_OR_UNSTABLE"
    sign=1 if side=="CE" else -1
    def valid(b,at):
        try:
            return (all(num(b[k]) for k in ("open","high","low","close"))
                    and b["low"]<=min(b["open"],b["close"])<=max(b["open"],b["close"])<=b["high"]
                    and stamp(b["candle_end"])==at
                    and at<=stamp(b["acquired_at"])<=asof)
        except (KeyError,TypeError,ValueError,AttributeError):return False
    path="UNKNOWN"; approach="UNKNOWN"; distance=None; wick=None
    if valid(body,cut):
        o,c=sign*(body["open"]-wall),sign*(body["close"]-wall)
        near=sign*((body["low"] if sign==1 else body["high"])-wall)
        wick=max(0,-near);distance=max(0,near)
        prev=sign*(previous["close"]-wall) if valid(previous,cut-timedelta(minutes=3)) else None
        if prev is not None:
            approach="FROM_HELD_SIDE" if prev>0 and o>=0 else "FROM_OPPOSITE_SIDE" if prev<0 and o<=0 else "MIXED_OR_AT_WALL"
        if body["low"]>wall+20 or body["high"]<wall-20:path="NO_CONTACT"
        elif c<0:path="CLOSE_THROUGH_WALL"
        elif c==0:path="CLOSE_AT_WALL"
        elif o<0 or (prev is not None and prev<0):path="CROSS_OR_RECLAIM_FROM_OPPOSITE"
        elif near<0:path="WICK_PENETRATION_AND_RECLAIM"
        elif c>o:path="HELD_SIDE_DIRECTIONAL_CANDLE"
        else:path="HELD_SIDE_NO_DIRECTIONAL_CONFIRMATION"
    strict=(role=="ESTABLISHED_30M_NO_FLIP" and approach=="FROM_HELD_SIDE"
            and path=="HELD_SIDE_DIRECTIONAL_CANDLE" and num(spot) and sign*(spot-wall)>=0)
    return dict(role=role,prior_same_role_minutes=streak*3,history_anchors=len(h),opposite_role=flip,
                approach=approach,price_path=path,distance=distance,wick_penetration=wick,
                genuine_reversal_candidate=strict,history=h)
