"""Pure BODY60 Normal entry filtering. Old native offers are preserved."""
from copy import deepcopy
from datetime import datetime,timedelta
from math import isfinite
OLD='Old Hilega in-zone'
VARIANTS=('BASELINE','BODY60_ALL_ENTRIES','BODY60_ZONE_FOLLOWUP')
PAIRS=(('EMA10_HIGH_EMA30_LOW','ema10_high','ema30_low'),('EMA10_LOW_EMA30_HIGH','ema10_low','ema30_high'))

def strength(f,side,adverse_limit):
 values=[f.get(k) for k in ('open','high','low','close')]
 valid=all(isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) for v in values)
 if not valid:return dict(passed=False,checks={'valid_candle':False},body_pct=None,adverse_wick_pct=None)
 o,h,l,c=values;span=h-l;body=abs(c-o);up=h-max(o,c);lo=min(o,c)-l
 valid=h>l and l<=min(o,c)<=max(o,c)<=h
 adverse=up if side=='CE' else lo
 checks=dict(valid_candle=valid,directional_colour=c>o if side=='CE' else c<o,
  body_at_least_60pct=valid and body+1e-8>=.6*span,each_wick_at_most_body=max(up,lo)<=body+1e-8,
  adverse_wick_limit=valid and adverse<=adverse_limit*span+1e-8)
 return dict(passed=all(checks.values()),checks=checks,body_pct=100*body/span if valid else None,adverse_wick_pct=100*adverse/span if valid else None)

def zone_geometry(f,side):
 levels=[f.get(k) for _,a,b in PAIRS for k in (a,b)]
 ready=all(isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) for v in levels)
 if not ready:return dict(ready=False,inside=[],crossed=[])
 inside=[];crossed=[]
 for name,a,b in PAIRS:
  low,high=sorted((f[a],f[b]))
  if low<=f['close']<=high:inside.append(name)
  touches=f['low']<=high and f['high']>=low
  beyond=f['close']>high if side=='CE' else f['close']<low
  if touches and beyond:crossed.append(name)
 return dict(ready=True,inside=inside,crossed=crossed)

def reject(ev,reason):
 ev=deepcopy(ev);route=ev.get('selected_route')
 if route:
  ev['eligible_routes'][route]=False
  ev['route_checks'][route][reason]=False
  ev['route_blockers'][route].append(reason)
 ev['selected_route']=None;ev['blockers'].append(reason)
 return ev

def body_filter(engine,frame,side,ev,filter_old=True):
 ev=deepcopy(ev);route=ev.get('selected_route')
 if route is None:return ev
 if route==OLD and not filter_old:return ev
 old=route==OLD
 quality=strength(frame,side,.30 if old else .20)
 original=frame
 if old:
  offer=engine.offers.get(side) or {};origin=engine.zone_frames.get(offer.get('setup_time'))
  if origin is None:raise ValueError('OLD_ORIGINAL_SETUP_MISSING')
  original=origin
 signal_quality=strength(original,side,.30 if old else .20)
 ev['policy_strength60']=dict(signal=signal_quality,confirmation=quality)
 if not signal_quality['passed']:return reject(ev,'POLICY_SIGNAL_BODY60_OR_WICK_FAILED')
 if not quality['passed']:return reject(ev,'POLICY_CONFIRMATION_BODY60_OR_WICK_FAILED')
 return ev

def filtered_engine(base,followup,filter_old=True):
 class Filtered(base):
  def __init__(self,*args,**kwargs):
   super().__init__(*args,**kwargs);self.policy_pending={};self.policy_prepared={};self.policy_origins={}
  def prepare_old(self,bar,frame,entry_block_reason):
   super().prepare_old(bar,frame,entry_block_reason)
   now=datetime.fromisoformat(frame['start'])+timedelta(minutes=3)
   prepared={};new_pending={};origins={}
   for side in ('CE','PE'):
    ev=body_filter(self,frame,side,super().evaluate_entry(frame,side),filter_old=filter_old)
    geo=zone_geometry(frame,side);pending=self.policy_pending.get(side) if followup else None
    audit=dict(phase='DIRECT',zones=geo,setup_start=None,setup_end=None,followup_start=None,breakout_pass=None)
    # A pending clearance expires after precisely the next completed 3m candle.
    if pending:
     setup=pending['frame'];expected=datetime.fromisoformat(setup['start'])+timedelta(minutes=3)
     correct_time=datetime.fromisoformat(frame['start'])==expected
     beyond=frame['close']>setup['high'] if side=='CE' else frame['close']<setup['low']
     quality=strength(frame,side,.20)
     route=pending['route']
     route_ok=bool(ev.get('eligible_routes',{}).get(route))
     confirmed=correct_time and beyond and quality['passed'] and geo['ready'] and not geo['inside'] and route_ok and not entry_block_reason
     audit.update(phase='FOLLOWUP_CONFIRMED' if confirmed else 'FOLLOWUP_FAILED_CANCELLED',setup_start=setup['start'],setup_end=expected.isoformat(),followup_start=frame['start'],breakout_pass=beyond,followup_strength=quality,original_route=route)
     if confirmed:
      ev=deepcopy(ev);ev['selected_route']=route;origins[side]=deepcopy(setup)
      ev['policy_zone_followup']=audit;prepared[side]=ev;continue
     if ev.get('selected_route'):ev=reject(ev,'POLICY_ZONE_FOLLOWUP_FAILED')
     else:ev['blockers'].append('POLICY_ZONE_FOLLOWUP_FAILED')
     # No replacement/re-arming on the failed follow-up candle. A later bar can start a new setup.
     ev['policy_zone_followup']=audit;prepared[side]=ev;continue
    route=ev.get('selected_route')
    if followup and geo['ready'] and geo['crossed'] and not geo['inside'] and route and not entry_block_reason:
     # Only outside-zone current-route offers can clear the zones. Old in-zone rules retain their own confirmation.
     if route==OLD:raise ValueError('OLD_ROUTE_OUTSIDE_ZONE_INVARIANT')
     new_pending[side]=dict(frame=deepcopy(frame),route=route)
     audit.update(phase='WAITING_FOR_NEXT_CANDLE',setup_start=frame['start'],setup_end=now.isoformat(),original_route=route)
     ev=reject(ev,'POLICY_ZONE_CLEARANCE_REQUIRES_FOLLOWUP')
    ev['policy_zone_followup']=audit;prepared[side]=ev
   self.policy_pending=new_pending;self.policy_prepared=prepared;self.policy_origins=origins
  def evaluate_entry(self,frame,side):
   return deepcopy(self.policy_prepared[side])
  def advance(self,bar,minutes,entry_block_reason=None):
   result=super().advance(bar,minutes,entry_block_reason)
   if self.active and any(e['event']=='ENTRY' for e in result['events']):
    side=self.active['side'];origin=self.policy_origins.get(side)
    if origin:
     self.active.update(entry_frame=deepcopy(origin),entry_candle_start=origin['start'],policy_zone_clearance=deepcopy(origin),policy_followup=deepcopy(result['frame']))
   return result
 return Filtered

def make_classes(original_module):
 return dict(BASELINE=original_module.Engine,BODY60_ALL_ENTRIES=filtered_engine(original_module.Engine,False),BODY60_ZONE_FOLLOWUP=filtered_engine(original_module.Engine,True))

