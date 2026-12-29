"""Read-only causal timing audit. No live worker or strategy state mutations."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

WINDOWS = (45, 60, 75, 90)

def journal_samples(path, stamp, canonical):
    refs, samples = {}, []
    tip, seq = "0" * 64, 0
    with path.open("rb") as f:
        limit = os.fstat(f.fileno()).st_size
        while f.tell() < limit:
            line = f.readline()
            if not line or f.tell() > limit or not line.endswith(b"\n"):
                break
            r = json.loads(line)
            digest = r.pop("record_hash")
            if (r["model"] != "HILEGA_MARKET_EVIDENCE_V1"
                or r["sequence"] != seq + 1 or r["previous_hash"] != tip
                or hashlib.sha256(canonical(r)).hexdigest() != digest):
                raise ValueError(f"JOURNAL_CHAIN_INVALID:{seq+1}")
            seq, tip = seq + 1, digest
            if r["kind"] != "underlying" or r["status"] != "OK":
                continue
            if r.get("response_ref"):
                value = refs.get(r["response_ref"])
            else:
                value = r.get("response")
                refs[hashlib.sha256(canonical(value)).hexdigest()] = value
                while len(refs) > 8:
                    refs.pop(next(iter(refs)))
            acquired, observed = stamp(r["acquired_utc"]), stamp(r["args"]["now"])
            if observed > acquired:
                raise ValueError(f"JOURNAL_CLOCK_INVALID:{seq}")
            samples.append((acquired, observed, value))
    return seq, samples

def read_observations(path, day, stamp):
    if not path.is_file():
        raise FileNotFoundError(path)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=20)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("""
            SELECT id, recorded_at,
                   json_extract(snapshot,'$.received_at'),
                   json_extract(snapshot,'$.expiry'),
                   json_extract(snapshot,'$.provider'),
                   json_extract(snapshot,'$.underlying')
            FROM observations WHERE session_date=? ORDER BY id
        """, (day,)).fetchall()
    out = []
    for ident, recorded, received, expiry, provider, underlying in rows:
        out.append(dict(id=ident, recorded=stamp(recorded),
                        received=stamp(received) if received else None,
                        expiry=expiry, provider=provider, underlying=underlying))
    return out

def source_matches(o, day, underlying):
    return (o["provider"] == "upstox" and o["underlying"] == underlying
            and isinstance(o["expiry"], str) and o["expiry"] >= day)

def source_ok(o, day, underlying):
    return source_matches(o, day, underlying) and o["received"] is not None

def delays(cut, samples, obs, expected_expiry, day, underlying, e, max_window=90):
    """Reconstruct earliest data-ready lower bound; not a worker tick replay."""
    end = cut + timedelta(seconds=max_window)
    first_body = None
    for sample in samples:
        acquired, observed, _ = sample
        if cut <= observed <= acquired <= end:
            e.recent = [sample]
            if e.body(cut, acquired):
                if first_body is None or acquired < first_body:
                    first_body = acquired

    earliest_pcr = None
    pair = None
    for o in sorted(obs, key=lambda x: (x["recorded"], x["id"])):
        rec, recv = o["recorded"], o["received"]
        if not cut <= rec <= end or not source_ok(o, day, underlying):
            continue
        if o["expiry"] != expected_expiry or not cut <= recv <= rec:
            continue
        if first_body is not None and recv >= first_body:
            if earliest_pcr is None or recv < earliest_pcr:
                earliest_pcr = recv

        # Model the existing worker's source selection and caught-up cursor
        # at the observation's database recording time, not a later quote.
        present = [x for x in obs if x["recorded"] <= rec]
        provider_rows = [x for x in present if source_matches(x, day, underlying)]
        source = min(provider_rows, key=lambda x: (x["expiry"], -x["id"]))
        if source["id"] != o["id"] or max(x["id"] for x in present) != o["id"]:
            continue
        e.recent = [s for s in samples if s[0] <= rec][-8:]
        body = e.body(cut, recv)
        if body:
            pair = dict(id=o["id"], received=recv, recorded=rec, body=body)
            break
    return first_body, earliest_pcr, pair

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--day", required=True)
    p.add_argument("--start", default="10:15")
    p.add_argument("--end", default="12:00")
    p.add_argument("--db", type=Path)
    a = p.parse_args()
    repo = a.repo.resolve()
    sys.path.insert(0, str(repo / "backend"))
    from market_lab.nifty_oi_row_f_shadow_v1 import Evidence, canonical, DECISION_WINDOW_SECONDS
    from market_lab.nifty_three_strike_oi_service_v1 import IST, UNDERLYING, stamp
    from datetime import date
    day = date.fromisoformat(a.day).isoformat()
    state = json.loads((repo / "data/live-observation/nifty-three-strike-oi" /
                        f"row_f_shadow_{day}.json").read_text())
    if state["session"] != day or state.get("broker_execution_enabled") is not False:
        raise ValueError("SESSION_OR_SAFETY_MISMATCH")
    journal = repo / "data/live-observation/hilega-directional-market-evidence-v1" / f"{day}.jsonl"
    records, samples = journal_samples(journal, stamp, canonical)
    obs = read_observations(a.db or repo / "data/lab.db", day, stamp)
    by_id = {o["id"]: o for o in obs}
    e = Evidence(journal)
    e.caught_up = True
    def sec(cut, t):
        return (t-cut).total_seconds() if t is not None else None
    def fmt(t):
        return t.astimezone(IST).isoformat(timespec="milliseconds") if t else None
    print("JOURNAL_CHAIN_PASS", records, "UNDERLYING_SAMPLES", len(samples),
          "OBSERVATIONS", len(obs), "CURRENT_WINDOW", DECISION_WINDOW_SECONDS)
    missed = []
    all_rows = []
    causes = Counter()
    for d in state["decisions"]:
        cut = stamp(d["time"]).astimezone(IST)
        if not a.start <= cut.strftime("%H:%M") <= a.end:
            continue
        original = by_id.get(d["observation_id"])
        if not original or not source_ok(original, day, UNDERLYING):
            raise ValueError(f"DECISION_OBSERVATION_MISSING_OR_WRONG_DB:{d['observation_id']}")
        first, next_pcr, pair = delays(cut, samples, obs, original["expiry"], day, UNDERLYING, e)
        delay = sec(cut, pair["recorded"]) if pair else None
        accepted = bool(d.get("body"))
        if accepted:
            cause = "LIVE_VERIFIED"
        elif first is None:
            cause = "NO_VALID_BODY_WITHIN_90S"
        elif sec(cut, first) > DECISION_WINDOW_SECONDS:
            cause = "BODY_AFTER_45S"
        elif pair is None:
            cause = "NO_CAUSAL_SOURCE_PAIR_WITHIN_90S"
        elif delay > DECISION_WINDOW_SECONDS:
            cause = "SOURCE_PAIR_AFTER_45S"
        else:
            cause = "PAIR_WITHIN_45S_WORKER_TIMING_UNPROVEN"
        row = dict(time=cut.strftime("%H:%M"), verified=accepted,
                   first_body_s=sec(cut, first), next_pcr_received_s=sec(cut, next_pcr),
                   first_pair_received_s=sec(cut, pair["received"]) if pair else None,
                   first_pair_db_s=delay, first_pair_id=pair["id"] if pair else None,
                   recorded_decision_id=d["observation_id"],
                   decision_obs_received_s=sec(cut, original["received"]),
                   decision_obs_db_s=sec(cut, original["recorded"]),
                   recorded_body_acquired_at=d["body"].get("acquired_at") if accepted else None,
                   worker_processed_at=None, statuses=d.get("statuses"),
                   reason=d.get("eligibility_reason"), finding=cause)
        print(json.dumps(row, separators=(",", ":")))
        all_rows.append(row)
        if not accepted:
            missed.append(row)
            causes[cause] += 1
    if not all_rows:
        raise ValueError("NO_DECISIONS_IN_WINDOW")
    print("MISSED_CAUSES", json.dumps(causes, sort_keys=True))
    print("WINDOW_COMPARISON_DATA_READY_LOWER_BOUND")
    for w in WINDOWS:
        def ready(r):
            return r["first_pair_db_s"] is not None and r["first_pair_db_s"] <= w
        n = sum(ready(r) for r in missed)
        print(json.dumps(dict(window_s=w, missed_pairs_ready=n, missed_total=len(missed),
                              all_pairs_ready=sum(ready(r) for r in all_rows),
                              all_total=len(all_rows))))
    print("NOTE: actual processing/commit timestamps are absent from the decision schema; "
          "pair availability does not prove an executed decision, eligibility, or fill.")
    print("READ_ONLY_PCR_CORRELATION_PASS")

if __name__ == "__main__":
    main()
