#!/usr/bin/env bash
# New service only. No repository checkout, code replacement, or existing service restart.
set -Eeuo pipefail
umask 077
MODE="${1:---check}"
[[ "$MODE" == --check || "$MODE" == --apply ]] || { echo "Usage: $0 --check|--apply"; exit 2; }
PKG="$(cd "$(dirname "$0")/.." && pwd -P)"
REPO="$(realpath "${REPO:-$HOME/RB-ITOS-AI}")"
PY="$REPO/.venv/bin/python"
DEST="$HOME/.local/share/nifty-oi-mrpe-v1"
STATE="$HOME/.local/state/nifty-oi-mrpe-v1"
UNIT="nifty-oi-mrpe-v1.service"
U="$HOME/.config/systemd/user/$UNIT"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
[[ -x "$PY" && -d "$REPO/backend" ]]
[[ "$REPO$DEST$STATE" != *[[:space:]%]* ]]
[[ ! -e "$DEST" && ! -L "$DEST" && ! -e "$U" && ! -L "$U" ]] || { echo "EXISTING_MRPE_INSTALL_REFUSE_OVERWRITE"; exit 1; }
files=()
while read -r hash rel; do
  [[ -f "$PKG/$rel" && ! -L "$PKG/$rel" ]]
  [[ "$(git hash-object "$PKG/$rel")" == "$hash" ]] || { echo "PACKAGE_PIN_MISMATCH $rel"; exit 1; }
  files+=("$rel")
done <<'EOF'
ab6d99b112b7c7cc0d12dda2802bd393c10c1743 scripts/nifty_oi_mrpe_forward_v1.py
e462bc699a69d253d7413c488bdef134fbda778e scripts/nifty_oi_mrpe_monitor_v1.html
3a6d711d7782bdcf49eca179d8d98403b53e8fad tests/test_nifty_oi_mrpe_forward_v1.py
1979ead3eed773954812bc150a665bfeba920a0c tests/test_nifty_oi_mp001_ack_qualified_v1.py
0f6357f952d774d2b88acbc5cb5c06ba45e8cc0e tests/test_nifty_oi_mp001_fec_early_v1.py
1983b9c7d8a3e73b48cbd166346f3e44f8df89ca tests/test_nifty_oi_mp001_ack_quality_v1.py
ebf8400355e32757a40bf83d6986e4955907b006 scripts/nifty_oi_mp001_ack_qualified_core_v1.py
2828f8e0c9d71ba2cae675898c0db373995d1a4e scripts/nifty_oi_mp001_ack_quality_core_v1.py
0f2a2967f511e1c0fb8e2adf7f9c67336f1807c7 scripts/nifty_oi_mp001_ack_forensics_core_v1.py
aa28c5569a81f2378b0a5676ff97eb3932f3c0f9 scripts/nifty_oi_fcw_lifecycle_v1.py
9f60ebe33484d224d62729a5bffeac20605ce75f scripts/nifty_oi_mp001_fec_overlap_core_v1.py
8bd8c64ebf5e2daddb1dd4d2bf64f8f6d51e65a7 scripts/nifty_oi_mp001_fec_early_core_v1.py
c52b958134b04342c2c4a41e01b6592409c42f13 scripts/research_nifty_oi_fec_cec_independent_v1.py
b87bfe9a45b824b0abc9302f703bb4e694404fe3 scripts/replay_nifty_row_g8_research_v1.py
5d49bd98736b82bc4ea5e607a2be2324e03cbe53 scripts/qualify_nifty_oi_confirmation_timing_v1.py
EOF
echo "MRPE_PACKAGE_SOURCE_PINS_PASS"
for test in test_nifty_oi_mp001_ack_qualified_v1 test_nifty_oi_mp001_ack_quality_v1 test_nifty_oi_mp001_fec_early_v1 test_nifty_oi_mrpe_forward_v1; do
  "$PY" -B -m unittest discover -s "$PKG/tests" -p "$test.py"
