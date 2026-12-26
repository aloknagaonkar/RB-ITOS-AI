from copy import deepcopy
import copy
ROUTE="Old Hilega in-zone"
def route_exit_decision(active,frame,old_context,current_checks,midpoint_exit,reversal,closing):
    """Exit owner is fixed by entry route, never by the current EMA zone."""
    if active is None:return dict(exit=False,reasons=[],checks={})
    old_owned=active.get('route_id')=='OLD_HILEGA_IN_ZONE' or active.get('route_name')==ROUTE
    owner='OLD_HILEGA_3_0_2' if old_owned else 'CURRENT_RSI_1_1'
    if not old_owned:
        passed=closing or reversal or midpoint_exit or current_checks['all_three_exit'] or current_checks['momentum_exit']
        reasons=['SESSION_END_1530'] if closing else ['QUALIFIED_OPPOSITE_ENTRY'] if reversal else ['SIGNAL_MIDPOINT_AND_RSI5_RSI9'] if midpoint_exit else ['ALL_THREE_MOMENTUM_WMA_PRICE'] if current_checks['all_three_exit'] else ['RSI5_RSI9_MOMENTUM'] if current_checks['momentum_exit'] else []
        return dict(exit=bool(passed),reasons=reasons,checks=dict(exit_policy_owner=owner))
    old_frame=old_context.get('frame') or {}
    rsi,ema,wma=(old_frame.get(k) for k in ('rsi9','ema3_rsi','wma21_rsi'))
    import math
    ready=all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (rsi,ema,wma))
    bull=active['side']=='CE'
    rsi_opposite=ready and (rsi<wma if bull else rsi>wma)
    ema_opposite=ready and (ema<wma if bull else ema>wma)
    wma40_pass=ready and (bull or wma>40)
    structural=bool(rsi_opposite and ema_opposite and wma40_pass)
    # Preserve the original asymmetry: only old PE has the confirmed bullish exception.
    bullish_exception=not bull and old_context.get('fully_confirmed_old_bullish') is True
    passed=bool(closing or structural or bullish_exception)
    reasons=['SESSION_END_1530'] if closing else ['OLD_HILEGA_BOTH_RSI9_EMA3_OPPOSITE_WMA21'] if structural else ['OLD_HILEGA_FULLY_CONFIRMED_OPPOSITE_BULLISH'] if bullish_exception else []
    checks=dict(exit_policy_owner=owner,old_indicators_ready=ready,old_rsi9=rsi,old_ema3_rsi=ema,old_wma21_rsi=wma,
        old_rsi_opposite_wma=rsi_opposite,old_ema_opposite_wma=ema_opposite,old_wma40_pass=wma40_pass,
        old_structural_exit=structural,old_confirmed_bullish_exit=bullish_exception,
        ignored_current_checks=copy.deepcopy(current_checks),momentum_exit=False,all_three_exit=False,
        signal_midpoint_rsi_confirmed_exit=False,opposite_entry_exit=bullish_exception,
        normal_exit_pass=structural,current_exit_rules_ignored=True)
    return dict(exit=passed,reasons=reasons,checks=checks)

