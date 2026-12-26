#!/usr/bin/env python3
"""Read-only historical backtest & MFE/MAE trade evidence generator for NIFTY Three-Strike OI."""
from __future__ import annotations
import csv, json, math, sqlite3, sys
from datetime import datetime, date, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from market_lab import nifty_three_strike_oi_service_v1 as svc

IST = ZoneInfo("Asia/Kolkata")
LOT_SIZE = 65
OUT_DIR = ROOT / "data/live-observation/nifty-three-strike-oi"
JSON_OUT = OUT_DIR / "backtest_trade_ledger_v1.json"
CSV_OUT = OUT_DIR / "backtest_trade_ledger_v1.csv"


def get_option_ltp(snapshot: dict, strike: float | int, side: str) -> float | None:
    _, strikes = svc.unpack(snapshot)
    row = strikes.get(strike)
    return row.get("call_ltp" if side == "CE" else "put_ltp") if row else None


def build_trigger_evidence(row: dict, mode: str = "ITM") -> dict:
    comm = row["market_commentary"] if mode == "ITM" else row["market_commentary_atm"]
    return {
        "observed_at": row["observed_at"],
        "observation_id": row["observation_id"],
        "expiry": row["expiry"],
        "locked_base": row["base"],
        "locked_strikes": [
            {"strike": s["strike"], "call_chg": s.get("call_chg"), "put_chg": s.get("put_chg"), "verdict": s.get("verdict")}
            for s in row.get("selected", [])
        ],
        "spot": row["spot"],
        "pcr": round(row["pcr"], 3) if row.get("pcr") is not None else None,
        "net_3strike_diff": row.get("difference"),
        "change_in_diff": row.get("change"),
        "cricket_score": row.get("cricket_score"),
        "signal": row.get("signal"),
        "tactical_support": svc.wall_at(row, "support"),
        "tactical_resistance": svc.wall_at(row, "resistance"),
        "gate_1_level": comm.get("gate_1_level"),
        "gate_2_signal": comm.get("gate_2_signal"),
        "gate_3_oi_reaction": comm.get("gate_3_oi_reaction"),
        "market_bias": row.get("market_bias"),
        "outlook_ahead": row.get("outlook_ahead"),
    }


