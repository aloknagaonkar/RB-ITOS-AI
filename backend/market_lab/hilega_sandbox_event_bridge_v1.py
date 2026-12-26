from __future__ import annotations

import argparse
import hashlib
import json
import os
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from threading import RLock

from .hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
from .hilega_verified_audit_snapshot_v1 import JournalError

from dotenv import dotenv_values
from filelock import FileLock

from .hilega_directional_coordinator_v1 import (
    BEARISH_ENTRY_EVENTS,
    BEARISH_EXIT_EVENTS,
    BULLISH_ENTRY_EVENTS,
    BULLISH_EXIT_EVENTS,
)
from .live_shadow_step_audit_v1 import ShadowStepAuditStoreV1


MODEL = "HILEGA_SANDBOX_EVENT_BRIDGE_V1"
DEFAULT_SOURCE = Path("data/live-observation/hilega-directional-v1/step-audit.jsonl")
DEFAULT_OUTPUT = Path("data/live-observation/hilega-upstox-sandbox-v1/would-submit.jsonl")
MANUAL_EXIT_ROOT = Path("data/live-observation/hilega-upstox-sandbox-v2")

EVENT_DIRECTION = {
    **{name: "BULLISH" for name in BULLISH_ENTRY_EVENTS | BULLISH_EXIT_EVENTS},
    **{name: "BEARISH" for name in BEARISH_ENTRY_EVENTS | BEARISH_EXIT_EVENTS},
}
ENTRY_EVENTS = BULLISH_ENTRY_EVENTS | BEARISH_ENTRY_EVENTS
EXIT_EVENTS = BULLISH_EXIT_EVENTS | BEARISH_EXIT_EVENTS


class BridgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class BridgeConfig:
    enabled: bool
    source: Path
    output: Path

    @classmethod
    def from_env(cls, env_path: str | Path = ".env") -> "BridgeConfig":
        values = dotenv_values(env_path)

        def value(name: str, default: str) -> str:
            return str(os.getenv(name, values.get(name, default) or default)).strip()

        return cls(
            enabled=value("HILEGA_SANDBOX_BRIDGE_OBSERVATION_ENABLED", "0") == "1",
            source=Path(value("HILEGA_SANDBOX_BRIDGE_SOURCE", str(DEFAULT_SOURCE))),
            output=Path(value("HILEGA_SANDBOX_BRIDGE_OUTPUT", str(DEFAULT_OUTPUT))),
        )


class IntentStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = FileLock(str(path) + ".lock")

    def rows(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def append(self, row: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")


# The basket worker constructs a new bridge on each poll. Retain one
# process-local verified replay projection, never a durable source cursor.
# A restart reconstructs it from a fully verified cold scan.
_REPLAY_LOCK = RLock()
_REPLAY_STATE = None


def _projection(record):
    # Retain precisely the inputs used by the unmodified bridge replay.
    # All records (including non-events) retain their strategy marker so that
    # open_trade_ids and legacy ignored-count behavior stay identical.
    payload=record.get("payload") or {}
    keys=("strategy_id", "strategy_version", "policy_id", "accepted_events",
          "decision_timestamp", "bar_timestamp", "cutoff_timestamp",
          "request_id", "trade_owner_after", "completed_at")
    return {**{k:record[k] for k in ("stage","status","record_hash","sequence",
                                   "checkpoint","event_time") if k in record},
            "payload":{k:payload[k] for k in keys if k in payload}}


class _ReplayState:
    def __init__(self, key):
        self.key=key
        self.reader=VerifiedAuditReaderV22()
        self.rows=[]
        self.checkpoint=None
        self.output_fingerprint=None


def _output_fingerprint(rows):
    # Canonical serialization also detects type changes such as 1 vs true.
    return hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':'),
                                     ensure_ascii=False).encode()).hexdigest()


