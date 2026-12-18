#!/usr/bin/env python3
"""Set the system clock from a paired iPhone over Bluetooth.

iPhones offer the standard Current Time Service to paired Bluetooth LE devices.
This pairs with a phone, then finds it again after each restart and reads the time.
Either side can start the connection: the Car Thing advertises itself and also looks
for the paired phone, because iPhones don't reliably reconnect on their own.
Pairing is only accepted for a few minutes after `bluetooth.sh pair`.
"""
import ctypes
import datetime as dt
import os
import socket
import struct
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

NAME = 'Car Thing'
FALLBACK_ZONE = 'America/Chicago'      # used only if the phone doesn't send its time zone
PAIR_SECONDS = 180
REREAD_SECONDS = 1800
RETRY_SECONDS = 20
DIAL_PAUSE_SECONDS = 8                 # rest between attempts to reach the phone
RUN = Path(os.environ.get('SKYTHING_RUN', '/run/skything'))
STATE = Path(os.environ.get('SKYTHING_STATE', '/var/lib/skything'))

BLUEZ = 'org.bluez'
PROPS = 'org.freedesktop.DBus.Properties'
ADAPTER, DEVICE, CHAR = BLUEZ + '.Adapter1', BLUEZ + '.Device1', BLUEZ + '.GattCharacteristic1'
ADVERT, AGENT = BLUEZ + '.LEAdvertisement1', BLUEZ + '.Agent1'
ANCS = '7905f431-b5ce-4e99-a40f-4b1e122d00d0'   # asking for this makes iPhones list the device
CURRENT_TIME = '00002a2b-0000-1000-8000-00805f9b34fb'
LOCAL_INFO = '00002a0f-0000-1000-8000-00805f9b34fb'
# Apple Media Service, remote command characteristic. Subscribing only tells us which playback
# commands are available; accessories that use this service are ones iOS tends to reconnect to.
MEDIA_COMMANDS = '9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2'


def log(msg):
    print(msg, flush=True)


def set_clock(t):
    time.clock_settime(time.CLOCK_REALTIME, t)


def decode_time(value, info=None):
    """Turn the phone's local time, and its time zone if given, into a Unix time."""
    year, month, day, hour, minute, second = struct.unpack('<HBBBBB', bytes(value[:7]))
    fraction = value[8] / 256 if len(value) > 8 else 0
    zone = ZoneInfo(FALLBACK_ZONE)
    if info is not None and len(info) >= 2:
        offset, dst = struct.unpack('bB', bytes(info[:2]))   # both in quarter hours
        if -48 <= offset <= 56 and dst in (0, 2, 4, 8):
            zone = dt.timezone(dt.timedelta(minutes=15 * (offset + dst)))
    return dt.datetime(year, month, day, hour, minute, second, tzinfo=zone).timestamp() + fraction


def pairing_open():
    try:
        return time.monotonic() - float((RUN / 'pair').read_text()) < PAIR_SECONDS
    except (OSError, ValueError):
        return False


class Rejected(dbus.DBusException):
    _dbus_error_name = 'org.bluez.Error.Rejected'


class Agent(dbus.service.Object):
    """Answers pairing requests, only while pairing is open."""

    def check(self):
        if not pairing_open():
            raise Rejected('Pairing is closed')

    @dbus.service.method(AGENT, in_signature='ou')
    def RequestConfirmation(self, _device, passkey):
        self.check()
        log(f'Pairing code: {passkey:06d}. It should match the one on your phone.')

    @dbus.service.method(AGENT, in_signature='o')
    def RequestAuthorization(self, _device):
        self.check()
        log('Accepted the pairing request.')

    @dbus.service.method(AGENT, in_signature='os')
    def AuthorizeService(self, _device, _uuid):
        pass

    @dbus.service.method(AGENT)
    def Cancel(self):
        log('The phone cancelled pairing.')

    @dbus.service.method(AGENT)
    def Release(self):
        pass


class Advert(dbus.service.Object):
    @dbus.service.method(PROPS, in_signature='s', out_signature='a{sv}')
    def GetAll(self, _interface):
        return {'Type': 'peripheral', 'LocalName': NAME, 'Discoverable': dbus.Boolean(True),
                'SolicitUUIDs': dbus.Array([ANCS], signature='s')}

    @dbus.service.method(ADVERT)
    def Release(self):
        pass


