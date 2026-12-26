"""Relay with a fake station and a fake cloud on localhost. Row numbers refer to docs/protocol.md, "Local mode"."""
import asyncio
import socket
import struct
import sys
import time
import unittest

from helpers import (
    CONNACK, CONNECT, PING, PONG, SERIAL, SERIAL_100, SUBACK, FakeCloud, Fast, closed, echo, event, expect, login, main_report, p,
    refusal, relay_module, report, station_module, subscribe, switched, topic, until)

CommandError = station_module.CommandError
HELLO = login(topic())
STRANGER = "5550001112223"
AC, DC, MODE = 2011, 2012, 2005
MODULE_BODY, DEVICE_BODY = b"MODULE0000001", b"Elite 200 V2&" + SERIAL.encode()
MODULE_HELLO = b"\0\1" + len(MODULE_BODY).to_bytes(2, "big") + MODULE_BODY
DEVICE_HELLO = b"\0\2" + len(DEVICE_BODY).to_bytes(2, "big") + DEVICE_BODY
DEVICE_ANSWER = b"\0\2\0\1\1"


def settings(**values):
    return type("S", (Fast,), values)


class RelayCase(unittest.IsolatedAsyncioTestCase):
    known = True

    async def asyncSetUp(self):
        for module in (relay_module, station_module):
            module.log.disabled = True
        self.cloud = FakeCloud()
        await self.cloud.start()
        self.updates = []
        self.relay = relay_module.Relay(Fast, self.cloud, lambda s: self.updates.append((s.serial, s.cells, s.firmware)))
        if self.known:
            self.station = self.relay.add(SERIAL, "Elite 200 V2", 12)
        await self.relay.start(0, "127.0.0.1")
        self.writers = []

    async def asyncTearDown(self):
        for module in (relay_module, station_module):
            module.log.disabled = False
        for w in self.writers:
            w.close()
        await asyncio.wait_for(self.relay.stop(), 3)
        await self.cloud.close()

    async def connect(self, hello=HELLO, answers=None, address="127.0.0.1"):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.relay.port, local_addr=(address, 0))
        self.writers.append(writer)
        if hello:
            writer.write(hello)
            await expect(reader, CONNACK + SUBACK * (answers or (2 if hello == HELLO else 1)))
        return reader, writer

    async def online(self, writer, text="ac_sw=1,dc_sw=1"):
        writer.write(event(text))
        await until(lambda: self.station.online)

    async def command(self, reg, value):
        """Start a command and let it reach the station."""
        task = asyncio.create_task(self.station.command(reg, value))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return task

    async def fails(self, reason, awaitable):
        with self.assertRaises(CommandError) as caught:
            await awaitable
        self.assertEqual(caught.exception.reason, reason)

    async def handled(self, writer):
        """Wait until the relay has read everything sent so far."""
        writer.write(PING)
        await until(lambda: self.cloud.received.endswith(PING))

    async def fill(self, reader, session):
        """Fill the path until data stays in our own queue, as with a lost Wi-Fi link.

        In steps, because Windows takes a write of any size; and the kernel may go on taking for a while.
        """
        reader._transport.pause_reading()
        session.s = settings(max_backlog=1 << 30)
        queued, stuck, transport = 0, 0, session.writer.transport
        async with asyncio.timeout(20):
            while stuck < 10:
                if transport.get_write_buffer_size() < 1 << 20:
                    session.send(PONG * 50_000)
                    await asyncio.sleep(0)
                    continue
                await asyncio.sleep(0.03)
                stuck = stuck + 1 if transport.get_write_buffer_size() == queued else 0
                queued = transport.get_write_buffer_size()

    async def read_all(self, reader):
        """Read again until the connection ends."""
        received = bytearray()
        reader._transport.resume_reading()
        try:
            while data := await asyncio.wait_for(reader.read(1 << 20), 3):
                received += data
        except (ConnectionError, TimeoutError):
            pass
        return received


