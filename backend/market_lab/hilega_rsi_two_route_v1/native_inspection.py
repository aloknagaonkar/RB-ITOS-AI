"""Display recorded entry and exit ownership without recomputing decisions."""
from .previous_v1.native_inspection import inspection as previous_inspection

def inspection(a):
    version=a.get('strategy_version') or next((c.get('strategy_version') for c in a.get('checks',[]) if c.get('strategy_version')),'')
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
