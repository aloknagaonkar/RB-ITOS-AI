#!/usr/bin/env python3
from __future__ import annotations
import json, math, sqlite3, sys
from datetime import datetime, date, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from market_lab import nifty_three_strike_oi_service_v1 as svc

IST = ZoneInfo("Asia/Kolkata")
LOT_SIZE = 65
OUT_DIR = ROOT / "data/live-observation/nifty-three-strike-oi"
JSON_OUT = OUT_DIR / "backtest_trade_ledger_v2.json"

VARIANTS = [
    ("baseline", "0. Baseline (Current Rules)", "Solid positive baseline"),
    ("no_bullish_1", "1. Block BULLISH (1) Only", "Cuts weak CE drifts"),
    ("breakouts_4_6", "2. Breakouts Require 4 or 6", "Highest total points & P&L"),
    ("strict_1415", "3. Block BULLISH (1) + 14:15 Cutoff", "Highest Profit Factor & fewer late trades"),
    ("be_trail_25", "4. Breakouts 4/6 + 25pt BE Trail", "Locks breakeven after +25pt favorable move"),
    ("strict_body_close", "5. Strict Wall Body Close (4/6 + 14:00 + OHLC)", "Confirmed OHLC body close (60.6% all / 65.2% recent win)"),
    ("finalized_row_e", "6. Finalized Row E (<=20p + PCR + OHLC)", "71.9% Win · 3.15 PF · No Trail / +25p Scale-Out"),
]

def allow_variant(vid, now_ist, setup, sig_dir, sig_score):
    if vid == "no_bullish_1":
        return not (sig_dir == "BULLISH" and sig_score == 1)
    if vid in ("breakouts_4_6", "be_trail_25"):
        return (sig_score in (4, 6)) if "Toot" in setup else True
    if vid == "strict_1415":
        return (not (sig_dir == "BULLISH" and sig_score == 1)) and now_ist <= time(14, 15)
    return True

def load_ohlc_map():
    ohlc = {}
    for f in sorted((ROOT / "data/historical-evidence/hilega-3m-warmup-verified-v1").glob("*.json")):
        doc = json.loads(f.read_text())
        ohlc[doc["session_date"]] = {c["timestamp"][11:16]: c for c in doc.get("candles", [])}
    for f in (ROOT / "data/live-observation/hilega-candle-input-v1").glob("*.json"):
        try:
            doc = json.loads(f.read_text())
            if doc.get("instrument_key") != "NSE_INDEX|Nifty 50": continue
            for row in ((doc.get("response") or {}).get("data") or {}).get("candles", []):
                ohlc.setdefault(row[0][:10], {})[row[0][11:16]] = {"open": float(row[1]), "high": float(row[2]), "low": float(row[3]), "close": float(row[4])}
        except Exception: pass
    return ohlc
OHLC_MAP = load_ohlc_map()

def get_option_ltp(snapshot, strike, side):
    _, strikes = svc.unpack(snapshot)
    row = strikes.get(strike)
    return row.get("call_ltp" if side == "CE" else "put_ltp") if row else None

def build_evidence(row):
    comm = row["market_commentary"]
    return {
        "observed_at": row["observed_at"], "expiry": row["expiry"], "locked_base": row["base"],
        "locked_strikes": [{"strike": s["strike"], "call_chg": s.get("call_chg"), "put_chg": s.get("put_chg"), "verdict": s.get("verdict")} for s in row.get("selected", [])],
        "spot": row["spot"], "pcr": round(row["pcr"], 3) if row.get("pcr") is not None else None,
        "net_3strike_diff": row.get("difference"), "change_in_diff": row.get("change"),
        "cricket_score": row.get("cricket_score"),
        "tactical_support": svc.wall_at(row, "support"), "tactical_resistance": svc.wall_at(row, "resistance"),
        "gate_1_level": comm.get("gate_1_level"), "gate_2_signal": comm.get("gate_2_signal"), "gate_3_oi_reaction": comm.get("gate_3_oi_reaction"),
    }

