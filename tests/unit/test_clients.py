"""Clients that behave oddly: unknown models, stalled or garbled stations, floods, too many connections; and the end."""
import asyncio
import types
import unittest

from helpers import (
    CONNACK, CONNECT, GOLDEN, PING, PONG, SERIAL, SERIAL_100, SUBACK, closed, event, expect, frames_of, identity_words, main_report, p,
    publish, read_reply, registers, relay_module, report, subscribe, topic, until)
from test_relay import AC, DC, HELLO, RelayCase, settings

BLANK = {f"r{reg}": 0 for reg in range(110, 120)}


def published(start, length, value=0):
    """What the diagnostics hold of a block with this value everywhere."""
    return {str(reg): value for reg in range(start, start + length) if reg in registers.PUBLISHED}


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
            {"reason": "unknown_model", "model": "AC300", "count": 2, "blocks": {100: 78, 2000: 30},
             "registers": {**published(100, 78), "102": 50, **published(2000, 30, 1)}}])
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


class UnusableDiagnosticsTest(OddCase):
    """What the diagnostics tell about a station that cannot be used, and what never gets there."""

    known = False

    @property
    def session(self):
        session, = self.relay.sessions
        return session

    async def leave(self, writer):
        writer.close()
        await until(lambda: not self.relay.sessions)

    async def test_the_values_of_an_unknown_model_are_the_last_ones_of_all_its_reports(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(2011, [1, 1]), report(1314, [2300]), report(2011, [0]))
        self.assertEqual(self.relay.rejected, {})
        await self.reports_and_ping(writer, main_report("AC300", r102=70))
        self.assertEqual(self.relay.rejected[SERIAL]["registers"], {
            "2011": 0, "2012": 1, "1314": 2300, **published(100, 78), "102": 70})
        await self.reports_and_ping(writer, report(102, [69]), report(1314, [2310]))
        found = self.relay.rejected[SERIAL]["registers"]
        self.assertEqual((found["102"], found["1314"], found["2012"]), (69, 2310, 1))

    async def test_no_values_when_the_serial_differs(self):
        """Neither of an unknown model nor of a known one."""
        for model, reason in (("AC300", "unknown_model"), ("EL100V2", "serial_mismatch")):
            self.relay.rejected.clear()
            _, writer = await self.connect()
            await self.reports_and_ping(
                writer, report(2011, [1, 1]), main_report(model, SERIAL_100, topic_serial=SERIAL), report(1314, [2300]))
            self.assertIsNone(self.session.values)
            self.assertEqual(self.relay.rejected, {SERIAL: {
                "reason": reason, "model": model, "count": 1, "blocks": {2011: 2, 100: 78, 1314: 1}}})
            await self.leave(writer)

    async def test_values_go_when_the_serial_is_no_longer_right(self):
        for serial in (SERIAL, SERIAL_100):
            _, writer = await self.connect()
            await self.reports_and_ping(writer, main_report("AC300", serial, topic_serial=SERIAL))
            self.assertEqual("registers" in self.relay.rejected[SERIAL], serial == SERIAL)
            await self.leave(writer)
        self.assertEqual(self.relay.rejected[SERIAL]["count"], 2)

    async def test_no_values_when_the_topic_has_an_unusable_serial(self):
        """Not even when another topic of the same connection has a good one."""
        for sub, pub in (("EL1234567", "EL1234567"), (SERIAL, "EL1234567"), ("EL1234567", SERIAL)):
            self.relay.rejected.clear()
            _, writer = await self.connect(CONNECT + subscribe(topic(serial=sub)))
            await self.reports_and_ping(writer, report(2011, [1, 1], serial=pub), main_report("AC300", topic_serial=pub),
                                        report(1314, [2300], serial=pub), report(7, [5], 0, serial=pub))
            self.assertIsNone(self.session.values)
            record, = self.relay.rejected.values()
            self.assertEqual((record["reason"], record.keys() & {"registers", "other_addresses"}), ("unusable_serial", set()))
            await self.leave(writer)

    async def test_no_values_in_an_older_record_of_another_reason(self):
        """A station that comes late with its identity takes up the record that is there."""
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(serial=SERIAL_100, topic_serial=SERIAL))
        await self.leave(writer)
        self.relay.s = settings(identify=0.2)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(1314, [2300]))
        await until(lambda: self.session.rejected)
        await self.reports_and_ping(writer, main_report("AC300"), report(1314, [2310]))
        self.assertIsNone(self.session.values)
        self.assertEqual(self.relay.rejected, {SERIAL: {
            "reason": "serial_mismatch", "model": "Elite 200 V2", "count": 2, "blocks": {100: 78, 1314: 1}}})

    async def test_private_and_unknown_registers_are_dropped_at_once(self):
        """A whole station with invented private texts; its main report comes last."""
        golden = {**GOLDEN["Elite 100 V2"], "text": "AC300", "serial": SERIAL}
        first, main, *others = frames_of(golden, "AC300")
        _, writer = await self.connect()
        await self.reports_and_ping(writer, first, *others)
        sent = {str(reg) for start, size in golden["blocks"] for reg in range(start, start + size) if reg in registers.PUBLISHED}
        self.assertEqual(set(self.session.values), {reg for reg in sent if not 100 <= int(reg) < 200})
        await self.reports_and_ping(writer, main)
        self.assertEqual(self.session.values, {})
        found = self.relay.rejected[SERIAL]["registers"]
        self.assertEqual(set(found), sent)
        self.assertFalse([reg for reg in found if registers.is_masked(int(reg))])
        self.assertEqual((found["2005"], found["1314"], found["11014"]), (4, 2310, 15982))

    async def test_frames_from_another_address(self):
        frames = (report(100, [5] * 78, 0), report(1300, [5] * 31, 0), report(6100, [5] * 90, 41),
                  read_reply(2000, [5] * 30, 0), publish(b"\1\xf9" + bytes(20)))
        others = {"0": {100: 78, 1300: 31}, "41": {6100: 90}}
        self.relay.s = settings(identify=0.2)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, *frames)
        await until(lambda: self.relay.rejected)
        self.assertEqual(self.relay.rejected, {SERIAL: {
            "reason": "unidentified", "model": "Elite 200 V2", "count": 1, "blocks": {}, "other_addresses": others}})
        await self.reports_and_ping(writer, report(7, [5], 0))
        others["0"][7] = 1
        self.assertEqual(self.relay.rejected[SERIAL]["other_addresses"], others)
        await self.leave(writer)
        self.relay.s = settings()
        for model, serial, reason in (("AC300", SERIAL, "unknown_model"), ("EL100V2", SERIAL_100, "serial_mismatch")):
            self.relay.rejected.clear()
            _, writer = await self.connect()
            await self.reports_and_ping(writer, *frames, main_report(model, serial, topic_serial=SERIAL), report(7, [5], 0))
            record = self.relay.rejected[SERIAL]
            self.assertEqual((record["reason"], record["blocks"]), (reason, {100: 78}))
            self.assertEqual(record.get("other_addresses"), others if reason == "unknown_model" else None)
            await self.leave(writer)

    async def test_the_number_of_blocks_is_bounded(self):
        def size():
            record = self.relay.rejected[SERIAL]
            return len(record["blocks"]) + sum(map(len, record["other_addresses"].values()))
        for start, number in ((1000, 61), (2000, 100)):  # each connection adds its own to the same record
            _, writer = await self.connect()
            before = [report(start + i, [1], address) for i in range(20) for address in (1, 0, 41)]
            await self.reports_and_ping(writer, *before, main_report("AC300"))
            self.assertEqual(size(), number)
            await self.leave(writer)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, *(report(3000 + i, [1], i % 2) for i in range(250)))
        noted = self.session.noted                       # before it is known who that is
        self.assertEqual(len(noted["blocks"]) + len(noted["other_addresses"]["0"]), 100)
        await self.reports_and_ping(writer, main_report("AC300"), *(report(4000 + i, [1], i % 2) for i in range(250)))
        self.assertEqual(size(), 100)

    async def test_a_known_station_that_connects_again_gets_new_values(self):
        """Its record is taken up at once, or before the main report if that comes late."""
        told = []
        self.relay.on_rejected = lambda: told.append(1)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report("AC300", r102=50), report(1314, [2300]))
        record = self.relay.rejected[SERIAL]
        await self.leave(writer)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(1314, [2310]), main_report("AC300", r102=49))
        self.assertEqual((record["registers"]["102"], record["registers"]["1314"]), (49, 2310))
        await self.leave(writer)
        self.relay.s = settings(identify=0.2)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(1314, [2320]))
        await until(lambda: self.session.rejected)
        self.assertIs(self.session.rejected, record)
        self.assertEqual(record["registers"]["1314"], 2310)  # not yet known who that is
        await self.reports_and_ping(writer, main_report("AC300", r102=48))
        self.assertEqual((record["registers"]["102"], record["registers"]["1314"]), (48, 2320))
        self.assertEqual((list(self.relay.rejected.values()), record["count"], len(told)), ([record], 3, 1))

    async def test_another_address_is_no_sign_of_life(self):
        station = self.relay.add(SERIAL, "Elite 200 V2", 12)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(r102=55))
        before = station.last_data, self.session.data_at, station.last_report, dict(station.regs), dict(station.blocks)
        await asyncio.sleep(0.05)
        await self.reports_and_ping(writer, report(100, [7] * 78, 0), report(102, [7], 41))
        self.assertEqual((station.last_data, self.session.data_at, station.last_report, station.regs, station.blocks), before)
        self.assertEqual((self.relay.rejected, station.regs[102]), ({}, 55))

    async def test_values_are_held_only_until_the_station_is_known(self):
        for stored in (False, True):
            self.relay.stations.clear()
            if stored:
                self.relay.add(SERIAL, "Elite 200 V2", 12)
            _, writer = await self.connect()
            await self.reports_and_ping(writer, report(1314, [2300]))
            self.assertEqual(self.session.values, {"1314": 2300})
            await self.reports_and_ping(writer, main_report())
            self.assertIsNone(self.session.values)
            await self.reports_and_ping(writer, report(1314, [2310]))
            self.assertIsNone(self.session.values)
            self.assertEqual(self.relay.rejected, {})
            await self.leave(writer)

    async def test_values_of_an_unidentified_station_stay_out_of_the_record(self):
        self.relay.s = settings(identify=0.2)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(1314, [2300]))
        await until(lambda: self.relay.rejected)
        await self.reports_and_ping(writer, report(1300, [500]))
        self.assertEqual(self.relay.rejected[SERIAL], {
            "reason": "unidentified", "model": "Elite 200 V2", "count": 1, "blocks": {1314: 1, 1300: 1}})
        await self.reports_and_ping(writer, main_report("AC300"))
        self.assertEqual(self.relay.rejected[SERIAL]["registers"], {"1314": 2300, "1300": 500, **published(100, 78), "102": 50})

    async def test_no_values_from_the_answer_to_a_read_request(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, read_reply(1314, [2300]), main_report("AC300"), read_reply(1300, [500]))
        record = self.relay.rejected[SERIAL]
        self.assertEqual(record["blocks"], {1314: 1, 100: 78, 1300: 1})
        self.assertEqual(record["registers"], {**published(100, 78), "102": 50})

    async def test_an_answer_without_its_first_register_says_nothing(self):
        """Only the tested models are known to name it in the header. Here it is 0 or 100, and the block holds a Wi-Fi name."""
        private = [0] * 100 + [0x4141] * 78
        for answer in (read_reply(0, private[58:]), read_reply(100, private[100:])):  # each has something at 110-119
            _, writer = await self.connect()
            await self.reports_and_ping(writer, answer)
            self.assertEqual((self.relay.rejected, self.relay.stations, self.session.values), ({}, {}, {}))
            await self.leave(writer)
        _, writer = await self.connect()
        self.assertEqual((self.relay.rejected, self.relay.stations, self.session.values), ({}, {}, {}))
        await self.reports_and_ping(writer, main_report("AC300"), read_reply(100, private[100:]))
        record = self.relay.rejected[SERIAL]
        self.assertEqual((record["model"], record["registers"]), ("AC300", {**published(100, 78), "102": 50}))
        await self.leave(writer)
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report("PR200V2", r102=77))
        station = self.relay.stations[SERIAL]
        before = dict(station.regs)
        await self.reports_and_ping(writer, read_reply(100, private[100:]), read_reply(100, private[100:109]), read_reply(13000, [5] * 40))
        self.assertEqual((station.regs, self.relay.rejected, station.session), (before, {}, self.session))
        self.assertEqual(station.blocks, {100: 9, 13000: 40})  # the last lengths; no values

    async def test_an_answer_of_a_tested_model_is_used(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(r102=55), read_reply(102, [54]))
        self.assertEqual(self.relay.stations[SERIAL].regs[102], 54)

    async def test_an_answer_before_the_main_report(self):
        """It identifies a tested station, but not an experimental one."""
        words = [0] * 78
        words[2] = 54
        for model, known in (("EL200V2", True), ("PR200V2", False)):
            self.relay.stations.clear()
            words[10:20] = identity_words(model, SERIAL)
            _, writer = await self.connect()
            await self.reports_and_ping(writer, read_reply(100, words))
            self.assertEqual(([s.regs[102] for s in self.relay.stations.values()], self.relay.rejected), ([54] if known else [], {}))
            await self.leave(writer)

    async def test_an_answer_of_a_stored_tested_station_before_its_main_report(self):
        station = self.relay.add(SERIAL, "Elite 200 V2")
        _, writer = await self.connect()
        await self.reports_and_ping(writer, read_reply(102, [53]))
        self.assertEqual(station.regs[102], 53)

    async def test_a_main_report_that_is_not_filled_yet_is_not_held(self):
        _, writer = await self.connect()
        await self.reports_and_ping(writer, main_report(**BLANK, r102=77))
        self.assertEqual((self.session.values, self.session.noted), ({}, {"blocks": {100: 78}}))

    async def test_no_values_when_there_are_too_many_records(self):
        for i in range(20):
            self.relay.reject("unknown_model", "AC300", str(10**12 + i))
        _, writer = await self.connect()
        await self.reports_and_ping(writer, report(1314, [2300]), main_report("AC300"), report(1314, [2300]))
        self.assertEqual((len(self.relay.rejected), self.session.rejected, self.session.values), (20, None, None))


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
