"""Frames and, above all, the write guard."""
import unittest

from helpers import CONNECT, echo, event, p, read_reply, refusal, registers, report


class WriteGuardTest(unittest.TestCase):
    def refused(self, reg, value):
        with self.assertRaises(p.WriteRefused, msg=(reg, value)):
            p.write_command(b"SUB/x/1", reg, value)

    def test_2006_control_event_is_refused(self):
        for value in range(0, 300):
            self.refused(2006, value)

    def test_2013_power_off_is_refused(self):
        for value in range(0, 300):
            self.refused(2013, value)

    def test_2206_factory_reset_is_refused(self):
        for value in range(0, 300):
            self.refused(2206, value)

    def test_2246_generator_is_refused(self):
        for value in range(0, 300):
            self.refused(2246, value)

    def test_only_the_listed_registers_and_values_pass(self):
        expected = {
            2005: [1, 2, 4, 5], 2011: [0, 1], 2012: [0, 1], 2014: [0, 1], 2015: [1, 2, 3, 4],
            2016: list(range(5, 21)), 2017: [0, 1], 2018: [1, 2, 3, 4], 2019: list(range(10, 41)),
            2020: [0, 1, 2], 2021: [0, 1], 2022: list(range(5, 101)), 2023: list(range(5, 101)), 2067: [2, 3, 4, 5]}
        allowed = {}
        for reg in range(0x10000):
            for value in (*range(110), 404, 0xFFFF) if 1900 < reg < 2400 else (0, 1, 2):
                try:
                    p.write_command(b"SUB/x/1", reg, value)
                except p.WriteRefused:
                    continue
                allowed.setdefault(reg, []).append(value)
        self.assertEqual(allowed, expected)

    def test_values_that_only_look_right_are_refused(self):
        for value in (True, False, 1.0, "1", None, -1, 65536):
            self.refused(2011, value)
        self.refused(True, 1)
        self.refused("2011", 1)

    def test_the_register_table_offers_nothing_beyond_the_guard(self):
        for control in registers.CONTROLS:
            self.assertEqual(frozenset(control.values), p.WRITABLE[control.reg], control.key)
        self.assertEqual({c.reg for c in registers.CONTROLS}, set(p.WRITABLE))


class FrameTest(unittest.TestCase):
    def test_command_equals_the_one_captured_from_the_app(self):
        pkt = p.write_command(b"SUB/x", 2011, 0)
        self.assertEqual(p.parse_publish(pkt)[2].hex(" "), "01 f8 0f 07 db 00 00 00 00 00 01 06 07 db 00 00 f8 85")

    def test_echo_and_damaged_frames(self):
        echo = bytes.fromhex("01f80f07d50000c00000010607d500049885")
        self.assertEqual(p.decode(echo), ("echo", {2005: 4}))
        self.assertIsNone(p.decode(echo[:-1] + b"\0"))
        self.assertIsNone(p.decode(b""))
        self.assertIsNone(p.decode(b"\1\1\3 " + bytes(30)))
        self.assertIsNone(p.decode(echo + bytes(2000)))

    def test_refused_write(self):
        self.assertEqual(p.decode(p.parse_publish(refusal(2005, 3))[2]), ("refused", {2005: 3}))

    def test_tls_is_not_a_connect(self):
        for first in range(0x11, 0x20):
            with self.assertRaises(p.FramingError):
                list(p.split_packets(bytearray([first, 3, 1, 2, 0, 1, 0])))
        self.assertEqual(list(p.split_packets(bytearray(CONNECT))), [CONNECT])

    def test_event_captured_from_a_real_station(self):
        modbus = bytes.fromhex("01492261635f73773d312c64635f73773d302c70765f73773d302c677269645f73773d3122917b")
        self.assertEqual(p.decode(b"\1\xf8" + bytes(8) + modbus),
                         ("event", {"ac_sw": 1, "dc_sw": 0, "pv_sw": 0, "grid_sw": 1}))
        self.assertEqual(p.decode(p.parse_publish(event("x=\u00b2,soc=5"))[2]), ("event", {"soc": 5}))

    def test_read_reply(self):
        modbus = b"\1\3\4\0\1\0\2"
        payload = b"\1\xf8\0" + (100).to_bytes(2, "big") + bytes(5) + modbus + p.crc16(modbus)
        self.assertEqual(p.decode(payload), ("regs", {100: 1, 101: 2}))

    def test_header_of_a_report_from_any_address(self):
        def header(pkt, change=None):
            payload = bytearray(p.parse_publish(pkt)[2])
            if change is not None:
                payload[change] ^= 1
            return p.report_header(bytes(payload)), p.decode(bytes(payload)) is not None
        for address in (0, 1, 41):
            self.assertEqual(header(report(1300, [7] * 31, address=address)), ((address, 1300, 31), address == 1))
        self.assertEqual(header(report(1300, [7] * 31, address=0), 1), (None, False))    # another prefix
        self.assertEqual(header(report(1300, [7] * 31, address=0), -1), (None, False))   # damaged
        self.assertEqual(header(read_reply(100, [7] * 9, address=0)), (None, False))
        for pkt in (read_reply(100, [7] * 9), event("soc=5"), echo(2005, 4), refusal(2005)):
            self.assertEqual(header(pkt), (None, True))
        for payload in (b"", b"\1\xf8", b"\1\xf8" + bytes(2000)):
            self.assertIsNone(p.report_header(payload))

    def test_framing_error_does_not_show_the_bytes(self):
        with self.assertRaises(p.FramingError) as caught:
            list(p.split_packets(bytearray(b"\0\1secret")))
        self.assertNotIn("secret", str(caught.exception))

    def test_topic_serial(self):
        self.assertEqual(p.topic_serial(b"PUB/Elite 200 V2/1234567890123", b"PUB"), "1234567890123")
        for topic in (b"SUB/Elite 200 V2/1234567890123", b"PUB/1234567890123", b"PUB/x/+", b"PUB/x/#", b"PUB/x/12a4567",
                      b"PUB//1234567890123", b"PUB/x/1234567890123/y", b"PUB/x/"):
            self.assertIsNone(p.topic_serial(topic, b"PUB"), topic)

    def test_identity(self):
        for model in ("Elite 200 V2", "EL100V2"):
            regs = p.decode(p.parse_publish(report(100, registers_with(model, 1234567890123)))[2])[1]
            self.assertEqual(p.identity(regs), (model, 1234567890123))
        self.assertIsNone(p.identity({110: 1}))


def registers_with(model, serial):
    from helpers import identity_words
    return [0] * 10 + identity_words(model, serial)


if __name__ == "__main__":
    unittest.main()
