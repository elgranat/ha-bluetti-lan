"""Clients that behave oddly: unknown models, stalled or garbled stations, floods, too many connections; and the end."""
import asyncio
import types
import unittest

from helpers import (
    CONNACK, CONNECT, PING, PONG, SERIAL, SERIAL_100, SUBACK, closed, event, expect, main_report, p, publish, relay_module, report,
    subscribe, topic, until)
from test_relay import AC, DC, HELLO, RelayCase, settings

BLANK = {f"r{reg}": 0 for reg in range(110, 120)}


class OddCase(RelayCase):
    async def reports_and_ping(self, writer, *packets):
        """Send packets and wait until the relay has handled them."""
        start = len(self.cloud.received)  # the answer to an earlier ping proves nothing
        writer.write(b"".join(packets) + PING)
        await until(lambda: self.cloud.received.endswith(PING, start))

    async def pings(self, reader, writer, seconds):
        """Only pings from now on. Returns True if the relay has closed the connection."""
        try:
            async with asyncio.timeout(seconds):
                while True:
                    writer.write(PING)
                    try:
                        if not await asyncio.wait_for(reader.read(1000), 0.05):
                            return True
                    except TimeoutError:
                        pass
                    await asyncio.sleep(0.02)
        except TimeoutError:
            return False
        except OSError:
            return True


