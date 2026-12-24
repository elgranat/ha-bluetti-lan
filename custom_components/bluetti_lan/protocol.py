"""BLUETTI Wi-Fi protocol: MQTT framing, Modbus-like frames, commands. No I/O and no Home Assistant here."""
import time

CONNECT, CONNACK, PUBLISH, PUBACK, SUBSCRIBE, SUBACK = 1, 2, 3, 4, 8, 9
PINGREQ, PINGRESP, DISCONNECT = 12, 13, 14
MODULE_HELLO, DEVICE_HELLO = 0x101, 0x102  # packet kinds of the vendor prelude, outside the MQTT range
MAX_PACKET = 1024 * 1024
MAX_PRELUDE = 256
MAX_FRAME = 1024  # a station frame carries at most 127 registers

SOC, STATUS_BITS, GRID_V, CELL_COUNT = 102, 124, 1314, 6300
GRID_INPUT, PV_INPUT = 1 << 4, 1 << 5  # in STATUS_BITS
MODEL_REGS, SERIAL_REGS = range(110, 116), range(116, 120)
WORK_MODE, AC_ON, DC_ON, SOC_LOW, SOC_HIGH = 2005, 2011, 2012, 2022, 2023
NOT_SUPPORTED = 404  # in a setting or an unused register; energy, power and voltage can really have this value

# The write guard. Nothing outside this table can ever be sent to a station by this integration.
# It is written out here on purpose instead of being taken from registers.py: a mistake there must not widen it.
# Never add 2006 (control event), 2013 (power off), 2206 (factory reset), 2246 (generator).
WRITABLE = {
    WORK_MODE: frozenset({1, 2, 4, 5}),
    AC_ON: frozenset({0, 1}),
    DC_ON: frozenset({0, 1}),
    2014: frozenset({0, 1}),
    2015: frozenset({1, 2, 3, 4}),
    2016: frozenset(range(5, 21)),
    2017: frozenset({0, 1}),
    2018: frozenset({1, 2, 3, 4}),
    2019: frozenset(range(10, 41)),
    2020: frozenset({0, 1, 2}),
    2021: frozenset({0, 1}),
    SOC_LOW: frozenset(range(5, 101)),
    SOC_HIGH: frozenset(range(5, 101)),
    2067: frozenset({2, 3, 4, 5}),
}


class FramingError(ValueError):
    """The stream is not MQTT."""


class WriteRefused(ValueError):
    """The register or the value is not on the list of allowed writes."""


def split_packets(buf):
    """Cut complete MQTT packets and vendor prelude frames off the front of a bytearray.

    Prelude: `00 <type 1 or 2> <length:2> <body>`, sent by a station after a cold start, mixed with MQTT.
    Learned from https://github.com/citroale90/ha-bluetti-local (MIT), proven there on an EL30V2.
    The body holds identifiers: never log it.
    """
    while len(buf) >= 2:
        if buf[0] == 0:
            if buf[1] not in (1, 2):
                raise FramingError("not MQTT")
            if len(buf) < 4:
                return
            size = int.from_bytes(buf[2:4], "big")
            if size > MAX_PRELUDE:
                raise FramingError("prelude too large")
            if len(buf) < 4 + size:
                return
            pkt = bytes(buf[:4 + size])
            del buf[:4 + size]
            yield pkt
            continue
        if buf[0] >> 4 not in range(1, 15) or 0x10 < buf[0] < 0x20:  # CONNECT has no flags; 0x16 is TLS
            raise FramingError("not MQTT")
        size, i = 0, 1
        while True:
            if i >= len(buf):
                return
            if i > 4:
                raise FramingError("bad length")
            size |= (buf[i] & 127) << 7 * (i - 1)
            i += 1
            if not buf[i - 1] & 128:
                break
        size += i
        if size > MAX_PACKET:
            raise FramingError("packet too large")
        if len(buf) < size:
            return
        pkt = bytes(buf[:size])
        del buf[:size]
        yield pkt


def packet(first_byte, body):
    """Build an MQTT packet."""
    n, out = len(body), bytearray([first_byte])
    while True:
        n, low = n >> 7, n & 127
        out.append(low | (128 if n else 0))
        if not n:
            return bytes(out) + body


def kind_of(pkt):
    """MQTT packet type, or MODULE_HELLO / DEVICE_HELLO."""
    return 0x100 + pkt[1] if pkt[0] == 0 else pkt[0] >> 4


def prelude_answer(kind):
    """Answer a prelude frame as the vendor does; its clock runs eight hours behind UTC."""
    if kind == MODULE_HELLO:
        return b"\0\1\0\4" + ((int(time.time()) - 8 * 3600) & 0xFFFFFFFF).to_bytes(4, "big")
    return b"\0\2\0\1\1"


def body_of(pkt):
    """Return the packet without its fixed header."""
    i = 1
    while pkt[i] & 128:
        i += 1
    return pkt[i + 1:]