class RelayTest(RelayCase):
    async def test_bytes_reach_the_cloud_unchanged_even_when_split(self):
        reader, writer = await self.connect()
        stream = main_report() + PING + event("ac_sw=1,dc_sw=0,grid_sw=1")
        for i in range(0, len(stream), 7):
            writer.write(stream[i:i + 7])
            await writer.drain()
            await asyncio.sleep(0)
        await expect(reader, PONG)
        await until(lambda: bytes(self.cloud.received) == HELLO + stream)
        self.assertEqual((self.station.regs[102], self.station.regs[AC], self.station.grid, self.station.cloud),
                         (50, 1, True, True))

    async def test_row1_cloud_unreachable(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect()
        writer.write(PING)
        await expect(reader, PONG)
        await self.online(writer)
        self.assertFalse(self.station.cloud)
        task = await self.command(DC, 0)
        await expect(reader, p.write_command(topic(), DC, 0))
        writer.write(switched(DC, 0))
        await task

    async def test_new_connection_without_a_cloud_that_serves(self):
        """The login of a real station begins with a topic that names nobody."""
        self.relay.s = settings(cloud_reply_timeout=0.2)
        for mode in ("refuse", "silent", "deny", "drop"):
            with self.subTest(mode):
                self.cloud.mode = mode
                reader, writer = await self.connect(None)
                for part in p.split_packets(bytearray(HELLO)):  # one packet at a time, as a station sends them
                    writer.write(part)
                    await asyncio.sleep(0.01)
                await expect(reader, CONNACK + SUBACK * 2)
                await self.online(writer)
                await until(lambda: self.station.cloud is False)
                writer.write(PING)
                await expect(reader, PONG)
                writer.close()
                await until(lambda: not self.relay.sessions)

    async def test_clients_that_only_knock_do_not_block_the_cloud(self):
        self.cloud.mode = "refuse"
        self.relay.s = settings(max_sessions=self.relay.opened.maxlen, burst=10)
        for _ in range(self.relay.opened.maxlen + 5):
            reader, writer = await self.connect(None)
            writer.write(CONNECT + subscribe(topic("PUB")))
            self.assertEqual(await asyncio.wait_for(reader.read(), 2), CONNACK)  # and then the end
        self.assertEqual((len(self.relay.opened), self.cloud.failures), (0, 0))
        self.cloud.mode = "ok"
        _, writer = await self.connect()
        await self.online(writer)
        await until(lambda: self.station.cloud)

    async def test_row2_cloud_closes_and_session_survives(self):
        reader, writer = await self.connect()
        self.cloud.writers[0].close()
        await until(lambda: self.station.session.local_since is not None)
        writer.write(PING)
        await expect(reader, PONG)

    async def test_row2_unanswered_requests_are_answered_after_the_cloud_closes(self):
        reader, writer = await self.connect()
        self.cloud.mode = "silent"
        self.station.session.s = settings(cloud_reply_timeout=30)
        await self.handled(writer)
        self.cloud.writers[0].close()
        await expect(reader, PONG)

    async def test_row3_silent_cloud(self):
        reader, writer = await self.connect()
        self.cloud.mode = "silent"
        writer.write(PING)
        await expect(reader, PONG)
        self.assertIsNotNone(self.station.session.local_since)
        self.assertEqual(self.cloud.failures, 1)

    async def test_row3_cloud_silent_from_the_first_packet(self):
        self.cloud.mode = "silent"
        reader, writer = await self.connect(None)
        writer.write(HELLO)
        await expect(reader, CONNACK + SUBACK)

    async def test_row4_returns_to_the_cloud(self):
        self.cloud.mode = "refuse"
        reader, _ = await self.connect()
        self.cloud.mode = "ok"
        started = time.monotonic()
        self.assertTrue(await closed(reader, 3))
        self.assertGreater(time.monotonic() - started, 0.4)

    async def test_row4_does_not_cut_off_a_command_under_way(self):
        self.cloud.mode = "refuse"
        self.station.s = settings(confirm_timeout=1.5)
        reader, writer = await self.connect()
        await self.online(writer)
        self.cloud.mode = "ok"
        task = await self.command(DC, 0)
        await asyncio.sleep(1)
        writer.write(switched(DC, 0))
        await task
        await expect(reader, p.write_command(topic(), DC, 0))
        self.assertTrue(await closed(reader, 3))

    async def test_row4_stays_local_while_the_cloud_is_down(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect()
        await asyncio.sleep(1)
        writer.write(PING)
        await expect(reader, PONG)

    async def test_row7_silence(self):
        self.relay.s = self.station.s = settings(station_silence=0.2, station_dead=0.5)
        changes = []
        reader, writer = await self.connect()
        self.station.listen(lambda: changes.append(self.station.online))
        await self.online(writer)
        await until(lambda: changes[-1] is False)  # noticed without any data
        await self.fails("offline", self.station.command(AC, 0))
        self.assertTrue(await closed(reader))

    async def test_row8_new_connection_replaces_the_old(self):
        old_reader, _ = await self.connect()
        reader, writer = await self.connect()
        self.assertTrue(await closed(old_reader))
        await self.online(writer, "ac_sw=0")
        task = await self.command(AC, 1)
        await expect(reader, p.write_command(topic(), AC, 1))
        writer.write(switched(AC, 1))
        await task

    async def other_client(self):
        """The station is connected and sends data; then a client with another address names its serial."""
        first = await self.connect()
        await self.online(first[1], "ac_sw=1,grid_sw=1")
        return first, self.station.session, await self.connect(address="127.0.0.2")

    async def test_row8_another_address_needs_more_than_the_serial(self):
        (reader, writer), old, (_, other) = await self.other_client()
        other.write(event("ac_sw=0,grid_sw=0") + report(2011, [0]) + main_report("EL200V2", SERIAL_100, topic_serial=SERIAL))
        await until(lambda: self.relay.rejected)  # all of it has been handled
        self.assertIs(self.station.session, old)
        self.assertEqual((self.station.regs[AC], self.station.grid), (1, True))
        task = await self.command(AC, 0)
        await expect(reader, p.write_command(topic(), AC, 0))
        writer.write(switched(AC, 0))
        await task

    async def test_row8_another_address_with_a_matching_main_report(self):
        (reader, _), old, (_, other) = await self.other_client()
        other.write(report(2011, [0]) + main_report())
        self.assertTrue(await closed(reader))
        self.assertIsNot(self.station.session, old)
        self.assertEqual(self.station.regs[AC], 1)      # from before the main report: not used
        self.assertEqual(self.station.blocks, {2011: 1, 100: 78})
        await self.online(other, "ac_sw=0")
        await until(lambda: self.station.regs[AC] == 0)

    async def test_row8_another_address_after_the_old_one_has_left(self):
        (_, writer), _, (_, other) = await self.other_client()
        writer.close()
        await until(lambda: self.station.session is None)
        other.write(event("ac_sw=0"))
        await until(lambda: self.station.regs[AC] == 0)

    async def test_row8_another_address_when_the_old_one_is_silent(self):
        self.relay.s = settings(station_silence=0.3, station_dead=30)
        (reader, _), _, (_, other) = await self.other_client()
        await asyncio.sleep(0.4)
        other.write(event("ac_sw=0"))
        await until(lambda: self.station.regs[AC] == 0)
        self.assertTrue(await closed(reader))

    async def test_row8_a_client_without_data_does_not_hold_the_station(self):
        self.relay.s = settings(station_silence=0.3)
        reader, _ = await self.connect(address="127.0.0.2")
        await asyncio.sleep(0.4)
        await self.connect()
        self.assertTrue(await closed(reader))

    async def station_and_reconnect(self):
        """The station is online and connects again from its own address; it has not sent data on the new connection yet."""
        _, writer = await self.connect()
        await self.online(writer, "ac_sw=1,dc_sw=1,grid_sw=1")
        return await self.connect()

    async def test_waiting_serial_alone_right_after_a_reconnect_of_the_station(self):
        await self.station_and_reconnect()
        session = self.station.session
        await self.connect(address="127.0.0.2")
        self.assertIs(self.station.session, session, "the serial alone has taken the station over")

    async def test_waiting_a_waiting_client_gets_in_by_itself_at_the_next_reconnect(self):
        _, writer = await self.connect()
        await self.online(writer, "ac_sw=1,dc_sw=1,grid_sw=1")
        _, other = await self.connect(address="127.0.0.2")

        async def knock():
            while True:
                other.write(event("grid_sw=0"))
                await asyncio.sleep(0.01)
        task = asyncio.create_task(knock())
        await asyncio.sleep(0.1)
        self.assertIs(self.station.grid, True)
        reader, writer = await self.connect(None)
        writer.write(HELLO)
        cut_off = True
        try:
            await asyncio.wait_for(reader.read(), 0.3)  # until the end of the connection
        except ConnectionError:
            pass
        except TimeoutError:
            cut_off = False
        task.cancel()
        self.assertEqual({"station cut off": cut_off, "grid": self.station.grid}, {"station cut off": False, "grid": True})

    async def test_waiting_and_gets_the_commands(self):
        reader, _ = await self.station_and_reconnect()
        other_reader, _ = await self.connect(address="127.0.0.2")
        self.assertTrue(self.station.online)  # kept from before the reconnect
        await self.command(DC, 0)
        wanted = p.write_command(topic(), DC, 0)
        try:
            await expect(reader, wanted, 0.2)
        except (OSError, EOFError, TimeoutError):
            await expect(other_reader, wanted, 0.2)  # the proof
            self.fail("the command of Home Assistant went to the client that only knows the serial")

    async def test_waiting_the_main_report_that_takes_over_decides_the_model(self):
        _, writer = await self.connect()
        await self.online(writer)
        old = self.station.session
        _, other = await self.connect(CONNECT + subscribe(topic(model="EL30V2")), address="127.0.0.2")
        other.write(main_report("EL30V2"))
        await until(lambda: self.station.session is not old)
        await until(lambda: self.station.regs.get(102) == 50)
        self.assertTrue(self.station.experimental, "an experimental model with controls until the next main report")

    async def test_waiting_no_repair_issue_about_a_known_station_that_works(self):
        self.relay.s = settings(station_silence=0.6, station_dead=30, identify=0.2)
        _, writer = await self.connect()
        await self.online(writer)
        _, other = await self.connect(address="127.0.0.2")
        for _ in range(8):
            other.write(event("ac_sw=0"))
            await asyncio.sleep(0.1)
        await until(lambda: self.station.regs[AC] == 0)  # it has the station now
        self.assertEqual(self.relay.rejected, {})

    async def test_waiting_raw_while_waiting_is_reset_like_any_raw_station(self):
        self.relay.s = settings(station_silence=0.3, station_dead=0.6, raw_max=0.3)
        _, writer = await self.connect()
        await self.online(writer)
        reader, other = await self.connect(address="127.0.0.2")
        self.cloud.mode = "silent"  # it does not close the connection either
        other.write(b"\0\3")

        async def go_on():
            while True:
                other.write(b"abc")
                await asyncio.sleep(0.05)
        task = asyncio.create_task(go_on())
        try:
            self.assertTrue(await closed(reader, 3))
        finally:
            task.cancel()

    async def test_waiting_connections_from_a_new_address_do_not_pile_up(self):
        _, writer = await self.connect()
        await self.online(writer)
        for _ in range(10):
            await self.connect(address="127.0.0.2")
        await asyncio.sleep(0.1)
        self.assertLessEqual(len(self.relay.sessions), 2)

    async def test_waiting_a_contradicting_report_does_not_cost_the_old_connection(self):
        self.relay.s = settings(station_silence=0.3, station_dead=30)
        _, writer = await self.connect()
        await self.online(writer)
        old = self.station.session
        _, other = await self.connect(address="127.0.0.2")
        await asyncio.sleep(0.4)
        other.write(main_report(serial=SERIAL_100, topic_serial=SERIAL))
        await until(lambda: self.relay.rejected)
        self.assertIs(self.station.session, old)

    async def test_waiting_a_client_that_is_held_back_leaves_a_trace_in_the_log(self):
        _, writer = await self.connect()
        await self.online(writer)
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "INFO"):
            _, other = await self.connect(address="127.0.0.2")
            other.write(event("ac_sw=0"))
            await asyncio.sleep(0.1)

    async def stays(self, reader, seconds=0.2):
        with self.assertRaises(TimeoutError):
            await closed(reader, seconds)

    async def test_long_connected_station_keeps_its_place(self):
        """The usual case: the station has been here for longer than the silence limit and sends data."""
        self.relay.s = settings(station_silence=0.4)
        _, writer = await self.connect()
        await self.online(writer, "ac_sw=1,dc_sw=1,grid_sw=1")
        session = self.station.session
        for _ in range(12):
            writer.write(event("ac_sw=1"))
            await asyncio.sleep(0.05)
        await self.connect(address="127.0.0.2")
        self.assertIs(self.station.session, session)

    async def test_another_address_does_not_drop_the_waiting_station(self):
        """the station waits with its new address, a client with a third one names the serial too."""
        _, writer = await self.connect()
        await self.online(writer)
        reader, _ = await self.connect(address="127.0.0.2")
        await self.connect(address="127.0.0.3")
        await self.stays(reader)

    async def test_two_stations_behind_one_address_do_not_drop_each_other(self):
        second = self.relay.add(STRANGER, "Elite 200 V2", 12)
        for serial, station in ((SERIAL, self.station), (STRANGER, second)):
            _, writer = await self.connect(CONNECT + subscribe(topic(serial=serial)))
            writer.write(event("ac_sw=1,dc_sw=1", serial=serial))
            await until(lambda station=station: station.online)
        first_reader, _ = await self.connect(address="127.0.0.2")
        second_reader, _ = await self.connect(CONNECT + subscribe(topic(serial=STRANGER)), address="127.0.0.2")
        await self.stays(first_reader)
        await self.stays(second_reader)

    async def test_a_raw_client_without_a_serial_does_not_end_the_tick(self):
        reader, writer = await self.connect(None)
        self.cloud.mode = "silent"
        writer.write(b"\0\3abc")
        await until(lambda: any(session.raw for session in self.relay.sessions))
        await asyncio.sleep(0.2)
        self.assertFalse(self.relay.ticker.done())

    async def test_the_waiting_client_that_stays_is_the_newest(self):
        """the older one goes on sending."""
        _, writer = await self.connect()
        await self.online(writer)
        _, older = await self.connect(address="127.0.0.2")
        older_session = next(session for session in self.relay.sessions if not session.station)
        older_session.kill = older_session.close = lambda: None  # as if its end came late
        reader, _ = await self.connect(address="127.0.0.2")
        older.write(event("ac_sw=0"))
        await self.stays(reader)

    async def own_reset(self, stranger):
        """The station sends only pings any more. Is its connection reset? `stranger`: a raw waiting client was reset before."""
        # No other reason may close the connection of the station: neither the return of the cloud nor a mute one.
        self.relay.s = settings(station_silence=5, station_dead=0.5, raw_max=0.2, dead_pause=60, raw_pause=60, local_min=60, cloud_reply_timeout=60)
        reader, writer = await self.connect()
        await self.online(writer)
        if stranger:
            _, other = await self.connect(address="127.0.0.2")
            self.cloud.mode = "silent"
            other.write(b"\0\3")
            for _ in range(20):
                other.write(b"abc")
                writer.write(event("ac_sw=1"))
                await asyncio.sleep(0.03)
            await until(lambda: not any(session.raw for session in self.relay.sessions), 2)  # the raw waiting client is reset
            self.cloud.mode = "ok"
            self.assertFalse(self.station.session.raw)

        async def ping():
            while True:
                writer.write(PING)
                await asyncio.sleep(0.05)
        own, pings = self.station.session, asyncio.create_task(ping())
        self.assertIsNotNone(own)
        try:
            await until(lambda: own not in self.relay.sessions, 3)
            return True
        except TimeoutError:
            return False
        finally:
            pings.cancel()

    async def test_a_station_that_only_pings_is_reset(self):
        self.assertTrue(await self.own_reset(stranger=False))

    async def test_pause_of_a_raw_stranger_is_not_the_pause_of_the_station(self):
        self.assertTrue(await self.own_reset(stranger=True), "not reset: the pause after the stranger counts for the station too")

    async def test_another_address_does_not_change_the_model(self):
        _, writer = await self.connect()
        await self.online(writer)
        await self.connect(CONNECT + subscribe(topic(model="EL30V2")), address="127.0.0.2")
        self.assertEqual(self.station.model, "Elite 200 V2")

    async def test_the_main_report_gives_a_tested_station_its_name_back(self):
        await self.connect(CONNECT + subscribe(topic(model="EL30V2")), address="127.0.0.2")
        self.assertTrue(self.station.experimental)
        _, writer = await self.connect()
        writer.write(main_report())
        await until(lambda: not self.station.experimental)
        self.assertEqual((self.station.model, self.station.label), ("Elite 200 V2", "Elite 200 V2 0123"))

    async def test_row9_offline(self):
        await self.fails("offline", self.station.command(AC, 0))  # never connected
        _, writer = await self.connect()
        await self.fails("offline", self.station.command(AC, 0))  # connected, but no data yet
        await self.online(writer)
        writer.close()
        await until(lambda: self.station.session is None)
        await self.fails("offline", self.station.command(AC, 0))

    async def test_forbidden_writes_are_refused_and_never_sent(self):
        reader, writer = await self.connect()
        await self.online(writer)
        for reg, value in ((2006, 1), (2013, 1), (2206, 1), (2246, 1), (AC, 2), (MODE, 3), (2020, 4), (AC, True)):
            await self.fails("refused", self.station.command(reg, value))
        writer.write(PING)
        await expect(reader, PONG)  # nothing came before it

    async def test_row9_one_command_at_a_time_and_no_repeats(self):
        reader, writer = await self.connect()
        await self.online(writer)
        await self.station.command(AC, 1)  # already on: nothing is sent
        task = await self.command(AC, 0)
        await self.fails("busy", self.station.command(AC, 0))
        await self.fails("busy", self.station.command(AC, 1))
        writer.write(echo(AC, 0) + event("ac_sw=0"))
        await task
        self.assertEqual(self.station.regs[AC], 0)
        await asyncio.sleep(0.4)
        self.assertFalse(self.station.session.writer.is_closing())
        await expect(reader, p.write_command(topic(), AC, 0))
        writer.write(PING)
        await expect(reader, PONG)

    async def test_row9_opposite_command_between_echo_and_event(self):
        _, writer = await self.connect()
        await self.online(writer, "ac_sw=0")
        task = await self.command(AC, 1)
        writer.write(echo(AC, 1))
        await until(lambda: self.station.echoed)
        await self.fails("busy", self.station.command(AC, 0))
        writer.write(event("ac_sw=1"))
        await task

    async def test_row9_scene_switches_ac_and_dc_together(self):
        reader, writer = await self.connect()
        await self.online(writer)
        tasks = [await self.command(AC, 0), await self.command(DC, 0)]
        await expect(reader, p.write_command(topic(), AC, 0) + p.write_command(topic(), DC, 0))
        writer.write(echo(AC, 0) + echo(DC, 0) + event("ac_sw=0,dc_sw=0"))
        await asyncio.gather(*tasks)
        self.assertTrue(self.station.session.can_command)

    async def test_row9_state_from_before_a_reconnect_does_not_block_a_command(self):
        _, writer = await self.connect()
        await self.online(writer)
        reader, writer = await self.connect()
        task = await self.command(AC, 1)
        await expect(reader, p.write_command(topic(), AC, 1))
        writer.write(switched(AC, 1))
        await task

    async def test_output_is_confirmed_by_a_report_with_the_new_value(self):
        _, writer = await self.connect()
        writer.write(report(AC, [1, 1]))
        await until(lambda: self.station.online)
        task = await self.command(DC, 0)
        writer.write(echo(DC, 0) + report(AC, [1, 0]))
        await task
        self.assertTrue(self.station.session.can_command)

    async def test_setting_is_confirmed_by_the_echo(self):
        _, writer = await self.connect()
        writer.write(report(MODE, [4]))
        await until(lambda: self.station.online)
        task = await self.command(MODE, 2)
        writer.write(report(MODE, [4]) + report(MODE, [2]))  # reports do not count for a setting
        await self.handled(writer)
        self.assertFalse(task.done())
        self.assertEqual(self.station.regs[MODE], 4)
        writer.write(echo(MODE, 2) + report(MODE, [4]))
        await task
        self.assertEqual(self.station.regs[MODE], 2)
        await asyncio.sleep(0.4)
        writer.write(report(MODE, [5]))
        await until(lambda: self.station.regs[MODE] == 5)

    async def test_setting_without_an_echo(self):
        reader, writer = await self.connect()
        writer.write(report(MODE, [4]))
        await until(lambda: self.station.online)
        await self.fails("unconfirmed", self.station.command(MODE, 2))
        await expect(reader, p.write_command(topic(), MODE, 2))
        self.assertTrue(await closed(reader))
        self.assertNotIn(MODE, self.station.regs)
        self.assertNotIn(MODE, self.station.hold)

    async def test_soc_limits_keep_their_order(self):
        _, writer = await self.connect()
        await self.online(writer)
        await self.fails("not_ready", self.station.command(2022, 30))  # the other limit is unknown
        writer.write(report(2022, [20, 80]))
        await until(lambda: 2023 in self.station.regs)
        await self.fails("soc_order", self.station.command(2022, 76))
        await self.fails("soc_order", self.station.command(2023, 24))
        task, other = await self.command(2022, 75), await self.command(2023, 50)
        writer.write(echo(2022, 75))
        await task
        await self.fails("soc_order", other)
        await self.fails("soc_order", self.station.command(2023, 79))

    async def test_soc_limits_both_at_once(self):
        for pair in (((2022, 30), (2023, 90)), ((2023, 95), (2022, 40))):
            reader, writer = await self.connect()
            writer.write(report(2022, [20, 80]))
            await until(lambda: 2023 in self.station.fresh)
            tasks = [await self.command(*one) for one in pair]
            for reg, value in pair:
                await expect(reader, p.write_command(topic(), reg, value))
                writer.write(echo(reg, value))
            await asyncio.gather(*tasks)
            self.assertEqual({reg: self.station.regs[reg] for reg, _ in pair}, dict(pair))
            await asyncio.sleep(0.35)

    async def test_soc_limit_twice_while_the_other_one_is_under_way(self):
        """Both wait for the low limit. Only the first may be written: two writes of one register confuse the confirmation."""
        reader, writer = await self.connect()
        writer.write(report(2022, [20, 80]))
        await until(lambda: 2023 in self.station.fresh)
        low, high, again = [await self.command(*one) for one in ((2022, 30), (2023, 90), (2023, 80))]
        await expect(reader, p.write_command(topic(), 2022, 30))
        writer.write(echo(2022, 30))
        await low
        await self.fails("busy", again)
        await expect(reader, p.write_command(topic(), 2023, 90))
        writer.write(echo(2023, 90) + PING)
        await high
        await expect(reader, PONG)  # nothing came before it

    async def test_soc_limit_that_has_waited_goes_to_the_present_connection(self):
        """The station has connected again in the meantime and answers there."""
        self.station.s = settings(confirm_timeout=2)
        reader, writer = await self.connect()
        writer.write(report(2022, [20, 80]))
        await until(lambda: 2023 in self.station.fresh)
        low, high = [await self.command(*one) for one in ((2022, 30), (2023, 90))]
        await expect(reader, p.write_command(topic(), 2022, 30))
        reader, writer = await self.connect()
        writer.write(echo(2022, 30))
        await low
        await expect(reader, p.write_command(topic(), 2023, 90))
        writer.write(echo(2023, 90))
        await high

    async def test_soc_limit_with_its_present_value(self):
        _, writer = await self.connect()
        writer.write(report(2023, [80]))
        await until(lambda: 2023 in self.station.fresh)
        await self.station.command(2023, 80)  # nothing is sent, so the other limit does not matter

    async def test_soc_order_is_not_checked_against_an_old_value(self):
        reader, writer = await self.connect()
        writer.write(report(2022, [20, 80]))
        await until(lambda: 2023 in self.station.fresh)
        await self.fails("unconfirmed", self.station.command(2022, 70))
        reader, writer = await self.connect()
        await self.online(writer)
        await self.fails("not_ready", self.station.command(2023, 50))
        writer.write(PING)
        await expect(reader, PONG)  # nothing came before it

    async def test_soc_limit_from_before_a_reconnect_does_not_count(self):
        _, writer = await self.connect()
        writer.write(report(2022, [20, 80]))
        await until(lambda: 2023 in self.station.fresh)
        await self.connect()
        await self.fails("not_ready", self.station.command(2023, 50))

    async def test_setting_that_the_station_does_not_have(self):
        _, writer = await self.connect()
        writer.write(report(2020, [404]))
        await until(lambda: self.station.online)
        await self.fails("unsupported", self.station.command(2020, 1))

    async def test_row11_echo_without_a_new_state(self):
        reader, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        writer.write(echo(DC, 0))
        await self.fails("unconfirmed", task)
        self.assertNotIn(DC, self.station.regs)  # accepted, but not reported: unknown
        self.assertTrue(self.station.session.can_command)  # delivered, so nothing can arrive late
        writer.write(event("dc_sw=0"))
        await until(lambda: self.station.regs.get(DC) == 0)

    async def test_row9_command_that_changes_nothing_after_a_reconnect(self):
        _, writer = await self.connect()
        await self.online(writer)
        reader, writer = await self.connect()
        task = await self.command(DC, 1)
        await expect(reader, p.write_command(topic(), DC, 1))
        writer.write(echo(DC, 1))  # nothing changes: no event
        await task
        await asyncio.sleep(0.4)
        self.assertTrue(self.station.session.can_command)

    async def test_row11_confirmed_by_something_else_but_never_delivered(self):
        reader, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        writer.write(event("dc_sw=0"))  # the button on the station; the command has no echo
        await task
        self.assertEqual(self.station.regs[DC], 0)
        await until(lambda: self.station.session is None)

    async def test_row11_answer_that_waits_in_the_socket_while_the_loop_is_blocked(self):
        reader, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        await expect(reader, p.write_command(topic(), DC, 0))
        writer.write(echo(DC, 0) + event("dc_sw=0"))
        await asyncio.sleep(0)
        time.sleep(0.4)
        await task
        self.assertTrue(self.station.session.can_command)

    async def test_row11_station_reconnects_after_it_has_switched(self):
        _, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        _, writer = await self.connect()
        await self.fails("unconfirmed", task)
        self.assertNotIn(DC, self.station.regs)
        self.assertTrue(self.station.session.can_command)

    async def test_row11_reset_for_one_command_leaves_the_other_unknown(self):
        reader, writer = await self.connect()
        await self.online(writer)
        first = await self.command(2014, 1)
        await asyncio.sleep(0.25)
        second = await self.command(DC, 0)
        await expect(reader, p.write_command(topic(), 2014, 1) + p.write_command(topic(), DC, 0))
        await self.fails("unconfirmed", first)
        await self.fails("unconfirmed", second)
        self.assertNotIn(DC, self.station.regs)

    async def test_row9_event_before_the_echo(self):
        _, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        writer.write(event("dc_sw=0"))
        await until(lambda: self.station.regs[DC] == 0)
        self.assertFalse(task.done())
        writer.write(echo(DC, 0))
        await task
        await asyncio.sleep(0.4)
        self.assertTrue(self.station.session.can_command)

    async def test_refused_by_the_station(self):
        _, writer = await self.connect()
        writer.write(report(MODE, [4]))
        await until(lambda: self.station.online)
        task = await self.command(MODE, 5)
        started = time.monotonic()
        writer.write(refusal(MODE))
        await self.fails("refused", task)
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertEqual(self.station.regs[MODE], 4)
        await asyncio.sleep(0.4)
        self.assertTrue(self.station.session.can_command)

    async def test_value_that_is_already_set_is_refused_by_the_station(self):
        _, writer = await self.connect()
        writer.write(report(MODE, [4]))
        await until(lambda: self.station.online)
        _, writer = await self.connect()
        task = await self.command(MODE, 4)
        writer.write(refusal(MODE))
        await task

    async def test_row11_old_value_or_another_echo_is_not_a_confirmation(self):
        _, writer = await self.connect()
        writer.write(report(AC, [1, 1]) + report(MODE, [4]))
        await until(lambda: MODE in self.station.regs)
        tasks = [await self.command(DC, 0), await self.command(MODE, 2)]
        writer.write(echo(DC, 0) + report(AC, [1, 1]) + echo(MODE, 5))
        for task in tasks:
            await self.fails("unconfirmed", task)
        self.assertEqual(self.station.regs[DC], 1)

    async def test_a_command_goes_only_to_its_own_station(self):
        other = self.relay.add(SERIAL_100, "Elite 100 V2", 16)
        who = {"serial": SERIAL_100, "model": "Elite 100 V2"}
        reader, writer = await self.connect()
        reader_2, writer_2 = await self.connect(CONNECT + subscribe(topic(**who)))
        await self.online(writer)
        writer_2.write(event("ac_sw=1,dc_sw=1", **who))
        await until(lambda: other.online)
        task = asyncio.create_task(other.command(DC, 0))
        await expect(reader_2, p.write_command(topic(**who), DC, 0))
        writer_2.write(switched(DC, 0, **who))
        await task
        self.assertEqual((self.station.regs[DC], other.regs[DC]), (1, 0))
        writer.write(PING)
        await expect(reader, PONG)  # nothing came before it

    async def test_row11_every_close_discards_the_kernel_queue(self):
        await self.connect()
        sock = self.station.session.writer.get_extra_info("socket")
        size = 4 if sys.platform == "win32" else 8
        option = sock.getsockopt(socket.SOL_SOCKET, socket.SO_LINGER, size)
        self.assertEqual(option, struct.pack("hh" if size == 4 else "ii", 1, 0))

    async def test_row11_unconfirmed_command_drops_the_connection(self):
        _, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        await asyncio.sleep(0.1)
        writer.write(report(AC, [1, 1]))  # the old value is not a confirmation
        await self.fails("unconfirmed", task)
        await until(lambda: self.station.session is None)
        self.assertFalse(self.station.waiting)
        self.assertNotIn(DC, self.station.regs)

    async def test_row11_old_value_reported_after_the_command_stays(self):
        _, writer = await self.connect()
        await self.online(writer)
        await asyncio.sleep(0.35)
        task = await self.command(DC, 0)
        writer.write(report(AC, [1, 1]))
        await self.fails("unconfirmed", task)
        self.assertEqual(self.station.regs[DC], 1)

    async def test_row11_cancelled_caller_does_not_cancel_the_check(self):
        _, writer = await self.connect()
        await self.online(writer)
        task = await self.command(DC, 0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIn(DC, self.station.waiting)
        await until(lambda: self.station.session is None)
        self.assertFalse(self.station.waiting)

    async def test_row11_undelivered_command_never_arrives(self):
        reader, writer = await self.connect()
        await self.online(writer)
        await self.fill(reader, self.station.session)
        await self.fails("unconfirmed", self.station.command(AC, 0))
        await until(lambda: self.station.session is None, 3)
        self.assertFalse(p.write_command(topic(), AC, 0) in await self.read_all(reader), "a late command was delivered")

    async def test_row8_command_in_the_queue_of_the_old_connection_never_arrives(self):
        reader, writer = await self.connect()
        await self.online(writer)
        await self.fill(reader, self.station.session)
        task = await self.command(AC, 0)
        await self.connect()  # the station is back on a new connection, then the old path recovers
        self.assertFalse(p.write_command(topic(), AC, 0) in await self.read_all(reader), "a late command was delivered")
        await self.fails("unconfirmed", task)

    async def test_station_that_does_not_read_is_dropped(self):
        reader, _ = await self.connect()
        reader._transport.pause_reading()
        session = self.station.session
        for _ in range(60):
            session.send(PONG * 200_000)
        await until(lambda: self.station.session is None)

    async def test_row12_damaged_frame_is_forwarded_but_not_used(self):
        _, writer = await self.connect()
        bad = bytearray(event("ac_sw=0"))
        bad[-1] ^= 1
        writer.write(bytes(bad))
        await until(lambda: self.cloud.received.endswith(bad))
        self.assertFalse(self.station.online)

    async def test_row13_raw_in_the_middle_of_a_session(self):
        reader, writer = await self.connect()
        self.cloud.mode = "silent"
        self.cloud.writers[0].write(PONG + b"\x30\x05\0")  # the last packet is incomplete
        await expect(reader, PONG)
        await self.online(writer)
        writer.write(PING + b"\0\3")
        await expect(reader, b"\x30\x05\0")
        await asyncio.sleep(0.5)
        self.assertFalse(self.station.session.writer.is_closing())
        await until(lambda: self.cloud.received.endswith(PING + b"\0\3"))
        await self.fails("offline", self.station.command(AC, 0))

    async def test_row13_not_mqtt(self):
        self.cloud.mode = "silent"
        for garbage in (b"\0\3\0\4abcd", b"\0\1\1\1" + bytes(300), b"\xff\1abcd"):  # type 3, oversized, anything else
            before = len(self.cloud.received)
            reader, writer = await self.connect(None)
            writer.write(garbage)
            await until(lambda: self.cloud.received[before:] == garbage)
            self.cloud.writers[-1].write(b"\xff\xfeanswer")
            await expect(reader, b"\xff\xfeanswer")

    async def test_unknown_bytes_without_the_cloud_only_their_number_is_logged(self):
        self.cloud.mode = "refuse"
        relay_module.log.disabled = False
        for garbage in (b"\0\3\0\6secret", b"\0\1\1\1secret"):
            reader, writer = await self.connect(None)
            with self.assertLogs(relay_module.log, "WARNING") as logs:
                writer.write(garbage)
                self.assertTrue(await closed(reader))
            self.assertIn("10 bytes", logs.output[0])
            self.assertNotIn("secret", "".join(logs.output))
            self.assertRegex(logs.records[0].getMessage(), "^client: [A-Za-z ]+, 10 bytes without the cloud; closing$")

    async def test_row14_phone_app_is_only_passed_on(self):
        reader, writer = await self.connect(CONNECT + subscribe(topic("PUB")))  # the app listens to the station
        writer.write(p.packet(0x30, len(topic()).to_bytes(2, "big") + topic() + b"abc"))
        await until(lambda: self.cloud.received.endswith(b"abc"))
        self.assertFalse(self.station.online)
        self.assertIsNone(self.station.session)
        self.cloud.writers[0].close()
        self.assertTrue(await closed(reader))

    async def test_row14_phone_app_is_not_answered_without_the_cloud(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect(None)
        writer.write(CONNECT + subscribe(topic("PUB")))
        self.assertEqual(await asyncio.wait_for(reader.read(), 2), CONNACK)

    async def test_row16_changed_serial_closes_the_connection(self):
        reader, writer = await self.connect()
        writer.write(event("ac_sw=1", serial=SERIAL_100))
        self.assertTrue(await closed(reader))
        self.assertFalse(self.station.online)

    async def test_row16_report_that_contradicts_the_topic(self):
        _, writer = await self.connect()
        writer.write(main_report(serial=SERIAL_100, topic_serial=SERIAL) + event("ac_sw=1"))
        await self.handled(writer)
        self.assertFalse(self.station.online)
        self.assertIsNone(self.station.session)
        self.assertEqual(list(self.relay.stations), [SERIAL])

    async def test_stop_closes_every_client_before_it_waits_for_the_server(self):
        reader, writer = await self.connect()
        await self.online(writer)
        nobody, _ = await self.connect(None)
        app, _ = await self.connect(CONNECT + subscribe(topic("PUB")))
        self.station.s = settings(confirm_timeout=30)
        task = await self.command(DC, 0)
        port, server = self.relay.port, self.relay.server
        original, left = server.wait_closed, []

        async def wait_closed():
            left.append(len(self.relay.sessions))
            await original()
        server.wait_closed = wait_closed
        await asyncio.wait_for(self.relay.stop(), 2)
        self.assertEqual(left, [0])
        await self.fails("unconfirmed", task)  # it was sent and may have been carried out
        for client in (reader, nobody, app):
            try:
                await asyncio.wait_for(client.read(), 2)
            except ConnectionError:
                pass
            self.assertTrue(client.at_eof() or client.exception())
        self.assertFalse(self.relay.sessions or self.relay.tasks or self.station.tasks)
        again = await asyncio.start_server(lambda r, w: None, "127.0.0.1", port)  # the port is free
        again.close()

    async def test_port_in_use(self):
        other = relay_module.Relay(Fast, self.cloud)
        if sys.platform != "win32":
            with self.assertRaises(OSError):
                await other.start(self.relay.port, "127.0.0.1")
        await other.stop()

    async def test_forget_only_a_station_that_is_away(self):
        self.station.s = settings(station_silence=0.3)
        _, writer = await self.connect()
        self.assertFalse(self.relay.forget(SERIAL))
        await self.online(writer)
        writer.close()
        await until(lambda: self.station.session is None)
        self.assertFalse(self.relay.forget(SERIAL))
        await until(lambda: not self.station.online)
        self.relay.back_in[SERIAL] = 1
        self.assertTrue(self.relay.forget(SERIAL))
        self.assertEqual((self.relay.stations, self.relay.back_in), ({}, {}))


class ColdStartTest(RelayCase):
    """The vendor prelude, known from an EL30V2. Not yet seen on Elite 200 V2 / Elite 100 V2."""

    known = False

    async def expect_time(self, reader):
        await expect(reader, b"\0\1\0\4")
        answer = int.from_bytes(await asyncio.wait_for(reader.readexactly(4), 2), "big")
        self.assertAlmostEqual(answer, time.time() - 8 * 3600, delta=3)

    async def test_locally(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect(None)
        writer.write(MODULE_HELLO)
        await self.expect_time(reader)
        writer.write(CONNECT + DEVICE_HELLO + subscribe(topic()))
        await expect(reader, CONNACK + DEVICE_ANSWER + SUBACK)
        self.assertEqual(self.relay.stations, {})  # type 2 names the station, but does not create it
        writer.write(main_report())
        await until(lambda: self.relay.stations)

    async def test_with_the_cloud(self):
        self.cloud.mode = "silent"
        reader, writer = await self.connect(None)
        writer.write(MODULE_HELLO)
        await until(lambda: bytes(self.cloud.received) == MODULE_HELLO)
        session = next(iter(self.relay.sessions))
        self.cloud.writers[0].write(b"\0\1\0\4\1\2\3\4")  # its time, not ours
        await expect(reader, b"\0\1\0\4\1\2\3\4")
        self.assertEqual(session.pending, [])
        writer.write(CONNECT + DEVICE_HELLO)
        await until(lambda: bytes(self.cloud.received) == MODULE_HELLO + CONNECT + DEVICE_HELLO)
        self.cloud.writers[0].write(CONNACK + DEVICE_ANSWER)
        await expect(reader, CONNACK + DEVICE_ANSWER)
        await asyncio.sleep(0.4)
        self.assertIsNone(session.local_since)  # everything was answered, the cloud is not taken for dead
        self.assertFalse(session.raw)

    async def test_cloud_dies_before_it_answers_type_1(self):
        self.cloud.mode = "silent"
        for silent in (False, True):
            reader, writer = await self.connect(None)
            before = len(self.cloud.received)
            writer.write(MODULE_HELLO)
            await until(lambda: self.cloud.received[before:] == MODULE_HELLO)
            if not silent:
                self.cloud.writers[-1].close()
            await self.expect_time(reader)
            writer.write(CONNECT + DEVICE_HELLO)
            await expect(reader, CONNACK + DEVICE_ANSWER)

    async def test_frames_split_across_tcp_chunks(self):
        self.cloud.mode = "refuse"
        reader, writer = await self.connect(None)
        for byte in MODULE_HELLO + CONNECT + DEVICE_HELLO:
            writer.write(bytes([byte]))
            await writer.drain()
            await asyncio.sleep(0.001)
        await self.expect_time(reader)
        await expect(reader, CONNACK + DEVICE_ANSWER)

    async def test_bodies_are_not_logged(self):
        self.cloud.mode = "refuse"
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "DEBUG") as logs:
            reader, writer = await self.connect(None)
            writer.write(MODULE_HELLO + CONNECT + DEVICE_HELLO)
            await self.expect_time(reader)
            await expect(reader, CONNACK + DEVICE_ANSWER)
        self.assertNotIn(MODULE_BODY.decode(), "".join(logs.output))
        self.assertNotIn(SERIAL, "".join(logs.output))


class DiscoveryTest(RelayCase):
    known = False

    async def test_new_station_appears_after_a_verified_main_report(self):
        _, writer = await self.connect()
        writer.write(event("ac_sw=1") + report(2011, [1, 1]))
        await self.handled(writer)
        self.assertEqual(self.relay.stations, {})
        writer.write(main_report("EL200V2"))
        await until(lambda: self.relay.stations)
        station = self.relay.stations[SERIAL]
        self.assertEqual((station.model, station.regs[102], station.cells), ("Elite 200 V2", 50, None))
        writer.write(report(6300, [12]) + report(1112, [1, 1, 21903, 3]) + report(6300, [12]))
        await until(lambda: len(self.updates) == 3)
        self.assertEqual(self.updates[-1], (SERIAL, 12, "2185.11"))
        await self.handled(writer)
        self.assertEqual(len(self.updates), 3)

    async def test_an_experimental_station_takes_no_command(self):
        reader, writer = await self.connect()
        writer.write(main_report("EL30V2") + report(2000, [0] * 93))
        await until(lambda: self.relay.stations)
        self.station = self.relay.stations[SERIAL]
        self.assertEqual((self.station.model, self.station.label), ("Elite 30 V2", "Elite 30 V2 0123"))
        await self.handled(writer)
        await expect(reader, PONG)
        self.assertTrue(self.station.online and self.station.session.can_command)
        for reg, values in p.WRITABLE.items():
            await self.fails("refused", self.station.command(reg, max(values)))
        self.assertEqual((self.station.waiting, self.station.tasks), ({}, set()))
        await self.handled(writer)
        await expect(reader, PONG)  # nothing came before it

    async def test_an_experimental_station_stored_under_a_tested_name(self):
        """For example by a copy of 0.1.0 that was changed by hand. What the station reports counts."""
        told = []
        self.relay.on_update = lambda station: told.append(station.model)
        self.station = self.relay.add(SERIAL, "Elite 100 V2", 16)
        reader, writer = await self.connect()  # the topic names a tested model
        writer.write(report(1100, [7] * 67) + main_report("EL30V2"))
        await until(lambda: self.station.experimental)
        await self.handled(writer)
        await expect(reader, PONG)
        self.assertEqual((self.station.model, self.station.label), ("Elite 30 V2", "Elite 30 V2 0123"))
        self.assertEqual(told, ["Elite 100 V2", "Elite 30 V2"])  # the firmware was known before the model
        for reg, values in p.WRITABLE.items():
            await self.fails("refused", self.station.command(reg, max(values)))
        await self.handled(writer)
        await expect(reader, PONG)  # nothing came before it

    async def test_the_topic_corrects_a_stored_tested_name(self):
        """There is no command in the time before the main report either."""
        self.station = self.relay.add(SERIAL, "Elite 100 V2", 16)
        reader, writer = await self.connect(CONNECT + subscribe(topic(model="EL30V2")))
        writer.write(report(2011, [1, 1], model="EL30V2"))
        await until(lambda: self.station.online)
        await self.handled(writer)
        await expect(reader, PONG)
        self.assertEqual(self.station.label, "Elite 30 V2 0123")
        await self.fails("refused", self.station.command(2011, 0))
        await self.handled(writer)
        await expect(reader, PONG)

    async def test_a_command_that_waits_is_refused_when_the_model_turns_out_to_be_experimental(self):
        _, writer = await self.connect()
        writer.write(main_report() + report(2000, [0] * 22 + [10, 90] + [0] * 69))
        await until(lambda: self.relay.stations)
        self.station = self.relay.stations[SERIAL]
        await self.handled(writer)
        first = asyncio.create_task(self.station.command(2022, 20))
        await until(lambda: self.station.waiting)
        second = asyncio.create_task(self.station.command(2023, 80))
        await asyncio.sleep(0)
        self.station.correct("Elite 30 V2")
        writer.write(echo(2022, 20))
        await first
        await self.fails("refused", second)
        self.assertNotIn(2023, self.station.waiting)

    async def test_two_stations_from_one_address(self):
        _, first = await self.connect()
        _, second = await self.connect(CONNECT + subscribe(topic(serial=SERIAL_100, model="Elite 100 V2")))
        first.write(main_report())
        second.write(main_report("Elite 100 V2", SERIAL_100))
        await until(lambda: len(self.relay.stations) == 2)
        self.assertTrue(all(s.session for s in self.relay.stations.values()))

    async def test_damaged_main_report_creates_nothing(self):
        _, writer = await self.connect()
        bad = bytearray(main_report())
        bad[-40] ^= 1
        writer.write(bytes(bad))
        await self.handled(writer)
        self.assertEqual(self.relay.stations, {})

    async def test_unknown_model_is_logged_once_and_only_passed_on(self):
        relay_module.log.disabled = False
        with self.assertLogs(relay_module.log, "WARNING") as logs:
            for _ in range(2):
                reader, writer = await self.connect()
                writer.write(main_report("AC300") + main_report("AC300"))
                await self.handled(writer)
                await expect(reader, PONG)
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn(SERIAL, logs.output[0])
        self.assertEqual(self.relay.stations, {})

    async def test_the_log_never_holds_a_serial(self):
        for module in (relay_module, station_module):
            module.log.disabled = False
        login = p.packet(0x10, b"\0\4MQTT\4\xc2\0\x32\0\6client\0\4user\0\6secret")
        unknown = "5550001112223"
        with self.assertLogs(relay_module.log.name.rpartition(".")[0], "DEBUG") as logs:
            _, writer = await self.connect(login + subscribe(topic()))
            writer.write(main_report() + report(2011, [1, 1]))
            await until(lambda: self.relay.stations)
            self.station = self.relay.stations[SERIAL]
            await until(lambda: 2012 in self.station.regs)
            await self.fails("unconfirmed", self.station.command(DC, 0))
            await until(lambda: self.station.session is None)
            _, writer = await self.connect()
            writer.write(event("ac_sw=1", serial=SERIAL_100))
            await until(lambda: self.station.session is None)
            # A client that has named its serial, but is no station of ours, has a line of its own when the cloud goes.
            _, writer = await self.connect(login + subscribe(topic(serial=unknown)))
            writer.write(main_report("AC300", unknown))
            await until(lambda: self.relay.rejected)
            self.cloud.writers[-1].close()
            await until(lambda: any("local mode" in line for line in logs.output))
        self.assertGreater(len(logs.output), 4)
        for word in (SERIAL, SERIAL_100, unknown, "127.0.0.1", "MQTT", "'user'", "secret", login.hex(), login.hex(" ")):
            self.assertFalse([line for line in logs.output if word in line], word)


class LimitsTest(unittest.TestCase):
    def test_production_limits(self):
        """The tests above replace these numbers; docs/protocol.md, "Local mode", promises them."""
        self.assertEqual({k: v for k, v in vars(station_module.Settings).items() if not k.startswith("__")}, {
            "connect_timeout": 3, "lookup_wait": 1, "cloud_reply_timeout": 4, "cloud_retry": 60, "local_min": 300,
            "first_byte": 10, "station_silence": 90, "station_dead": 150, "dead_pause": 900, "raw_max": 300,
            "raw_pause": 3600, "identify": 60, "rejected_max": 7 * 86400, "event_priority": 5, "confirm_timeout": 5, "tick": 5,
            "max_backlog": 256 * 1024, "max_pending": 64, "max_sessions": 32,
            "burst": 10})


if __name__ == "__main__":
    unittest.main()
