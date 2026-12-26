"""Normal-only BODY60 control versus directional-wick zone follow-up."""
from copy import deepcopy
from datetime import datetime,timedelta
from importlib import import_module
from math import isfinite
from .entry_filters import filtered_engine,strength,zone_geometry,reject
from .entry_routes import NORMAL,OLD,filter_routes,route_engine
VARIANTS=('NORMAL_ONLY','NORMAL_ZONE_FOLLOWUP_WICK')
ALLOWED={n:(NORMAL,) for n in VARIANTS}

def followup_wick(f,side):
 values=[f.get(k) for k in ('open','high','low','close')]
 if not all(isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) for v in values):
  return dict(passed=False,checks={'valid_candle':False},body_pct=None,adverse_wick_pct=None)
 o,h,l,c=values;body=abs(c-o);span=h-l
 valid=h>l and l<=min(o,c)<=max(o,c)<=h
 adverse=h-max(o,c) if side=='CE' else min(o,c)-l
 checks=dict(valid_candle=valid,directional_colour=c>o if side=='CE' else c<o,adverse_wick_at_most_body=adverse<=body+1e-8)
 return dict(passed=all(checks.values()),checks=checks,body_points=body,adverse_wick_points=adverse,body_pct=100*body/span if valid else None,adverse_wick_pct=100*adverse/span if valid else None)

def followup_engine(base,reference_entry,allow_old=False):
 class Followup(base):
  def __init__(self,*args,**kwargs):
   super().__init__(*args,**kwargs);self.pending={};self.prepared={};self.origins={}
  def prepare_old(self,bar,frame,entry_block_reason):
   super().prepare_old(bar,frame,entry_block_reason)
   prepared={};new_pending={};origins={}
   for side in ('CE','PE'):
    pending=self.pending.get(side);geo=zone_geometry(frame,side)
    audit=dict(phase='DIRECT',zones=geo,setup_start=None,setup_end=None,followup_start=None,breakout_pass=None)
    if pending:
     setup=pending['frame'];expected=datetime.fromisoformat(setup['start'])+timedelta(minutes=3)
     ev=filter_routes(reference_entry(frame,side),(NORMAL,));quality=followup_wick(frame,side)
     beyond=frame['close']>setup['high'] if side=='CE' else frame['close']<setup['low']
     checks=dict(next_completed_candle=datetime.fromisoformat(frame['start'])==expected,
      close_beyond_signal=beyond,**quality['checks'],outside_both_zones=geo['ready'] and not geo['inside'],
      normal_route_gates=ev.get('selected_route')==NORMAL,entry_not_blocked=not entry_block_reason)
     confirmed=all(checks.values())
     ev['policy_strength60']=dict(signal=strength(setup,side,.20),confirmation=quality)
     audit.update(phase='FOLLOWUP_CONFIRMED' if confirmed else 'FOLLOWUP_FAILED_CANCELLED',setup_start=setup['start'],setup_end=expected.isoformat(),followup_start=frame['start'],breakout_pass=beyond,checks=checks,followup_strength=quality)
     if allow_old:
      native=deepcopy(super().evaluate_entry(frame,side))
      if native.get('selected_route')==OLD:
       # A failed Normal confirmation must not suppress independently confirmed old in-zone offers.
       native['policy_zone_followup']=dict(audit,phase='OLD_NATIVE_IN_ZONE',normal_followup_cancelled=True)
       prepared[side]=native;continue
     if confirmed:
      origins[side]=deepcopy(setup);ev['route_checks'][NORMAL].update(checks)
     else:
      for key,passed in checks.items():
       if not passed:ev=reject(ev,'POLICY_FOLLOWUP_FAILED:'+key)
     # The immediate follow-up is consumed even on failure; no re-arming on this bar.
    else:
     ev=deepcopy(super().evaluate_entry(frame,side))
     if ev.get('selected_route')==NORMAL and geo['ready'] and geo['crossed'] and not geo['inside'] and not entry_block_reason:
      new_pending[side]=dict(frame=deepcopy(frame))
      audit.update(phase='WAITING_FOR_NEXT_CANDLE',setup_start=frame['start'],setup_end=(datetime.fromisoformat(frame['start'])+timedelta(minutes=3)).isoformat())
      ev=reject(ev,'POLICY_ZONE_CLEARANCE_REQUIRES_FOLLOWUP')
    ev['policy_zone_followup']=audit;prepared[side]=ev
   self.pending=new_pending;self.prepared=prepared;self.origins=origins
  def evaluate_entry(self,frame,side):return deepcopy(self.prepared[side])
  def advance(self,bar,minutes,entry_block_reason=None):
   result=super().advance(bar,minutes,entry_block_reason)
   if self.active and any(e['event']=='ENTRY' for e in result['events']):
    origin=self.origins.get(self.active['side'])
    if origin:
     # Preserve the clearance signal for midpoint exits and original-signal audit.
     self.active.update(entry_frame=deepcopy(origin),entry_candle_start=origin['start'],policy_zone_clearance=deepcopy(origin),policy_followup=deepcopy(result['frame']))
   return result
 return Followup

def make_classes(original_module):
 masked=route_engine(original_module.Engine,(NORMAL,))
 baseline=filtered_engine(masked,False)
 reference=import_module(original_module.__package__+'.reference')
 return dict(NORMAL_ONLY=baseline,NORMAL_ZONE_FOLLOWUP_WICK=followup_engine(baseline,reference.evaluate_entry))