def update_open_trade(ot, obs_rec, obs_snap, slot_dt):
    tick_spot, _ = svc.unpack(obs_snap)
    tick_ist = obs_rec.astimezone(IST)
    bull = ot["side"] == "CE"
    fav = (tick_spot - ot["entry_spot"]) if bull else (ot["entry_spot"] - tick_spot)
    if fav > ot["mfe_spot_pts"]:
        ot["mfe_spot_pts"] = round(fav, 2)
        ot["mfe_spot_time"] = tick_ist.strftime("%H:%M:%S")
        ot["minutes_to_peak_mfe"] = round((tick_ist - ot["_entry_dt"]).total_seconds() / 60.0, 1)
        c_itm = get_option_ltp(obs_snap, ot["itm_strike"], ot["side"])
        if c_itm is not None:
            ot["mfe_itm_ltp"] = round(c_itm, 2)
            ot["mfe_itm_pnl"] = round((c_itm - ot["itm_entry_ltp"]) * LOT_SIZE, 2)
    if fav >= 25.0 and ot["first_25pt_hit_time"] is None:
        ot["first_25pt_hit_time"] = tick_ist.strftime("%H:%M:%S")
        if ot.get("vid") == "be_trail_25":
            ot["stop_loss_spot"] = ot["entry_spot"]
            ot["be_armed"] = True
    if -fav > ot["mae_spot_pts"]:
        ot["mae_spot_pts"] = round(-fav, 2)
    end_t = (tick_spot >= ot["target_spot"]) if bull else (tick_spot <= ot["target_spot"])
    end_s = (tick_spot <= ot["stop_loss_spot"]) if bull else (tick_spot >= ot["stop_loss_spot"])
    if end_t or end_s or tick_ist.time() >= time(15, 15):
        rsn = "TARGET" if end_t else ("STOP_LOSS" if end_s else "EOD_1515")
        i_ex = get_option_ltp(obs_snap, ot["itm_strike"], ot["side"]) or ot["itm_entry_ltp"]
        a_ex = get_option_ltp(obs_snap, ot["atm_strike"], ot["side"]) or ot["atm_entry_ltp"]
        ot.update(exit_time=tick_ist.strftime("%H:%M:%S"), duration_mins=round((tick_ist - ot["_entry_dt"]).total_seconds() / 60.0, 1), exit_spot=round(tick_spot, 2), exit_reason=rsn, spot_pts=round(fav, 2), itm_exit_ltp=round(i_ex, 2), atm_exit_ltp=round(a_ex, 2), itm_pnl=round((i_ex - ot["itm_entry_ltp"]) * LOT_SIZE, 2), atm_pnl=round((a_ex - ot["atm_entry_ltp"]) * LOT_SIZE, 2))
        ot.pop("_entry_dt", None)
        return True
    return False

