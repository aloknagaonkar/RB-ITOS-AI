"""Causal research-only fixed-strike wall lifecycle and adaptive basket."""
from dataclasses import dataclass, field
from datetime import timedelta
from math import floor,isfinite

CONFIGS={"FCW_L":(None,1),"FCW_D0":(0,1),"FCW_D15_1":(15,1),"FCW_D15_2":(15,2),"FCW_D20_1":(20,1),"FCW_D20_2":(20,2)}
WALL_CONFIGS=tuple((n,p) for n in (1_000_000,2_000_000,3_000_000) for p in (3,6,9,12,15))
def valid(x):return type(x) in (int,float) and isfinite(x)
def quadrant(a,b,leg):
    if not a or not b or not all(valid(x.get(leg+"_"+k)) for x in (a,b) for k in ("oi","ltp")):return "UNAVAILABLE"
    oi=b[leg+"_oi"]-a[leg+"_oi"];premium=b[leg+"_ltp"]-a[leg+"_ltp"]
    if not oi or not premium:return "FLAT"
    return ("LONG_BUILDUP" if oi>0 else "SHORT_COVERING") if premium>0 else ("SHORT_BUILDUP" if oi>0 else "LONG_UNWINDING")

@dataclass
class Basket:
    base:int
    hysteresis:int|None
    confirmations:int=1
    pending:int=0
    last:object=None
    expiry:str|None=None
    shifts:int=0
    def reset(self):
        self.pending=0;self.last=None
    def update(self,cut,expiry,close):
        if self.last is None or cut-self.last!=timedelta(minutes=3) or self.expiry!=expiry:self.pending=0
        self.last=cut;self.expiry=expiry
        if self.hysteresis is None or not valid(close):self.pending=0;return False
        direction=1 if close>self.base+100+self.hysteresis else -1 if close<self.base-self.hysteresis else 0
        if self.hysteresis==0 and close==self.base+100:direction=1
        self.pending=(self.pending+direction if direction*self.pending>0 else direction)
        if not direction or abs(self.pending)<self.confirmations:return False
        new=floor(close/100)*100
        self.pending=0
        if new==self.base:return False
        self.base=new;self.shifts+=1;return True

@dataclass
class Wall:
    level:float
    threshold:int
    persistence:int
    side:str|None=None
    age:int=0
    last:object=None
    expiry:str|None=None
    pending:dict|None=None
    samples:list=field(default_factory=list)
    last_reversal:object=None
    geometric_side:str|None=None
    last_flip:object=None
    weakening:bool=False
    def reset(self):
        self.side=None;self.age=0;self.last=None;self.pending=None;self.samples=[];self.last_reversal=None;self.geometric_side=None;self.last_flip=None;self.weakening=False
    def update(self,cut,expiry,spot,body,leg):
        if self.last is None or cut-self.last!=timedelta(minutes=3) or self.expiry!=expiry:self.reset()
        self.last=cut;self.expiry=expiry
        if not leg or not valid(spot) or not body or not all(valid(body.get(k)) for k in ("open","high","low","close")):
            self.reset();return []
        o,h,l,c=(body[k]-self.level for k in ("open","high","low","close"))
        old=self.side;established=self.age>=self.persistence
        geometric="FARSH" if spot>self.level else "CHHAT" if spot<self.level else None
        if geometric and self.geometric_side and geometric!=self.geometric_side:self.last_flip=cut
        if geometric:self.geometric_side=geometric
        recent_flip=self.last_flip is not None and cut-self.last_flip<timedelta(minutes=30)
        self.samples=(self.samples+[leg])[-4:]
        def flow(key):
            xs=[r.get(key+"_oi") for r in self.samples]
            if len(xs)!=4 or not all(valid(v) for v in xs):return None
            d=[b-a for a,b in zip(xs,xs[1:])]
            return dict(changes=d,rise_2of3=sum(x>0 for x in d)>=2,fall_2of3=sum(x<0 for x in d)>=2)
        evidence=dict(call_quadrant=quadrant(self.samples[-2] if len(self.samples)>1 else None,leg,"call"),
                      put_quadrant=quadrant(self.samples[-2] if len(self.samples)>1 else None,leg,"put"),
                      call_flow=flow("call"),put_flow=flow("put"))
        out=[]
        def emit(kind,side,**extra):
            out.append(dict(kind=kind,side=side,wall=self.level,threshold=self.threshold,persistence=self.persistence,
                            prior_role=old,prior_age=self.age,observed_role_flip_last_30m=recent_flip,**evidence,**extra))
        def actual(side):
            return (spot>self.level and c>0) if side=="FARSH" else (spot<self.level and c<0)
        # Existing broken wall can survive a change in today's tactical selection.
        if self.pending:
            p=self.pending;age=int((cut-p["at"]).total_seconds()/60);new=p["new"]
            if age>12:
                emit("RETEST_EXPIRED",new,break_at=p["at"].isoformat());self.pending=None
            elif (new=="FARSH" and c<0) or (new=="CHHAT" and c>0):
                emit("FAILED_ROLE_REVERSAL",new,break_at=p["at"].isoformat());self.pending=None
            elif age>=3 and actual(new) and ((new=="FARSH" and 0<=l<=20 and o>=0 and c>o) or (new=="CHHAT" and -20<=h<=0 and o<=0 and c<o)):
                emit("CHHAT_TOOTA_RETEST" if new=="FARSH" else "FARSH_TOOTA_RETEST",new,break_at=p["at"].isoformat(),retest_age=age)
                self.pending=None
        if established and old=="FARSH" and o>=0 and c<0 and spot<self.level:
            emit("FARSH_TOOTA","CHHAT");self.pending={"at":cut,"new":"CHHAT"}
        elif established and old=="CHHAT" and o<=0 and c>0 and spot>self.level:
            emit("CHHAT_TOOTA","FARSH");self.pending={"at":cut,"new":"FARSH"}
        elif established and not self.pending and actual(old) and (self.last_reversal is None or cut-self.last_reversal>=timedelta(minutes=15)):
            if old=="FARSH" and 0<=l<=20 and o>=0 and c>o:
                emit("FLIPPED_FARSH_HOLD" if recent_flip else "FARSH_BOUNCE",old);self.last_reversal=cut
            elif old=="CHHAT" and -20<=h<=0 and o<=0 and c<o:
                emit("FLIPPED_CHHAT_HOLD" if recent_flip else "CHHAT_REJECTION",old);self.last_reversal=cut
        # Eligibility is current OI concentration + price-side; continuity uses
        # same expiry and consecutive qualified samples, not moving basket.
        side="FARSH" if spot>self.level else "CHHAT" if spot<self.level else None
        oi=leg.get("put_oi" if side=="FARSH" else "call_oi")
        if side is None or not valid(oi) or oi<self.threshold or not actual(side):
            self.side=None;self.age=0;self.weakening=False
        else:
            age=self.age+3 if side==old else 0
            if age>=self.persistence and (not established or side!=old):emit("WALL_ESTABLISHED",side,qualified_age=age)
            f=evidence["put_flow" if side=="FARSH" else "call_flow"]
            weak=bool(f and f["fall_2of3"])
            if age>=self.persistence and weak and (not self.weakening or side!=old):emit("WALL_WEAKENING",side,qualified_age=age)
            self.side=side;self.age=age;self.weakening=weak
        return out
