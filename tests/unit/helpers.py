"""Shared by all tests: frames of a fake station, a fake cloud, golden register values. All serials are invented.

Loads the modules that do not need Home Assistant without running the package's __init__.py. In the tests with
Home Assistant the real package is used.
"""
import asyncio
import importlib
import pathlib
import sys
import types

from golden import GOLDEN

ROOT = pathlib.Path(__file__).parents[2]


def _load():
    try:
        import homeassistant  # noqa: F401
    except ImportError:
        package = types.ModuleType("bluetti_lan")
        package.__path__ = [str(ROOT / "custom_components" / "bluetti_lan")]
        sys.modules["bluetti_lan"] = package
        name = "bluetti_lan"
    else:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        name = "custom_components.bluetti_lan"
    return [importlib.import_module(f"{name}.{module}") for module in ("protocol", "registers", "station", "relay")]


p, registers, station_module, relay_module = _load()

SERIAL, SERIAL_100 = (golden["serial"] for golden in GOLDEN.values())
CONNECT = p.packet(0x10, b"\0\4MQTT\4\2\0\x32\0\1x")
PING, PONG = b"\xc0\0", b"\xd0\0"
CONNACK, SUBACK, DENIED = b"\x20\2\0\0", b"\x90\3\0\7\0", b"\x20\2\0\5"


def topic(prefix="SUB", serial=SERIAL, model="Elite 200 V2"):
    return f"{prefix}/{model}/{serial}".encode()


def subscribe(name):
    return p.packet(0x82, b"\0\7" + len(name).to_bytes(2, "big") + name + b"\0")


def login(name, model="Elite 200 V2"):
    """What a real station asks for: first a topic without a serial, in a packet of its own."""
    return CONNECT + subscribe(f"PUBLIC/{model}/POWER".encode()) + subscribe(name)


def publish(payload, serial=SERIAL, model="Elite 200 V2"):
    name = topic("PUB", serial, model)
    return p.packet(0x30, len(name).to_bytes(2, "big") + name + payload)


def report(start, values, address=1, **station):
    data = b"".join(v.to_bytes(2, "big") for v in values)
    modbus = bytes([address, 0x10]) + start.to_bytes(2, "big") + len(values).to_bytes(2, "big") + bytes([len(data)]) + data
    return publish(b"\1\xf8" + bytes(8) + modbus + p.crc16(modbus), **station)


def read_reply(start, values, address=1, **station):
    """The answer to a read request, as the phone app sends them."""
    data = b"".join(v.to_bytes(2, "big") for v in values)
    modbus = bytes([address, 3, len(data)]) + data
    return publish(b"\1\xf8\0" + start.to_bytes(2, "big") + bytes(5) + modbus + p.crc16(modbus), **station)


def event(text, **station):
    modbus = b"\1\x49\"" + text.encode("latin1") + b"\""
    return publish(b"\1\xf8" + bytes(8) + modbus + p.crc16(modbus), **station)


def echo(reg, value, **station):
    modbus = b"\1\6" + reg.to_bytes(2, "big") + value.to_bytes(2, "big")
    return publish(b"\1\xf8\x0f" + reg.to_bytes(2, "big") + bytes(5) + modbus + p.crc16(modbus), **station)


def switched(reg, value, **station):
    """What a station sends after it has switched an output: the echo of the command, then the event."""
    return echo(reg, value, **station) + event(f"{'ac_sw' if reg == p.AC_ON else 'dc_sw'}={value}", **station)


def refusal(reg, code=2, **station):
    """The station refuses a write: a Modbus exception."""
    modbus = b"\1\x86" + bytes([code])
    return publish(b"\1\xf8\x0f" + reg.to_bytes(2, "big") + bytes(5) + modbus + p.crc16(modbus), **station)


def identity_words(model, serial):
    text = model.encode().ljust(12, b"\0")
    return [int.from_bytes(text[i:i + 2], "little") for i in range(0, 12, 2)] + [
        int(serial) >> 16 * i & 0xFFFF for i in range(4)]


def main_report(model="Elite 200 V2", serial=SERIAL, topic_serial=None, **values):
    """Report 100 with the identity; values as r102=55."""
    words = [0] * 78
    words[10:20] = identity_words(model, serial)
    words[2] = 50
    for name, value in values.items():
        words[int(name[1:]) - 100] = value
    return report(100, words, serial=topic_serial or serial)