class RejectedTest(OddCase):
    known = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.told = []
        self.relay.on_rejected = lambda: self.told.append([r["reason"] for r in self.relay.rejected.values()])

    async def test_unknown_model(self):
        for _ in range(2):
            _, writer = await self.connect()
            await self.reports_and_ping(writer, main_report("AC300"), main_report("AC300"), report(2000, [1] * 30))
        self.assertEqual(list(self.relay.rejected.values()), [
            {"reason": "unknown_model", "model": "AC300", "count": 2, "blocks": {100: 78, 2000: 30}}])
        self.assertEqual(self.told, [["unknown_model"]])
        self.assertEqual(self.relay.stations, {})

    async def test_text_from_the_network_is_cleaned(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report("[A](b)\n\x07-1."))
        self.assertEqual([r["model"] for r in self.relay.rejected.values()], ["Ab-1."])

    async def test_a_contradiction_ends_when_the_station_is_right(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(serial=SERIAL_100, topic_serial=SERIAL))
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report())
        self.assertEqual(self.told, [["serial_mismatch"], []])
        self.assertTrue(self.relay.stations[SERIAL].online)

    async def test_a_station_that_never_says_which_one_it_is(self):
        """Another place of the identity, another frame, or only garbage after the login: the owner must get to know it."""
        self.relay.s = settings(identify=0.3)
        for number, frames, blocks in (
                (1, lambda **who: (report(10, [1] * 11, **who), report(2000, [1] * 30, **who)), {10: 11, 2000: 30}),
                (2, lambda **who: (report(100, [0] * 78, **who),), {100: 78}),
                (3, lambda **who: (publish(b"\1\xf9" + bytes(20), **who),), {})):
            serial = str(5550001112220 + number)
            self.relay.rejected.clear()
            _, writer = await self.connect(CONNECT + subscribe(topic(serial=serial, model="AC-9[x]")))
            await asyncio.sleep(0.4)
            self.assertEqual(self.relay.rejected, {})                      # nothing sent yet: no statement
            await self.reports_and_ping(writer, *frames(serial=serial, model="AC-9[x]"))
            self.assertEqual(self.relay.rejected, {})                      # it gets some time
            await until(lambda: self.relay.rejected)
            self.assertEqual(self.relay.rejected, {serial: {
                "reason": "unidentified", "model": "AC-9x", "count": 1, "blocks": blocks}}, number)
            writer.close()

    async def test_a_station_that_is_late_with_its_identity(self):
        self.relay.s = settings(identify=0.2)
        for reports, told in (((main_report(),), []), ((main_report("AC300"),), ["unknown_model"])):
            self.relay.stations.clear()
            _, writer = await self.connect()
            await self.reports_and_ping(writer, report(2000, [1] * 30))
            await until(lambda: self.relay.rejected)
            self.assertEqual(self.told[-1], ["unidentified"])
            await self.reports_and_ping(writer, *reports)
            self.assertEqual(self.told[-1], told)
            await asyncio.sleep(0.4)
            self.assertEqual(self.told[-1], told)
            writer.close()
            await until(lambda: not self.relay.sessions)
        self.assertEqual(self.relay.rejected[SERIAL]["blocks"], {100: 78, 2000: 30})

    async def test_a_late_name_does_not_replace_a_better_reason(self):
        """The user may have chosen to ignore the issue: it must not go and come back."""
        self.relay.s = settings(identify=0.2)
        self.relay.stations.clear()
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report("AC300"))
        self.assertEqual(self.told, [["unknown_model"]])
        writer.close()
        await until(lambda: not self.relay.sessions)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(2000, [1] * 30))
        await asyncio.sleep(0.4)
        await self.reports_and_ping(writer, main_report("AC300"))
        self.assertEqual(self.told, [["unknown_model"]])

    async def test_blocks_before_the_main_report_are_noted(self):
        self.relay.stations.clear()
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(0, [1] * 21), main_report(), report(2000, [1] * 30))
        self.assertEqual(self.relay.stations[SERIAL].blocks, {0: 21, 100: 78, 2000: 30})

    async def test_blocks_of_a_stored_station_with_another_serial_are_noted(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(serial=SERIAL_100, topic_serial=SERIAL))
        self.assertEqual(self.relay.rejected[SERIAL]["blocks"], {100: 78})

    async def test_an_app_and_a_known_station_need_no_identity(self):
        self.relay.s = settings(identify=0.2)
        self.relay.add(SERIAL, "Elite 200 V2", 12)
        _, known = await self.connect()
        _, app = await self.connect(CONNECT + subscribe(topic("PUB")))
        name = topic(serial=SERIAL_100)
        app.write(p.packet(0x30, len(name).to_bytes(2, "big") + name + b"abc"))
        await self.reports_and_ping(known, event("ac_sw=1"))
        await asyncio.sleep(0.5)
        self.assertEqual((self.relay.rejected, self.told), ({}, []))

    async def test_streams_that_are_not_mqtt_are_counted(self):
        for mode in ("silent", "refuse"):
            self.cloud.mode = mode
            _, writer = await self.connect(None)
            writer.write(b"\x16\3\1\2\0")
        await until(lambda: self.relay.raw_connections == 2)

    async def test_topic_with_an_unusable_serial(self):
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            for _ in range(2):
                _, writer = await self.connect(CONNECT + subscribe(topic(serial="EL1234567")))
                await self.reports_and_ping(writer, main_report(topic_serial="EL1234567"))
        self.assertEqual(list(self.relay.rejected.values()), [
            {"reason": "unusable_serial", "model": "Elite 200 V2", "count": 2, "blocks": {100: 78}}])
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("1234567", str(logs.output))

    async def test_a_serial_at_the_place_of_the_model_is_not_kept(self):
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            _, writer = await self.connect(CONNECT + subscribe(f"SUB/{SERIAL}/AC-9".encode()))
            await self.reports_and_ping(writer)
            _, writer = await self.connect()
            await self.reports_and_ping(writer, main_report("X 1-234567"))
        self.assertEqual(sorted(r["model"] for r in self.relay.rejected.values()), ["...", "X 1-..."])
        self.assertNotRegex(str(logs.output), r"\d{6}")

    async def test_an_app_or_a_damaged_report_is_no_reason(self):
        _, writer = await self.connect(CONNECT + subscribe(topic("PUB")) + subscribe(b"SUB/x/#") + subscribe(b"SUB/x/+"),
                                       answers=3)
        bad = bytearray(main_report("AC300"))
        bad[-40] ^= 1
        await self.reports_and_ping(writer, bytes(bad), p.packet(0x30, b"\0\5a/b/c" + bytes(30)))
        self.assertEqual((self.relay.rejected, self.told), ({}, []))

    async def test_the_list_is_bounded(self):
        for i in range(30):
            _, writer = await self.connect(CONNECT + subscribe(topic(serial=str(10**12 + i))))
            await self.reports_and_ping(writer, main_report(f"X{i}", serial=10**12 + i))
            writer.close()
        self.assertEqual((len(self.relay.rejected), len(self.told)), (20, 20))

    async def test_a_station_that_stays_away_is_forgotten(self):
        self.relay.s = settings(rejected_max=0.4)

        async def visit(model, serial):
            _, writer = await self.connect(CONNECT + subscribe(topic(serial=serial)))
            await self.reports_and_ping(writer, main_report(model, serial))
            return writer
        await visit("AC300", SERIAL)
        guest = await visit("EP500", SERIAL_100)
        for _ in range(2):
            await asyncio.sleep(0.6)                                       # here for longer than the limit
            guest.close()
            await asyncio.sleep(0.1)                                       # a reconnect is no departure
            guest = await visit("EP500", SERIAL_100)
        self.assertEqual([(r["model"], r["count"]) for r in self.relay.rejected.values()], [("AC300", 1), ("EP500", 3)])
        self.assertEqual(len(self.told), 2)
        guest.close()
        await until(lambda: len(self.told) == 3)
        self.assertEqual([r["model"] for r in self.relay.rejected.values()], ["AC300"])
        await visit("EP500", SERIAL_100)
        self.assertEqual((len(self.told), self.relay.rejected[SERIAL_100]["count"]), (4, 1))

    async def test_a_client_with_ever_new_models_warns_once(self):
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            for i in range(5):
                self.relay.reject("unknown_model", f"X{i}", SERIAL)
        self.assertEqual(len(logs.output), 1)
        self.assertEqual([r["model"] for r in self.relay.rejected.values()], ["X4"])

    async def test_warnings_are_bounded(self):
        for i in range(300):
            self.relay.warn_once(i, "text")
        self.assertLessEqual(len(self.relay.warned), 100)


