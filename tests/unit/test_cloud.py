"""The way to the cloud: address lookup, a cloud that is there but does not serve, a redirect that leads back."""
import asyncio
import socket
import struct
import sys
import threading
import time
import unittest
from unittest import mock

from helpers import (
    CONNACK, CONNECT, PING, PONG, SERIAL, SERIAL_100, SUBACK, FakeCloud, Fast, event, expect, p, relay_module,
    station_module, subscribe, topic, until)
from test_relay import DEVICE_ANSWER, DEVICE_HELLO, HELLO, RelayCase, settings

HOST = "iotde.bluettipower.com"


def dns_reply(query, *records, code=0):
    """Answer a query with (type, data) records."""
    body = b"".join(b"\xc0\x0c" + struct.pack(">HHIH", kind, 1, 60, len(data)) + data for kind, data in records)
    return query[:2] + bytes([0x81, 0x80 | code]) + b"\0\1" + struct.pack(">HHH", len(records), 0, 0) + query[12:] + body


class LookupTest(unittest.TestCase):
    def ask(self, answer):
        """Run one lookup against a server that replies answer(query). Returns (result, query)."""
        queries = []
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
            server.bind(("127.0.0.1", 0))
            server.settimeout(2)

            def serve():
                query, client = server.recvfrom(1000)
                queries.append(query)
                server.sendto(answer(query), client)
            thread = threading.Thread(target=serve)
            thread.start()
            try:
                return relay_module.query_public_dns(HOST, "127.0.0.1", 2, server.getsockname()[1]), queries[0]
            finally:
                thread.join()

    def test_address_behind_an_alias(self):
        found, query = self.ask(lambda q: dns_reply(q, (5, b"\3foo\xc0\x0c"), (1, bytes([9, 8, 7, 6]))))
        self.assertEqual(found, "9.8.7.6")
        self.assertEqual(query[12:], b"\5iotde\x0cbluettipower\3com\0\0\1\0\1")

    def test_only_the_answer_to_this_question_counts(self):
        good = (1, bytes([9, 9, 9, 9]))
        for name, answer in {
            "id": lambda q: bytes([q[0] ^ 1]) + dns_reply(q, good)[1:],
            "question": lambda q: dns_reply(q, good).replace(b"iotde", b"iotxx"),
            "no such name": lambda q: dns_reply(q, good, code=3),
            "no address": lambda q: dns_reply(q, (5, b"\3foo\xc0\x0c")),
        }.items():
            self.assertIsNone(self.ask(answer)[0], name)

    def test_damaged_reply(self):
        for missing in (8, 16):
            with self.assertRaises((IndexError, struct.error)):
                self.ask(lambda q, missing=missing: dns_reply(q, (1, bytes([9, 9, 9, 9])))[:-missing])

    def test_the_id_changes(self):
        ids = {self.ask(lambda q: dns_reply(q))[1][:2] for _ in range(6)}
        self.assertGreater(len(ids), 1)


class CloudTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.asked, self.kept, self.connected = [], [], []
        self.answers = {}      # server -> address, or an exception
        self.delay, self.delays = 0, {}      # for all servers, for one
        self.fail = False

        def query(name, server):
            self.asked.append((name, server))
            time.sleep(self.delays.get(server, self.delay))
            found = self.answers.get(server, TimeoutError())
            if isinstance(found, Exception):
                raise found
            return found

        async def open_connection(host, port):
            self.connected.append((host, port))
            await asyncio.sleep(0)  # as a real connection: the lookup gets its turn
            if self.fail:
                raise ConnectionRefusedError
            return "reader", "writer"
        for patch in (mock.patch.object(relay_module, "query_public_dns", query),
                      mock.patch.object(asyncio, "open_connection", open_connection)):
            patch.start()
            self.addCleanup(patch.stop)

    def cloud(self, *args, s=Fast):
        return relay_module.Cloud(s, *args, on_address=lambda *found: self.kept.append(found))

    async def test_row1_failure_is_remembered_and_a_probe_clears_it(self):
        cloud, self.fail = self.cloud(HOST, "8.8.4.4"), True
        for _ in range(3):
            with self.assertRaises(OSError):
                await cloud.open()
        self.assertEqual(len(self.connected), 1)
        self.fail = False
        await cloud.open(probe=True)
        self.assertEqual(await cloud.open(), ("reader", "writer"))

    async def test_the_first_connection_uses_the_answer_of_the_lookup(self):
        self.answers, self.delay = {"1.1.1.1": "9.8.7.6"}, 0.05
        cloud = self.cloud("iotus.bluettipower.com", "8.8.4.4")
        self.assertEqual((cloud.address, cloud.source, cloud.lookup_age), ("8.8.4.4", "stored", None))
        await asyncio.gather(cloud.open(), cloud.open())
        self.assertEqual(self.connected, [("9.8.7.6", 18760)] * 2)
        self.assertEqual(sorted(self.asked), [("iotus.bluettipower.com", server) for server in ("1.1.1.1", "8.8.8.8")])
        self.assertEqual(self.kept, [("iotus.bluettipower.com", "9.8.7.6")])
        self.assertEqual((cloud.address, cloud.source, round(cloud.lookup_age)), ("9.8.7.6", "lookup", 0))

    async def test_a_slow_lookup_does_not_hold_up_the_connection(self):
        self.answers, self.delay = {"1.1.1.1": "9.8.7.6"}, 0.4
        cloud = self.cloud(HOST, "8.8.4.4")
        started = time.monotonic()
        await cloud.open()
        self.assertLess(time.monotonic() - started, 0.35)
        self.assertEqual(self.connected, [("8.8.4.4", 18760)])
        await cloud.lookup
        await cloud.open()
        self.assertEqual(self.connected[1:], [("9.8.7.6", 18760)])

    async def test_without_any_address_nobody_is_contacted(self):
        cloud = self.cloud()
        with self.assertRaises(OSError):
            await cloud.open()
        self.assertEqual((self.connected, self.kept, cloud.address, cloud.source), ([], [], None, None))
        self.answers = {"8.8.8.8": "9.8.7.6"}
        await cloud.open(probe=True)
        self.assertEqual(self.connected, [("9.8.7.6", 18760)])

    async def test_an_address_that_is_not_public_is_never_used(self):
        for bad in ("192.168.1.5", "127.0.0.1", "", "nonsense", None, 5):
            self.answers = dict.fromkeys(("1.1.1.1", "8.8.8.8"), bad)
            cloud = self.cloud(HOST, bad)
            with self.assertRaises(OSError):
                await cloud.open()
            self.assertIsNone(cloud.address, bad)
        self.assertEqual((self.connected, self.kept), ([], []))

    async def test_only_a_wrong_answer_is_a_warning_and_only_once(self):
        cloud = self.cloud(HOST, "8.8.4.4")
        with self.assertNoLogs(relay_module.log, "WARNING"):
            await cloud.resolve()                         # an ordinary outage
        for answer in ("192.168.1.5", struct.error()):    # a router that answers port 53 itself
            self.answers = dict.fromkeys(("1.1.1.1", "8.8.8.8"), answer)
            cloud = self.cloud(HOST, "8.8.4.4")
            with self.assertLogs(relay_module.log, "WARNING") as logs:
                await cloud.resolve()
                await cloud.resolve()
            self.assertEqual(len(logs.output), 1)
            self.assertEqual((cloud.address, cloud.source), ("8.8.4.4", "stored"))

    async def test_one_dead_dns_server_does_not_cost_the_first_connection(self):
        for dead, alive in (("1.1.1.1", "8.8.8.8"), ("8.8.8.8", "1.1.1.1")):
            self.answers, self.delays = {alive: "9.8.7.6"}, {dead: 0.5}
            cloud = self.cloud()
            self.assertEqual(await cloud.open(), ("reader", "writer"))
            self.assertEqual((cloud.address, cloud.source), ("9.8.7.6", "lookup"))

    async def test_a_wrong_answer_does_not_hide_the_right_one(self):
        self.answers, self.delays = {"1.1.1.1": "192.168.1.5", "8.8.8.8": "9.8.7.6"}, {"8.8.8.8": 0.05}
        cloud = self.cloud()
        with self.assertNoLogs(relay_module.log, "WARNING"):
            await cloud.open()
        self.assertEqual(cloud.address, "9.8.7.6")

    async def test_the_relay_looks_the_address_up_before_the_first_connection(self):
        self.answers = {"1.1.1.1": "9.8.7.6"}
        cloud = self.cloud()
        relay = relay_module.Relay(Fast, cloud)
        await relay.start(0, "127.0.0.1")
        self.addAsyncCleanup(relay.stop)
        await until(lambda: cloud.address)
        self.assertEqual((self.connected, relay.connections), ([], 0))

    async def test_dns_that_is_blocked_is_a_warning_and_only_once(self):
        """The router lets nobody ask a DNS server of the internet. The owner has to learn which port that is."""
        for address, says in ((None, "local mode"), ("8.8.4.4", "last known address")):
            cloud = self.cloud(HOST, address)
            with self.assertLogs(relay_module.log, "WARNING") as logs:
                for _ in range(3):
                    try:
                        await cloud.open(probe=True)
                    except OSError:
                        pass
                    await cloud.lookup
            self.assertEqual(len(logs.output), 1, address)
            for word in ("UDP port 53", "1.1.1.1", "8.8.8.8", HOST, says):
                self.assertIn(word, logs.output[0])

    async def test_an_outage_with_a_known_address_is_no_dns_warning(self):
        cloud, self.fail = self.cloud(HOST, "8.8.4.4"), True
        with self.assertNoLogs(relay_module.log, "WARNING"):
            for _ in range(2):
                with self.assertRaises(OSError):
                    await cloud.open(probe=True)
                await cloud.lookup
            # Home Assistant starts before the router: the first lookup fails, then everything works.
            self.fail, cloud = False, self.cloud(HOST, "8.8.4.4")
            cloud.look_up()
            await cloud.lookup
            self.answers = {"8.8.8.8": "9.8.7.6"}
            await cloud.open()
            await cloud.lookup

    async def test_after_a_failed_connection_the_address_is_asked_again(self):
        self.answers = {"1.1.1.1": "9.8.7.6"}
        cloud = self.cloud()
        await cloud.open()
        await cloud.open()
        self.assertEqual([server for _, server in self.asked].count("1.1.1.1"), 1)  # one lookup for both
        self.answers, self.fail = {"1.1.1.1": "9.8.7.7"}, True
        with self.assertRaises(OSError):
            await cloud.open()
        self.fail = False
        with self.assertRaises(OSError):
            await cloud.open()
        await cloud.open(probe=True)
        await cloud.lookup
        await cloud.open()
        self.assertEqual(self.connected[-1], ("9.8.7.7", 18760))
        self.assertEqual(self.kept, [(HOST, "9.8.7.6"), (HOST, "9.8.7.7")])

    async def test_an_error_of_the_caller_does_not_matter(self):
        self.answers = {"1.1.1.1": "9.8.7.6"}
        cloud = relay_module.Cloud(Fast, on_address=lambda *found: 1 / 0)
        with self.assertLogs(relay_module.log, "ERROR"):
            await cloud.open()
        self.assertEqual(self.connected, [("9.8.7.6", 18760)])

    def test_the_hosts(self):
        self.assertEqual(relay_module.CLOUD_HOSTS, (HOST, "iotus.bluettipower.com", "iot.bluettipower.com"))
        self.assertEqual(relay_module.Cloud().host, HOST)


