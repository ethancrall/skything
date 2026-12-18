#!/bin/sh
# Runs on the Car Thing as root. bluetooth.sh uploads and starts it.
set -eu
cd "$(dirname "$0")"

PACKAGES="bluez python3-dbus python3-gi tzdata"
if ! dpkg-query -W -f '${Status}\n' $PACKAGES 2>/dev/null | grep -c 'install ok installed' | grep -qx 4; then
  echo "Installing packages (this can take a few minutes)..."
  export DEBIAN_FRONTEND=noninteractive
  # Reach the Debian servers through the SSH connection to your computer
  PROXY="-o Acquire::http::Proxy=socks5h://127.0.0.1:1080 -o Acquire::https::Proxy=socks5h://127.0.0.1:1080"
  apt-get $PROXY -qq update
  apt-get $PROXY -qq -y --no-install-recommends install $PACKAGES >/dev/null
fi
command -v btattach >/dev/null || { echo "The bluez package here has no btattach."; exit 1; }

# The chip needs its vendor firmware. Copy it from the stock Spotify partition, which this image keeps.
if [ ! -f /lib/firmware/brcm/BCM20703A2.hcd ]; then
  mkdir -p /lib/firmware/brcm /tmp/stock
  found=""
  for part in /dev/system_a /dev/system_b; do
    mount -t ext4 -o ro,noload "$part" /tmp/stock 2>/dev/null || continue
    found="$(find /tmp/stock -name '*.hcd' 2>/dev/null | sort | head -n 1)"
    if [ -n "$found" ]; then
      cp "$found" /lib/firmware/brcm/BCM20703A2.hcd
      cp "$found" /lib/firmware/brcm/BCM.hcd
      echo "Copied Bluetooth firmware from $part: ${found#/tmp/stock}"
    fi
    umount /tmp/stock
    [ -n "$found" ] && break
  done
  [ -n "$found" ] || { echo "No Bluetooth firmware found on the stock partitions."; exit 1; }
fi

# Low energy only, so phones don't treat this as a speaker or car stereo
CONF=/etc/bluetooth/main.conf
if grep -q '^ControllerMode' $CONF; then sed -i 's/^ControllerMode.*/ControllerMode = le/' $CONF
else sed -i '0,/^\[General\]/s//[General]\nControllerMode = le/' $CONF; fi

mkdir -p /opt/skything
cp bt-start.sh phone-clock.py /opt/skything/
chmod 755 /opt/skything/bt-start.sh
cp skything-bt.service skything-clock.service /etc/systemd/system/
# This kernel reports /run as having no space, so systemd refuses daemon-reload.
# Enable without reloading; bluetooth.sh restarts the device to load the services.
systemctl --no-reload enable bluetooth skything-bt skything-clock 2>/dev/null
for unit in bluetooth skything-bt skything-clock; do
  [ "$(systemctl is-enabled $unit 2>/dev/null)" = enabled ] || { echo "Could not enable $unit."; exit 1; }
done
sync
echo "Installed."
