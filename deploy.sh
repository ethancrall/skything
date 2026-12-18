#!/usr/bin/env bash
# Upload ./ui to the Car Thing, set its clock from this computer, and restart the screen.
#   bash deploy.sh         do everything
#   bash deploy.sh clock   only set the clock (after a power loss, for example)
set -euo pipefail
cd "$(dirname "$0")"
HOST="superbird@${CARTHING:-192.168.7.2}"
PAGE="file:///home/superbird/ui/index.html"

# Share one connection so you type the password at most once.
SOCK="$(mktemp -u /tmp/carthing-XXXXXX)"
run() { ssh -o ConnectTimeout=5 -o ControlMaster=auto -o ControlPath="$SOCK" -o ControlPersist=20 "$HOST" "$@"; }
trap 'ssh -o ControlPath="$SOCK" -O exit "$HOST" 2>/dev/null || true' EXIT

run true
run "sudo date -u -s @$(date +%s) >/dev/null"
echo "Clock set."
[ "${1:-}" = clock ] && exit 0

tar -C ui -cf - . | run "mkdir -p ~/ui && tar -C ~/ui -xf -"
run "sudo sed -i 's|\"url\": \"[^\"]*\"|\"url\": \"$PAGE\"|' /etc/kiosk/config.json && sudo systemctl restart kiosk"
echo "Uploaded. The screen should come back in under a minute."
