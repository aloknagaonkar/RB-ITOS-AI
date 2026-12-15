#!/usr/bin/env bash
set -euo pipefail
# Managed by hilega-sandbox-autostart-v1
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=${XDG_RUNTIME_DIR}/bus"
systemctl --user start hilega-upstox-sandbox.service
echo "Hilega sandbox service start requested"
