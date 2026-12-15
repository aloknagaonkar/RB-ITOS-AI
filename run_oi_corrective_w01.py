#!/usr/bin/env python3
"""W01: original warmups, causal 15:14 cutoff. Research only; original controls unchanged."""
import ast, inspect, json, csv, hashlib
from pathlib import Path
from datetime import datetime
from decimal import Decimal as D
import run_oi_extended_primary as p
import run_oi_extended_primary_hybrid as h
import run_oi_extended_timeframe_challengers as t
import run_oi_extended_rsi_integration as r

CONTROL=set(p.ds.CONTROL); VALIDATION=set(p.ds.VALIDATION)
ROOT=p.ROOT
STAMP=datetime.now().strftime('%Y%m%dT%H%M%S%f')
OUT=ROOT/('corrective-w01-v1-'+STAMP)

def replace_once(code,old,new):
    assert code.count(old)==1, ('SOURCE_MARKER_MISMATCH',old,code.count(old))
    return code.replace(old,new,1)

def oi_patch(code):
    code=replace_once(code,'        entry = market[j]','''        entry = market[j]
        _w01 = str(entry['time'].date()) in _w01_validation
        _cutoff = entry['time'].replace(hour=15,minute=14,second=0,microsecond=0)
        _deadline = _cutoff.replace(minute=15)
        if _w01 and entry['time'] >= _cutoff:
            rejected['W01_ENTRY_CUTOFF'] += 1
            continue''')
    code=replace_once(code,'        for m in market[j+1:]:','''        for m in market[j+1:]:
            if _w01 and m['time'] >= _deadline:
                break
            if _w01 and m['time'] > _cutoff and pending_exit_reason is None:
                pending_exit_reason = 'W01_MANDATORY_EXIT' ''')
    code=replace_once(code,'        if reason is None:\n','''        if _w01 and reason is None:
            rejected['MISSING_SESSION_CLOSE_QUOTE'] += 1
            locked_until = times[-1]
            continue

        if reason is None:
''')
    return code

def patch_loader(opt):
    original=opt.load_engine
    def load(day,folder):
        ns=original(day,folder)
        path=folder/'frozen_engine_prefix.py'
        raw=path.read_text(); node=next(n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='simulate')
        old=ast.get_source_segment(raw,node); new=oi_patch(old)
        # New output only; retain original source alongside adapted source.
        (folder/'w01_original_engine_sha256.txt').write_text(hashlib.sha256(raw.encode()).hexdigest()+'\n')
        patched=replace_once(raw,old,new);path.write_text(patched)
        ns['_w01_validation']=VALIDATION
        exec(compile(new,'<W01 OI simulator>','exec'),ns)
        return ns
    opt.load_engine=load

def partial(module):
    src=inspect.getsource(module.replay)
    src=replace_once(src,'    for at,kind,i in events:', '''    _w01 = str(times[0].date()) in _w01_validation
    _cutoff = times[0].replace(hour=15,minute=14,second=0,microsecond=0)
    _deadline = _cutoff.replace(minute=15)
    _expected_audits = sum(kind==1 and (not _w01 or at<_cutoff) for at,kind,i in events)
    if _w01:
        events = [e for e in events if e[0] < _deadline]
    for at,kind,i in events:
        if _w01 and at >= _cutoff:
            if request is not None:
                log(at,'W01_PENDING_ENTRY_CANCELLED',trade_id=request[1]['trade_id']);request=None;reset()
            if kind==0 and position is not None:
                m=market[i]
                position['flag'] |= last_quote_time is not None and (at-last_quote_time).total_seconds()>30
                last_quote_time=at
                if exit_request is None:
                    exit_request=(_cutoff,'W01_MANDATORY_EXIT')
                    log(_cutoff,'W01_EXIT_REQUEST',trade_id=position['trade_id'])
                q=quote(m,position['instrument_key']) if m['expiry']==position['expiry'] else None
                if q is None:position['flag']=True
                elif at>_cutoff or exit_request[0]<_cutoff:
                    close(at,m,q[0],exit_request[1])
            continue''')
    src=replace_once(src,'    assert len(engine.audits)==125','    assert len(engine.audits)==_expected_audits and (_w01 or len(bars) in (124,125))')
    ns=dict(vars(module));ns['_w01_validation']=VALIDATION
    exec(compile(src,'<W01 stateful controller>','exec'),ns)
    return ns['replay']

