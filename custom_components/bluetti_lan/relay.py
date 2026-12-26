"""Relay between the stations and the BLUETTI cloud, with a local mode. No Home Assistant imports.

Row numbers refer to the table in docs/protocol.md, "Local mode".
"""
import asyncio
from collections import deque
import ipaddress
import logging
import os
import re
import secrets
import socket
import struct
import time

from . import protocol as p
from .registers import EXPERIMENTAL, MODELS, PUBLISHED
from .station import MAX_BLOCKS, NEVER, Settings, Station

log = logging.getLogger(__name__)

# A station belongs to one region; the connection does not say to which. There is no built-in address on purpose:
# when BLUETTI gives an address up, the unencrypted login of a station would go to its next owner.
CLOUD_HOSTS = ("iotde.bluettipower.com", "iotus.bluettipower.com", "iot.bluettipower.com")
CLOUD_PORT = 18760
DNS_SERVERS = ("1.1.1.1", "8.8.8.8")
NETWORK_ERRORS = (OSError, TimeoutError)
MAX_REJECTED = 20
MAX_WARNED = 100
MAX_DELAYS = 100


def query_public_dns(name, server, timeout=3, port=53):
    """A-record lookup that bypasses the home DNS, which points the name at this very host."""
    query = struct.pack(">HHHHHH", secrets.randbits(16), 0x0100, 1, 0, 0, 0)
    query += b"".join(bytes([len(x)]) + x.encode() for x in name.split(".")) + b"\0\0\1\0\1"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.connect((server, port))
        s.send(query)
        reply = s.recv(2048)
    if reply[:2] != query[:2] or reply[3] & 15 or reply[12:len(query)] != query[12:]:
        return None
    pos = len(query)
    for _ in range(int.from_bytes(reply[6:8], "big")):
        while reply[pos] and reply[pos] < 0xC0:
            pos += reply[pos] + 1
        pos += 2 if reply[pos] >= 0xC0 else 1
        kind, _, _, size = struct.unpack(">HHIH", reply[pos:pos + 10])
        pos += 10
        if kind == 1 and size == 4:
            return socket.inet_ntoa(reply[pos:pos + 4])
        pos += size
    return None


def is_public(address):
    """True for an address on the internet. A private one would be this very host: the relay would talk to itself."""
    try:
        return isinstance(address, str) and ipaddress.ip_address(address).is_global
    except ValueError:
        return False


