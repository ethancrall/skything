# skything

A desk display for the discontinued Spotify Car Thing. It shows the real sky over Nashville and a focus timer you wind with the dial.

It is one HTML page stored on the device. There are no accounts, APIs or build step, and it doesn't need an internet connection.

![The sky screen at dawn, noon, sunset and night](docs/sky.png)

![The focus timer at 50, 25 and 6 minutes, and when time is up](docs/timer.png)

## Controls

| Input | Sky | Timer |
|---|---|---|
| Button 1 | | Go to the sky |
| Button 2 | Go to the timer | |
| Turn the dial | Look ahead or back, 10 minutes per click | Set the time, up to 60 minutes |
| Press the dial | Return to now | Start or pause |
| Small button by the dial | Return to now | Reset |

**Sky:** the view faces south. The sun, moon, moon phase and bright stars are calculated from the date and location. The skyline is decorative.

**Timer:** the top edge of the sun lines up with the minutes left on the scale. The timer starts 2 seconds after you stop turning. When time is up, the sky brightens and dims for a minute.

## Requirements

- A Car Thing running [superbird-debian-kiosk](https://github.com/bishopdynamics/superbird-debian-kiosk). Flashing it removes the Spotify software, so follow that project's instructions and make a backup first.
- A Linux computer with `ssh` and NetworkManager. Other systems need an equivalent way to set the USB network address.

## Install

1. Plug in the Car Thing, let it boot, and find its network interface. It usually starts with `enx` or `usb`:

   ```bash
   ip -br link
   ```

2. Give your side of the USB link its address, using your interface name:

   ```bash
   sudo nmcli con add type ethernet con-name carthing ifname <interface> \
     ipv4.method manual ipv4.addresses 192.168.7.1/24 \
     ipv4.never-default yes ipv6.method disabled
   sudo nmcli con up carthing
   ```

3. Upload the page. The kiosk image's default password is `superbird`:

   ```bash
   bash deploy.sh
   ```

The script copies `ui/` to the device, sets its clock, points the kiosk browser at the page, and restarts it. To use a different address, run `CARTHING=<address> bash deploy.sh`.

If the time is wrong after a power loss, run `bash deploy.sh clock`.

## Optional: set the clock from an iPhone

The Car Thing may lose the time when it is unplugged. This add-on reads the time from a paired iPhone over Bluetooth, so the display can run from any USB charger. It only reads the time.

```bash
bash bluetooth.sh
```

The script installs BlueZ on the device, downloading it through your computer's internet connection. It then waits for you to pair the phone. Some iOS versions don't list this kind of device in Settings, so use the free nRF Connect app to connect to "Car Thing" and accept the pairing request. You can delete the app afterwards. The chip's firmware is copied from the Car Thing's stock partition and isn't included here.

Pairing is only accepted for 3 minutes after running `bash bluetooth.sh` or `bash bluetooth.sh pair`. Until the phone connects after a restart, the sky screen says "Waiting for your phone". After each restart, the Car Thing looks for the paired phone and connects by itself. Use `bash bluetooth.sh status` to troubleshoot and `bash bluetooth.sh remove` to turn it off.

## Customize

The settings are at the top of the script in [`ui/index.html`](ui/index.html):

- `LAT`, `LON` and `TIME_ZONE` set the location. The view faces south, so it suits places north of the tropics.
- `DEFAULT_MINUTES` and `MAX_MINUTES` set the timer's range. The scale is drawn for 60 minutes.

To preview changes, open `ui/index.html` in a desktop browser at 800×480. Use keys `1` and `2`, the left and right arrows, Enter, and Escape.

The Car Thing has no graphics acceleration in this setup, so avoid blur effects and constant animation.

## License

The code is under the [MIT License](LICENSE). The embedded Jost typeface is under the [SIL Open Font License](docs/Jost-OFL.txt).

This project is not affiliated with Spotify.
