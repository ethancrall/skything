#!/usr/bin/env bash
# Optional: set the Car Thing's clock from an iPhone over Bluetooth.
#   bash bluetooth.sh          install, then pair a phone
#   bash bluetooth.sh pair     pair a phone
#   bash bluetooth.sh update   upload changes to phone-clock.py, keeping the pairing
#   bash bluetooth.sh status   show what is happening, for troubleshooting
#   bash bluetooth.sh remove   turn it off
set -euo pipefail
cd "$(dirname "$0")"
IP="${CARTHING:-192.168.7.2}"
HOST="superbird@$IP"
CMD="${1:-install}"
case "$CMD" in install|pair|update|status|remove) ;; *) sed -n '2,7p' "$0"; exit 1;; esac

# One shared connection, so you type the password once per connection. For the install it also
# lets the Car Thing download packages through this computer (-R), only while this runs.
SOCK="$(mktemp -u /tmp/carthing-XXXXXX)"
OPTS=(-o ConnectTimeout=5 -o ControlPath="$SOCK")
connect() { ssh -fNM "${OPTS[@]}" "$@" "$HOST"; }
disconnect() { ssh "${OPTS[@]}" -O exit "$HOST" 2>/dev/null || true; }
trap disconnect EXIT
if [ "$CMD" = install ]; then connect -o ExitOnForwardFailure=yes -R 1080; else connect; fi
run() { ssh "${OPTS[@]}" "$HOST" "$@"; }

restart() {
  echo "Restarting the Car Thing to start Bluetooth..."
  run "sudo reboot" 2>/dev/null || true
  disconnect
  sleep 15
  for _ in $(seq 60); do
    if timeout 2 bash -c "exec 3<>/dev/tcp/$IP/22" 2>/dev/null; then
      sleep 3
      echo "It's back. You may need to enter the password again."
      connect
      return
    fi
    sleep 2
  done
  echo "The Car Thing hasn't come back at $IP after two minutes. If its screen is on, this"
  echo "computer's USB network needs reconnecting. Then run: bash bluetooth.sh pair"
  exit 1
}

pair() {
  if ! run 'for _ in $(seq 30); do [ -d /sys/class/bluetooth/hci0 ] && exit 0; sleep 1; done; exit 1'; then
    echo "The Bluetooth chip did not start. Run 'bash bluetooth.sh status' for details."
    exit 1
  fi
  echo
  echo "On your iPhone, open the nRF Connect app, scan, and tap Connect next to \"Car Thing\"."
  echo "Accept the pairing request. (Some iOS versions also list it in Settings > Bluetooth.)"
  echo "You have 3 minutes. Waiting..."
  # Print new log lines until the clock is set. A cursor is used because the clock itself may jump.
  run 'sudo sh -s' <<'REMOTE' || true
btmon > /run/skything/trace 2>&1 &
TRACE=$!
LOG="journalctl -q -u skything-clock -o cat --cursor-file=/run/skything/cursor"
$LOG -n 1 >/dev/null
cut -d' ' -f1 /proc/uptime > /run/skything/pair
END=$(( $(cut -d. -f1 /proc/uptime) + 180 ))
while [ "$(cut -d. -f1 /proc/uptime)" -lt $END ]; do
  NEW="$($LOG)"
  [ -n "$NEW" ] && echo "$NEW"
  case "$NEW" in *"Clock set from phone"*) break;; esac
  sleep 2
done
kill $TRACE 2>/dev/null
sleep 1
REMOTE
  echo
  if run "grep -q true /run/skything/clock.js"; then echo "Done. The clock now follows your phone."
  else
    # Keep only the pairing conversation, and never any keys
    run "sudo cat /run/skything/trace" | awk '
      function flush() { if (keep && !secret) printf "%s", block; block = ""; keep = secret = 0 }
      /^[<>@=]/ { flush() }
      { block = block $0 "\n" }
      /SMP:|Pair Device|User Confirm|Authentication Failed|Disconnect|Encryption Change|Connection Complete/ { keep = 1 }
      /[Kk]ey Request Reply|Start Encryption|New Long Term|New Identity|Identity Information|Encryption Information|Signing|Load / { secret = 1 }
      END { flush() }' > pairing-trace.txt
    echo "No time received. Details are in $PWD/pairing-trace.txt"
  fi
  run "sudo rm -f /run/skything/trace"
}

case "$CMD" in
  install)
    run "sudo date -u -s @$(date +%s) >/dev/null"     # downloads fail if the clock is far off
    tar -C bluetooth -cf - . | run "rm -rf /tmp/skything-bt && mkdir -p /tmp/skything-bt && tar -C /tmp/skything-bt -xf -"
    run "sudo sh /tmp/skything-bt/install.sh"
    restart
    pair ;;
  pair) pair ;;
  update)
    tar -C bluetooth -cf - bt-start.sh phone-clock.py | run "sudo tar -C /opt/skything --no-same-owner -xf - && sudo systemctl restart skything-clock"
    echo "Updated." ;;
  status)
    run "uname -r; grep PRETTY /etc/os-release; date; ls -l /lib/firmware/brcm/ 2>&1; ls /sys/class/bluetooth 2>&1
      cat /run/skything/clock.js 2>&1
      systemctl --no-pager -n 0 status skything-bt bluetooth skything-clock 2>&1 | grep -E '●|○|×|Active'
      sudo dmesg | grep -iE 'bluetooth|bcm|ttyS1' | tail -n 15
      sudo journalctl --no-pager -u skything-bt -u bluetooth -u skything-clock -n 40 -o short" ;;
  remove)
    run "sudo systemctl stop skything-clock skything-bt bluetooth; sudo systemctl --no-reload disable skything-clock skything-bt bluetooth; sudo rm -f /run/skything/clock.js"
    echo "Turned off. Also forget \"Car Thing\" in your phone's Bluetooth settings." ;;
esac