class Cloud:
    """Knows the cloud address and opens connections to it.

    `address` is the last good one, kept by the caller for this host; `on_address(host, address)` tells a new one.
    """

    def __init__(self, settings=Settings, host=CLOUD_HOSTS[0], address=None, on_address=None):
        self.s, self.host = settings, host
        self.on_address = on_address or (lambda host, address: None)
        self.address, self.source = (address, "stored") if is_public(address) else (None, None)
        self.found_at = None                 # time of the last successful lookup
        self.checked = NEVER                 # the same, but forgotten when the address does not work
        self.asked = False                   # a lookup has ended, whatever it found
        self.warned = set()                  # kinds of trouble with the lookup that have been logged
        self.opened_at = NEVER               # when a connection has worked last
        self.failed_at = NEVER
        self.lookup = None

    @property
    def lookup_age(self):
        """Seconds since the last successful lookup, None if there was none."""
        return None if self.found_at is None else time.monotonic() - self.found_at

    def look_up(self):
        """Start a lookup of the address unless one is running."""
        if not self.lookup or self.lookup.done():
            self.lookup = asyncio.create_task(self.resolve())

    async def resolve(self):
        """Refresh the address once an hour. The servers are asked at the same time: one may be blocked."""
        if time.monotonic() - self.checked < 3600:
            return
        started = time.monotonic()
        asks = [asyncio.create_task(self._ask(server)) for server in DNS_SERVERS]
        answers = []
        try:
            for ask in asyncio.as_completed(asks):
                answers.append(found := await ask)
                if found:
                    self._found(found)
                    break
            else:
                self._lookup_failed(False in answers, started)
            self.asked = True
        finally:
            for ask in asks:
                ask.cancel()
            await asyncio.wait(asks)

    async def _ask(self, server):
        """Return the address, False for an answer that cannot be used, None for no answer."""
        try:
            found = await asyncio.to_thread(query_public_dns, self.host, server)
        except OSError as e:
            log.info("no answer to the address lookup from %s: %s", server, type(e).__name__)
            return None
        except (IndexError, struct.error):
            return False
        return found if is_public(found) else False

    def _lookup_failed(self, answered, started):
        """Warn once for each kind. Silence with a known address is one only if that address has worked since: no outage then."""
        kind = "wrong" if answered else "silent"
        if kind in self.warned or not (answered or not self.address or self.opened_at >= started):
            return
        self.warned.add(kind)
        if answered:
            log.warning("%s: the public DNS servers give no usable address. Does the router answer DNS queries itself?", self.host)
        else:
            log.warning(
                "%s: no answer from the DNS servers %s about the address of the cloud. If the internet works, something in the "
                "network blocks Home Assistant from asking them on UDP port 53. %s", self.host, " and ".join(DNS_SERVERS),
                "Until then the last known address is used, which may be out of date" if self.address else
                "Until this works the stations stay in local mode and the BLUETTI app does not reach them")

    def _found(self, address):
        new = address != self.address
        self.address, self.source = address, "lookup"
        self.checked = self.found_at = time.monotonic()
        if new:
            try:
                self.on_address(self.host, address)
            except Exception:
                log.exception("the address of the cloud could not be stored")

    def failed(self):
        """Remember a failure: for a while nobody waits for the cloud again."""
        self.failed_at = time.monotonic()

    async def open(self, probe=False):
        """Connect to the cloud. After a failure everyone goes local at once; only a probe tries earlier."""
        if not probe and time.monotonic() - self.failed_at < self.s.cloud_retry:
            raise ConnectionRefusedError("cloud failed a moment ago")
        try:
            link = await asyncio.wait_for(self.connect(), self.s.connect_timeout)
        except NETWORK_ERRORS:
            self.failed()
            self.checked = NEVER  # the address may have changed
            raise
        self.failed_at, self.opened_at = NEVER, time.monotonic()
        return link

    async def connect(self):
        """Open the TCP connection."""
        # The address lookup runs beside the connection, so a dead internet costs one timeout, not three.
        self.look_up()
        if not self.asked or not self.address:
            await asyncio.wait([self.lookup], timeout=self.s.lookup_wait)
        if not self.address:
            raise ConnectionRefusedError("the address of the cloud is not known")
        return await asyncio.open_connection(self.address, CLOUD_PORT)

    async def stop(self):
        """Cancel the address lookup."""
        if self.lookup and not self.lookup.done():
            self.lookup.cancel()
            await asyncio.wait([self.lookup])


def note(record, first, length, address=None):
    """Note first register and length of a block for the diagnostics; with `address`, of one that came from another address."""
    if (len(record["blocks"]) + sum(map(len, record.get("other_addresses", {}).values())) >= MAX_BLOCKS
            or address and record.get("reason") in ("serial_mismatch", "unusable_serial")):  # there it explains nothing
        return
    blocks = record.setdefault("other_addresses", {}).setdefault(address, {}) if address else record["blocks"]
    blocks[first] = length