def run_backtest():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{ROOT / 'data/lab.db'}?mode=ro", uri=True)
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT session_date FROM observations ORDER BY session_date ASC")
    dates = [r[0] for r in cur.fetchall()]
    all_trades = {v[0]: [] for v in VARIANTS}
    t_cnt = {v[0]: 0 for v in VARIANTS}
    signals, s_cnt, sess_cnt = [], 0, 0

    for day_str in dates:
        d = date.fromisoformat(day_str)
        cur.execute("SELECT id, recorded_at, snapshot FROM observations WHERE session_date = ? ORDER BY id ASC", (day_str,))
        raw = [(oid, svc.stamp(r), json.loads(s)) for oid, r, s in cur.fetchall()]
        raw = [(o, r, s) for o, r, s in raw if s.get("provider") == "upstox" and s.get("underlying") == svc.UNDERLYING and s.get("expiry", "") >= day_str]
        if not raw: continue
        exp = sorted({s["expiry"] for _, _, s in raw})[0]
        obs = [(o, r, s) for o, r, s in raw if s["expiry"] == exp]
        sess_cnt += 1
        if day_str not in OHLC_MAP:
            bkt = {}
            for _, r_dt, s_obj in obs:
                dt_i = r_dt.astimezone(IST)
                k3 = f"{dt_i.hour:02d}:{(dt_i.minute // 3) * 3:02d}"
                sp_v = float(s_obj["spot"])
                bar = bkt.setdefault(k3, {"open": sp_v, "high": sp_v, "low": sp_v, "close": sp_v})
                bar["high"] = max(bar["high"], sp_v); bar["low"] = min(bar["low"], sp_v); bar["close"] = sp_v
            OHLC_MAP[day_str] = bkt
        rows, base, open_t, act_s, idx = [], None, {v[0]: None for v in VARIANTS}, [], 0
        slot = datetime.combine(d, time(9, 15), tzinfo=IST)
        end = datetime.combine(d, time(15, 27), tzinfo=IST)
        while slot <= end:
            cut = slot.astimezone(timezone.utc)
            best = None
            while idx < len(obs) and obs[idx][1] <= cut:
                best = obs[idx]
                for vid, ot in list(open_t.items()):
                    if ot and update_open_trade(ot, obs[idx][1], obs[idx][2], slot):
                        all_trades[vid].append(ot); open_t[vid] = None
                idx += 1
            if best and (cut - svc.stamp(best[2]["received_at"])).total_seconds() <= svc.MAX_AGE:
                if base is None:
                    base = int(math.floor(svc.unpack(best[2])[0] / 100.0) * 100)
                row = svc.make_row(best[2], best[0], cut, base, rows)
                rows.append(row)
                spot, n_ist = row["spot"], slot.time()
                cwin = f"{(slot - timedelta(minutes=3)):%H:%M}-{slot:%H:%M} IST"
                for se in act_s:
                    fav = (spot - se["signal_spot"]) if se["direction"] == "BULLISH" else (se["signal_spot"] - spot)
                    if fav > se["post_signal_mfe_pts"]:
                        se["post_signal_mfe_pts"], se["post_signal_mfe_time"], se["mins_to_signal_mfe"] = round(fav, 2), slot.strftime("%H:%M"), int((slot - se["_dt"]).total_seconds() // 60)
                if row.get("signal"):
                    s_cnt += 1
                    ri, ra = row["recommendations"]["ITM"], row["recommendations"]["ATM"]
                    sname = ri["reason"].split(":")[0].strip()
                    for vid, _, _ in VARIANTS:
                        if vid == "finalized_row_e":
                            c_bar = OHLC_MAP.get(day_str, {}).get(cwin[:5])
                            s_dir, s_sc = row["signal"]["direction"], row["signal"]["score"]
                            b_ok = bool(c_bar and ((c_bar["close"] > c_bar["open"]) if s_dir == "BULLISH" else (c_bar["close"] < c_bar["open"])))
                            w_ref = svc.wall_at(row, "support" if s_dir == "BULLISH" else "resistance")
                            d_ok = bool(w_ref and (w_ref.get("distance") or 999) <= 20.0)
                            p_v = row.get("pcr")
                            p_ok = True if p_v is None else ((p_v >= 0.90) if s_dir == "BULLISH" else (p_v <= 1.15))
                            ok = (sname in ("Farsh Bounce", "Chhat Rejection")) and (s_sc in (1, 4, 6)) and (n_ist <= time(14, 0)) and b_ok and d_ok and p_ok
                        elif vid == "strict_body_close":
                            c_bar = OHLC_MAP.get(day_str, {}).get(cwin[:5])
                            s_dir, s_sc = row["signal"]["direction"], row["signal"]["score"]
                            b_ok = bool(c_bar and ((c_bar["close"] > c_bar["open"]) if s_dir == "BULLISH" else (c_bar["close"] < c_bar["open"])))
                            if b_ok and sname == "Chhat Tooti":
                                rw = svc.wall_at(row, "resistance")
                                b_ok = bool(rw and c_bar["close"] > rw["strike"])
                            elif b_ok and sname == "Farsh Toota":
                                sw = svc.wall_at(row, "support")
                                b_ok = bool(sw and c_bar["close"] < sw["strike"])
                            ok = (s_sc in (4, 6)) and (n_ist <= time(14, 0)) and b_ok
                        else:
                            ok = allow_variant(vid, n_ist, sname, row["signal"]["direction"], row["signal"]["score"])
                        ent = open_t[vid] is None and n_ist < time(15, 0) and ok and ri["action"] in ("BUY CALL (CE)", "BUY PUT (PE)") and ri["ltp"] and ri["ltp"] > 0
                        tid = None
                        if ent:
                            t_cnt[vid] += 1; tid = f"{day_str}-T{t_cnt[vid]:03d}"
                            open_t[vid] = {"vid": vid, "trade_id": tid, "signal_id": f"{day_str}-S{s_cnt:03d}", "session_date": day_str, "expiry": exp, "signal_candle_window": cwin, "entry_time": slot.strftime("%H:%M:%S"), "_entry_dt": slot, "side": ri["side"], "setup": sname, "signal_label": row["signal"]["label"], "entry_spot": round(spot, 2), "stop_loss_spot": round(ri["stop"], 2), "target_spot": round(ri["target"], 2), "itm_strike": ri["strike"], "atm_strike": ra["strike"], "itm_entry_ltp": round(ri["ltp"], 2), "atm_entry_ltp": round(ra["ltp"] or ri["ltp"], 2), "mfe_spot_pts": 0.0, "mfe_spot_time": slot.strftime("%H:%M:%S"), "minutes_to_peak_mfe": 0.0, "first_25pt_hit_time": None, "mfe_itm_ltp": round(ri["ltp"], 2), "mfe_itm_pnl": 0.0, "mae_spot_pts": 0.0, "trigger_evidence": build_evidence(row)}
                        if vid == "baseline":
                            why = None if ent else ("Already in open trade" if open_t["baseline"] else ri["reason"])
                            se = {"signal_id": f"{day_str}-S{s_cnt:03d}", "session_date": day_str, "signal_time": slot.strftime("%H:%M"), "signal_candle_window": cwin, "_dt": slot, "direction": row["signal"]["direction"], "signal_label": row["signal"]["label"], "cricket_score": row["cricket_score"], "signal_spot": round(spot, 2), "trade_invoked": ent, "trade_id": tid, "blocked_reason": why, "post_signal_mfe_pts": 0.0, "post_signal_mfe_time": slot.strftime("%H:%M"), "mins_to_signal_mfe": 0}
                            act_s.append(se); signals.append(se)
            slot += timedelta(minutes=3)
        for se in act_s: se.pop("_dt", None)
    conn.close()

    sums = []
    for vid, vlab, vtak in VARIANTS:
        vt = all_trades[vid]
        w = [t for t in vt if t["itm_pnl"] > 0]; l = [t for t in vt if t["itm_pnl"] <= 0]
        gw, gl = sum(t["itm_pnl"] for t in w), abs(sum(t["itm_pnl"] for t in l))
        sums.append({"id": vid, "label": vlab, "takeaway": vtak, "total_trades": len(vt), "wins": len(w), "losses": len(l), "win_rate_pct": round(100.0*len(w)/len(vt), 1) if vt else 0.0, "profit_factor": round(gw/gl, 2) if gl > 0 else 99.0, "net_spot_pts": round(sum(t["spot_pts"] for t in vt), 1), "avg_mfe_spot_pts": round(sum(t["mfe_spot_pts"] for t in vt)/len(vt), 1) if vt else 0.0, "avg_mins_to_peak_mfe": round(sum(t["minutes_to_peak_mfe"] for t in vt)/len(vt), 1) if vt else 0.0, "net_itm_pnl": round(sum(t["itm_pnl"] for t in vt), 0), "net_atm_pnl": round(sum(t["atm_pnl"] for t in vt), 0)})
    res = {"model": "NIFTY_THREE_STRIKE_OI_BACKTEST_LEDGER_V2", "generated_at": datetime.now(IST).isoformat(), "lot_size": LOT_SIZE, "sessions_count": sess_cnt, "variant_summaries": sums, "trades_by_variant": all_trades, "signals": signals}
    JSON_OUT.write_text(json.dumps(res, indent=2))
    return res

if __name__ == "__main__":
    res = run_backtest()
    print(f"SAVED_LEDGER_V2: {JSON_OUT} ({JSON_OUT.stat().st_size:,} bytes) | Sessions: {res['sessions_count']} | Signals: {len(res['signals'])}\n")
    for v in res["variant_summaries"]:
        print(f"{v['label']:36s} | {v['total_trades']:3d} trades | Win: {v['win_rate_pct']:5.1f}% | PF: {v['profit_factor']:.2f} | Avg MFE: +{v['avg_mfe_spot_pts']:.1f} pts ({v['avg_mins_to_peak_mfe']:.0f}m) | ITM P&L: Rs {v['net_itm_pnl']:+9,.0f}")