class IdentityTest(OddCase):
    async def test_blank_identity_is_no_contradiction(self):
        _, writer = await self.connect()
        for blank in (BLANK, {f"r{reg}": 0 for reg in range(116, 120)}, {f"r{reg}": 0 for reg in range(110, 116)}):
            await self.reports_and_ping(writer, main_report(**blank), event("ac_sw=1"))
            self.assertTrue(self.station.session and self.station.online)
        self.assertEqual(self.relay.rejected, {})

    async def test_a_report_that_is_not_filled_yet_is_no_statement(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(r102=55, r152=300))
        await self.reports_and_ping(writer, main_report(**BLANK, r102=0))
        self.assertEqual((self.station.regs[102], self.station.regs[152]), (55, 300))

    async def test_no_command_before_the_answer_to_the_login(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report())
        session = self.station.session
        self.assertTrue(session.can_command)
        session.pending.append((p.CONNECT, b"", 0))
        self.assertFalse(session.can_command)
        session.pending.clear()
        self.assertTrue(session.can_command)

    async def test_rejected_stays_rejected(self):
        _, writer = await self.connect()
        await self.reports_and_ping(
            writer, main_report(serial=SERIAL_100, topic_serial=SERIAL), main_report(), event("ac_sw=1"))
        self.assertIsNone(self.station.session)
        self.assertFalse(self.station.online)

    async def test_a_replaced_connection_says_nothing_any_more(self):
        _, writer = await self.connect()
        await self.online(writer, "ac_sw=1")
        old = self.station.session
        await self.connect(None)
        await until(lambda: len(self.relay.sessions) == 2)
        self.relay.bind(next(s for s in self.relay.sessions if s is not old), self.station)
        old.take(p.parse_publish(event("ac_sw=0"))[2])
        self.assertEqual(self.station.regs[AC], 1)


class StalledTest(OddCase):
    async def test_row7_pings_without_reports(self):
        self.relay.s = self.station.s = settings(station_silence=0.2, station_dead=0.4, dead_pause=30)
        reader, writer = await self.connect()
        self.assertFalse(await self.pings(reader, writer, 0.8))  # never sent anything usable: left alone
        await self.online(writer)
        self.assertTrue(await self.pings(reader, writer, 1.5))
        reader, writer = await self.connect()
        await self.online(writer)
        self.assertFalse(await self.pings(reader, writer, 0.8))  # not again so soon

    async def test_row13_raw_station_is_reported_and_reset_once(self):
        self.relay.s = settings(raw_max=0.4, raw_pause=30)
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            for reset in (True, False):
                self.cloud.mode = "ok"
                reader, writer = await self.connect()
                self.cloud.mode = "silent"  # it takes everything, also what is not MQTT
                await self.online(writer)
                self.assertFalse(self.station.raw)
                writer.write(b"\0\3\0\4secret")
                await until(lambda: self.station.raw)
                await self.fails("offline", self.station.command(AC, 0))
                self.assertEqual(await self.pings(reader, writer, 0.9), reset)
        self.assertEqual(len([line for line in logs.output if "(00 03)" in line]), 1)  # two bytes and not one more
        self.assertEqual(len(logs.output), 2)  # the other one is the reset
        self.assertNotIn("secret", str(logs.output))
        self.assertNotIn(b"secret".hex(" "), str(logs.output))

    async def test_row13_raw_is_closed_with_the_cloud(self):
        reader, writer = await self.connect()
        self.cloud.mode = "silent"
        writer.write(b"\0\3")
        await until(lambda: self.station.raw)
        self.cloud.writers[0].close()
        self.assertTrue(await closed(reader, 0.4))  # at once, not when the cloud is back


