#!/usr/bin/env bash
# Isolated observation-only service. Existing MRPE and broker units are never restarted.
set -Eeuo pipefail
umask 077
MODE="${1:---check}"
[[ "$MODE" == --check || "$MODE" == --apply ]]
PKG="$(cd "$(dirname "$0")/.." && pwd -P)"
REPO="$(realpath "${REPO:-$HOME/RB-ITOS-AI}")"
PY="$REPO/.venv/bin/python"
SOURCE="$HOME/.local/state/nifty-oi-mrpe-v1"
DEST="$HOME/.local/share/nifty-oi-mrpe-pcr-companion-v1"
STATE="$HOME/.local/state/nifty-oi-mrpe-pcr-companion-v1"
UNIT="nifty-oi-mrpe-pcr-companion-v1.service"
U="$HOME/.config/systemd/user/$UNIT"
SCRIPT="nifty_oi_mrpe_pcr_companion_v1.py"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
[[ -x "$PY" && -d "$SOURCE" && ! -L "$SOURCE" ]]
[[ "$REPO$DEST$STATE$SOURCE" != *[[:space:]%\"]* ]]
for p in "$DEST" "$STATE" "$U"; do
  [[ ! -e "$p" && ! -L "$p" ]] || { echo "EXISTING_INSTALL_REFUSE_OVERWRITE: $p"; exit 1; }
done
[[ "$(systemctl --user show "$UNIT" -p LoadState --value)" == not-found ]]
systemctl --user is-active --quiet nifty-oi-mrpe-v1.service
echo "6ce2f4b248d88e598f01f77117cf64cc6d91753bde617b0f7993b6ecc46fed2f  $PKG/scripts/$SCRIPT" | sha256sum -c -
"$PY" -I -B -u "$PKG/scripts/$SCRIPT" --repo "$REPO" --source-dir "$SOURCE" --state-dir "$STATE" --check
protected=(nifty-oi-mrpe-v1.service hilega-api.service hilega-production-source-worker.service hilega-worker.service hilega-policy-observer.service hilega-e08-lifecycle-v1.service hilega-e08-validation-monitor.service hilega-upstox-sandbox.service nifty-three-strike-oi-worker.service nifty-row-g8-forward-v1.service nifty-oi-fec-forward-v1.service nifty-oi-cec-forward-v1.service nifty-oi-d15-forward-v1.service)
capture() {
  for s in "${protected[@]}"; do
    echo "$s"
    systemctl --user show "$s" -p MainPID -p InvocationID -p NRestarts -p ActiveState
  done
}
before="$(capture)"
echo "PROTECTED_SERVICES_SNAPSHOT_PASS"
if [[ "$MODE" == --check ]]; then echo "MRPE_PCR_DEPLOYMENT_CHECK_PASS"; exit 0; fi
"$PY" -I -B - <<'PY'
from datetime import datetime,time
from zoneinfo import ZoneInfo
n=datetime.now(ZoneInfo("Asia/Kolkata"))
if n.weekday()<5 and time(9,5)<=n.time()<=time(15,35):raise SystemExit("INSTALL_OUTSIDE_MARKET_WINDOW_REQUIRED")
print("OUTSIDE_MARKET_INSTALL_PASS")
PY
created_dest=0
created_unit=0
rollback() {
  rc=$?
  if ((rc)); then
    if ((created_unit)); then systemctl --user disable --now "$UNIT" || true; rm -f -- "$U"; systemctl --user daemon-reload || true; fi
    if ((created_dest)); then rm -rf -- "$DEST"; fi
    echo "COMPANION_INSTALL_FAILED; new state retained for audit; existing services not modified"
  fi
  exit "$rc"
}
trap rollback EXIT
mkdir -p "$(dirname "$DEST")" "$(dirname "$STATE")" "$(dirname "$U")"
mkdir "$DEST"; created_dest=1
mkdir "$STATE"
# Copy Python scripts from the exact reviewed archive, no live checkout writes.
mkdir "$DEST/scripts"
find "$PKG/scripts" -maxdepth 1 -type f -name '*.py' -exec install -m 400 {} "$DEST/scripts/" \;
echo "6ce2f4b248d88e598f01f77117cf64cc6d91753bde617b0f7993b6ecc46fed2f  $DEST/scripts/$SCRIPT" | sha256sum -c -
"$PY" -I -B -u "$DEST/scripts/$SCRIPT" --repo "$REPO" --source-dir "$SOURCE" --state-dir "$STATE" --check
cat > "$U" <<EOF
[Unit]
Description=NIFTY MRPE isolated PCR observation companion
[Service]
Type=simple
WorkingDirectory=$DEST
ExecStart=$PY -I -B -u $DEST/scripts/$SCRIPT --repo $REPO --source-dir $SOURCE --state-dir $STATE
UMask=0077
Nice=15
CPUQuota=15%
MemoryMax=512M
NoNewPrivileges=yes
Restart=on-failure
RestartSec=10
[Install]
WantedBy=default.target
EOF
created_unit=1
systemctl --user daemon-reload
systemctl --user enable --now "$UNIT"
"$PY" -I -B -u - "$STATE" <<'PY'
import json,sys,time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
root=Path(sys.argv[1])
for _ in range(30):
    try:
        now=datetime.now(ZoneInfo("Asia/Kolkata"))
        s=json.loads((root/f"session_{now.date().isoformat()}.json").read_text())
        assert s["model"]=="NIFTY_MRPE_PCR_COMPANION_V1" and s["observation_only"] is True and s["broker_execution_enabled"] is False and s["lifecycle_gate_enabled"] is False
        assert 0<=(now-datetime.fromisoformat(s["updated_at"])).total_seconds()<=15
        assert s["status"]=="OUTSIDE_FORWARD_COHORT" or s["status"]=="OUTSIDE_SESSION"
        print("PCR_COMPANION_HEARTBEAT_PASS",s["session"],s["status"]);break
    except (OSError,ValueError,KeyError,AssertionError):pass
    time.sleep(1)
else:raise SystemExit("COMPANION_HEARTBEAT_FAILED")
PY
systemctl --user is-active --quiet "$UNIT"
after="$(capture)"
[[ "$before" == "$after" ]] || { echo "PROTECTED_SERVICE_STATE_CHANGED_ABORT_NEW_INSTALL"; exit 1; }
echo "MRPE_PCR_COMPANION_DEPLOYMENT_PASS"
echo "ONLY_NEW_SERVICE_STARTED; PROTECTED_SERVICES_UNCHANGED; NO_BROKER_ORDERS"
echo "STATE: $STATE"
trap - EXIT
