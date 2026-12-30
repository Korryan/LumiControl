"""Minimal OpenRGB SDK server (protocol 3) for tests with the real client library."""
import socket
import struct
import threading
import time

from openrgb.utils import (ControllerData, DeviceType, LEDData, MetaData, ModeColors, ModeData, ModeFlags, RGBColor,
                           ZoneData, ZoneType)

SAVE = 1 << 8
AUTOMATIC_SAVE = 1 << 9


def make_mode(index, name, flags, color_mode, colors=None, brightness=None):
    has = brightness is not None
    count = len(colors) if colors else None
    return ModeData(index, name, index, ModeFlags(flags), None, None, 0 if has else None, 100 if has else None,
                    1 if count else None, count, None, brightness, None, color_mode, colors)


def make_device(name, kind, zones, *, save=False, location="HID: \\\\?\\hid#vid_0b05&pid_19af&mi_02", brightness=None):
    static_flags = ModeFlags.HAS_MODE_SPECIFIC_COLOR | (SAVE if save else 0)
    native = ModeFlags.HAS_BRIGHTNESS if brightness is not None else 0
    modes = [make_mode(0, "Rainbow", 0, ModeColors.NONE),
             make_mode(1, "Direct", ModeFlags.HAS_PER_LED_COLOR | native, ModeColors.PER_LED, brightness=brightness),
             make_mode(2, "Static", static_flags, ModeColors.MODE_SPECIFIC, [RGBColor(255, 0, 0)])]
    total = sum(count for _name, count in zones)
    return ControllerData(
        name, MetaData("ASUS", "desc", "1", "SER", location), kind, [LEDData(f"LED {i}", i) for i in range(total)],
        [ZoneData(n, ZoneType.LINEAR, 0, 120, c, 0, 0) for n, c in zones], modes,
        [RGBColor(255, 255, 255)] * total, 0)


def cheap_keyboard():
    """Like OpenRGB's EVision keyboards: no Direct mode, every write goes to the keyboard's memory."""
    stored = ModeFlags.HAS_BRIGHTNESS | AUTOMATIC_SAVE
    own = ModeFlags.HAS_MODE_SPECIFIC_COLOR | ModeFlags.HAS_RANDOM_COLOR | ModeFlags.HAS_SPEED | stored
    red = [RGBColor(255, 0, 0)]
    modes = [make_mode(0, "Custom", ModeFlags.HAS_PER_LED_COLOR | stored, ModeColors.PER_LED, brightness=100),
             make_mode(1, "Color Wave", own, ModeColors.RANDOM, red, 100),
             make_mode(2, "Spectrum Cycle", ModeFlags.HAS_SPEED | stored, ModeColors.NONE, brightness=100),
             make_mode(3, "Breathing", own, ModeColors.RANDOM, red, 100)]
    for mode in modes[1:]:
        mode.speed_min, mode.speed_max, mode.speed = 5, 0, 2       # the slowest is the highest number
    return ControllerData("Cheap keys", MetaData("EVision", "", "1", "", "HID: x"), DeviceType.KEYBOARD,
                          [LEDData(f"Key {i}", i) for i in range(6)],
                          [ZoneData("Keyboard", ZoneType.LINEAR, 6, 6, 6, 0, 0)], modes, [RGBColor(0, 0, 0)] * 6, 0)


class FakeServer:
    def __init__(self, devices, port=0):
        self.devices = devices
        self.packets = []
        self.delay = 0.0        # time a slow device needs for one update
        self._clients = []
        self._server = socket.create_server(("127.0.0.1", port))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            self._clients.append(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    @staticmethod
    def _exact(client, size):
        data = b""
        while len(data) < size:
            part = client.recv(size - len(data))
            if not part:
                raise ConnectionError
            data += part
        return data

    def _serve(self, client):
        def reply(device, kind, data):
            client.sendall(struct.pack("4sIII", b"ORGB", device, kind, len(data)) + data)
        try:
            while True:
                _magic, device, kind, size = struct.unpack("4sIII", self._exact(client, 16))
                data = self._exact(client, size) if size else b""
                if kind == 40:
                    reply(0, 40, struct.pack("I", 6))       # like OpenRGB 1.1
                elif kind == 0:
                    reply(0, 0, struct.pack("I", len(self.devices)))
                elif kind == 1:
                    reply(device, 1, self.devices[device].pack(3))
                elif kind == 150:
                    reply(0, 150, struct.pack("IH", 6, 0))
                else:
                    if self.delay:
                        time.sleep(self.delay)
                    self.packets.append((kind, device, data))
                    if kind in (1101, 1102):
                        self.devices[device].active_mode = struct.unpack("i", data[4:8])[0]
        except OSError:
            pass

    def kinds(self):
        return [p[0] for p in self.packets]

    def notify_list_changed(self):
        for client in self._clients:
            client.sendall(struct.pack("4sIII", b"ORGB", 0, 100, 0))

    def stop(self):
        self._server.close()
        for client in self._clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()


def board():
    return make_device("ASUS PRIME B660M-A", DeviceType.MOTHERBOARD, [("Aura Mainboard", 2), ("Addressable 1", 3),
                                                                     ("Addressable 2", 0)], save=True)
