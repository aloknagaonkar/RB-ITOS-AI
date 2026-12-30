"""Pure research model selection and sampled exit accounting."""
from datetime import timedelta,time
from math import isfinite
PATTERNS=("FARSH_BOUNCE","CHHAT_REJECTION","FARSH_TOOTA","CHHAT_TOOTA","FARSH_TOOTA_RETEST","CHHAT_TOOTA_RETEST")
PERSISTENCE=(3,6,9)
GATES=("STRUCTURE","OI_CONFIRM","OI_ROW_F_QUADRANT","OI_MOMENTUM_QUADRANT")
EXITS=("SL20_T40","TR40_20")
LOT=65
def finite(x):return type(x) in (int,float) and isfinite(x)
def gating(side,signal,pcr,net,quadrant):
    sign=1 if side=="CE" else -1
    cricket=(signal or {}).get("direction")==("BULLISH" if sign==1 else "BEARISH")
    pcr_pass=finite(pcr) and (pcr>=.90 if sign==1 else pcr<=1.15)
    net_pass=finite(net) and sign*net>=600000
    oi=cricket and pcr_pass and net_pass
    return dict(STRUCTURE=True,OI_CONFIRM=oi,OI_ROW_F_QUADRANT=oi and quadrant in ("SHORT_COVERING","LONG_UNWINDING"),
                OI_MOMENTUM_QUADRANT=oi and quadrant in ("SHORT_COVERING","LONG_BUILDUP"),
                cricket=cricket,pcr_pass=pcr_pass,net_pass=net_pass)
def choice(events,gate):
    xs=[x for x in events if x["gates"][gate] and finite(x.get("entry_ltp")) and x["entry_ltp"]>0 and x.get("contract_key")]
    return min(xs,key=lambda x:(abs(x["spot"]-x["wall"]),x["wall"],x["observation_id"])) if xs else None
def update(p,at,recv,expiry,spot,price,key,observation_id,ist):
    if not (expiry==p["expiry"] and observation_id>p["last_id"] and timedelta(0)<at-p["last_at"]<=timedelta(seconds=45)
            and timedelta(0)<recv-p["last_recv"]<=timedelta(seconds=45) and finite(spot)):
        return "UNRESOLVED",dict(p,unresolved_reason="GAP_EXPIRY_OR_INVALID_SAMPLE",first_bad_observation=observation_id)
    points=(spot-p["entry_spot"])*(1 if p["side"]=="CE" else -1)
    p.update(last_id=observation_id,last_at=at,last_recv=recv,mfe=max(p["mfe"],points),mae=max(p["mae"],-points))
    reason="STOP_LOSS" if points<=-20 else None
    if reason is None:
        if p["policy"]=="SL20_T40" and points>=40:reason="TARGET"
        elif p["policy"]=="TR40_20" and p["mfe"]>=40 and points<=p["mfe"]-20:reason="TRAIL"
        elif at.astimezone(ist).time()>=time(15,15):reason="EOD"
    if not reason:return "ACTIVE",None
    priced=key==p["contract_key"] and finite(price) and price>0
    return "CLOSED",dict(p,exit_reason=reason,exit_observation_id=observation_id,exit_time=at.isoformat(),exit_spot=spot,
                        exit_ltp=price if priced else None,spot_points=round(points,4),
                        option_points=round(price-p["entry_ltp"],4) if priced else None,
                        modeled_pnl=round((price-p["entry_ltp"])*LOT,2) if priced else None)