# Per-day sensitivity reference, exported from the completed VM log.
REFERENCE = {'F01 2026-10-22': ('0', 0), 'F02 2026-10-22': ('0', 0), 'F03 2026-10-22': ('0', 0), 'F04 2026-10-22': ('0', 0), 'F05 2026-10-22': ('0', 0), 'F06 2026-10-22': ('0', 0), 'F07 2026-10-22': ('0', 0), 'F08 2026-10-22': ('0', 0), 'F09 2026-10-22': ('-4529.00', 0), 'F10 2026-10-22': ('0', 0), 'F11 2026-10-22': ('0', 0), 'F12 2026-10-22': ('0', 0), 'F13 2026-10-22': ('167.00', 1), 'F14 2026-10-22': ('-1077.50', 0), 'F15 2026-10-22': ('0', 0), 'F16 2026-10-22': ('-1045.75', 0), 'F17 2026-10-22': ('176.25', 0), 'F18 2026-10-22': ('167.00', 1), 'F01 2026-10-23': ('0', 0), 'F02 2026-10-23': ('0', 0), 'F03 2026-10-23': ('0', 0), 'F04 2026-10-23': ('0', 0), 'F05 2026-10-23': ('0', 0), 'F06 2026-10-23': ('-815.0', 0), 'F07 2026-10-23': ('0', 0), 'F08 2026-10-23': ('0', 0), 'F09 2026-10-23': ('2004.25', 0), 'F10 2026-10-23': ('0', 0), 'F11 2026-10-23': ('0', 0), 'F12 2026-10-23': ('0', 0), 'F13 2026-10-23': ('-1578.00', 0), 'F14 2026-10-23': ('4194.75', 1), 'F15 2026-10-23': ('-1526.00', 0), 'F16 2026-10-23': ('-1112.50', 0), 'F17 2026-10-23': ('-2574.25', 0), 'F18 2026-10-23': ('3119.75', 0), 'F01 2026-10-26': ('-977.5', 0), 'F02 2026-10-26': ('-977.5', 0), 'F03 2026-10-26': ('-977.5', 0), 'F04 2026-10-26': ('-977.5', 0), 'F05 2026-10-26': ('-977.5', 0), 'F06 2026-10-26': ('8324.0', 0), 'F07 2026-10-26': ('-977.5', 0), 'F08 2026-10-26': ('0', 0), 'F09 2026-10-26': ('-1444.75', 0), 'F10 2026-10-26': ('-928.75', 0), 'F11 2026-10-26': ('658.75', 0), 'F12 2026-10-26': ('1724.75', 0), 'F13 2026-10-26': ('473.5', 0), 'F14 2026-10-26': ('3297.00', 0), 'F15 2026-10-26': ('-493.50', 0), 'F16 2026-10-26': ('250.00', 0), 'F17 2026-10-26': ('484.00', 0), 'F18 2026-10-26': ('-1679.00', 0), 'F01 2026-10-27': ('0', 0), 'F02 2026-10-27': ('0', 0), 'F03 2026-10-27': ('0', 0), 'F04 2026-10-27': ('0', 0), 'F05 2026-10-27': ('0', 0), 'F06 2026-10-27': ('3969.75', 0), 'F07 2026-10-27': ('0', 0), 'F08 2026-10-27': ('0', 0), 'F09 2026-10-27': ('112.0', 0), 'F10 2026-10-27': ('-1003.5', 0), 'F11 2026-10-27': ('-421.0', 0), 'F12 2026-10-27': ('-1509.75', 0), 'F13 2026-10-27': ('2825.0', 1), 'F14 2026-10-27': ('-2879.75', 0), 'F15 2026-10-27': ('-447.0', 1), 'F16 2026-10-27': ('-3498.75', 1), 'F17 2026-10-27': ('-447.0', 1), 'F18 2026-10-27': ('-6145.25', 1), 'F01 2026-10-28': ('-474.75', 0), 'F02 2026-10-28': ('795.25', 0), 'F03 2026-10-28': ('795.25', 0), 'F04 2026-10-28': ('0', 0), 'F05 2026-10-28': ('795.25', 0), 'F06 2026-10-28': ('33.25', 0), 'F07 2026-10-28': ('0', 0), 'F08 2026-10-28': ('876.50', 0), 'F09 2026-10-28': ('795.25', 0), 'F10 2026-10-28': ('366.25', 0), 'F11 2026-10-28': ('-1408.25', 0), 'F12 2026-10-28': ('-2593.00', 0), 'F13 2026-10-28': ('2034.25', 0), 'F14 2026-10-28': ('2422.75', 0), 'F15 2026-10-28': ('-3529.00', 0), 'F16 2026-10-28': ('-2298.75', 0), 'F17 2026-10-28': ('-355.25', 0), 'F18 2026-10-28': ('-4441.50', 0), 'F01 2026-11-02': ('-1154.00', 1), 'F02 2026-11-02': ('-1154.00', 1), 'F03 2026-11-02': ('1256.75', 1), 'F04 2026-11-02': ('-1032.75', 0), 'F05 2026-11-02': ('-1154.00', 1), 'F06 2026-11-02': ('-1433.50', 1), 'F07 2026-11-02': ('-1032.75', 0), 'F08 2026-11-02': ('-1059.75', 1), 'F09 2026-11-02': ('-143.25', 1), 'F10 2026-11-02': ('305.25', 1), 'F11 2026-11-02': ('3676.25', 1), 'F12 2026-11-02': ('3254.50', 1), 'F13 2026-11-02': ('380.75', 1), 'F14 2026-11-02': ('-131.75', 1), 'F15 2026-11-02': ('370.25', 1), 'F16 2026-11-02': ('-1174.25', 1), 'F17 2026-11-02': ('-894.75', 1), 'F18 2026-11-02': ('4585.50', 0), 'F01 2026-11-03': ('-3766.25', 0), 'F02 2026-11-03': ('-3766.25', 0), 'F03 2026-11-03': ('-3766.25', 0), 'F04 2026-11-03': ('-5235.25', 0), 'F05 2026-11-03': ('-2664.50', 0), 'F06 2026-11-03': ('-1619.50', 0), 'F07 2026-11-03': ('-5235.25', 0), 'F08 2026-11-03': ('-2096.50', 0), 'F09 2026-11-03': ('-3766.25', 0), 'F10 2026-11-03': ('-1432.75', 0), 'F11 2026-11-03': ('385.75', 0), 'F12 2026-11-03': ('1323.25', 0), 'F13 2026-11-03': ('-5933.25', 0), 'F14 2026-11-03': ('-2277.75', 0), 'F15 2026-11-03': ('-2225.75', 0), 'F16 2026-11-03': ('-3380.25', 0), 'F17 2026-11-03': ('-1560.25', 0), 'F18 2026-11-03': ('-4351.25', 0), 'F01 2026-11-04': ('-3867.75', 0), 'F02 2026-11-04': ('-3867.75', 0), 'F03 2026-11-04': ('-1768.25', 0), 'F04 2026-11-04': ('-2728.5', 0), 'F05 2026-11-04': ('-3867.75', 0), 'F06 2026-11-04': ('342.75', 0), 'F07 2026-11-04': ('-2728.5', 0), 'F08 2026-11-04': ('-1768.25', 0), 'F09 2026-11-04': ('-1768.25', 0), 'F10 2026-11-04': ('-1938.0', 0), 'F11 2026-11-04': ('-3959.5', 0), 'F12 2026-11-04': ('-2553.25', 0), 'F13 2026-11-04': ('-6346.00', 0), 'F14 2026-11-04': ('376.0', 0), 'F15 2026-11-04': ('-4693.25', 0), 'F16 2026-11-04': ('-3745.75', 0), 'F17 2026-11-04': ('-3745.75', 0), 'F18 2026-11-04': ('-8111.50', 0), 'F01 2026-11-05': ('5919.75', 0), 'F02 2026-11-05': ('5919.75', 0), 'F03 2026-11-05': ('4061.50', 0), 'F04 2026-11-05': ('5919.75', 0), 'F05 2026-11-05': ('5919.75', 0), 'F06 2026-11-05': ('5919.75', 0), 'F07 2026-11-05': ('5919.75', 0), 'F08 2026-11-05': ('4061.50', 0), 'F09 2026-11-05': ('4061.50', 0), 'F10 2026-11-05': ('7583.75', 0), 'F11 2026-11-05': ('5247.00', 0), 'F12 2026-11-05': ('6479.50', 0), 'F13 2026-11-05': ('6759.75', 0), 'F14 2026-11-05': ('6463.25', 0), 'F15 2026-11-05': ('5919.75', 0), 'F16 2026-11-05': ('3950.25', 0), 'F17 2026-11-05': ('2943.50', 0), 'F18 2026-11-05': ('5605.25', 0), 'F01 2026-11-06': ('1521.75', 0), 'F02 2026-11-06': ('1521.75', 0), 'F03 2026-11-06': ('4679.75', 0), 'F04 2026-11-06': ('0', 0), 'F05 2026-11-06': ('1521.75', 0), 'F06 2026-11-06': ('1864.50', 0), 'F07 2026-11-06': ('0', 0), 'F08 2026-11-06': ('1864.50', 0), 'F09 2026-11-06': ('4679.75', 0), 'F10 2026-11-06': ('961.00', 0), 'F11 2026-11-06': ('1689.75', 0), 'F12 2026-11-06': ('1324.75', 0), 'F13 2026-11-06': ('-1372.50', 0), 'F14 2026-11-06': ('8327.00', 1), 'F15 2026-11-06': ('-1878.00', 1), 'F16 2026-11-06': ('462.00', 1), 'F17 2026-11-06': ('1558.00', 1), 'F18 2026-11-06': ('2529.00', 1), 'F01 2026-11-09': ('-233.25', 0), 'F02 2026-11-09': ('-233.25', 0), 'F03 2026-11-09': ('-1444.75', 0), 'F04 2026-11-09': ('-233.25', 0), 'F05 2026-11-09': ('10.5', 0), 'F06 2026-11-09': ('959.5', 0), 'F07 2026-11-09': ('-233.25', 0), 'F08 2026-11-09': ('-1444.75', 0), 'F09 2026-11-09': ('-3008.25', 0), 'F10 2026-11-09': ('-1.75', 0), 'F11 2026-11-09': ('2326.75', 0), 'F12 2026-11-09': ('-2222.75', 0), 'F13 2026-11-09': ('129.00', 0), 'F14 2026-11-09': ('8435.75', 0), 'F15 2026-11-09': ('1386.75', 0), 'F16 2026-11-09': ('-11791.25', 0), 'F17 2026-11-09': ('-2697.00', 0), 'F18 2026-11-09': ('-6618.25', 0), 'F01 2026-11-11': ('896.00', 0), 'F02 2026-11-11': ('1551.75', 0), 'F03 2026-11-11': ('896.00', 0), 'F04 2026-11-11': ('0', 0), 'F05 2026-11-11': ('1551.75', 0), 'F06 2026-11-11': ('0', 0), 'F07 2026-11-11': ('0', 0), 'F08 2026-11-11': ('697.75', 0), 'F09 2026-11-11': ('1208.75', 1), 'F10 2026-11-11': ('697.75', 0), 'F11 2026-11-11': ('-685.0', 0), 'F12 2026-11-11': ('-1714.5', 0), 'F13 2026-11-11': ('-3582.75', 1), 'F14 2026-11-11': ('1057.75', 0), 'F15 2026-11-11': ('105.5', 0), 'F16 2026-11-11': ('454.00', 1), 'F17 2026-11-11': ('-40.00', 1), 'F18 2026-11-11': ('-5428.75', 1), 'F01 2026-11-12': ('465.5', 0), 'F02 2026-11-12': ('465.5', 0), 'F03 2026-11-12': ('1570.5', 0), 'F04 2026-11-12': ('465.5', 0), 'F05 2026-11-12': ('465.5', 0), 'F06 2026-11-12': ('0', 0), 'F07 2026-11-12': ('465.5', 0), 'F08 2026-11-12': ('0', 0), 'F09 2026-11-12': ('1570.5', 0), 'F10 2026-11-12': ('1291.0', 0), 'F11 2026-11-12': ('465.5', 0), 'F12 2026-11-12': ('756.25', 0), 'F13 2026-11-12': ('2820.75', 0), 'F14 2026-11-12': ('-612.00', 0), 'F15 2026-11-12': ('1285.25', 0), 'F16 2026-11-12': ('1441.25', 0), 'F17 2026-11-12': ('-62.75', 0), 'F18 2026-11-12': ('1546.75', 0), 'F01 2026-11-20': ('2414.50', 0), 'F02 2026-11-20': ('3171.00', 0), 'F03 2026-11-20': ('1433.75', 0), 'F04 2026-11-20': ('3579.75', 0), 'F05 2026-11-20': ('3171.00', 0), 'F06 2026-11-20': ('3060.50', 0), 'F07 2026-11-20': ('3579.75', 0), 'F08 2026-11-20': ('2304.00', 0), 'F09 2026-11-20': ('1433.75', 0), 'F10 2026-11-20': ('2801.25', 0), 'F11 2026-11-20': ('2436.5', 0), 'F12 2026-11-20': ('2509.50', 0), 'F13 2026-11-20': ('-1086.75', 0), 'F14 2026-11-20': ('-5567.50', 0), 'F15 2026-11-20': ('-2680.00', 1), 'F16 2026-11-20': ('3239.25', 1), 'F17 2026-11-20': ('-2099.75', 1), 'F18 2026-11-20': ('-1773.25', 1), 'F01 2026-11-23': ('8045.00', 1), 'F02 2026-11-23': ('8045.00', 1), 'F03 2026-11-23': ('8044.25', 0), 'F04 2026-11-23': ('8541.50', 1), 'F05 2026-11-23': ('2757.25', 1), 'F06 2026-11-23': ('4299.50', 1), 'F07 2026-11-23': ('8541.50', 1), 'F08 2026-11-23': ('4854.5', 0), 'F09 2026-11-23': ('7075.50', 1), 'F10 2026-11-23': ('6818.25', 1), 'F11 2026-11-23': ('5351.0', 0), 'F12 2026-11-23': ('7360.25', 0), 'F13 2026-11-23': ('8892.25', 1), 'F14 2026-11-23': ('5376.00', 1), 'F15 2026-11-23': ('9629.25', 0), 'F16 2026-11-23': ('-263.50', 1), 'F17 2026-11-23': ('87.5', 0), 'F18 2026-11-23': ('-333.50', 1), 'F01 2026-11-25': ('547.50', 0), 'F02 2026-11-25': ('547.50', 0), 'F03 2026-11-25': ('2126.25', 0), 'F04 2026-11-25': ('0', 0), 'F05 2026-11-25': ('547.50', 0), 'F06 2026-11-25': ('0', 0), 'F07 2026-11-25': ('0', 0), 'F08 2026-11-25': ('2126.25', 0), 'F09 2026-11-25': ('1971.75', 0), 'F10 2026-11-25': ('547.50', 0), 'F11 2026-11-25': ('124.25', 0), 'F12 2026-11-25': ('728.75', 0), 'F13 2026-11-25': ('3017.25', 1), 'F14 2026-11-25': ('5589.75', 0), 'F15 2026-11-25': ('1802.75', 0), 'F16 2026-11-25': ('4707.5', 0), 'F17 2026-11-25': ('5260.75', 0), 'F18 2026-11-25': ('5081.00', 1), 'F01 2026-11-26': ('290.75', 0), 'F02 2026-11-26': ('-613.5', 0), 'F03 2026-11-26': ('-690.00', 0), 'F04 2026-11-26': ('0', 0), 'F05 2026-11-26': ('-613.5', 0), 'F06 2026-11-26': ('-980.75', 0), 'F07 2026-11-26': ('0', 0), 'F08 2026-11-26': ('-690.00', 0), 'F09 2026-11-26': ('-1235.25', 0), 'F10 2026-11-26': ('290.75', 0), 'F11 2026-11-26': ('580.00', 0), 'F12 2026-11-26': ('1721.50', 0), 'F13 2026-11-26': ('437.50', 0), 'F14 2026-11-26': ('-2813.0', 0), 'F15 2026-11-26': ('1006.50', 1), 'F16 2026-11-26': ('-109.0', 1), 'F17 2026-11-26': ('102.25', 1), 'F18 2026-11-26': ('437.50', 0), 'F01 2026-11-30': ('-3004.0', 0), 'F02 2026-11-30': ('-3004.0', 0), 'F03 2026-11-30': ('-4036.75', 0), 'F04 2026-11-30': ('-2033.0', 0), 'F05 2026-11-30': ('-3004.0', 0), 'F06 2026-11-30': ('-3276.25', 0), 'F07 2026-11-30': ('-2033.0', 0), 'F08 2026-11-30': ('-3276.25', 0), 'F09 2026-11-30': ('-4036.75', 0), 'F10 2026-11-30': ('-2383.25', 0), 'F11 2026-11-30': ('-3165.75', 0), 'F12 2026-11-30': ('1528.75', 0), 'F13 2026-11-30': ('-4354.50', 0), 'F14 2026-11-30': ('-3630.50', 0), 'F15 2026-11-30': ('-2502.75', 0), 'F16 2026-11-30': ('-1684.50', 0), 'F17 2026-11-30': ('-3494.00', 0), 'F18 2026-11-30': ('-2907.50', 0), 'F01 2026-12-02': ('0', 0), 'F02 2026-12-02': ('0', 0), 'F03 2026-12-02': ('897.75', 0), 'F04 2026-12-02': ('0', 0), 'F05 2026-12-02': ('0', 0), 'F06 2026-12-02': ('0', 0), 'F07 2026-12-02': ('0', 0), 'F08 2026-12-02': ('0', 0), 'F09 2026-12-02': ('541.00', 0), 'F10 2026-12-02': ('1135.0', 0), 'F11 2026-12-02': ('1109.0', 0), 'F12 2026-12-02': ('1206.5', 0), 'F13 2026-12-02': ('-1244.25', 1), 'F14 2026-12-02': ('-1490.25', 0), 'F15 2026-12-02': ('2071.75', 0), 'F16 2026-12-02': ('-153.75', 0), 'F17 2026-12-02': ('437.75', 0), 'F18 2026-12-02': ('-1244.25', 1), 'F01 2026-12-04': ('-699.75', 0), 'F02 2026-12-04': ('-699.75', 0), 'F03 2026-12-04': ('281.00', 0), 'F04 2026-12-04': ('2795.75', 0), 'F05 2026-12-04': ('-699.75', 0), 'F06 2026-12-04': ('-2728.50', 1), 'F07 2026-12-04': ('2795.75', 0), 'F08 2026-12-04': ('2795.75', 0), 'F09 2026-12-04': ('-1319.75', 0), 'F10 2026-12-04': ('892.75', 0), 'F11 2026-12-04': ('2418.75', 0), 'F12 2026-12-04': ('862.50', 0), 'F13 2026-12-04': ('-1497.75', 1), 'F14 2026-12-04': ('-3862.00', 0), 'F15 2026-12-04': ('-699.75', 0), 'F16 2026-12-04': ('-2406.75', 0), 'F17 2026-12-04': ('-999.5', 0), 'F18 2026-12-04': ('-749.50', 1)}