def _sync_output(path):
    # IntentStore.append closes each JSONL append. fsync the existing intent
    # journal and its directory before acknowledging the in-memory reader.
    # With no intents there is no durable effect to checkpoint.
    if path.exists():
        with path.open("rb") as handle:
            os.fsync(handle.fileno())
        fd=os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _timestamp(record: dict[str, Any]) -> str:
    payload = record.get("payload") or {}
    candidate = (
        payload.get("decision_timestamp")
        or record.get("checkpoint")
        or payload.get("bar_timestamp")
        or payload.get("cutoff_timestamp")
        or record.get("event_time")
    )
    if not candidate:
        raise BridgeError("recognized event has no causal timestamp")
    datetime.fromisoformat(str(candidate))
    return str(candidate)


def _trade_id(direction: str, timestamp: str, record_hash: str) -> str:
    local = datetime.fromisoformat(timestamp)
    stamp = local.strftime("%Y%m%d-%H%M")
    return f"HIL-{stamp}-{direction}-{record_hash[:8]}"


class HilegaSandboxEventBridgeV1:
    def __init__(self, config: BridgeConfig) -> None:
        self.config = config
        self.source = ShadowStepAuditStoreV1(config.source)
        self.store = IntentStore(config.output)

    @staticmethod
    def _accepted_events(record: dict[str, Any]) -> list[str]:
        if record.get("stage") not in {"DIRECTIONAL_DECISION", "DIRECTIONAL_SESSION_CUTOFF"}:
            return []
        if record.get("status") not in {"PROCESSED", "PASS"}:
            return []
        events = (record.get("payload") or {}).get("accepted_events") or []
        return [str(name) for name in events if str(name) in EVENT_DIRECTION]

    @staticmethod
    def _active_trades(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        active: dict[str, dict[str, Any]] = {}
        for row in rows:
            if row.get("event_type") == "RESET" and row.get("decision") == "STATE_RESET":
                closed = set(row.get('trade_ids') or [])
                active = {side: trade for side, trade in active.items() if trade['trade_id'] not in closed}
                continue
            if row.get("decision") != "WOULD_SUBMIT":
                continue
            direction = row["direction"]
            if row["event_type"] == "ENTRY":
                active[direction] = row
            elif row["event_type"] == "EXIT":
                active.pop(direction, None)
        return active

    @staticmethod
    def _verified_manual_reset(record: dict[str, Any], active: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        if record.get("stage") != "DIRECTIONAL_MANUAL_EXIT_RESET" or record.get("status") != "PROCESSED":
            return None
        payload = record.get("payload") or {}
        request_id = payload.get("request_id")
        if not request_id or payload.get("trade_owner_after") != "NONE" or not payload.get("completed_at"):
            return None
        requests_path = MANUAL_EXIT_ROOT / "manual-exit.json"
        acks_path = MANUAL_EXIT_ROOT / "manual-reset-acks.json"
        if not requests_path.exists() or not acks_path.exists():
            return None
        requests = json.loads(requests_path.read_text()).get("requests", [])
        acks = json.loads(acks_path.read_text())
        request = next((r for r in requests if r.get("request_id") == request_id), None)
        ack = acks.get(request_id)
        if not request or request.get("status") != "READY_FOR_FRESH_SIGNAL" or not isinstance(ack, dict):
            return None
        if request.get("strategy_id") != payload.get("strategy_id"):
            return None
        if request.get("completed_at") != payload.get("completed_at"):
            return None
        if ack.get("completed_at") != payload.get("completed_at") or not ack.get("applied_at"):
            return None
        completed = datetime.fromisoformat(payload['completed_at'])
        applied = datetime.fromisoformat(ack['applied_at'])
        if completed.tzinfo is None or applied.tzinfo is None or applied < completed:
            return None
        if request.get('session_date') != completed.date().isoformat():
            return None
        if any(datetime.fromisoformat(row['event_timestamp']) > completed for row in active.values()):
            return None
        open_ids = {row["trade_id"] for row in active.values()}
        if open_ids and not open_ids.issubset(set(request.get("trade_ids") or [])):
            return None
        return request

    def run_once(self) -> dict[str, Any]:
        if not self.config.enabled:
            raise BridgeError("HILEGA_SANDBOX_BRIDGE_OBSERVATION_ENABLED is not 1")
        if not self.config.source.exists():
            raise BridgeError(f"source audit does not exist: {self.config.source}")
        global _REPLAY_STATE
        key=(str(self.config.source.absolute()),str(self.config.output.absolute()))
        with _REPLAY_LOCK:
            if _REPLAY_STATE is None or _REPLAY_STATE.key!=key:
                _REPLAY_STATE=_ReplayState(key)
            state=_REPLAY_STATE
            try:
                batch=state.reader.scan(self.config.source)
            except JournalError as exc:
                raise BridgeError(f"source audit integrity failed: {exc}") from None
            try:
                tail=[_projection(row) for row in batch.records]
                new_rows=state.rows+tail
                with self.store.lock:
                    existing=self.store.rows()
                    # The output is small relative to the source. Compare its
                    # actual decoded contents, not timestamps alone. An
                    # external edit or a partial prior write forces old replay.
                    incremental=(state.checkpoint is not None
                                 and not state.checkpoint["unresolved_reset"]
                                 and _output_fingerprint(existing)==state.output_fingerprint)
                    if incremental:
                        context=deepcopy(state.checkpoint)
                        records=tail
                    else:
                        context=self._new_checkpoint()
                        records=new_rows
                    result=self._replay_segment(records,existing,context)
                    fingerprint=_output_fingerprint(existing)
                    _sync_output(self.config.output)
                    state.reader.commit(batch)
                    state.rows=new_rows
                    state.checkpoint=context
                    state.output_fingerprint=fingerprint
                return result
            except BaseException:
                state.reader.discard(batch)
                raise

    @staticmethod
    def _new_checkpoint():
        return dict(active_by_strategy={},last_strategy=None,
                    source_rows=0,event_count=0,unresolved_reset=False)

    def _replay(self, records):
        # Retain the full-replay entry point for existing offline callers.
        return self._replay_segment(records,self.store.rows(),self._new_checkpoint())

    def _replay_segment(self, records, existing, context):
        existing_ids = {row["intent_id"] for row in existing}
        existing_by_id = {r['intent_id']: r for r in existing}
        active_by_strategy = context["active_by_strategy"]
        active = active_by_strategy.get(context["last_strategy"], {})
        written = 0
        ignored = context["event_count"]
        blocked = 0

        for record in records:
            record_strategy = (record.get("payload") or {}).get("strategy_id") or "HILEGA_DIRECTIONAL_SHADOW_V1"
            active = active_by_strategy.setdefault(record_strategy, {})
            context["last_strategy"] = record_strategy
            if record.get("stage") == "DIRECTIONAL_MANUAL_EXIT_RESET":
                reset_id = hashlib.sha256(f"{record['record_hash']}|MANUAL_RESET".encode()).hexdigest()
                if reset_id in existing_ids:
                    saved = existing_by_id[reset_id]
                    closed = set(saved.get('trade_ids') or [])
                    for side in list(active):
                        if active[side]['trade_id'] in closed:
                            active.pop(side)
                    continue
                request = self._verified_manual_reset(record, active)
                if request is None:
                    # A reset with late external evidence can become valid
                    # on a subsequent poll. Preserve the original full-replay
                    # semantics until all historic reset decisions stabilize.
                    context["unresolved_reset"]=True
                    continue
                row = {
                    "model": MODEL, "intent_id": reset_id, "event_type": "RESET",
                    "strategy_id": record_strategy, "decision": "STATE_RESET",
                    "reason_code": "VERIFIED_MANUAL_EXIT_RESET",
                    "request_id": request["request_id"],
                    "trade_ids": request.get("trade_ids", []),
                    "source_sequence": record.get("sequence"),
                    "source_record_hash": record.get("record_hash"),
                    "event_timestamp": (record.get("payload") or {}).get("completed_at"),
                    "broker_called": False, "sandbox_order_sent": False,
                    "live_order_sent": False, "observation_only": True,
                }
                self.store.append(row)
                existing.append(row)
                existing_by_id[reset_id]=row
                existing_ids.add(reset_id)
                for side in list(active):
                    if active[side]["trade_id"] in set(request.get("trade_ids") or []):
                        active.pop(side)
                written += 1
                continue
            names = self._accepted_events(record)
            if not names:
                continue
            if len(names) > 1 and not (record_strategy in {"HILEGA_WMA_GAP_V2_LIVE_SHADOW", "HILEGA_V2_ALIGNMENT_DUAL_EXIT", "HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"} and len(names)==2 and sum(n in EXIT_EVENTS for n in names)==1 and sum(n in ENTRY_EVENTS for n in names)==1):
                raise BridgeError(f"ambiguous accepted execution events: {names}")
            # Causal ordering within one record: SELL intent before BUY intent.
            for name in sorted(names, key=lambda n: 0 if n in EXIT_EVENTS else 1):
                context["event_count"]+=1
                intent_id = hashlib.sha256(
                    f"{record['record_hash']}|{name}".encode()
                ).hexdigest()
                if intent_id in existing_ids:
                    saved = existing_by_id[intent_id]
                    if saved.get('decision') == 'WOULD_SUBMIT':
                        if saved['event_type'] == 'ENTRY':
                            active[saved['direction']] = saved
                        elif saved['event_type'] == 'EXIT':
                            active.pop(saved['direction'], None)
                    ignored += 1
                    continue

                direction = EVENT_DIRECTION[name]
                event_type = "ENTRY" if name in ENTRY_EVENTS else "EXIT"
                timestamp = _timestamp(record)
                open_trade = active.get(direction)

                if event_type == "ENTRY":
                    if open_trade is not None:
                        decision = "WOULD_NOT_SUBMIT"
                        reason_code = "DIRECTION_ALREADY_OPEN"
                        trade_id = open_trade["trade_id"]
                        blocked += 1
                    else:
                        decision = "WOULD_SUBMIT"
                        reason_code = "ACCEPTED_HILEGA_ENTRY"
                        trade_id = _trade_id(direction, timestamp, record["record_hash"])
                else:
                    if open_trade is None:
                        decision = "WOULD_NOT_SUBMIT"
                        reason_code = "NO_OPEN_BRIDGE_TRADE"
                        trade_id = None
                        blocked += 1
                    else:
                        decision = "WOULD_SUBMIT"
                        reason_code = "ACCEPTED_HILEGA_EXIT"
                        trade_id = open_trade["trade_id"]

                row = {
                    "model": MODEL,
                    "intent_id": intent_id,
                    "event_id": f"HILEGA-AUDIT-{record['record_hash'][:24]}-{event_type}",
                    "trade_id": trade_id,
                    "event_type": event_type,
                    "direction": direction,
                    "option_type": "CE" if direction == "BULLISH" else "PE",
                    "transaction_type": "BUY" if event_type == "ENTRY" else "SELL",
                    "event_timestamp": timestamp,
                    "source_event": name,
                    "source_sequence": record.get("sequence"),
                    "source_record_hash": record.get("record_hash"),
                    "strategy_id": record_strategy,
                    "strategy_version": (record.get("payload") or {}).get("strategy_version"),
                    "policy_id": (record.get("payload") or {}).get("policy_id"),
                    "decision": decision,
                    "reason_code": reason_code,
                    "quantity_policy": "ONE_DYNAMIC_BROKER_LOT",
                    "broker_called": False,
                    "sandbox_order_sent": False,
                    "live_order_sent": False,
                    "observation_only": True,
                }
                self.store.append(row)
                existing.append(row)
                existing_ids.add(intent_id)
                existing_by_id[intent_id]=row
                written += 1
                if decision == "WOULD_SUBMIT" and event_type == "ENTRY":
                    active[direction] = row
                elif decision == "WOULD_SUBMIT" and event_type == "EXIT":
                    active.pop(direction, None)

        context["source_rows"]+=len(records)
        return {
            "model": MODEL,
            "source_rows": context["source_rows"],
            "written": written,
            "idempotent_ignored": ignored,
            "blocked": blocked,
            "open_trade_ids": {key: row["trade_id"] for key, row in active.items()},
            "broker_called": False,
            "sandbox_order_sent": False,
            "live_order_sent": False,
            "observation_only": True,
            "output": str(self.config.output),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Observation-only Hilega audit to sandbox-intent bridge")
    parser.add_argument("--once", action="store_true", required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args()
    result = HilegaSandboxEventBridgeV1(BridgeConfig.from_env(args.env_file)).run_once()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

