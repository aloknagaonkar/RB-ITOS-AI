"""BODY60 route-isolation research. Entry gates and owned exits remain unchanged."""
from copy import deepcopy
from .entry_filters import filtered_engine
NORMAL='Normal Route'
OLD='Old Hilega in-zone'
BYPASS='WMA_bypass'
ALLOWED={
 'BODY60_BASELINE':(NORMAL,OLD,BYPASS),
 'NORMAL_ONLY':(NORMAL,),
 'NORMAL_PLUS_OLD':(NORMAL,OLD),
 'NORMAL_PLUS_WMA_BYPASS':(NORMAL,BYPASS),
}
VARIANTS=tuple(ALLOWED)

def filter_routes(evaluation,allowed):
 ev=deepcopy(evaluation);original=ev.get('selected_route')
 ev['policy_route_before_filter']=original;ev['policy_allowed_routes']=list(allowed)
 ev['policy_route_filter_pass']=original is None or original in allowed
 for route in ev.get('eligible_routes',{}):
  if route not in allowed:
   ev['eligible_routes'][route]=False
   ev['route_checks'][route]['policy_route_enabled']=False
   if 'POLICY_ROUTE_DISABLED' not in ev['route_blockers'][route]:ev['route_blockers'][route].append('POLICY_ROUTE_DISABLED')
 if original is not None and original not in allowed:
  ev['selected_route']=None;ev['blockers'].append('POLICY_ROUTE_DISABLED:'+original)
 # Normal Route remains enabled in every variant. No inside-zone fallback or
 # route substitution is invented when an old-route offer is disabled.
 return ev

def route_engine(base,allowed):
 class Engine(base):
  def evaluate_entry(self,frame,side):return filter_routes(super().evaluate_entry(frame,side),allowed)
 return Engine

def make_classes(original_module):
 base=filtered_engine(original_module.Engine,False)
 return {name:base if name=='BODY60_BASELINE' else route_engine(base,allowed) for name,allowed in ALLOWED.items()}

