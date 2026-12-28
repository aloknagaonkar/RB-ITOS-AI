"""Display recorded entry and exit ownership without recomputing decisions."""
from .previous_v1.native_inspection import inspection as previous_inspection

def inspection(a):
    version=a.get('strategy_version') or next((c.get('strategy_version') for c in a.get('checks',[]) if c.get('strategy_version')),'')
    if version==V15_VERSION:return _v15_inspection(a)
    if '1.3.0' not in version and '1.4.0' not in version:return previous_inspection(a)
    out=[]
    def add(label,result,value,requirement,explanation=''):
        out.append(dict(label=label,status='INFO' if result is None else 'PASS' if result else 'FAIL',value=str(value),requirement=requirement,explanation=explanation))
    add('Active strategy',None,'Combined Hilega — Route-owned exits','Current routes outside zones; old Hilega 3.0.2 inside zones')
    current=[c for c in a.get('checks',[]) if not c.get('current_entry_checks_not_applicable')]
    if current and '1.4.0' not in version:out+=previous_inspection(dict(a,checks=current,exit_validation=None))[1:]
    for c in a.get('checks',[]):
        old=c.get('old_hilega_in_zone')
        if not old:continue
        prefix=c['direction']+' · Old Hilega · '
        add(prefix+'Zone selector',True,old['zones'],'Setup and confirmation closes must both be in an EMA zone')
        add(prefix+'Current RSI/body gates',None,'Not applicable','Old route uses its original setup/follow-up rules')
        evidence=old.get('audit') or {};f=evidence.get('old_frame') or {}
        add(prefix+'RSI9 / EMA3 / WMA21',None,f"{f.get('rsi9')} / {f.get('ema3_rsi')} / {f.get('wma21_rsi')}",'EMA3 and WMA21 calculated on RSI9')
        add(prefix+'Price EMA10',None,f"close {f.get('close')}; EMA10 {f.get('ema10')}; previous {f.get('previous_ema10')}",'Directional close and EMA10 slope')
        for check in evidence.get('checks',[]):
            if check.get('direction')!=c['direction']:continue
            add(prefix+'Two-of-three strength/gap',check.get('strength_gap_pass'),check.get('strength_gap_pass_count'),'At least2: positive gap, WMA strength>=0.75, expansion','; '.join(check.get('reasons') or []))
        for event in evidence.get('policy_events',[]):
            if event.get('direction')!=c['direction']:continue
            add(prefix+event.get('event','setup'),event.get('passed'),event.get('signal_time') or event.get('time'),'Original Hilega 3.0.2 setup/follow-up checks','; '.join(event.get('reasons') or []))
        add(prefix+'Entry decision',c['status']=='ENTRY',c['status'],'One owner; route qualification does not itself mean a new position','; '.join(c.get('reasons') or []))
    v=a.get('exit_validation')
    if v and v.get('exit_policy_owner')=='OLD_HILEGA_3_0_2':
        add('Exit policy owner',None,'OLD_HILEGA_3_0_2','Fixed at entry; current RSI5/midpoint exits do not apply')
        for key,rule in (
            ('old_rsi_opposite_wma','RSI9 opposite WMA21'),('old_ema_opposite_wma','EMA3(RSI9) opposite WMA21'),
            ('old_wma40_pass','Old PE additionally requires WMA21>40; not required for CE'),
            ('old_structural_exit','Both indicators opposite WMA; old PE WMA40 gate'),
            ('old_confirmed_bullish_exit','Original old PE confirmed-bullish exception')):
            add('Old exit · '+key,v.get(key),v.get(key),rule)
        add('Old exit decision',None,v.get('action'),'Own structural exit / original PE exception / session end15:30')
    elif v:
        out+=previous_inspection(dict(a,checks=[],exit_validation=v))[1:]
        add('Exit policy owner',None,'CURRENT_RSI_1_1','Current RSI/midpoint/all-three/opposite/session exits')
    if '1.4.0' in version:
        add('Active policy',None,'Normal BODY60 + zone follow-up + old directional confirmation','WMA bypass disabled; route-owned exits retained')
        for c in a.get('checks',[]):
            prefix=c.get('direction','')+' · '
            if not c.get('old_hilega_in_zone'):
                f=c.get('frame') or {}
                add(prefix+'Normal RSI/price evidence',None,f"close {f.get('close')}; RSI5 {f.get('rsi5')}; RSI9 {f.get('rsi9')}; WMA21 {f.get('wma21_rsi9')}",'At least2 directional RSI thresholds, WMA50 and EMA30 price gate')
                for key,passed in (c.get('route_checks',{}).get('Normal Route') or {}).items():
                    add(prefix+'Normal gate · '+key,passed if isinstance(passed,bool) else None,passed,'Recorded entry gate result')
                add(prefix+'Entry decision',c.get('status')=='ENTRY',c.get('status'),'One owner and all applicable gates; '+'; '.join(c.get('reasons') or []))
            quality=c.get('policy_strength60') or {}
            for role,q in quality.items():
                for key,passed in (q.get('checks') or {}).items():add(prefix+role+' · '+key,passed,q.get('body_pct'),'Normal signal body>=60%; original Normal wick limits')
            clearance=c.get('policy_zone_followup') or {}
            if clearance:
                add(prefix+'Zone clearance state',None,clearance.get('phase'),'Confirmation required only after qualifying zone clearance')
                for key,passed in (clearance.get('checks') or {}).items():add(prefix+'Follow-up · '+key,passed,passed,'Next completed directional candle closes beyond original high/low; directional wick<=body')
            if c.get('old_hilega_in_zone'):
                add(prefix+'Old price confirmation',None,'Waived','Colour, RSI direction, native setup/WMA and zone checks remain')
    return out