def read(path):
    with path.open() as f:return list(csv.DictReader(f))

def main():
    OUT.mkdir(); print('W01_OUTPUT',OUT,flush=True)
    seen=set()
    for mod in (p,h,t,r):
        if id(mod.opt) not in seen:
            patch_loader(mod.opt);seen.add(id(mod.opt))
    r.partial_replay=partial
    folders=[]
    for module,old,tag in [(p,'extended-primary-v1-','primary'),(h,'extended-primary-hybrid-v1-','hybrid'),(t,'extended-timeframe-challengers-v1-','timeframe'),(r,'extended-rsi-integration-v1-','rsi')]:
        # Redirect existing stage main to isolated subfolders, retaining its original control gates.
        code=inspect.getsource(module.main)
        code=replace_once(code,repr(old),repr('corrective-w01-v1-'+STAMP+'-'+tag+'-'))
        prefix='corrective-w01-v1-'+STAMP+'-'+tag+'-'
        exec(compile(code,'<W01 stage '+tag+'>','exec'),vars(module))
        module.main()
        found=list(ROOT.glob(prefix+'*'));assert len(found)==1,found
        folders.append(found[0]); print('W01_STAGE_COMPLETE',tag,found[0],flush=True)
    daily=[];trades=[];decisions=[];parity=[]
    for folder in folders:
        daily+=read(folder/'daily.csv');trades+=read(folder/'trades.csv');decisions+=read(folder/'decisions.csv');parity+=read(folder/'control_parity.csv')
    assert len(parity)==90 and all(x['passed']=='True' for x in parity)
    dd=[x for x in daily if x['cohort']=='validation'];tt=[x for x in trades if x['cohort']=='validation']
    assert len(dd)==360 and len({(x['test_id'],x['date']) for x in dd})==360
    for x in tt:
        e=p.dt(x['entry_time']);z=p.dt(x['exit_time']);assert e.strftime('%H:%M')<'15:14' and z.strftime('%H:%M')<'15:15',(x['test_id'],x['date'],e,z)
        assert x['exit_reason']!='SESSION_END_MARK',x
    comparisons=[];ranked=[]
    for x in dd:
        key=x['test_id']+' '+x['date'];ref=REFERENCE[key];actual=D(x['modelled_net_pnl']);delta=actual-D(ref[0]);comparisons.append(dict(test_id=x['test_id'],date=x['date'],reference=ref[0],actual=str(actual),delta=str(delta),unresolved=x['unresolved']))
        if delta or int(x['unresolved']):print('W01_DIFFERENCE',json.dumps(comparisons[-1]),flush=True)
    for fid in sorted({x['test_id'] for x in dd}):
        rows=[x for x in dd if x['test_id']==fid];fills=sorted([x for x in tt if x['test_id']==fid],key=lambda x:p.dt(x['exit_time']))
        # CSV values are strings; metrics computed explicitly with Decimal.
        net=peak=drawdown=D(0);wins=0
        for x in fills:
            n=D(x['gross_pnl'])-100;net+=n;wins+=n>0;peak=max(peak,net);drawdown=max(drawdown,peak-net)
        assert net==sum(D(x['modelled_net_pnl']) for x in rows)
        item=dict(test_id=fid,net=str(net),drawdown=str(drawdown),recovery=float(net/drawdown) if drawdown else None,trades=len(fills),net_wins=wins,forced=sum(x['exit_reason']=='W01_MANDATORY_EXIT' for x in fills),unresolved=sum(int(x['unresolved']) for x in rows))
        ranked.append(item);print('W01_RANK',json.dumps(item),flush=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('control_parity',parity),('sensitivity_comparison',comparisons),('ranked',ranked)]:p.opt.write(OUT/(name+'.csv'),rows)
    p.dump(OUT/'rules.json',dict(stage='W01',warmup='ORIGINAL',validation_cutoff='15:14',deadline='15:15 exclusive',controls='unchanged full day',stage_folders=list(map(str,folders)),limitations='Recorded bid/ask, not actual fills; original pre-cutoff semantics retained; prior pending exit reason retained; warmup uncorrected.'))
    print('W01_COMPLETE validation 360/360 controls 90/90 sensitivity_matches',sum(D(x['delta'])==0 and not int(x['unresolved']) for x in comparisons),'/360 unresolved',sum(x['unresolved'] for x in ranked),flush=True)
if __name__=='__main__':main()