def parse_publish(pkt):
    """Return (topic, packet id or None, payload)."""
    body = body_of(pkt)
    end = 2 + int.from_bytes(body[:2], "big")
    topic = body[2:end]
    if pkt[0] & 6:
        return topic, body[end:end + 2], body[end + 2:]
    return topic, None, body[end:]


def subscribe_topics(pkt):
    """Return (packet id, [topics])."""
    body, topics, i = body_of(pkt), [], 2
    while i + 2 < len(body):
        n = int.from_bytes(body[i:i + 2], "big")
        topics.append(body[i + 2:i + 2 + n])
        i += 3 + n
    return body[:2], topics


def suback(pkt):
    """Answer a SUBSCRIBE packet: every topic granted with QoS 0."""
    pid, topics = subscribe_topics(pkt)
    return packet(SUBACK << 4, pid + bytes(len(topics)))


def topic_serial(topic, prefix):
    """Return the serial from `<prefix>/<model>/<serial>`, None for any other topic."""
    parts = topic.split(b"/")
    if len(parts) != 3 or parts[0] != prefix or not parts[1]:
        return None
    serial = parts[2]
    if not 6 <= len(serial) <= 20 or not serial.isdigit():
        return None
    return serial.decode("ascii")


def odd_serial(topic, prefix):
    """Return (model, serial) as bytes if a topic looks like one of a station, but its serial cannot be used."""
    parts = topic.split(b"/")
    if (len(parts) != 3 or parts[0] != prefix or not parts[1] or not parts[2] or parts[2] in (b"+", b"#")
            or topic_serial(topic, prefix)):
        return None
    return parts[1], parts[2]


def crc16(data):
    """Modbus CRC, low byte first."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, "little")


def check_write(reg, value):
    """Raise WriteRefused unless this exact write is allowed."""
    if type(reg) is not int or type(value) is not int or value not in WRITABLE.get(reg, ()):
        raise WriteRefused(f"write of {value!r} to register {reg!r} is not allowed")


def write_command(topic, reg, value):
    """Build the MQTT packet of a write command. The only place where commands are made."""
    check_write(reg, value)
    r = reg.to_bytes(2, "big")
    modbus = b"\x01\x06" + r + value.to_bytes(2, "big")
    payload = b"\x01\xf8\x0f" + r + bytes(5) + modbus + crc16(modbus)
    return packet(PUBLISH << 4, len(topic).to_bytes(2, "big") + topic + payload)


def decode(payload):
    """Decode a station payload. None if unknown or damaged, else (kind, {register or name: value}).

    Kinds: "regs" report or read reply, "event" text event, "echo" the station repeats a write command,
    "refused" it refuses one: {register: error code}. Not yet seen on a real station; other models do it.
    """
    if not 14 <= len(payload) <= MAX_FRAME or payload[:2] != b"\x01\xf8":
        return None
    modbus = payload[10:]
    fc = modbus[1]
    if modbus[0] != 1 or crc16(modbus[:-2]) != modbus[-2:]:
        return None
    if fc == 0x49:
        event = {}
        for part in modbus[2:-2].decode("latin1").strip('"').split(","):
            name, _, value = part.partition("=")
            if value.isascii() and value.isdigit():
                event[name] = int(value)
        return ("event", event) if event else None
    if fc == 0x06 and len(modbus) == 8:
        return "echo", {int.from_bytes(modbus[2:4], "big"): int.from_bytes(modbus[4:6], "big")}
    if fc == 0x86 and len(modbus) == 5:
        return "refused", {int.from_bytes(payload[3:5], "big"): modbus[2]}
    if fc == 0x10 and len(modbus) > 9:
        start, data = int.from_bytes(modbus[2:4], "big"), modbus[7:-2]
    elif fc == 0x03:
        start, data = int.from_bytes(payload[3:5], "big"), modbus[3:-2]
        if modbus[2] != len(data):
            return None
    else:
        return None
    return "regs", {start + i // 2: int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data) - 1, 2)}


def report_header(payload):
    """Return (address, first register, length) of a report that a station sends by itself, None for anything else.

    `decode` takes only the address 1; other models may use another one.
    """
    modbus = payload[10:]
    if (not 14 <= len(payload) <= MAX_FRAME or payload[:2] != b"\x01\xf8" or modbus[1] != 0x10 or len(modbus) <= 9
            or crc16(modbus[:-2]) != modbus[-2:]):
        return None
    return modbus[0], int.from_bytes(modbus[2:4], "big"), len(modbus[7:-2]) // 2


def identity(regs):
    """Return (model text, serial number) from a report that holds registers 110-119, else None."""
    if any(reg not in regs for reg in (*MODEL_REGS, *SERIAL_REGS)):
        return None
    text = b"".join(regs[reg].to_bytes(2, "little") for reg in MODEL_REGS)  # ASCII with swapped bytes
    number = sum(regs[reg] << 16 * i for i, reg in enumerate(SERIAL_REGS))
    return text.rstrip(b"\0 ").decode("ascii", "replace"), number