def run_backtest() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{ROOT / 'data/lab.db'}?mode=ro", uri=True)
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT session_date FROM observations ORDER BY session_date ASC")
    dates = [r[0] for r in cur.fetchall()]
    all_trades, daily_sessions, trade_counter = [], [], 0

    for day_str in dates:
        d = date.fromisoformat(day_str)
        cur.execute("SELECT id, recorded_at, snapshot FROM observations WHERE session_date = ? ORDER BY id ASC", (day_str,))
        raw_obs = []
        for oid, rec_at, snap_json in cur.fetchall():
            snap = json.loads(snap_json)
            if snap.get("provider") == "upstox" and snap.get("underlying") == svc.UNDERLYING and snap.get("expiry", "") >= day_str:
                raw_obs.append((oid, svc.stamp(rec_at), snap))
        if not raw_obs:
            continue
        expiries = sorted({s["expiry"] for _, _, s in raw_obs if s["expiry"] >= day_str})
        if not expiries:
            continue
        target_expiry = expiries[0]
        day_obs = [(oid, rec, s) for oid, rec, s in raw_obs if s["expiry"] == target_expiry]

        rows, base, open_trade, day_trades, idx, n_obs = [], None, None, [], 0, len(day_obs)
        slot_dt = datetime.combine(d, time(9, 15), tzinfo=IST)
        end_dt = datetime.combine(d, time(15, 27), tzinfo=IST)

        while slot_dt <= end_dt:
            cutoff_utc = slot_dt.astimezone(timezone.utc)
            best = None
            while idx < n_obs and day_obs[idx][1] <= cutoff_utc:
                best = day_obs[idx]
                idx += 1
            if best is not None:
                oid, rec, snap = best
                if (cutoff_utc - svc.stamp(snap["received_at"])).total_seconds() <= svc.MAX_AGE:
                    if base is None:
                        open_spot, _ = svc.unpack(snap)
                        base = int(math.floor(open_spot / 100.0) * 100)
                    row = svc.make_row(snap, oid, cutoff_utc, base, rows)
                    rows.append(row)
                    spot, now_ist = row["spot"], slot_dt.time()

                    if open_trade is not None:
                        bull = open_trade["side"] == "CE"
                        fav_pts = (spot - open_trade["entry_spot"]) if bull else (open_trade["entry_spot"] - spot)
                        adv_pts = -fav_pts
                        cur_itm = get_option_ltp(snap, open_trade["itm_strike"], open_trade["side"])
                        cur_atm = get_option_ltp(snap, open_trade["atm_strike"], open_trade["side"])

                        if fav_pts > open_trade["mfe_spot_pts"]:
                            open_trade["mfe_spot_pts"] = round(fav_pts, 2)
                            open_trade["mfe_spot_time"] = slot_dt.strftime("%H:%M")
                            if cur_itm is not None:
                                open_trade["mfe_itm_ltp"] = round(cur_itm, 2)
                                open_trade["mfe_itm_pnl"] = round((cur_itm - open_trade["itm_entry_ltp"]) * LOT_SIZE, 2)
                        if adv_pts > open_trade["mae_spot_pts"]:
                            open_trade["mae_spot_pts"] = round(adv_pts, 2)
                            open_trade["mae_spot_time"] = slot_dt.strftime("%H:%M")

                        hit_target = (spot >= open_trade["target_spot"]) if bull else (spot <= open_trade["target_spot"])
                        hit_stop = (spot <= open_trade["stop_loss_spot"]) if bull else (spot >= open_trade["stop_loss_spot"])
                        if hit_target or hit_stop or now_ist >= time(15, 15):
                            exit_reason = "TARGET" if hit_target else ("STOP_LOSS" if hit_stop else "EOD_1515")
                            itm_exit = cur_itm if cur_itm is not None else open_trade["itm_entry_ltp"]
                            atm_exit = cur_atm if cur_atm is not None else open_trade["atm_entry_ltp"]
                            open_trade.update(
                                exit_time=slot_dt.strftime("%H:%M"),
                                duration_mins=int((slot_dt - open_trade["_entry_dt"]).total_seconds() // 60),
                                exit_spot=round(spot, 2), exit_reason=exit_reason, spot_pts=round(fav_pts, 2),
                                itm_exit_ltp=round(itm_exit, 2), atm_exit_ltp=round(atm_exit, 2),
                                itm_pnl=round((itm_exit - open_trade["itm_entry_ltp"]) * LOT_SIZE, 2),
                                atm_pnl=round((atm_exit - open_trade["atm_entry_ltp"]) * LOT_SIZE, 2),
                            )
                            open_trade.pop("_entry_dt", None)
                            day_trades.append(open_trade)
                            open_trade = None

                    if open_trade is None and now_ist < time(15, 0):
                        rec_itm, rec_atm = row["recommendations"]["ITM"], row["recommendations"]["ATM"]
                        if rec_itm["action"] in ("BUY CALL (CE)", "BUY PUT (PE)") and rec_itm["ltp"] and rec_itm["ltp"] > 0:
                            trade_counter += 1
                            setup_name = rec_itm["reason"].split(":")[0].strip()
                            sig_score = row["signal"]["score"] if row.get("signal") else 0
                            sig_dir = row["signal"]["direction"] if row.get("signal") else ""
                            open_trade = {
                                "trade_id": f"{day_str}-T{trade_counter:03d}", "session_date": day_str,
                                "expiry": target_expiry, "entry_time": slot_dt.strftime("%H:%M"), "_entry_dt": slot_dt,
                                "side": rec_itm["side"], "setup": setup_name,
                                "signal_label": row["signal"]["label"] if row.get("signal") else "UNKNOWN",
                                "strict_filter_pass": (sig_score in (4, 6) if "Toot" in setup_name else True) and not (sig_dir == "BULLISH" and sig_score == 1) and now_ist <= time(14, 15),
                                "entry_spot": round(spot, 2), "stop_loss_spot": round(rec_itm["stop"], 2), "target_spot": round(rec_itm["target"], 2),
                                "itm_strike": rec_itm["strike"], "atm_strike": rec_atm["strike"],
                                "itm_entry_ltp": round(rec_itm["ltp"], 2), "atm_entry_ltp": round(rec_atm["ltp"] or rec_itm["ltp"], 2),
                                "mfe_spot_pts": 0.0, "mfe_spot_time": slot_dt.strftime("%H:%M"),
                                "mfe_itm_ltp": round(rec_itm["ltp"], 2), "mfe_itm_pnl": 0.0,
                                "mae_spot_pts": 0.0, "mae_spot_time": slot_dt.strftime("%H:%M"),
                                "trigger_evidence": build_trigger_evidence(row, "ITM"),
                            }
            slot_dt += timedelta(minutes=3)

        all_trades.extend(day_trades)
        daily_sessions.append({
            "session_date": day_str, "expiry": target_expiry, "locked_base_strike": base,
            "trades_count": len(day_trades), "wins": sum(1 for t in day_trades if t["itm_pnl"] > 0),
            "losses": sum(1 for t in day_trades if t["itm_pnl"] <= 0),
            "net_spot_pts": round(sum(t["spot_pts"] for t in day_trades), 2),
            "net_itm_pnl": round(sum(t["itm_pnl"] for t in day_trades), 2),
        })

    conn.close()
    ledger = {"model": "NIFTY_THREE_STRIKE_OI_BACKTEST_LEDGER_V1", "generated_at": datetime.now(IST).isoformat(), "lot_size": LOT_SIZE, "sessions_count": len(daily_sessions), "total_trades": len(all_trades), "daily_sessions": daily_sessions, "trades": all_trades}
    JSON_OUT.write_text(json.dumps(ledger, indent=2))
    with CSV_OUT.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["trade_id", "session_date", "entry_time", "exit_time", "side", "setup", "signal_label", "strict_filter_pass", "entry_spot", "exit_spot", "spot_pts", "mfe_spot_pts", "mfe_spot_time", "mae_spot_pts", "itm_strike", "itm_entry_ltp", "itm_exit_ltp", "mfe_itm_ltp", "itm_pnl", "mfe_itm_pnl", "exit_reason"])
        for t in all_trades:
            w.writerow([t[k] for k in ["trade_id", "session_date", "entry_time", "exit_time", "side", "setup", "signal_label", "strict_filter_pass", "entry_spot", "exit_spot", "spot_pts", "mfe_spot_pts", "mfe_spot_time", "mae_spot_pts", "itm_strike", "itm_entry_ltp", "itm_exit_ltp", "mfe_itm_ltp", "itm_pnl", "mfe_itm_pnl", "exit_reason"]])
    return ledger


if __name__ == "__main__":
    res = run_backtest()
    trades = res["trades"]
    print(f"SAVED_JSON: {JSON_OUT} ({JSON_OUT.stat().st_size:,} bytes)")
    print(f"SAVED_CSV : {CSV_OUT} ({CSV_OUT.stat().st_size:,} bytes)")
    print(f"TOTAL_SESSIONS: {res['sessions_count']} | TOTAL_TRADES: {len(trades)}")
    if trades:
        print(f"AVG_MFE_SPOT: +{sum(t['mfe_spot_pts'] for t in trades)/len(trades):.1f} pts | AVG_MAE_SPOT: -{sum(t['mae_spot_pts'] for t in trades)/len(trades):.1f} pts")
        r25 = sum(1 for t in trades if t["mfe_spot_pts"] >= 25.0)
        r40 = sum(1 for t in trades if t["mfe_spot_pts"] >= 40.0)
        print(f"REACHED_>=25_PTS_FAVORABLE: {r25}/{len(trades)} ({100*r25/len(trades):.1f}%)")
        print(f"REACHED_>=40_PTS_FAVORABLE: {r40}/{len(trades)} ({100*r40/len(trades):.1f}%)")
