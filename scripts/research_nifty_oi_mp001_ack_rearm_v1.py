import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

IST = timezone(timedelta(hours=5, minutes=30))
MIN_OI = 1_000_000          # 10 lakh OI floor
WALL_PERSIST_BARS = 3       # 3 consecutive 3m bars (~6 min span)
RETEST_TOL_PTS = 10.0       # retest zone tolerance for ACK_5
START_DATE = "2026-09-28"
END_DATE = "2026-12-30"
PHASE1_DAYS = ("2026-12-29", "2026-12-30")

VARIANTS = [
    ("V1_BASELINE",  1,    None),    # one-shot (no re-arm)
    ("V2A_UNLIM",    None, None),    # unlimited re-arm, no cutoff
    ("V2B_MAX2",     2,    None),    # max 2 attempts, no cutoff
    ("V2C_CUT1330",  None, 13*60+30),# unlimited re-arm, 13:30 IST cutoff
    ("V2D_MAX2_CUT", 2,    13*60+30),# max 2 attempts, 13:30 IST cutoff
]

db_path = Path("data/lab.db").resolve()
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

def parse_ts(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST)
    except Exception:
        return None

def bucket_3m(dt):
    m = (dt.minute // 3) * 3
    return dt.replace(minute=m, second=0, microsecond=0) + timedelta(minutes=3)

rows = cur.execute("""
    SELECT provider_timestamp, received_at, underlying_spot, strike,
           call_oi, put_oi, panel_pcr
    FROM pcr_history_snapshots
    WHERE substr(received_at, 1, 10) BETWEEN '2026-09-27' AND '2026-12-31'
      AND underlying_spot IS NOT NULL
      AND strike IS NOT NULL
    ORDER BY id ASC
""").fetchall()
conn.close()

bars_by_day = defaultdict(dict)
oi_by_day = defaultdict(lambda: defaultdict(dict))
pcr_non_null = 0

for r in rows:
    dt = parse_ts(r["provider_timestamp"]) or parse_ts(r["received_at"])
    if not dt:
        continue
    day = dt.strftime("%Y-%m-%d")
    if not (START_DATE <= day <= END_DATE):
        continue
    hm = dt.hour * 60 + dt.minute
    if hm < 9 * 60 + 15 or hm > 15 * 60 + 30:
        continue
    if r["panel_pcr"] is not None:
        pcr_non_null += 1
    end = bucket_3m(dt)
    spot = float(r["underlying_spot"])
    b = bars_by_day[day].get(end)
    if b is None:
        bars_by_day[day][end] = {
            "open": spot, "high": spot, "low": spot, "close": spot,
            "pcr": float(r["panel_pcr"]) if r["panel_pcr"] is not None else None,
        }
    else:
        b["high"] = max(b["high"], spot)
        b["low"] = min(b["low"], spot)
        b["close"] = spot
        if r["panel_pcr"] is not None:
            b["pcr"] = float(r["panel_pcr"])
    oi_by_day[day][end][float(r["strike"])] = (
        float(r["call_oi"] or 0),
        float(r["put_oi"] or 0),
    )

def run_variant(day, times, bars, oi_map, max_attempts, cutoff_hm):
    farsh_streak = defaultdict(int)
    chhat_streak = defaultdict(int)
    established_farsh = set()
    established_chhat = set()

    net_oi_hist = []
    stage = 0
    attempt = 1
    halted = False
    invalidations = 0
    max_stage = 0
    trap_wall = None
    broken_walls = []
    reclaim_streak = 0
    best_ack_spots = {}   # stage -> (idx, spot)
    stage_attempt = {}    # stage -> attempt number when first reached
    acks = []

    def log_ack(new_stage, state, t, idx, spot, trigger_wall, net_oi, note):
        nonlocal stage, max_stage
        stage = new_stage
        if new_stage > max_stage:
            max_stage = new_stage
        best_ack_spots.setdefault(new_stage, (idx, spot))
        stage_attempt.setdefault(new_stage, attempt)
        acks.append((attempt, new_stage, t.strftime("%H:%M"), state, trigger_wall, round(spot, 2), note))

    for i, t in enumerate(times):
        b = bars[t]
        spot = b["close"]
        smap = oi_map[t]
        pcr = b["pcr"]
        hm = t.hour * 60 + t.minute

        near_strikes = [k for k in smap if abs(k - spot) <= 500]
        net_oi = sum((smap[k][1] - smap[k][0]) for k in near_strikes) / 100_000.0
        net_oi_hist.append(net_oi)

        for k in near_strikes:
            coi, poi = smap[k]
            if spot > k and poi >= MIN_OI:
                farsh_streak[k] += 1
                chhat_streak[k] = 0
                if farsh_streak[k] >= WALL_PERSIST_BARS:
                    established_farsh.add(k)
            elif spot < k and coi >= MIN_OI:
                chhat_streak[k] += 1
                farsh_streak[k] = 0
                if chhat_streak[k] >= WALL_PERSIST_BARS:
                    established_chhat.add(k)
            else:
                farsh_streak[k] = 0
                chhat_streak[k] = 0

        if i < 2 or halted:
            continue
        prev = bars[times[i - 1]]

        # Stage 0 -> 1
        if stage == 0:
            if cutoff_hm is not None and hm > cutoff_hm:
                continue
            crossed_up = [k for k in established_chhat if prev["close"] <= k < spot]
            if crossed_up and (pcr is None or pcr >= 0.90):
                trap_wall = max(crossed_up)
                reclaim_streak = 0
                broken_walls = []
                log_ack(1, "OPENING_BULLISH_EXPANSION", t, i, spot, trap_wall, net_oi,
                        f"Crossed above Chhat {int(trap_wall)}")
                continue

        # Invalidation guard after Stage 2
        if stage >= 2 and trap_wall is not None:
            if spot > trap_wall:
                reclaim_streak += 1
                if reclaim_streak >= 2:
                    invalidations += 1
                    can_rearm = (max_attempts is None) or (attempt < max_attempts)
                    if can_rearm:
                        acks.append((attempt, stage, t.strftime("%H:%M"), "INVALIDATED_REARM",
                                     trap_wall, round(spot, 2), f"Re-arming to Stage 0"))
                        stage = 0
                        attempt += 1
                        trap_wall = None
                        broken_walls = []
                        reclaim_streak = 0
                    else:
                        acks.append((attempt, stage, t.strftime("%H:%M"), "INVALIDATED_HALT",
                                     trap_wall, round(spot, 2), f"Max attempts ({max_attempts}) reached"))
                        halted = True
                    continue
            else:
                reclaim_streak = 0

        # Stage 1 -> 2
        if stage == 1 and trap_wall is not None and spot < trap_wall:
            broken_walls.append(trap_wall)
            log_ack(2, "BULL_TRAP_SUSPECTED", t, i, spot, trap_wall, net_oi,
                    f"Failed reclaim below {int(trap_wall)}")
            continue

        # Stage 2 -> 3
        if stage == 2 and len(net_oi_hist) >= 4:
            deltas = [net_oi_hist[j] - net_oi_hist[j - 1] for j in (-3, -2, -1)]
            neg_count = sum(1 for d in deltas if d < 0)
            if neg_count >= 2:
                log_ack(3, "EROSION_STARTED", t, i, spot, trap_wall, net_oi,
                        f"Net OI fell in {neg_count}/3 bars (last {deltas[-1]:+.1f}L)")
                continue

        # Stage 3 -> 4
        if stage == 3:
            newly_broken = [
                k for k in established_farsh
                if k not in broken_walls and prev["close"] >= k > spot
            ]
            if newly_broken:
                bw = min(newly_broken)
                broken_walls.append(bw)
                if len(broken_walls) >= 2:
                    log_ack(4, "FARSH_EROSION_CASCADE", t, i, spot, bw, net_oi,
                            f"Broken walls: {[int(x) for x in broken_walls]}")
                    continue

        # Stage 4 -> 5
        if stage == 4 and broken_walls:
            retest_hit = [
                k for k in broken_walls
                if prev["close"] < k and (k - RETEST_TOL_PTS) <= b["high"] <= (k + 2.0)
                and b["close"] < k and b["close"] < b["open"]
            ]
            if retest_hit:
                rw = max(retest_hit)
                log_ack(5, "BREAKDOWN_RETEST_CONFIRMED", t, i, spot, rw, net_oi,
                        f"Red rejection at {int(rw)} (high {b['high']:.2f})")

    rem_moves = {}
    for st, (idx, sp) in best_ack_spots.items():
        if idx + 1 < len(times):
            fut_low = min(bars[tt]["low"] for tt in times[idx + 1:])
            rem_moves[st] = round(sp - fut_low, 2)

    return {
        "day": day, "max_stage": max_stage, "invalidations": invalidations,
        "halted": halted, "rem_moves": rem_moves, "stage_attempt": stage_attempt,
        "acks": acks,
    }

qual_days = [d for d in sorted(bars_by_day.keys()) if len(bars_by_day[d]) >= 80]
hist_days = [d for d in qual_days if d < "2026-12-30"]
print(f"panel_pcr non-null rows: {pcr_non_null} | qualified hist days: {len(hist_days)}")

print("\n===== PHASE 1 CHECK: 2026-12-29 & 2026-12-30 =====")
for vname, max_att, cut in VARIANTS:
    parts = []
    for d in PHASE1_DAYS:
        res = run_variant(d, sorted(bars_by_day[d]), bars_by_day[d], oi_by_day[d], max_att, cut)
        s5 = res["rem_moves"].get(5)
        parts.append(f"{d}: S{res['max_stage']} inv={res['invalidations']} remS5={s5}")
    print(f"  {vname:13s} | " + "  |  ".join(parts))

print("\n===== 57-SESSION STAGE 4 & STAGE 5 COMPARISON =====")
print(f"{'VARIANT':13s} | {'S4':>3s} {'S4_MED':>7s} {'S4_INV':>6s} | {'S5':>3s} {'S5_MED':>7s} {'S5_INV':>6s} | {'S5_A1/A2/A3+':>12s}")
for vname, max_att, cut in VARIANTS:
    runs = [run_variant(d, sorted(bars_by_day[d]), bars_by_day[d], oi_by_day[d], max_att, cut) for d in hist_days]
    s4 = [r for r in runs if r["max_stage"] >= 4]
    s5 = [r for r in runs if r["max_stage"] >= 5]
    s4_med = round(median([r["rem_moves"][4] for r in s4 if 4 in r["rem_moves"]]), 2) if s4 else 0
    s5_med = round(median([r["rem_moves"][5] for r in s5 if 5 in r["rem_moves"]]), 2) if s5 else 0
    s4_inv = round(sum(r["invalidations"] for r in s4) / len(s4), 2) if s4 else 0
    s5_inv = round(sum(r["invalidations"] for r in s5) / len(s5), 2) if s5 else 0
    a1 = sum(1 for r in s5 if r["stage_attempt"].get(5) == 1)
    a2 = sum(1 for r in s5 if r["stage_attempt"].get(5) == 2)
    a3 = sum(1 for r in s5 if (r["stage_attempt"].get(5) or 0) >= 3)
    print(f"{vname:13s} | {len(s4):3d} {s4_med:7.2f} {s4_inv:6.2f} | {len(s5):3d} {s5_med:7.2f} {s5_inv:6.2f} | {a1:>3d}/{a2:>3d}/{a3:>3d}")

print("\nMP001_5VARIANT_VALIDATION_COMPLETE")