class PhoneClock:
    def __init__(self, bus):
        self.bus = bus
        self.agent = Agent(bus, '/skything/agent')
        self.advert = Advert(bus, '/skything/advert')
        self.agent_ready = False
        self.adapter = None
        self.advertising = False
        self.busy = set()              # devices with a pairing or read in progress
        self.next_read = {}
        self.next_pair = {}            # don't rush: phones refuse repeated attempts
        self.last_error = ''
        self.dialing = False
        self.next_dial = 0
        self.dial_error = None
        self.subscribed = set()

    def get(self, path, interface):
        return dbus.Interface(self.bus.get_object(BLUEZ, path), interface)

    def tick(self):
        try:
            self.step()
            self.last_error = ''
        except dbus.DBusException as ex:
            if str(ex) != self.last_error:
                self.last_error = str(ex)
                log(f'Bluetooth is not ready: {ex.get_dbus_message()}')
        return True

    def step(self):
        objects = self.get('/', 'org.freedesktop.DBus.ObjectManager').GetManagedObjects()
        adapter = next((p for p, i in objects.items() if ADAPTER in i), None)
        if adapter != self.adapter:
            self.adapter, self.advertising = adapter, False
            log(f'Bluetooth chip ready: {objects[adapter][ADAPTER]["Address"]}' if adapter else 'Bluetooth chip went away')
            if adapter:
                announce_faster(adapter)
                use_legacy_pairing(adapter)
        if adapter is None:
            return
        if not self.agent_ready:
            manager = self.get('/org/bluez', BLUEZ + '.AgentManager1')
            # Simple pairing, without a code to compare. Pairing is only open for a few minutes.
            manager.RegisterAgent('/skything/agent', 'NoInputNoOutput')
            manager.RequestDefaultAgent('/skything/agent')
            self.agent_ready = True

        now, settings, window = objects[adapter][ADAPTER], self.get(adapter, PROPS), pairing_open()
        for key, want in (('Powered', True), ('Alias', NAME), ('Pairable', window)):
            if now.get(key) != want:
                settings.Set(ADAPTER, key, dbus.Boolean(want) if isinstance(want, bool) else want)

        connected = [(p, i[DEVICE]) for p, i in objects.items() if i.get(DEVICE, {}).get('Connected')]
        for path, device in connected:
            if path not in self.busy:
                self.handle(path, device, objects, window)
        gone = set(self.next_read) - {p for p, _ in connected}
        for path in gone:
            del self.next_read[path]
            self.subscribed.discard(path)
            log('Phone disconnected')

        # Advertise again after each connection; older controllers drop the advert when one is made.
        if connected and self.advertising:
            self.advertising = False
            self.get(adapter, BLUEZ + '.LEAdvertisingManager1').UnregisterAdvertisement('/skything/advert')
        elif not connected and not self.advertising:
            self.advertising = True
            self.get(adapter, BLUEZ + '.LEAdvertisingManager1').RegisterAdvertisement(
                '/skything/advert', dbus.Dictionary({}, signature='sv'),
                reply_handler=lambda: log(f'Visible to your phone as "{NAME}"'), error_handler=self.advert_failed)

        if not connected and not window and not self.dialing and time.monotonic() >= self.next_dial:
            phone = next((p for p, i in objects.items() if i.get(DEVICE, {}).get('Paired')), None)
            if phone:
                self.dial(phone)

    def dial(self, path):
        """Look for the paired phone and connect to it. Each attempt lasts up to about 20 seconds."""
        def reached():
            self.dialing = False
            self.dial_error = None
            log('Reached your phone')

        def failed(ex):
            self.dialing = False
            self.next_dial = time.monotonic() + DIAL_PAUSE_SECONDS
            if str(ex) != self.dial_error:
                self.dial_error = str(ex)
                log(f'Still looking for your phone ({ex.get_dbus_message()})')
        if self.dial_error is None:
            log('Looking for your phone')
        self.dialing = True
        self.get(path, DEVICE).Connect(reply_handler=reached, error_handler=failed, timeout=60)

    def advert_failed(self, ex):
        log(f'Could not advertise: {ex}')
        GLib.timeout_add_seconds(RETRY_SECONDS, lambda: setattr(self, 'advertising', False))

    def handle(self, path, device, objects, window):
        remote = self.get(path, DEVICE)
        if not device.get('Paired'):
            if not window:
                return remote.Disconnect(reply_handler=lambda: None, error_handler=lambda ex: None)
            if time.monotonic() < self.next_pair.get(path, 0):
                return None
            log('Phone connected. Accept the pairing request on it.')
            self.busy.add(path)

            def paired():
                self.busy.discard(path)
                self.get(path, PROPS).Set(DEVICE, 'Trusted', dbus.Boolean(True))
                (RUN / 'pair').unlink(missing_ok=True)
                log('Paired.')

            def failed(ex):
                self.busy.discard(path)
                self.next_pair[path] = time.monotonic() + RETRY_SECONDS
                log(f'Pairing failed: {ex}. Trying again in {RETRY_SECONDS} seconds if still connected.')
            return remote.Pair(reply_handler=paired, error_handler=failed, timeout=60)

        if not device.get('ServicesResolved') or time.monotonic() < self.next_read.get(path, 0):
            return None
        chars = {str(i[CHAR]['UUID']).lower(): p for p, i in objects.items()
                 if CHAR in i and p.startswith(path + '/')}
        self.next_read[path] = time.monotonic() + RETRY_SECONDS
        if CURRENT_TIME not in chars:
            log('Connected, but the phone is not offering the time yet.')
            return None
        self.busy.add(path)
        self.read_time(path, chars)
        return None

    def read_time(self, path, chars):
        def failed(ex):
            self.busy.discard(path)
            log(f'Could not read the time: {ex}')

        def got_info(info):
            started = time.monotonic()

            def got_time(value):
                self.busy.discard(path)
                try:
                    # The reading is about half a round trip old by now.
                    target = decode_time(value, info) + (time.monotonic() - started) / 2
                except (struct.error, ValueError) as ex:
                    log(f'The phone sent an invalid time: {ex}')
                    return
                change = target - time.time()
                if abs(change) > 1:
                    set_clock(target)
                self.next_read[path] = time.monotonic() + REREAD_SECONDS
                save_time()
                mark_synced(True)
                log(f'Clock set from phone (changed by {change:+.1f} s)')
                self.subscribe(path, chars)
            self.get(chars[CURRENT_TIME], CHAR).ReadValue({}, reply_handler=got_time, error_handler=failed, timeout=30)

        if LOCAL_INFO in chars:
            self.get(chars[LOCAL_INFO], CHAR).ReadValue(
                {}, reply_handler=got_info, error_handler=lambda ex: got_info(None), timeout=30)
        else:
            got_info(None)


    def subscribe(self, path, chars):
        if path in self.subscribed or MEDIA_COMMANDS not in chars:
            return
        self.subscribed.add(path)
        self.get(chars[MEDIA_COMMANDS], CHAR).StartNotify(
            reply_handler=lambda: log('Subscribed, so the phone should remember to reconnect'),
            error_handler=lambda ex: log(f'Could not subscribe: {ex}'), timeout=30)