# Invented private texts, at the places where a station keeps passwords, addresses, the Wi-Fi name and serials.
PRIVATE = {7: "BTPASS4321", 1101: "BMSMODEL-SN0000001", 2200: "PIN54321", 6101: "PACKMODEL-SN0000002", 11000: "MODULE-SN0000003",
           11020: "LANADDRESS01", 11106: "HOMEWIFINAME-A", 11123: "GATE", 11127: "BLESERIAL-0000004", 12000: "HOMEWIFINAME-B",
           12100: "WIFIPASSWORD-1", 12161: "NETMASK1", 12205: "BLEKEY01", 13600: "CLOUDKEY-0000005", 13727: "CLOUDKEY-0000006"}


def text_words(text, order="little"):
    """Return a text as registers; "little" has the two characters of a register swapped, as in the model text."""
    data = text.encode() + b"\0" * (len(text) % 2)
    return [int.from_bytes(data[i:i + 2], order) for i in range(0, len(data), 2)]


def frames_of(golden, model, order="little", **changes):
    """All blocks of a golden station as PUBLISH packets. `changes`: r2012=1 replaces a register."""
    regs = dict(golden["regs"])
    for start, text in PRIVATE.items():
        regs.update(enumerate(text_words(text, order), start))
    regs.update(enumerate(identity_words(golden["text"], golden["serial"]), 110))
    regs.update({int(name[1:]): value for name, value in changes.items()})
    return [report(start, [regs.get(reg, 0) for reg in range(start, start + size)], serial=golden["serial"], model=model)
            for start, size in golden["blocks"]]


def golden_frames(model, **changes):
    """All blocks of a model, see golden.py."""
    return frames_of(GOLDEN[model], model, **changes)


def payload(pkt):
    return p.decode(p.parse_publish(pkt)[2])


class Fast(station_module.Settings):
    """Short times for the tests."""

    connect_timeout = 0.5
    cloud_reply_timeout = 0.2
    local_min = 0.6
    confirm_timeout = 0.3
    event_priority = 0.3
    tick = 0.05
    lookup_wait = 0.2


class FakeCloud:
    """mode: ok, silent (accepts, never answers), refuse (no connection), deny (refuses the login), drop (closes at once)."""

    host = address = source = lookup_age = None  # for the diagnostics

    def __init__(self):
        self.mode, self.received, self.writers, self.failures, self.delay = "ok", bytearray(), [], 0, 0
        self.denied = None     # client id: only this login is refused

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    def look_up(self):
        """Called by the relay at its start; the address of the fake one is known."""

    async def stop(self):
        """Called by the relay; the fake server is closed by `close`."""

    async def close(self):
        for writer in self.writers:
            writer.close()
        self.server.close()
        await asyncio.wait_for(self.server.wait_closed(), 3)

    def failed(self):
        self.failures += 1

    async def open(self, probe=False):
        await asyncio.sleep(self.delay)
        if self.mode == "refuse":
            raise ConnectionRefusedError
        return await asyncio.open_connection("127.0.0.1", self.port)

    async def handle(self, reader, writer):
        self.writers.append(writer)
        if self.mode == "drop":
            writer.close()
            return
        buf = bytearray()
        try:
            while data := await reader.read(4096):
                self.received += data
                buf += data
                if self.mode not in ("ok", "deny"):
                    continue
                for pkt in p.split_packets(buf):
                    deny = self.mode == "deny" or self.denied and pkt.endswith(self.denied.encode())
                    if answer := {1: DENIED if deny else CONNACK, 8: SUBACK, 12: PONG}.get(pkt[0] >> 4):
                        writer.write(answer)
        except OSError:
            pass
        writer.close()


async def until(check, timeout=2):
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.01)


async def expect(reader, data, timeout=2):
    got = await asyncio.wait_for(reader.readexactly(len(data)), timeout)
    assert got == data, (got, data)


async def closed(reader, timeout=2):
    try:
        return await asyncio.wait_for(reader.read(), timeout) == b""
    except ConnectionError:
        return True