class LogTest(OddCase):
    async def without_cloud(self, garbage):
        reader, writer = await self.connect(None)
        writer.write(garbage)
        self.assertTrue(await closed(reader))

    async def test_without_the_cloud_the_same_fault_warns_once(self):
        self.cloud.mode = "refuse"
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            for size in (4, 5, 6):
                await self.without_cloud(b"\0\3" + bytes(size))
        self.assertEqual(len(logs.output), 1)

    async def test_tls_of_the_phone_app_is_no_warning(self):
        self.cloud.mode = "refuse"
        relay_module.log.disabled = False
        with self.assertNoLogs(relay_module.log, "WARNING"):
            await self.without_cloud(b"\x16\3\1\2\0\1\0\1\xfc\3\3" + bytes(500))

    async def test_a_port_that_leads_back_is_noticed(self):
        await self.connect()
        await self.connect()
        self.assertEqual(self.cloud.failures, 1)
        self.station.session.started -= 2
        await self.connect()
        self.assertEqual(self.cloud.failures, 1)


class FloodTest(OddCase):
    def count_writes(self, writer):
        """Replace the writer of a session by one that counts."""
        writes = []

        class Counting:
            def __getattr__(self, name):
                return getattr(writer, name)

            def write(self, data):
                writes.append(len(data))
                writer.write(data)
        return Counting(), writes

    async def test_answers_of_one_chunk_are_one_write(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect()
        session = self.station.session
        session.writer, writes = self.count_writes(session.writer)
        writer.write(PING * 5000)
        await expect(reader, PONG * 5000)
        self.assertLess(len(writes), 50)

    async def test_packets_of_one_chunk_are_one_write_to_the_cloud(self):
        self.cloud.mode = "silent"
        _, writer = await self.connect(None)
        await until(lambda: self.cloud.writers)
        session = next(iter(self.relay.sessions))
        session.cloud, writes = self.count_writes(session.cloud)
        name = b"\0\1x"
        writer.write(p.packet(0x30, name) * 5000)
        await until(lambda: self.cloud.received == p.packet(0x30, name) * 5000)
        self.assertLess(len(writes), 50)

    async def test_unanswered_requests_are_answered_in_one_write(self):
        self.cloud.mode = "silent"
        self.relay.s = settings(cloud_reply_timeout=1)
        reader, writer = await self.connect(None)
        writer.write(HELLO + PING * 40)
        await until(lambda: self.cloud.received.endswith(PING * 40))
        session = self.station.session
        session.writer, writes = self.count_writes(session.writer)
        self.cloud.writers[0].close()
        await expect(reader, CONNACK + SUBACK * 2 + PONG * 40)
        self.assertEqual(len(writes), 1)

    async def test_too_many_unanswered_requests(self):
        self.cloud.mode = "silent"
        self.relay.s = settings(cloud_reply_timeout=30)
        reader, writer = await self.connect(None)
        writer.write(PING * 64)
        await until(lambda: self.cloud.received == PING * 64)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.relay.sessions), 1)
        writer.write(PING)
        self.assertTrue(await closed(reader))

    async def test_too_many_connections(self):
        self.relay.s = settings(max_sessions=2)
        reader, writer = await self.connect()
        _, second = await self.connect(None)
        await until(lambda: len(self.relay.sessions) == 2)
        third, _ = await self.connect(None)
        self.assertTrue(await closed(third))
        second.close()
        await until(lambda: len(self.relay.sessions) == 1)
        await self.connect()
        self.assertEqual(self.relay.connections, 3)

    async def test_a_silent_client_leaves_soon(self):
        self.relay.s = settings(first_byte=0.3)
        reader, writer = await self.connect(None)
        half, writer = await self.connect(None)
        writer.write(CONNECT[:5])
        self.assertTrue(await closed(reader, 1))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.relay.sessions), 1)

    async def test_qos_1_is_acknowledged_without_the_cloud(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect()
        name = topic("PUB")
        writer.write(p.packet(0x32, len(name).to_bytes(2, "big") + name + b"\1\2body"))
        await expect(reader, b"\x40\2\1\2")


class StopTest(OddCase):
    async def test_entities_hear_nothing_of_the_stop(self):
        _, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        shown = []
        self.station.listen(lambda: shown.append(1))
        await self.relay.stop()
        self.assertEqual(shown, [])
        await self.fails("unconfirmed", task)

    async def test_a_client_that_does_not_read_cannot_hold_up_the_stop(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect()
        session = self.station.session
        await self.fill(reader, session)
        writer.write(b"\xff\xff")  # ends the session gracefully, with data left
        await until(lambda: not self.relay.sessions)
        await asyncio.wait_for(self.relay.stop(), 2)

    async def test_nobody_is_served_during_the_stop(self):
        await self.relay.stop()
        aborted = []
        writer = types.SimpleNamespace(transport=types.SimpleNamespace(abort=lambda: aborted.append(1)))
        await self.relay.handle(None, writer)
        self.assertEqual((aborted, self.relay.connections), ([1], 0))


if __name__ == "__main__":
    unittest.main()