V15_VERSION='rsi-two-route-1.5.0-3m-entry-window-symmetric-old'

def _v15_inspection(a):
    """Render V1.5 evidence only; no rule evaluation, inference or mutation."""
    out=[]
    def add(label,result,value,requirement,explanation=''):
        out.append(dict(label=label,status='PASS' if result is True else 'FAIL' if result is False else 'INFO',
                        value=str(value) if value is not None else 'Not recorded',requirement=requirement,explanation=explanation))
    def reasons(c):
        return '; '.join(map(str,c.get('reasons') or c.get('blockers') or []))
    gate_labels={
        'valid_candle':'Valid OHLC; positive range',
        'body_at_least_60pct':'Normal signal body >=60% of range',
        'upper_wick_not_above_body':'Upper wick <= body',
        'lower_wick_not_above_body':'Lower wick <= body',
        'each_wick_at_most_body':'Each wick <= body',
        'adverse_wick_at_most_20pct':'CE upper / PE lower wick <=20% of range',
        'adverse_wick_limit':'Recorded Normal signal adverse wick limit',
        'adverse_wick_at_most_body':'Directional adverse wick <= body (follow-up)',
        'directional_colour':'CE green / PE red',
        'next_completed_candle':'Immediate next completed 3-minute candle',
        'close_beyond_signal':'CE close > original high / PE close < original low',
        'outside_both_zones':'Close outside both EMA zones',
        'normal_route_gates':'Recorded Normal route qualification',
        'entry_not_blocked':'No recorded entry block',
        'entry_window_open':'New entries 09:30 <= IST <14:00; exits unaffected',
    }
    def quality(prefix,q):
        for key,val in (q.get('checks') or {}).items():
            actual=(q.get('body_pct') if key.startswith('body_at_least_') else
                q.get('adverse_wick_pct') if key=='adverse_wick_limit' else
                q.get('adverse_wick_points') if key=='adverse_wick_at_most_body' else val)
            add(prefix+key,val,actual,gate_labels.get(key,'Recorded gate; no inferred meaning'))
    add('Active strategy',None,'HILEGA V1.5.0','Normal BODY60 + zone follow-up; old in-zone route; route-owned exits')
    for c in a.get('checks') or []:
        prefix=str(c.get('direction') or c.get('side') or 'Direction')+' · '
        old=c.get('old_hilega_in_zone') or {}
        if 'entry_window_open' in c:
            add(prefix+'New entry window',c['entry_window_open'],c['entry_window_open'],gate_labels['entry_window_open'])
        if old:
            add(prefix+'Old in-zone selector',old.get('confirmed'),old.get('zones'),'Recorded old-route confirmation within EMA zones')
            add(prefix+'Normal BODY60 / RSI gates',None,'Not applicable','Old route owns its entry checks')
            evidence=old.get('audit') or {};f=evidence.get('old_frame') or {}
            add(prefix+'Old RSI9 / EMA3 / WMA21',None,f"{f.get('rsi9')} / {f.get('ema3_rsi')} / {f.get('wma21_rsi')}",'Recorded old-route evidence')
            for check in evidence.get('checks') or []:
                if check.get('direction')!=c.get('direction'):continue
                add(prefix+'Old strength/gap votes',check.get('strength_gap_pass'),check.get('strength_gap_pass_count'),'Recorded original-route votes',reasons(check))
            for event in evidence.get('policy_events') or []:
                if event.get('direction')!=c.get('direction'):continue
                add(prefix+'Old '+str(event.get('event','setup')),event.get('passed'),event.get('signal_time') or event.get('time'),'Recorded old-route setup/follow-up evidence',reasons(event))
        elif not c.get('current_entry_checks_not_applicable'):
            f=c.get('frame') or {}
            add(prefix+'Normal price / RSI',None,f"close {f.get('close')}; RSI5 {f.get('rsi5')}; RSI9 {f.get('rsi9')}; WMA21 {f.get('wma21_rsi9')}",'Recorded price and directional RSI evidence')
            for key,val in (c.get('checks') or {}).items():
                add(prefix+'Normal gate · '+key,val,val,gate_labels.get(key,'Recorded entry gate'))
            q=c.get('moderate_entry_strength') or {}
            quality(prefix+'Normal body · ',q)
            for role,q in (c.get('policy_strength60') or {}).items():
                quality(prefix+str(role)+' · ',q)
        for route,gates in (c.get('route_checks') or {}).items():
            for key,val in (gates or {}).items():
                add(prefix+route+' · '+key,val,val,gate_labels.get(key,'Recorded route gate'))
        follow=c.get('policy_zone_followup') or {}
        if follow:
            add(prefix+'Zone clearance state',None,follow.get('phase'),'Only the next completed candle can confirm a pending Normal clearance')
            for key,val in (follow.get('checks') or {}).items():
                add(prefix+'Follow-up · '+key,val,val,gate_labels.get(key,'Recorded follow-up gate'))
            quality(prefix+'Follow-up quality · ',follow.get('followup_strength') or {})
        add(prefix+'Entry decision',c.get('status')=='ENTRY' if c.get('status') is not None else None,c.get('status'),'Recorded decision, not a new calculated signal',reasons(c))
    v=a.get('exit_validation') or {}
    if v:
        add('Exit policy owner',None,v.get('exit_policy_owner'),'Route ownership fixed at entry')
        for key,val in v.items():
            if isinstance(val,bool):
                add('Exit · '+key,val,val,'Recorded exit evidence')
        for key in ('signal_midpoint','old_rsi9','old_ema3_rsi','old_wma21_rsi','action'):
            if key in v:add('Exit · '+key,None,v[key],'Recorded exit evidence')
    return out