class RealCloudCase(unittest.IsolatedAsyncioTestCase):
    """The real Cloud class in front of a local port. local_min stands for 5 minutes."""

    s = settings(local_min=0.25, cloud_reply_timeout=0.1, cloud_retry=0.05, connect_timeout=0.3, max_sessions=32)

    async def asyncSetUp(self):
        for module in (relay_module, station_module):
            module.log.disabled = True
            self.addCleanup(setattr, module.log, "disabled", False)
        for patch in (mock.patch.object(relay_module, "query_public_dns", lambda name, server: None),
                      mock.patch.object(relay_module, "CLOUD_PORT", 0)):
            patch.start()
            self.addCleanup(patch.stop)

    async def start(self, mode, serials=(SERIAL,)):
        fake = FakeCloud()
        fake.mode = mode
        await fake.start()
        self.addAsyncCleanup(fake.close)
        relay_module.CLOUD_PORT = fake.port
        cloud = relay_module.Cloud(self.s)
        cloud.address = "127.0.0.1"
        relay = relay_module.Relay(self.s, cloud)
        for serial in serials:
            relay.add(serial, "Elite 200 V2", 12)
        await relay.start(0, "127.0.0.1")
        self.addAsyncCleanup(relay.stop)
        return fake, relay

    def station(self, relay, serial=SERIAL, at_once=False, patience=2):
        """A station that connects again after every reset. Returns the list of its connection times.

        An ordinary client names its topic only after the login was accepted; `at_once` does not wait for that.
        """
        login = p.packet(0x10, b"\0\4MQTT\4\2\0\x32" + len(serial).to_bytes(2, "big") + serial.encode())
        connections = []

        async def live():
            while True:
                reader, writer = await asyncio.open_connection("127.0.0.1", relay.port)
                connections.append(time.monotonic())
                try:
                    writer.write(login)
                    if not at_once:
                        await expect(reader, CONNACK, patience)
                    writer.write(subscribe(topic(serial=serial)))
                    while True:
                        try:
                            if not await asyncio.wait_for(reader.read(1000), 0.05):
                                break
                        except TimeoutError:
                            writer.write(event("ac_sw=1", serial=serial) + PING)
                except (OSError, EOFError):
                    pass
                finally:
                    writer.close()
                await asyncio.sleep(0.02)
        task = asyncio.create_task(live())

        async def end():
            task.cancel()
            await asyncio.wait([task])
        self.addAsyncCleanup(end)
        return connections

    def outage(self):
        """From now on no connection to the cloud is possible."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            relay_module.CLOUD_PORT = s.getsockname()[1]


class BackOffTest(RealCloudCase):
    async def bad_cloud(self, mode):
        _, relay = await self.start(mode, (SERIAL, SERIAL_100))
        connections = self.station(relay), self.station(relay, SERIAL_100, at_once=True)
        await asyncio.sleep(3)          # an hour
        for one, station in zip(connections, relay.stations.values()):
            self.assertIn(len(one) - 1, (1, 2, 3))
            self.assertGreaterEqual(relay.back_in[station.serial], 1)
            self.assertTrue(station.online)

    async def test_mute_cloud(self):
        await self.bad_cloud("silent")

    async def test_cloud_that_drops_every_connection(self):
        await self.bad_cloud("drop")

    async def test_cloud_that_refuses_the_login(self):
        await self.bad_cloud("deny")

    async def test_a_station_that_gives_up_on_a_mute_cloud_every_time(self):
        """So none of its connections that had a link to the cloud has ever named the station."""
        self.s = type("S", (self.s,), {"cloud_reply_timeout": 0.2, "cloud_retry": 0.2})
        _, relay = await self.start("silent")
        connections = self.station(relay, patience=0.15)
        await asyncio.sleep(3)          # an hour
        self.assertIn(len(connections), range(4, 9))  # two for each reset: the one it gives up, then the local one
        self.assertTrue(relay.stations[SERIAL].online)

    async def test_a_refused_station_beside_a_served_one(self):
        """The cloud wants only one of two. The other one is not reset every five minutes, and it does not hold up the first."""
        fake, relay = await self.start("ok", (SERIAL, SERIAL_100))
        fake.denied = SERIAL
        good = relay.stations[SERIAL_100]
        refused, served = self.station(relay), self.station(relay, SERIAL_100)
        await asyncio.sleep(3)          # an hour
        self.assertIn(len(refused) - 1, (1, 2, 3))
        self.assertTrue(relay.stations[SERIAL].online)
        self.assertEqual((len(served), good.cloud), (1, True))
        self.outage()
        for writer in fake.writers:
            writer.close()
        await until(lambda: not good.cloud)
        relay_module.CLOUD_PORT = fake.port
        await until(lambda: good.cloud, 1.5)

    async def test_the_delay_has_a_limit_and_goes_back_after_a_good_connection(self):
        self.s = type("S", (self.s,), {"local_min": 0.05})
        fake, relay = await self.start("deny")
        connections = self.station(relay)
        await until(lambda: len(connections) > 4, 5)
        self.assertEqual(relay.back_in[SERIAL], 12 * self.s.local_min)  # 2, 4, 8, then not 16
        fake.mode = "ok"
        await until(lambda: not relay.back_in, 5)
        self.assertTrue(relay.stations[SERIAL].cloud)

    async def test_an_outage_during_a_long_delay(self):
        """A cloud that is only away is tried again after a minute, not after the whole delay."""
        fake, relay = await self.start("ok")
        station = relay.stations[SERIAL]
        relay.back_in[SERIAL] = 1
        self.outage()
        self.station(relay)
        await until(lambda: station.online)
        since = station.session.local_since
        await until(lambda: station.session.local_since != since)  # the first try has failed
        relay_module.CLOUD_PORT = fake.port
        await until(lambda: station.cloud, 0.7)

    async def test_the_delays_are_bounded(self):
        """Any client can name a serial."""
        _, relay = await self.start("deny", (SERIAL, SERIAL_100))
        relay.back_in.update({SERIAL: self.s.local_min, **{str(i): 1 for i in range(99)}})
        known, new = self.station(relay), self.station(relay, SERIAL_100)
        await until(lambda: len(known) > 1 and len(new) > 1)
        self.assertEqual((len(relay.back_in), relay.back_in[SERIAL]), (100, 2 * self.s.local_min))

    async def test_ordinary_outage_is_not_punished(self):
        serials = (SERIAL, SERIAL_100, "5555555555555")
        fake, relay = await self.start("ok", serials)
        self.outage()
        connections = [self.station(relay, serial) for serial in serials]
        await until(lambda: all(s.online for s in relay.stations.values()))
        self.assertFalse(any(s.cloud for s in relay.stations.values()))
        await asyncio.sleep(1)          # the cloud is tried again and again, that does not count
        self.assertEqual(relay.back_in, {})
        relay_module.CLOUD_PORT = fake.port
        await until(lambda: all(s.cloud for s in relay.stations.values()))
        await until(lambda: not relay.back_in)
        self.assertEqual([len(one) for one in connections], [2, 2, 2])


class RedirectTest(RealCloudCase):
    """A port redirect that also catches the connections of Home Assistant itself."""

    s = type("S", (RealCloudCase.s,), {"cloud_retry": 60, "local_min": 60})

    async def loop(self):
        _, relay = await self.start("ok")
        relay_module.CLOUD_PORT = relay.port
        return relay

    async def test_the_chain_is_short(self):
        relay = await self.loop()
        _, writer = await asyncio.open_connection("127.0.0.1", relay.port)
        await until(lambda: len(relay.sessions) == 32, 5)
        await asyncio.sleep(0.3)
        self.assertLessEqual(relay.connections, 33)
        writer.close()

    async def test_the_chain_ends_after_a_client_that_leaves_at_once(self):
        """Such a chain dies at its head as fast as it grows at its tail: it never reaches the limit of 32 sessions."""
        for sent in (b"", b"GET / HTTP/1.1\r\n\r\n", CONNECT):
            relay = await self.loop()
            _, writer = await asyncio.open_connection("127.0.0.1", relay.port)
            writer.write(sent)
            await until(lambda: len(relay.sessions) > 2)
            writer.close()
            await until(lambda: not relay.sessions, 5)
            count = relay.connections
            await asyncio.sleep(0.2)
            self.assertEqual(relay.connections, count)

    async def test_a_station_is_served_all_the_same(self):
        relay = await self.loop()
        self.station(relay)
        station = relay.stations[SERIAL]

        def served():
            return bool(station.online and station.session and station.session.can_command and not station.cloud)
        await until(served, 4)
        await asyncio.sleep(0.5)        # the first links of the loop may look like a cloud for a moment
        count = relay.connections
        await asyncio.sleep(0.3)
        self.assertTrue(served())
        self.assertEqual(relay.connections, count)


class SessionTest(RelayCase):
    async def test_a_refused_login_is_answered_locally(self):
        self.cloud.mode = "deny"
        reader, writer = await self.connect()
        await self.online(writer)
        self.assertFalse(self.station.cloud)
        self.assertTrue(self.station.session.can_command)
        self.assertEqual(self.cloud.failures, 0)  # others may be welcome

    async def test_a_refused_login_is_one_warning_for_each_station(self):
        """The cloud refuses before the station has named itself. A phone app with a wrong login is not our business."""
        self.cloud.mode, self.cloud.host = "deny", HOST
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            for _ in range(2):
                _, writer = await self.connect()
                await self.online(writer)
                writer.close()
                await until(lambda: not self.relay.sessions)
            _, app = await self.connect(None)
            app.write(CONNECT + subscribe(topic("PUB")))
            await until(lambda: not self.relay.sessions)
        self.assertEqual(len(logs.output), 1)
        for word in (HOST, self.station.label, "refuses the login"):
            self.assertIn(word, logs.output[0])
        self.assertNotIn(SERIAL, logs.output[0])

    async def test_small_packets_are_sent_at_once_in_both_directions(self):
        """asyncio sets TCP_NODELAY itself. Without that, a command could wait for the TCP answer to the packet before it."""
        await self.connect()
        session = self.station.session
        # On Windows Python does not know the protocol of an accepted socket, and asyncio leaves it alone.
        for writer in (session.cloud, *(() if sys.platform == "win32" else (session.writer,))):
            self.assertTrue(writer.get_extra_info("socket").getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY))

    async def test_a_station_that_does_not_wait_for_a_mute_cloud(self):
        self.cloud.mode = "silent"
        self.relay.s = settings(cloud_reply_timeout=0.6)
        for wait, failures in ((0.05, 0), (0.4, 1)):
            _, writer = await self.connect(None)
            writer.write(HELLO)
            await asyncio.sleep(wait)
            writer.close()
            await until(lambda: not self.relay.sessions)
            self.assertEqual(self.cloud.failures, failures)

    async def test_an_unanswered_vendor_frame_does_not_make_the_cloud_dead(self):
        reader, writer = await self.connect(None)
        writer.write(CONNECT + DEVICE_HELLO + subscribe(topic()))  # this cloud ignores the vendor frame
        await expect(reader, CONNACK + SUBACK)
        await asyncio.sleep(0.5)
        self.assertIsNone(self.station.session.local_since)
        self.assertEqual(self.cloud.failures, 0)

    async def test_an_unanswered_login_does(self):
        self.cloud.mode = "silent"
        reader, writer = await self.connect(None)
        writer.write(CONNECT + DEVICE_HELLO + PING)
        await until(lambda: self.cloud.received.endswith(PING))
        self.cloud.writers[0].write(PONG)
        await expect(reader, PONG + CONNACK)
        self.assertEqual(self.cloud.failures, 1)

    async def test_a_cloud_that_does_not_read(self):
        reader, writer = await self.connect()
        session = self.station.session
        session.s = settings(max_backlog=-1)
        writer.write(event("ac_sw=1"))
        await until(lambda: session.local_since is not None)
        session.s = Fast
        writer.write(PING)
        await expect(reader, PONG)

    async def test_the_station_left_while_the_cloud_was_called(self):
        self.cloud.delay = 0.2
        links, original = [], self.cloud.open

        async def call(probe=False):
            links.append(await original(probe))
            return links[0]
        self.cloud.open = call
        await self.connect(None)
        await until(lambda: self.relay.sessions)
        next(iter(self.relay.sessions)).kill()
        await until(lambda: links and not self.relay.sessions)
        self.assertTrue(links[0][1].is_closing())

    async def test_loss_of_the_cloud_is_shown_at_once(self):
        await self.connect()
        self.relay.ticker.cancel()
        shown = []
        self.station.listen(lambda: shown.append((self.station.cloud, self.station.session is not None)))
        self.cloud.writers[0].close()
        await until(lambda: shown)
        self.assertEqual(shown, [(False, True)])

    def shown_about_the_cloud(self):
        """Every state of the cloud that an entity gets to see."""
        shown = [self.station.cloud]
        self.station.listen(lambda: shown.append(self.station.cloud) if self.station.cloud != shown[-1] else None)
        return shown

    async def test_the_end_of_a_connection_is_no_loss_of_the_cloud(self):
        shown = self.shown_about_the_cloud()
        _, writer = await self.connect()
        for leave in (writer.close, lambda: self.station.session.kill()):  # it goes, or it is sent away (row 11)
            leave()
            await until(lambda: not self.relay.sessions)
            self.station.notify()
            await self.connect()
        old, bind = self.station.session, self.relay.bind
        old.started -= 5

        def replace(session, station):                                     # row 8, and the old link ends just then
            bind(session, station)
            old.go_local("too late")
        with mock.patch.object(self.relay, "bind", replace):
            await self.connect()
        self.assertEqual((shown, self.station.session is old), ([None, True], False))
        self.cloud.mode = "refuse"                                         # this time it is lost (row 1)
        self.station.session.kill()
        await until(lambda: not self.relay.sessions)
        await self.connect()
        self.assertEqual(shown, [None, True, False])

    async def test_a_cloud_that_only_takes_connections_is_not_shown_as_back(self):
        _, writer = await self.connect()
        shown = self.shown_about_the_cloud()
        self.cloud.mode = "silent"
        writer.write(PING)
        for mode in ("silent", "ok"):
            await until(lambda: not self.relay.sessions, 5)                # row 4: the relay takes it for the return
            self.assertEqual(shown, [True, False])
            self.cloud.mode = mode
            await self.connect()
        self.assertEqual(shown, [True, False, True])

    async def test_cold_start_frames_are_answered_in_order_with_a_login_refused(self):
        self.cloud.mode = "deny"
        reader, writer = await self.connect(None)
        writer.write(CONNECT + DEVICE_HELLO + subscribe(topic()) + PING)
        await expect(reader, CONNACK + DEVICE_ANSWER + SUBACK + PONG)


if __name__ == "__main__":
    unittest.main()
