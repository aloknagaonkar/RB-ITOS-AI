"""Causal, observation-only session pattern classifier. No DB or broker operations."""
from dataclasses import dataclass,field
from datetime import datetime,timedelta,time
from math import isfinite

STEP=timedelta(minutes=3)
STAGES=("SCANNING","BULLISH_EXPANSION","BULL_TRAP","BEARISH_TRANSITION",
        "CASCADE_FORMING","CASCADE_CONFIRMED","CASCADE_EXHAUSTED")
ACTIVE=set(STAGES[3:6])
def num(x):return type(x) in (int,float) and isfinite(x)

@dataclass
class MP001:
    opening:float
    session:str
    stage:str="SCANNING"
    last:datetime|None=None
    expiry:str|None=None
    peak:float|None=None
    bull_at:datetime|None=None
    trap_at:datetime|None=None
    trap_wall:float|None=None
    bear_at:datetime|None=None
    breaks:list=field(default_factory=list)
    nets:list=field(default_factory=list)
    recovery:int=0
    seen_below:set=field(default_factory=set)
    crossed_up:set=field(default_factory=set)
    transitions:list=field(default_factory=list)

    def reset(self,cut,available,reason):
        old=self.stage
        self.stage="SCANNING";self.last=None;self.expiry=None
        self.peak=None;self.bull_at=None;self.trap_at=None;self.trap_wall=None
        self.bear_at=None;self.breaks=[];self.nets=[];self.recovery=0
        self.seen_below=set();self.crossed_up=set()
        self.transitions.append(dict(time=cut.isoformat(),available_at=available.isoformat(),
                                     previous=old,stage="SCANNING",reason=reason))

    def update(self,cut,available,expiry,body,spot,signal,net,levels,breaks):
        if cut.date().isoformat()!=self.session or not cut<=available<=cut+timedelta(seconds=65):
            raise ValueError("INVALID_BOUNDARY_OR_AVAILABILITY")
        if self.last is not None and cut<=self.last: raise ValueError("NON_MONOTONIC_BOUNDARY")
        if not all(num(body.get(k)) for k in ("open","high","low","close")) or not num(spot):
            raise ValueError("INVALID_PRICE")
        if self.last is not None and (cut-self.last!=STEP or self.expiry!=expiry):
            self.reset(cut,available,"EVIDENCE_GAP_OR_EXPIRY_CHANGE")
        self.last=cut;self.expiry=expiry
        starting_stage=self.stage
        c=body["close"]; self.peak=max(self.peak if self.peak is not None else c,body["high"])
        for level in levels:
            if spot<level and c<level:self.seen_below.add(level)
            elif spot>level and c>level and level in self.seen_below:self.crossed_up.add(level)
        self.nets=(self.nets+[net if num(net) else None])[-4:]
        falling=False;delta=None
        if len(self.nets)==4 and all(num(x) for x in self.nets):
            ds=[b-a for a,b in zip(self.nets,self.nets[1:])]
            delta=self.nets[-1]-self.nets[0]
            falling=delta<0 and sum(x<0 for x in ds)>=2
        direction=(signal or {}).get("direction")
        if direction=="BEARISH": self.bear_at=cut
        if direction=="BULLISH": self.bull_at=cut
        recent=lambda t:t is not None and cut-t<=timedelta(minutes=15)
        def advance(stage,reason):
            old=self.stage;self.stage=stage
            self.transitions.append(dict(time=cut.isoformat(),available_at=available.isoformat(),
                previous=old,stage=stage,reason=reason,spot=spot,close=c,trap_wall=self.trap_wall,
                broken_walls=[dict(x) for x in self.breaks],net_delta9=delta,cricket=direction))
        # Opening rally must be observable, not inferred from later high or session outcome.
        if self.stage=="SCANNING" and cut.time()<=time(10,30) and c>=self.opening+40 and spot>=self.opening+40 and recent(self.bull_at):
            advance("BULLISH_EXPANSION","OPENING_RALLY40_AND_RECENT_BULLISH_CRICKET")
        # Fixed walls must be previously established (6m) and have a witnessed below-to-above role.
        eligible=sorted({float(b["wall"]) for b in breaks if b.get("kind")=="FARSH_TOOTA"
                         and b.get("prior_age",0)>=6 and num(b.get("wall")) and c<b["wall"] and spot<b["wall"]},reverse=True)
        if starting_stage=="BULLISH_EXPANSION" and self.stage=="BULLISH_EXPANSION" and cut.time()<=time(11,30):
            traps=[w for w in eligible if w in self.crossed_up and w>=self.opening and self.peak-w>=20 and self.peak-c>=30]
            if traps:
                self.trap_wall=min(traps,key=lambda w:abs(spot-w));self.trap_at=cut
                self.breaks=[dict(time=cut.isoformat(),wall=self.trap_wall)]
                advance("BULL_TRAP","RECENTLY_CROSSED_ESTABLISHED_FARSH_FAILED")
        if self.stage in ("BULL_TRAP","BEARISH_TRANSITION","CASCADE_FORMING","CASCADE_CONFIRMED"):
            # A distinct lower wall at a later boundary only; no multiple stamps on one candle.
            if self.breaks and self.breaks[-1]["time"]!=cut.isoformat():
                lower=[w for w in eligible if w<self.breaks[-1]["wall"]]
                if lower:
                    w=max(lower)
                    self.breaks.append(dict(time=cut.isoformat(),wall=w))
            if self.stage=="BULL_TRAP" and cut-self.trap_at<=timedelta(minutes=60) and c<self.trap_wall and recent(self.bear_at) and falling:
                advance("BEARISH_TRANSITION","BEARISH_CRICKET_AND_PERSISTENT_NET_OI_DECLINE")
            if self.stage=="BEARISH_TRANSITION" and len(self.breaks)>=2 and cut-self.trap_at<=timedelta(minutes=60):
                advance("CASCADE_FORMING","SECOND_DISTINCT_LOWER_FARSH_BREAK")
            if self.stage=="CASCADE_FORMING" and len(self.breaks)>=3 and cut-self.trap_at<=timedelta(minutes=90):
                advance("CASCADE_CONFIRMED","THIRD_DISTINCT_LOWER_FARSH_BREAK")
            # Reclaim of last broken wall for two verified closes invalidates current bearish context.
            self.recovery=self.recovery+1 if c>self.breaks[-1]["wall"] and spot>self.breaks[-1]["wall"] else 0
            if self.recovery>=2:
                advance("CASCADE_EXHAUSTED","TWO_CLOSES_ABOVE_LAST_BROKEN_FARSH")
            elif self.stage in ("BULL_TRAP","BEARISH_TRANSITION","CASCADE_FORMING") and cut-self.trap_at>timedelta(minutes=90):
                advance("CASCADE_EXHAUSTED","FORMATION_DEADLINE_EXPIRED")
        return dict(time=cut.isoformat(),available_at=available.isoformat(),stage=self.stage,spot=spot,close=c,
            opening=self.opening,peak=self.peak,cricket=direction,net_oi=net if num(net) else None,
            net_delta9=delta,net_declining_2of3=falling,trap_wall=self.trap_wall,
            broken_walls=[dict(x) for x in self.breaks],active_bearish=self.stage in ACTIVE)
