#!/usr/bin/env python3
import json, sqlite3, sys
from pathlib import Path
from datetime import datetime, time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from market_lab import nifty_three_strike_oi_service_v1 as svc

IST = ZoneInfo("Asia/Kolkata")
LOT = 65
ledger = json.load(open(ROOT / "data/live-observation/nifty-three-strike-oi/backtest_trade_ledger_v2.json"))
base = ledger["trades_by_variant"]["baseline"]

candles_by_day = {}
for f in sorted((ROOT / "data/historical-evidence/hilega-3m-warmup-verified-v1").glob("*.json")):
    doc = json.loads(f.read_text())
    candles_by_day[doc["session_date"]] = {c["timestamp"][11:16]: c for c in doc.get("candles", [])}
for f in (ROOT / "data/live-observation/hilega-candle-input-v1").glob("*.json"):
    try:
        doc = json.loads(f.read_text())
        if doc.get("instrument_key") != "NSE_INDEX|Nifty 50": continue
        for row in ((doc.get("response") or {}).get("data") or {}).get("candles", []):
            candles_by_day.setdefault(row[0][:10], {})[row[0][11:16]] = {"open": float(row[1]), "high": float(row[2]), "low": float(row[3]), "close": float(row[4])}
    except Exception:
        pass

conn = sqlite3.connect(f"file:{ROOT / 'data/lab.db'}?mode=ro", uri=True)
cur = conn.cursor()

for day_str in sorted({t["session_date"] for t in base if t["session_date"] not in candles_by_day}):
    cur.execute("SELECT recorded_at, json_extract(snapshot, '$.spot') FROM observations WHERE session_date = ? ORDER BY id ASC", (day_str,))
    buckets = {}
    for rec_at, spot in cur.fetchall():
        if spot is None: continue
        dt = datetime.fromisoformat(rec_at).astimezone(IST)
        key = f"{dt.hour:02d}:{(dt.minute // 3) * 3:02d}"
        sp = float(spot)
        b = buckets.setdefault(key, {"open": sp, "high": sp, "low": sp, "close": sp})
        b["high"] = max(b["high"], sp); b["low"] = min(b["low"], sp); b["close"] = sp
    candles_by_day[day_str] = buckets

score = lambda t: 6 if "(6)" in t["signal_label"] else (4 if "(4)" in t["signal_label"] else 1)
def strict_ok(t):
    c = candles_by_day.get(t["session_date"], {}).get(t["signal_candle_window"][:5])
    if not c or not ((c["close"] > c["open"]) if t["side"] == "CE" else (c["close"] < c["open"])): return False
    ev = t.get("trigger_evidence") or {}
    if t["setup"] == "Chhat Tooti":
        res = (ev.get("tactical_resistance") or {}).get("strike")
        return res is not None and c["close"] > res
    if t["setup"] == "Farsh Toota":
        sup = (ev.get("tactical_support") or {}).get("strike")
        return sup is not None and c["close"] < sup
    return True

confirmed = [t for t in base if score(t) in (4, 6) and t["entry_time"] <= "14:00:00" and strict_ok(t)]
modes = ["none", "cost", "lock10", "dyn15"]
results = {m: [] for m in modes}
by_day = {}
for t in confirmed: by_day.setdefault(t["session_date"], []).append(t)

for day_str, day_trades in sorted(by_day.items()):
    cur.execute("SELECT recorded_at, snapshot FROM observations WHERE session_date = ? ORDER BY id ASC", (day_str,))
    ticks = []
    for rec_at, sj in cur.fetchall():
        snap = json.loads(sj)
        if snap.get("provider") == "upstox" and snap.get("underlying") == svc.UNDERLYING:
            ticks.append((datetime.fromisoformat(rec_at).astimezone(IST), snap))
    for t in day_trades:
        bull = t["side"] == "CE"
        entry_sp, tgt, init_sl = t["entry_spot"], t["target_spot"], t["stop_loss_spot"]
        for m in modes:
            sl, peak_sp, done = init_sl, entry_sp, False
            for dt_ist, snap in ticks:
                if snap.get("expiry") != t["expiry"] or dt_ist.strftime("%H:%M:%S") <= t["entry_time"]: continue
                sp, strikes = svc.unpack(snap)
                fav = (sp - entry_sp) if bull else (entry_sp - sp)
                peak_sp = max(peak_sp, sp) if bull else min(peak_sp, sp)
                if fav >= 25.0:
                    if m == "cost": sl = max(sl, entry_sp) if bull else min(sl, entry_sp)
                    elif m == "lock10": sl = max(sl, entry_sp + (10.0 if bull else -10.0)) if bull else min(sl, entry_sp + (10.0 if bull else -10.0))
                    elif m == "dyn15": sl = max(sl, peak_sp + (-15.0 if bull else 15.0)) if bull else min(sl, peak_sp + (-15.0 if bull else 15.0))
                if (sp >= tgt if bull else sp <= tgt) or (sp <= sl if bull else sp >= sl) or dt_ist.time() >= time(15, 15):
                    row = strikes.get(t["itm_strike"])
                    ex_ltp = (row.get("call_ltp" if bull else "put_ltp") if row else None) or t["itm_entry_ltp"]
                    results[m].append((ex_ltp - t["itm_entry_ltp"]) * LOT)
                    done = True; break
            if not done: results[m].append(t["itm_pnl"])
conn.close()

labels = {"none": "0. No Trail (Hold to Target or Initial SL)", "cost": "1. Trail SL to Cost (0pt) at +25pt MFE", "lock10": "2. Trail SL to +10pt Lock at +25pt MFE", "dyn15": "3. Dynamic Trail (Peak - 15pt) at +25pt MFE"}
for m in modes:
    pnls = results[m]
    w = [p for p in pnls if p > 0]; l = [p for p in pnls if p <= 0]
    pf = sum(w) / abs(sum(l)) if l else 99.0
    eq = pk = dd = 0.0
    for p in pnls:
        eq += p; pk = max(pk, eq); dd = max(dd, pk - eq)
    print(f"{labels[m]:44s} | {len(w):2d}W / {len(l):2d}L ({100*len(w)/len(pnls):5.1f}%) | PF: {pf:.2f} | MaxDD: Rs {dd:6,.0f} | Net P&L: Rs {eq:+8,.0f}")
