"""Versioned production policy shared by native decisions and historical replay."""
from copy import deepcopy
from .combined_base import Engine as CombinedEngine,bar_object
from .entry_routes import route_engine,NORMAL,OLD
from .entry_filters import filtered_engine
from .zone_clearance import followup_engine
from .reference import evaluate_entry as reference_entry

_NORMAL=filtered_engine(route_engine(CombinedEngine,(NORMAL,)),False,filter_old=False)
_COMBINED=filtered_engine(route_engine(CombinedEngine,(NORMAL,OLD)),False,filter_old=False)
_NORMAL_FOLLOW=followup_engine(_NORMAL,reference_entry)
_LIVE=followup_engine(_COMBINED,reference_entry,True)

class PersistedConfirmation:
    CONFIGURATION='LIVE'
    def clear_pending(self):
        super().clear_pending()
        for name in ('pending','prepared','origins','policy_pending','policy_prepared','policy_origins'):
            if hasattr(self,name):setattr(self,name,{})
    def snapshot(self):
        state=deepcopy(super().snapshot())
        state.update(configuration=self.CONFIGURATION,clearance_pending=deepcopy(getattr(self,'pending',{})))
        return state
    @classmethod
    def restore(cls,state):
        if state.get('configuration')!=cls.CONFIGURATION or 'clearance_pending' not in state:
            raise ValueError('POLICY_SNAPSHOT_CONFIGURATION_MISMATCH')
        result=super().restore(deepcopy(state))
        # Replay only recorded old-policy frames to restore native references and clearance state.
        if getattr(result,'pending',{})!=state['clearance_pending']:
            raise ValueError('CLEARANCE_SNAPSHOT_RECONSTRUCTION_MISMATCH')
        return result

class Engine(PersistedConfirmation,_LIVE):
    CONFIGURATION='LIVE'
class NormalOnlyEngine(PersistedConfirmation,_NORMAL):
    CONFIGURATION='NORMAL_BODY60'
class NormalFollowupEngine(PersistedConfirmation,_NORMAL_FOLLOW):
    CONFIGURATION='NORMAL_BODY60_FOLLOWUP'
ENGINES={'LIVE':Engine,'NORMAL_BODY60':NormalOnlyEngine,'NORMAL_BODY60_FOLLOWUP':NormalFollowupEngine}
def engine_for(configuration):
    try:return ENGINES[configuration]
    except KeyError:raise ValueError('UNKNOWN_REPLAY_CONFIGURATION') from None