def announce_faster(adapter):
    """Advertise every 152.5 ms, an interval Apple recommends, instead of every 1.28 s."""
    try:
        Path('/sys/kernel/debug/bluetooth', Path(adapter).name, 'adv_min_interval').write_text('244')
    except OSError as ex:
        log(f'Using slow announcements: {ex}')


def use_legacy_pairing(adapter):
    """Turn off LE Secure Connections, whose key exchange fails on the Car Thing's kernel.

    Phones then use the original Bluetooth LE pairing. BlueZ has no setting for this here,
    so ask the kernel directly (management command "Set Secure Connections").
    """
    command, family, control_channel = 0x002D, 31, 3
    index = int(Path(adapter).name[3:])
    try:
        with socket.socket(family, socket.SOCK_RAW, 1) as sock:
            # Python can't bind to the management channel itself
            address = struct.pack('<HHH', family, 0xFFFF, control_channel)
            if ctypes.CDLL(None, use_errno=True).bind(sock.fileno(), address, len(address)) != 0:
                raise OSError(ctypes.get_errno(), 'bind failed')
            sock.settimeout(3)
            sock.send(struct.pack('<HHHB', command, index, 1, 0))
            while True:
                reply = sock.recv(1024)
                event, about = struct.unpack_from('<HH', reply)
                if event in (1, 2) and about == index and len(reply) >= 9:
                    answered, status = struct.unpack_from('<HB', reply, 6)
                    if answered == command:
                        break
        log('Using legacy pairing' if status == 0 else f'Could not select legacy pairing (status {status})')
    except OSError as ex:
        log(f'Could not select legacy pairing: {ex}')


def mark_synced(ok):
    """The page loads this file to know whether the clock can be trusted."""
    temp = RUN / 'clock.tmp'
    temp.write_text(f'clockSynced({"true" if ok else "false"});\n')
    temp.replace(RUN / 'clock.js')


def save_time():
    temp = STATE / 'clock.tmp'
    temp.write_text(str(int(time.time())))
    temp.replace(STATE / 'clock')
    return True


def restore_time():
    """After a power loss, continue from the last saved time until the phone connects."""
    try:
        saved = int((STATE / 'clock').read_text())
    except (OSError, ValueError):
        return
    if time.time() < saved:
        set_clock(saved)
        log('Restored the last saved time')


def main():
    RUN.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    restore_time()
    if not (RUN / 'clock.js').exists():    # keep the state if only this program restarted
        mark_synced(False)
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    loop = GLib.MainLoop()
    # If the Bluetooth service restarts, start over; systemd runs this program again.
    bus.watch_name_owner(BLUEZ, lambda owner, seen=[False]: loop.quit() if not owner and seen[0]
                         else seen.__setitem__(0, seen[0] or bool(owner)))
    clock = PhoneClock(bus)
    clock.tick()
    GLib.timeout_add_seconds(2, clock.tick)
    GLib.timeout_add_seconds(300, save_time)
    loop.run()
    return 1


if __name__ == '__main__':
    sys.exit(main())