class Session:
    """One TCP connection: relays to the cloud or, for a station, answers it ourselves.

    Who is there is learned from the topics. Until then, and for a phone app, bytes are only passed on.
    """

    def __init__(self, relay, reader, writer):
        self.relay, self.reader, self.writer = relay, reader, writer
        self.cloud_link, self.s = relay.cloud, relay.s
        self.station = None        # set once the identity is known
        self.serial = None         # from the topic
        self.text = None           # the model text in that topic
        self.peer = (writer.get_extra_info("peername") or (None,))[0]  # never logged
        self.held = False          # has had to wait for a station, see `join`
        self.distrusted = False    # the report contradicts the topic, or the model is unknown: relay only
        self.rejected = None       # the record about it in Relay.rejected
        self.sending = None        # (time, model text in the topic) of the first message under the serial
        self.noted = {"blocks": {}}  # what came on this connection, see `note`; the same as `rejected` once there is one
        self.values = {}           # register -> value until it is known who that is, then None; see `verify`
        self.refused = False       # the cloud has refused the login
        self.other = False         # talks like a phone app or an unknown client
        self.cloud = None          # writer to the cloud, None in local mode
        self.cloud_ok = None       # True once the cloud has answered, False in local mode
        self.cloud_task = None
        self.raw = False
        self.raw_since = None
        self.topic = None          # where the station listens for commands
        self.pending = []          # (request type, local answer, time): what the cloud still has to answer
        self.started = time.monotonic()
        self.cloud_since = self.local_since = None
        self.data_at = None        # time of the last frame used for the state
        self.station_buf, self.cloud_buf = bytearray(), bytearray()
        # What one received chunk gives to pass on is sent in one write: thousands of tiny ones block the event loop.
        self.to_station, self.to_cloud = bytearray(), bytearray()

    @property
    def label(self):
        """Name for the log; never the serial or the address."""
        return self.station.label if self.station else "client"

    async def run(self):
        """Serve the connection until it ends."""
        try:
            cloud_reader, cloud = await self.cloud_link.open()
            self.relay.cloud_opened()
            if self.writer.is_closing():
                cloud.close()
                return
            self.cloud, self.cloud_since = cloud, time.monotonic()
            self.cloud_task = asyncio.create_task(self.from_cloud(cloud_reader))
        except NETWORK_ERRORS:
            self.go_local("cloud unreachable")
        watch = asyncio.create_task(self.watch())
        try:
            await self.from_station()
        except OSError as e:
            log.info("%s: connection lost: %s", self.label, type(e).__name__)
        finally:
            if self.cloud and self.pending and time.monotonic() - self.pending[0][2] > self.s.cloud_reply_timeout / 2:
                self.cloud_link.failed()  # the station did not wait for a mute cloud: answer it at once next time
            tasks = [task for task in (watch, self.cloud_task) if task]
            for task in tasks:
                task.cancel()
            self.close()
            await asyncio.wait(tasks)

    def close(self):
        """Close both sides."""
        for w in (self.cloud, self.writer):
            if w:
                w.close()
        self.cloud = None

    def kill(self):
        """Drop the station connection together with everything not delivered yet.

        A graceful close would still deliver a queued "AC OFF" when the Wi-Fi comes back, long after the press.
        abort() drops our own queue, SO_LINGER 0 (set in claim) the one in the kernel.
        """
        self.writer.transport.abort()

    def send(self, data=b""):
        """Write to the station: first what was collected."""
        data = bytes(self.to_station) + data
        self.to_station.clear()
        if not data or self.writer.is_closing():
            return
        self.writer.write(data)
        if self.writer.transport.get_write_buffer_size() > self.s.max_backlog:
            log.warning("%s: does not read, dropping the connection", self.label)
            self.kill()

    def enter_raw(self, reason, buf):
        """Row 13: from now on pass bytes without looking at them."""
        if self.station:
            # The first two bytes are the type of the frame; what follows may hold identifiers.
            self.relay.warn_once(
                ("raw", self.serial), "%s: a frame of an unknown type (%s). It is passed on, but Home Assistant shows no "
                "data of this station until it connects again", self.label, buf[:2].hex(" "))
        else:
            log.info("%s: %s; raw relay for this connection", self.label, reason)
        self.relay.raw_connections += 1
        self.raw, self.raw_since, self.topic = True, time.monotonic(), None
        self.pending.clear()
        self.send(bytes(self.cloud_buf))
        self.send_cloud(bytes(self.station_buf))
        self.cloud_buf.clear()
        self.station_buf.clear()

    async def from_station(self):
        """Read the station until it goes away."""
        buf, idle = self.station_buf, self.s.first_byte
        while True:
            try:
                data = await asyncio.wait_for(self.reader.read(65536), idle)
                idle = self.s.station_dead
            except TimeoutError:
                log.info("%s: silent for %s s, closing", self.label, idle)
                self.kill()
                return
            if not data:
                return
            if self.raw:
                self.send_cloud(data)
                continue
            buf += data
            try:
                for pkt in p.split_packets(buf):
                    if not self.station_packet(pkt):
                        return
            except p.FramingError as e:
                if not self.cloud:
                    self.relay.raw_connections += 1
                    # Unknown bytes may hold identifiers: only their number is logged. 0x16: TLS of the phone app.
                    text, args = "%s: %s, %s bytes without the cloud; closing", (self.label, e, len(buf))
                    if buf[0] == 0x16:
                        log.info(text, *args)
                    else:
                        self.relay.warn_once((self.label, str(e)), text, *args)
                    return
                self.enter_raw(e, buf)
            finally:
                self.send()
                self.send_cloud()
            if len(self.pending) > self.s.max_pending:
                log.warning("%s: too many requests that the cloud does not answer, dropping the connection", self.label)
                self.kill()
                return

    def station_packet(self, pkt):
        """Handle one packet of the station. False: close the connection."""
        kind, answer = p.kind_of(pkt), None
        if kind in (p.MODULE_HELLO, p.DEVICE_HELLO):
            answer = p.prelude_answer(kind)  # does not identify the station: only a report with a valid CRC does
        elif kind == p.CONNECT:
            answer = p.packet(p.CONNACK << 4, b"\0\0")
        elif kind == p.SUBSCRIBE:
            answer = p.suback(pkt)
            for topic in p.subscribe_topics(pkt)[1]:
                if topic.startswith(b"PUBLIC/"):
                    continue  # a station asks for this first, in a packet of its own: says nothing about who it is
                serial = p.topic_serial(topic, b"SUB")
                if not self.claim(serial, topic):
                    return False
                if serial:
                    self.topic = topic
                elif odd := p.odd_serial(topic, b"SUB"):
                    self.reject("unusable_serial", odd[0].decode("ascii", "replace"), odd[1])
        elif kind == p.PINGREQ:
            answer = p.packet(p.PINGRESP << 4, b"")
        elif kind == p.PUBLISH:
            topic, pid, payload = p.parse_publish(pkt)
            if pid is not None and pkt[0] & 6 == 2:
                answer = p.packet(p.PUBACK << 4, pid)
            serial = p.topic_serial(topic, b"PUB")
            if not self.claim(serial, topic):
                return False
            if odd := p.odd_serial(topic, b"PUB"):
                self.reject("unusable_serial", odd[0].decode("ascii", "replace"), odd[1])
            if serial and not self.sending:
                self.sending = time.monotonic(), topic.split(b"/")[1].decode("ascii", "replace")
            if serial or self.rejected:
                self.take(payload)
        if self.cloud:
            self.to_cloud += pkt
        elif self.other:
            return False  # row 14: nobody but a station is answered locally
        if answer:
            if self.cloud:
                self.pending.append((kind, answer, time.monotonic()))
            else:
                self.to_station += answer
        return True

    def claim(self, serial, topic):
        """Take the serial from a topic. False if this connection already belongs to another serial."""
        if serial is None:
            self.other = self.serial is None
            return True
        if self.serial is None:
            self.serial, self.other = serial, False
            self.text = topic.split(b"/")[1].decode("ascii", "replace")
            # Whatever closes this socket, even the end of the process, must not deliver old commands later.
            self.writer.get_extra_info("socket").setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if os.name == "nt" else "ii", 1, 0))
            self.join()
        if self.serial != serial:
            log.warning("%s: the serial in the topic has changed, closing the connection", self.label)
            return False
        return True

    def join(self):
        """Speak for a known station. Row 8: not while a client with another address does so and sends data.

        The serial in a topic alone must not take a station away from it; the main report does, see `verify`.
        """
        station = self.relay.stations.get(self.serial)
        if not station or self.station or self.distrusted:
            return
        old = station.session
        if old and old.peer != self.peer and time.monotonic() - (old.data_at or old.started) < self.s.station_silence:
            if not self.held:
                self.held = True
                log.info("%s: a client with another address names its serial; not used before its main report", station.label)
                self.relay.drop_waiting(self)
            return
        if (name := MODELS.get(self.text)) in EXPERIMENTAL:
            station.correct(name)
        self.relay.bind(self, station)
        station.blocks.update(self.noted["blocks"])

    def take(self, payload):
        """Use a payload for the state. Nothing that goes wrong here may stop the relay."""
        try:
            decoded, header = p.decode(payload), p.report_header(payload)
            if self.relay.stopping:
                return
            if not decoded:
                if header:  # only its address is wrong
                    address, first, length = header
                    note(self.noted, first, length, str(address))
                return
            regs = decoded[1] if decoded[0] == "regs" else {}
            if regs:
                note(self.noted, min(regs), len(regs))
            found = p.identity(regs)
            if regs and not header:
                # The answer to a read request has its first register only in the header, and only of the tested models it is
                # known to be right there. Elsewhere a Wi-Fi name could pass for the identity or for a reading.
                model = self.station.model if self.station else MODELS.get(found[0]) if found else None
                if model is None or model in EXPERIMENTAL:
                    if self.station and len(self.station.blocks) < MAX_BLOCKS:
                        self.station.blocks[min(regs)] = len(regs)
                    return
            if found and not any(found):
                return  # not filled yet: its zeros are no statement
            if header and self.values is not None:  # not from the answer to a read request: its place is less certain
                self.values.update((str(reg), value) for reg, value in regs.items() if reg in PUBLISHED)
            # Blank identity registers are no statement, so they contradict nothing.
            if found and all(found) and self.serial and not self.distrusted:
                self.verify(*found)
            if self.distrusted and self.values:
                self.rejected.setdefault("registers", {}).update(self.values)
                self.values.clear()
            self.join()  # the client that had the station may be gone by now
            if self.station and self.station.session is self:
                self.station.feed(decoded)
                self.data_at = time.monotonic()
                self.relay.check(self.station)
        except Exception:
            log.exception("%s: a report could not be used", self.label)

    def verify(self, model, number):
        """Compare the main report with the topic. A new station appears only here."""
        name = MODELS.get(model)
        if name and number == int(self.serial):
            station = self.station or self.relay.stations.get(self.serial) or self.relay.add(self.serial, name)
            station.correct(name)
            if not self.station:
                self.relay.bind(self, station)
                station.blocks.update(self.noted["blocks"])  # those that came before the main report
            self.relay.accept(self.serial)
            self.rejected = self.values = None
            return
        self.distrusted = True
        self.reject("serial_mismatch" if name else "unknown_model", model, self.serial)
        # The values are shown only if the right serial proves that this model has the identity at the known place.
        # The record may be an older one: of another reason, or with values from when the serial was right.
        if number != int(self.serial) or not self.rejected or self.rejected["reason"] != "unknown_model":
            self.values = None
            (self.rejected or {}).pop("registers", None)
        self.relay.unbind(self)

    def reject(self, reason, model, serial):
        """Note once per connection why a station is only passed on. A better reason replaces "unidentified"."""
        if not self.rejected or self.rejected["reason"] == "unidentified":
            model = re.sub(r"[^A-Za-z0-9 .-]", "", model)
            # Other models may have the serial at this place.
            self.rejected = self.relay.reject(reason, re.sub(r"[0-9]{6,}", "...", model)[:24], serial)
            if reason == "unusable_serial":
                self.values = None
            if self.rejected:
                noted, self.noted = self.noted, self.rejected  # from now on the same: later blocks get into the record
                for address, blocks in ((None, noted["blocks"]), *noted.get("other_addresses", {}).items()):
                    for first, length in blocks.items():
                        note(self.noted, first, length, address)

    def check_identity(self):
        """Row 16: the station sends, but does not say in the known way which one it is. The owner has to get to know that."""
        if (self.sending and not self.station and self.serial not in self.relay.stations and not self.rejected and not self.distrusted
                and time.monotonic() - self.sending[0] > self.s.identify):
            self.reject("unidentified", self.sending[1], self.serial)

    def warn_refused(self):
        """Tell the owner that the cloud does not want his station, as soon as it is known to be one."""
        if self.refused and self.station:
            self.relay.warn_once(
                ("refused", self.serial), "%s: the cloud server %s refuses the login of this station. Home Assistant goes on "
                "without the cloud, but the BLUETTI app does not reach the station. Is it registered in another region? The cloud "
                "server can be changed with 'Reconfigure'", self.label, self.cloud_link.host)

    @property
    def can_command(self):
        """True if a command can be sent now."""
        # MQTT 3.1.1: the first packet for a client is the answer to its login, which the cloud may still owe.
        login_open = any(kind == p.CONNECT for kind, _, _ in self.pending)
        return not self.raw and self.topic is not None and not login_open and not self.writer.is_closing()

    def command(self, reg, value):
        """Send a write command; the guard in protocol.write_command has the last word."""
        self.send(p.write_command(self.topic, reg, value))

    def send_cloud(self, data=b""):
        """Write to the cloud: first what was collected. Never wait: a dead link must not stop reading the station."""
        data = bytes(self.to_cloud) + data
        self.to_cloud.clear()
        if not data or not self.cloud:
            return
        self.cloud.write(data)
        if self.cloud.transport.get_write_buffer_size() > self.s.max_backlog:
            self.go_local("cloud does not read")

    async def from_cloud(self, reader):
        """Read the cloud until it goes away."""
        reason, buf = "cloud closed the connection", self.cloud_buf
        try:
            while data := await reader.read(65536):
                if self.raw:
                    self.send(data)
                    continue
                buf += data
                try:
                    for pkt in p.split_packets(buf):
                        if p.kind_of(pkt) == p.CONNACK and pkt[3:4] != b"\0":
                            # Not `failed`: the others may be welcome.
                            self.refused = True
                            self.go_local("the cloud refuses the login")
                            self.warn_refused()
                            return
                        self.answered(pkt)
                        self.set_cloud(True)
                        self.to_station += pkt
                except p.FramingError as e:
                    self.enter_raw(e, buf)
                finally:
                    self.send()
        except OSError as e:
            reason = f"cloud error: {type(e).__name__}"
        self.go_local(reason)

    def answered(self, pkt):
        """Strike a request off the list when the cloud answers it."""
        reply_to = {p.CONNACK: p.CONNECT, p.SUBACK: p.SUBSCRIBE, p.PINGRESP: p.PINGREQ, p.PUBACK: p.PUBLISH}
        kind = p.kind_of(pkt)
        prelude = kind in (p.MODULE_HELLO, p.DEVICE_HELLO)
        request = kind if prelude else reply_to.get(kind)
        for i, item in enumerate(self.pending):
            # The time in the answer to a prelude differs from ours, its first 4 bytes do not.
            if item[0] == request and (not prelude or item[1][:4] == pkt[:4]):
                # The cloud works; if it has passed over a vendor frame, it does not know it.
                self.pending[:i + 1] = [older for older in self.pending[:i] if older[0] < 0x100]
                return

    def set_cloud(self, ok):
        """Tell the station whether the cloud serves it. The end of a connection says nothing about that."""
        self.cloud_ok = ok
        station = self.station
        if station and station.session is self and station.cloud != ok:
            station.cloud = ok
            station.notify()

    def go_local(self, reason):
        """Rows 1-3: go on without the cloud."""
        if self.local_since is not None:
            return
        log.info("%s: local mode, %s", self.label, reason)
        self.local_since = time.monotonic()
        cloud, self.cloud = self.cloud, None
        self.set_cloud(False)
        if cloud:
            cloud.transport.abort()
        if self.cloud_task and self.cloud_task is not asyncio.current_task():
            self.cloud_task.cancel()
        if self.raw or self.other:
            self.writer.close()
            return
        for kind, answer, _ in self.pending:
            self.to_station += p.prelude_answer(kind) if kind == p.MODULE_HELLO else answer  # with the time of now
        self.pending.clear()
        self.send()

    async def watch(self):
        """Detect a silently dead cloud; leave local mode when the cloud is reachable again."""
        delays = self.relay.back_in
        while True:
            await asyncio.sleep(min(1, self.s.cloud_reply_timeout / 4))
            self.check_identity()
            now, delay = time.monotonic(), delays.get(self.serial, self.s.local_min)
            if self.cloud and now - self.cloud_since > self.s.local_min:
                delays.pop(self.serial, None)
            if self.cloud and self.pending and now - self.pending[0][2] > self.s.cloud_reply_timeout:
                self.cloud_link.failed()
                self.go_local("cloud does not answer")
            elif self.local_since is not None and now - self.local_since > delay:
                try:
                    _, probe = await self.cloud_link.open(probe=True)
                    probe.close()
                except NETWORK_ERRORS:
                    self.local_since = time.monotonic() - delay + min(60, self.s.local_min)
                    continue
                if self.station and self.station.waiting:
                    continue  # do not cut off a command under way
                # The probe proves little: if the return does not last, the next one comes later. Each station has its own
                # delay, because the cloud may refuse one and serve the others. It is not counted at the end of a cloud
                # link: a station names itself only after the login, so there a refused one has no serial yet.
                if self.serial in delays or len(delays) < MAX_DELAYS:
                    delays[self.serial] = min(2 * delay, 12 * self.s.local_min)
                log.info("%s: cloud is back, asking the station to reconnect", self.label)
                self.kill()
                return