done
"$PY" -I -B -u -c 'import sys,runpy; from pathlib import Path; p=Path(sys.argv[1]); sys.path.insert(0,str(p.parent)); sys.argv=sys.argv[1:]; runpy.run_path(str(p),run_name="__main__")' "$PKG/scripts/nifty_oi_mrpe_forward_v1.py" --repo "$REPO" --state-dir "$STATE" --check
"$PY" -I -B - <<'PY'
import socket
with socket.socket() as s:s.bind(("127.0.0.1",8124))
print("MRPE_PORT_8124_AVAILABLE")
PY
protected=(hilega-api.service hilega-policy-observer.service hilega-production-source-worker.service hilega-observation-readiness.service hilega-e08-lifecycle-v1.service hilega-e08-validation-monitor.service hilega-upstox-sandbox.service nifty-three-strike-oi-worker.service nifty-row-g8-forward-v1.service nifty-oi-fec-forward-v1.service nifty-oi-cec-forward-v1.service)
capture() { for s in "${protected[@]}"; do echo "$s"; systemctl --user show "$s" -p MainPID -p InvocationID -p NRestarts -p ActiveState; done; }
before="$(capture)"
echo "PROTECTED_SERVICES_SNAPSHOT_PASS"
if [[ "$MODE" == --check ]]; then echo "MRPE_READ_ONLY_QUALIFICATION_PASS"; exit 0; fi
"$PY" -I -B - <<'PY'
from datetime import datetime,time
from zoneinfo import ZoneInfo
n=datetime.now(ZoneInfo("Asia/Kolkata"))
if n.weekday()<5 and time(9,5)<=n.time()<=time(15,35):raise SystemExit("INSTALL_OUTSIDE_MARKET_WINDOW_REQUIRED")
print("OUTSIDE_MARKET_INSTALL_PASS")
PY
# State remains outside the checkout. Refuse an old or symlinked state directory.
[[ ! -e "$STATE" && ! -L "$STATE" ]] || { echo "EXISTING_STATE_REFUSE_OVERWRITE"; exit 1; }
created_dest=0
created_unit=0
rollback() {
  rc=$?
  if ((rc)); then
    if ((created_unit)); then systemctl --user disable --now "$UNIT" || true; rm -f -- "$U"; systemctl --user daemon-reload || true; fi
    if ((created_dest)); then rm -rf -- "$DEST"; fi
    echo "MRPE_INSTALL_FAILED; existing services not modified; new state retained for audit"
  fi
  exit "$rc"
}
trap rollback EXIT
mkdir -p "$(dirname "$DEST")" "$(dirname "$STATE")" "$(dirname "$U")"
mkdir "$DEST"; created_dest=1
mkdir "$STATE"
for rel in "${files[@]}"; do
  [[ "$rel" == scripts/* ]] || continue
  install -D -m 600 "$PKG/$rel" "$DEST/$rel"
done
# -I ignores PYTHONPATH; add only the immutable dedicated package to sys.path.
cat > "$U" <<EOF
[Unit]
Description=NIFTY isolated market regime monitor and FEC shadow comparator
[Service]
Type=simple
WorkingDirectory=$DEST
ExecStart=$PY -I -B -u -c "import sys,runpy; sys.path.insert(0,'$DEST/scripts'); runpy.run_path('$DEST/scripts/nifty_oi_mrpe_forward_v1.py',run_name='__main__')" --repo $REPO --state-dir $STATE --port 8124
UMask=0077
Nice=15
CPUQuota=25%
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
"$PY" -I -B -u - <<'PY'
import json,time
from urllib.request import urlopen
for _ in range(20):
    try:
        with urlopen("http://127.0.0.1:8124/api/mrpe/status",timeout=2) as r:s=json.load(r)
        if s.get("updated_at") and s["model"]=="NIFTY_MRPE_FORWARD_V1" and s["observation_only"] is True and s["broker_execution_enabled"] is False:
            print("MRPE_API_PASS",s["session"],s["status"]);break
    except (OSError,ValueError):pass
    time.sleep(1)
else:raise SystemExit("MRPE_HTTP_NOT_READY")
PY
systemctl --user is-active --quiet "$UNIT"
after="$(capture)"
[[ "$before" == "$after" ]] || { echo "PROTECTED_SERVICE_STATE_CHANGED_ABORT_NEW_INSTALL"; exit 1; }
echo "MRPE_DEPLOYMENT_PASS"
echo "ONLY_NEW_SERVICE_STARTED; PROTECTED_SERVICES_UNCHANGED; NO_BROKER_ORDERS"
echo "STATE: $STATE"
echo "MONITOR: http://127.0.0.1:8124/"
trap - EXIT