class Relay:
    """The TCP server and the stations behind it."""

    def __init__(self, settings=Settings, cloud=None, on_update=None, on_rejected=None):
        self.s = settings
        self.cloud = cloud or Cloud(settings)
        self.on_update = on_update or (lambda station: None)  # new station, or its cells or version became known
        self.on_rejected = on_rejected or (lambda: None)  # an entry of `rejected` has come or gone
        self.stations = {}         # serial -> Station
        # serial -> {"reason", "model", "count" of connections, "blocks": {start: length}}; perhaps also
        # "other_addresses": {address: {start: length}} and "registers": {register: value}
        self.rejected = {}
        self.rejected_at = {}      # serial -> when such a station was last seen here
        self.connections = 0       # since the start
        self.raw_connections = 0   # those of them that turned out not to be MQTT
        self.opened = deque(maxlen=settings.max_sessions)  # when the latest connections to the cloud were made
        self.reported = {}         # serial -> what on_update was told last
        self.no_reset = {}         # serial -> time until which `reset_useless` leaves the station alone
        self.back_in = {}          # serial -> time in local mode before the cloud is tried again, if not local_min (row 4)
        self.sessions = set()
        self.tasks = set()
        self.warned = set()
        self.server = self.ticker = None
        self.stopping = False

    def add(self, serial, model, cells=None):
        """Create a station: from storage at start, or after its first verified report."""
        station = self.stations[serial] = Station(serial, model, self.s, cells)
        return station

    def forget(self, serial):
        """Remove a station that is not connected. False if it is."""
        station = self.stations.get(serial)
        if station and (station.session or station.online):
            return False
        self.stations.pop(serial, None)
        self.reported.pop(serial, None)
        self.no_reset.pop(serial, None)
        self.back_in.pop(serial, None)
        return True

    def check(self, station):
        """Report a new station or a new fact about it."""
        facts = station.model, station.cells, station.firmware
        if self.reported.get(station.serial) != facts:
            self.reported[station.serial] = facts
            self.on_update(station)

    def reject(self, reason, model, serial):
        """Note a station that cannot be used. Returns the record, None if there are too many.

        The records are shown to the user and in the diagnostics, their key (the serial) never.
        """
        record = self.rejected.get(serial)
        if record and (reason == "unidentified" or (record["reason"], record["model"]) == (reason, model)):
            # "unidentified" says less than any other reason, so it replaces none.
            record["count"] += 1
            return record
        if not record and len(self.rejected) >= MAX_REJECTED:
            return None
        self.warn_once((reason, serial), {
            "unknown_model": "unknown model '%s': connected to the cloud only, no device is created",
            "serial_mismatch": "%s: the serial in a report differs from the topic; passed on, but not used",
            "unusable_serial": "%s: the serial in a topic does not have 6 to 20 digits; passed on, but not used",
            "unidentified": "%s: sends data, but no report that says which station it is; passed on, but no device is created",
        }[reason], model)
        record = self.rejected[serial] = {"reason": reason, "model": model, "count": 1, "blocks": {}}
        self.on_rejected()
        return record

    def accept(self, serial):
        """The station is all right now, or gone."""
        if self.rejected.pop(serial, None):
            self.on_rejected()

    def warn_once(self, key, text, *args):
        """Log a warning the first time, later only at the level INFO."""
        first = key not in self.warned and len(self.warned) < MAX_WARNED
        if first:
            self.warned.add(key)
        log.log(logging.WARNING if first else logging.INFO, text, *args)

    def warn_loop(self, what):
        """Say what a loop looks like and where it comes from."""
        self.warn_once("loop", "%s. If the router redirects the port, it must leave out the connections of Home Assistant "
                       "itself", what)

    def cloud_opened(self):
        """Row 17: count what a loop needs. Clients that only knock must not keep the cloud away from everybody."""
        self.opened.append(time.monotonic())
        if len(self.opened) == self.opened.maxlen and self.opened[-1] - self.opened[0] < self.s.burst:
            # Each connection to the cloud comes back as a new client. That goes on after the first client has left,
            # and with only a few sessions at a time, so the limit in `handle` does not end it.
            self.cloud.failed()
            self.warn_loop("many connections within a few seconds")

    def bind(self, session, station):
        """Row 8: the connection replaces the older one of the station; whether it may, `join` and `verify` have decided."""
        old = station.session
        if old and time.monotonic() - old.started < 1:
            self.cloud.failed()  # go on without the cloud for a while: that ends the loop
            self.warn_loop(f"{station.label} connected twice within a second")
        station.session, session.station = session, station
        if session.cloud_ok is not None:
            station.cloud = session.cloud_ok
        station.fresh.clear()
        if old:
            log.info("%s: new connection replaces the old one", station.label)
            old.kill()
            old.close()
        else:
            log.info("%s: connected", station.label)
        session.warn_refused()
        station.notify()

    def drop_waiting(self, newest):
        """Of the clients with one address that wait for the same station only the newest stays."""
        for session in list(self.sessions):
            if (session is not newest and not session.station and (session.serial, session.peer) == (newest.serial, newest.peer)):
                session.kill()
                session.close()

    def unbind(self, session):
        """The session no longer speaks for its station."""
        station = session.station
        if station and station.session is session:
            station.session = None
            log.info("%s: disconnected", station.label)
            station.notify()
        session.station = None
        session.topic = None

    async def start(self, port, host="0.0.0.0"):
        """Open the port. Raises OSError if it is taken."""
        self.server = await asyncio.start_server(self.handle, host, port)
        self.ticker = asyncio.create_task(self.tick())
        self.cloud.look_up()  # so that the first connection does not have to wait for the address

    @property
    def port(self):
        """The port really in use."""
        return self.server.sockets[0].getsockname()[1]

    async def tick(self):
        """Let the listeners notice that a station or one of its blocks has become too old."""
        while True:
            await asyncio.sleep(self.s.tick)
            for station in list(self.stations.values()):
                station.notify()
                self.reset_useless(station)
            for session in list(self.sessions):
                if (session.raw and not session.station and session.serial in self.stations
                        and time.monotonic() - session.raw_since > self.s.raw_max):
                    session.kill()  # without the pause of `reset_useless`: that one is for the connection in use
            self.forget_rejected()

    def forget_rejected(self):
        """The cause of a repair issue is gone when the station has stayed away for long; a reconnect is not enough."""
        now, here = time.monotonic(), [session.rejected for session in self.sessions]
        self.rejected_at = {serial: now if any(record is other for other in here) else self.rejected_at.get(serial, now)
                            for serial, record in self.rejected.items()}
        for serial, seen in self.rejected_at.items():
            if now - seen > self.s.rejected_max:
                self.accept(serial)

    def reset_useless(self, station):
        """Rows 7 and 13: a station that is connected but gives nothing usable any more may do better after a new start."""
        session, now = station.session, time.monotonic()
        if not session or now < self.no_reset.get(station.serial, NEVER):
            return
        if session.raw:
            since, limit, pause = session.raw_since, self.s.raw_max, self.s.raw_pause
        else:
            since, limit, pause = session.data_at, self.s.station_dead, self.s.dead_pause
        if since is not None and now - since > limit:
            self.no_reset[station.serial] = now + pause
            log.warning("%s: connected, but no usable data for %s s; closing the connection", station.label, limit)
            session.kill()

    async def stop(self):
        """Kill the sessions, close the server, end all tasks. Safe to call twice."""
        self.stopping = True
        for station in self.stations.values():
            station.listeners.clear()  # a stop is no loss of the station
        for session in list(self.sessions):
            session.kill()
            if session.cloud:
                session.cloud.transport.abort()
        if self.server:
            self.server.close()
        for station in list(self.stations.values()):
            await station.stop()
        tasks = [*self.tasks, *([self.ticker] if self.ticker else ())]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)
        await self.cloud.stop()
        if self.server:
            await self.server.wait_closed()  # waits for clients, so they had to go first

    async def handle(self, reader, writer):
        """Serve one connection."""
        if self.stopping or len(self.sessions) >= self.s.max_sessions:
            if not self.stopping:
                self.warn_loop("too many connections")
            writer.transport.abort()
            return
        self.connections += 1
        task = asyncio.current_task()
        session = Session(self, reader, writer)
        self.sessions.add(session)
        self.tasks.add(task)
        try:
            await session.run()
        except Exception:
            log.exception("%s: the connection failed", session.label)
        finally:
            writer.transport.abort()  # run() has closed it; this ends one that still waits for its client to read
            self.sessions.discard(session)
            self.tasks.discard(task)
            self.unbind(session)
