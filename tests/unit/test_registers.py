"""The register table against golden frames of both models, and the state of a station."""
import asyncio
import dataclasses
import importlib
import json
import types
import unittest
from unittest import mock

from golden import DISCHARGE, OVERLOAD
from helpers import (
    Fast, GOLDEN, PRIVATE, echo, event, frames_of, golden_frames, main_report, p, payload, registers, relay_module,
    report, station_module, text_words)

BIG, SMALL = "Elite 200 V2", "Elite 100 V2"
COMMON = {
    "battery_level": 100, "charging_state": "idle", "time_remaining": None, "time_to_full": None, "output_current": 0.1,
    "pv_power": 0, "dc_output_power": 0, "pv_energy": 0.0, "station_problem": False, "grid": True, "pv_input": False, "online": True,
    "eco_dc_hours": "4", "eco_ac_hours": "4", "eco_dc_power": 5, "eco_ac_power": 10, "soc_low": 20, "soc_high": 80,
    "screen_timeout": "1_minute", "pv_voltage": 0.0, "pv_current": 0.0, "work_mode": "backup", "ac_output": True,
    "eco_ac": False, "power_lifting": False, "inverter_state": "grid", "battery_maintenance": "not_needed", "schedule": True,
    "schedule_slot_1": "00:00-00:00", "schedule_slot_6": "00:00-00:00", "dc_5v_power": 0, "dc_12v_power": 0, "dc_24v_power": 0,
    "dc_5v_current": 0.0, "dc_12v_current": 0.0, "dc_24v_current": 0.0, "firmware_iot": "8024.14"}
EXPECTED = {
    BIG: {
        **COMMON, "ac_output_power": 0, "grid_power": 0, "grid_voltage": 234.2, "grid_current": 0.0, "grid_frequency": 50.0,
        "output_voltage": 232.1, "output_frequency": 50.0, "ac_output_energy": 100.3, "dc_output_energy": 1.2,
        "grid_energy": 150.4, "battery_temperature": 32, "battery_health": 100, "battery_voltage": 39.94, "battery_current": 0.0,
        "battery_power": 0, "battery_temperature_min": 29, "battery_temperature_max": 32, "battery_temperature_1": 32,
        "battery_temperature_2": 32, "battery_temperature_3": 29, "battery_temperature_4": 29, "battery_capacity": 54000,
        "inverter_power": 0, "max_grid_current": 10, "max_discharge_current": 86.4, "wifi_signal": -67, "cell_voltage_min": 3328,
        "cell_voltage_max": 3331, "cell_voltage_spread": 3, "cell_1": 3329, "cell_12": 3328, "dc_output": False,
        "charging_mode": "silent", "eco_dc": True, "firmware_arm": "2185.11", "firmware_dsp": "2184.09",
        "firmware_bms": "1068.11"},
    SMALL: {
        **COMMON, "ac_output_power": 123, "grid_power": 123, "inverter_power": 10, "ac_output_energy": 400.5,
        "dc_output_energy": 0.0, "grid_energy": 450.6, "grid_voltage": 231.0, "grid_current": 0.5, "grid_frequency": 49.9,
        "output_voltage": 230.4, "output_current": 0.5, "output_frequency": 49.9, "battery_voltage": 54.51,
        "battery_current": 0.1, "battery_power": 5, "battery_health": 98, "battery_temperature": 29,
        "battery_temperature_min": 27, "battery_temperature_max": 29, "battery_temperature_1": 29, "battery_temperature_2": 27,
        "battery_temperature_3": 28, "battery_temperature_4": 28, "battery_capacity": 20000, "max_grid_current": 6,
        "max_discharge_current": 60.0, "wifi_signal": -66, "cell_voltage_min": 3409, "cell_voltage_max": 3420,
        "cell_voltage_spread": 11, "cell_1": 3415, "cell_16": 3420, "dc_output": True, "charging_mode": "standard",
        "eco_dc": False, "firmware_arm": "2186.18", "firmware_dsp": "2200.16", "firmware_bms": "1083.08"},
}

# key: (platform, registers, device class, unit, state class, diagnostic, enabled, digits). Written out on purpose.
MEASURED, COUNTER = "measurement", "total_increasing"
PROBLEMS = (126, 127, 128, 129, 133, 134, 135, 136, 137, 138, 161)
FIRMWARE = tuple(range(1112, 1122))
ROWS = {
    "battery_level": ("sensor", (102,), "battery", "%", MEASURED, False, True, None),
    "ac_output_power": ("sensor", (142, 143), "power", "W", MEASURED, False, True, None),
    "dc_output_power": ("sensor", (140, 141), "power", "W", MEASURED, False, True, None),
    "pv_power": ("sensor", (144, 145), "power", "W", MEASURED, False, True, None),
    "grid_power": ("sensor", (146, 147), "power", "W", MEASURED, False, True, None),
    "charging_state": ("sensor", (103,), "enum", None, None, False, True, None),
    "inverter_state": ("sensor", (161,), "enum", None, None, False, True, None),
    "time_remaining": ("sensor", (103, 104), "duration", "min", None, False, True, None),
    "time_to_full": ("sensor", (103, 104), "duration", "min", None, False, True, None),
    "grid_voltage": ("sensor", (1314,), "voltage", "V", MEASURED, False, True, 1),
    "grid_current": ("sensor", (1315,), "current", "A", MEASURED, False, True, 1),
    "grid_frequency": ("sensor", (1300,), "frequency", "Hz", MEASURED, False, True, 1),
    "output_voltage": ("sensor", (1431,), "voltage", "V", MEASURED, False, True, 1),
    "output_current": ("sensor", (1432,), "current", "A", MEASURED, False, True, 1),
    "output_frequency": ("sensor", (1500,), "frequency", "Hz", MEASURED, False, True, 1),
    "ac_output_energy": ("sensor", (152, 153), "energy", "kWh", COUNTER, False, True, 1),
    "dc_output_energy": ("sensor", (150, 151), "energy", "kWh", COUNTER, False, True, 1),
    "pv_energy": ("sensor", (154, 155), "energy", "kWh", COUNTER, False, True, 1),
    "grid_energy": ("sensor", (156, 157), "energy", "kWh", COUNTER, False, True, 1),
    "battery_health": ("sensor", (6114,), None, "%", MEASURED, False, True, None),
    "battery_temperature": ("sensor", (6115,), "temperature", "°C", MEASURED, True, True, 0),
    "battery_voltage": ("sensor", (6111,), "voltage", "V", MEASURED, True, True, 2),
    "battery_current": ("sensor", (6112,), "current", "A", MEASURED, True, True, 1),
    "battery_power": ("sensor", (100, 101), "power", "W", MEASURED, True, False, 0),
    "battery_temperature_min": ("sensor", (6120,), "temperature", "°C", MEASURED, True, False, 0),
    "battery_temperature_max": ("sensor", (6121,), "temperature", "°C", MEASURED, True, False, 0),
    "battery_capacity": ("sensor", (6131,), None, "mAh", None, True, True, None),
    "battery_maintenance": ("sensor", (106,), "enum", None, None, True, False, None),
    "pv_voltage": ("sensor", (1213,), "voltage", "V", MEASURED, True, True, 1),
    "pv_current": ("sensor", (1214,), "current", "A", MEASURED, True, True, 1),
    "inverter_power": ("sensor", (148, 149), "power", "W", MEASURED, True, False, None),
    "dc_5v_power": ("sensor", (1404,), "power", "W", MEASURED, True, False, None),
    "dc_5v_current": ("sensor", (1405,), "current", "A", MEASURED, True, False, 1),
    "dc_12v_power": ("sensor", (1406,), "power", "W", MEASURED, True, False, None),
    "dc_12v_current": ("sensor", (1407,), "current", "A", MEASURED, True, False, 1),
    "dc_24v_power": ("sensor", (1408,), "power", "W", MEASURED, True, False, None),
    "dc_24v_current": ("sensor", (1409,), "current", "A", MEASURED, True, False, 1),
    "max_grid_current": ("sensor", (2214,), "current", "A", None, True, True, None),
    "max_discharge_current": ("sensor", (6012,), "current", "A", None, True, False, 1),
    "wifi_signal": ("sensor", (11026,), "signal_strength", "dBm", MEASURED, True, True, None),
    "firmware_arm": ("sensor", FIRMWARE, None, None, None, True, True, None),
    "firmware_dsp": ("sensor", FIRMWARE, None, None, None, True, True, None),
    "firmware_iot": ("sensor", (11014, 11015), None, None, None, True, True, None),
    "firmware_bms": ("sensor", FIRMWARE, None, None, None, True, True, None),
    "last_report": ("sensor", (), "timestamp", None, None, True, False, None),
    **{f"schedule_slot_{i}": ("sensor", (2027 + 3 * i, 2028 + 3 * i, 2029 + 3 * i), None, None, None, True, False, None)
       for i in range(1, 7)},
    "grid": ("binary_sensor", ("grid",), "power", None, None, False, True, None),
    "pv_input": ("binary_sensor", ("pv",), "power", None, None, False, True, None),
    "cloud": ("binary_sensor", (), "connectivity", None, None, True, True, None),
    "connection": ("binary_sensor", (), "connectivity", None, None, True, True, None),
    "station_problem": ("binary_sensor", PROBLEMS, "problem", None, None, True, True, None),
    "schedule": ("binary_sensor", (2029,), None, None, None, True, False, None),
}
# After the cells, here for 12 of them.
CELLS = tuple(range(6302, 6314))
ROWS_12 = {
    **{f"cell_voltage_{name}": ("sensor", CELLS, "voltage", "mV", MEASURED, True, True, 0) for name in ("min", "max", "spread")},
    **{f"cell_{i}": ("sensor", (6301 + i,), "voltage", "mV", MEASURED, True, False, 0) for i in range(1, 13)},
    **{f"battery_temperature_{i}": ("sensor", (6301, reg), "temperature", "°C", MEASURED, True, False, 0)
       for i, reg in ((1, 6314), (2, 6314), (3, 6315), (4, 6315))},
}
HOURS = {1: "1", 2: "2", 3: "3", 4: "4"}
# key: (platform, register, writable values, read-only values, names, device class, unit, config category, write is proven)
CONTROLS = {
    "ac_output": ("switch", 2011, (0, 1), (), {}, "outlet", None, False, True),
    "dc_output": ("switch", 2012, (0, 1), (), {}, "outlet", None, False, True),
    "work_mode": ("select", 2005, (1, 2, 4, 5), (), {1: "custom", 2: "self_use", 4: "backup", 5: "savings"}, None, None, False,
                  True),
    "charging_mode": ("select", 2020, (0, 1, 2), (), {0: "standard", 1: "silent", 2: "turbo", 4: "custom"}, None, None, True,
                      True),
    "eco_dc": ("switch", 2014, (0, 1), (), {}, None, None, True, True),
    "eco_dc_hours": ("select", 2015, (1, 2, 3, 4), (), HOURS, None, None, True, True),
    "eco_dc_power": ("number", 2016, tuple(range(5, 21)), (), {}, "power", "W", True, True),
    "eco_ac": ("switch", 2017, (0, 1), (), {}, None, None, True, True),
    "eco_ac_hours": ("select", 2018, (1, 2, 3, 4), (), HOURS, None, None, True, True),
    "eco_ac_power": ("number", 2019, tuple(range(10, 41)), (), {}, "power", "W", True, True),
    "power_lifting": ("switch", 2021, (0, 1), (), {}, None, None, True, True),
    "soc_low": ("number", 2022, tuple(range(5, 101)), (0, 1, 2, 3, 4), {}, None, "%", True, True),
    "soc_high": ("number", 2023, tuple(range(5, 101)), (0, 1, 2, 3, 4), {}, None, "%", True, True),
    "screen_timeout": ("select", 2067, (2, 3, 4, 5), (), {2: "30_seconds", 3: "1_minute", 4: "5_minutes", 5: "never"}, None,
                       None, True, True),
}


def fed(frames, cells=None):
    station = station_module.Station("1234567890123", SMALL, Fast, cells=cells)
    for frame in frames:
        station.feed(payload(frame))
    return station


def station_of(model, **changes):
    return fed(golden_frames(model, **changes))


def rows(station):
    found = {row.key: row for row in (*registers.READINGS, *registers.cell_readings(station.cells))}
    found.update((control.key, control) for control in registers.CONTROLS)
    return found


def regs_of(key):
    return next(row.regs for row in registers.READINGS if row.key == key)


def read(station, key):
    row = rows(station)[key]
    return row.read(station) if isinstance(row, registers.Control) else row.value(station)


def attributes(station, key):
    return rows(station)[key].attributes(station)


class TableTest(unittest.TestCase):
    def test_every_reading(self):
        for table, wanted in ((registers.READINGS, ROWS), (registers.cell_readings(12), ROWS_12)):
            self.assertEqual({r.key: (r.platform, r.regs, r.device_class, r.unit, r.state_class, r.diagnostic, r.enabled, r.digits)
                              for r in table}, wanted)
        self.assertEqual([r.key for r in registers.READINGS if r.always_available], ["last_report", "connection"])

    def test_every_control(self):
        self.assertEqual({c.key: (c.platform, c.reg, c.values, c.readable, c.names, c.device_class, c.unit, c.config, c.verified)
                          for c in registers.CONTROLS}, CONTROLS)
        for control in registers.CONTROLS:
            self.assertEqual(p.WRITABLE[control.reg], set(control.values))

    def test_states_of_the_enums(self):
        for reg, key, names in (
                (103, "charging_state", ("idle", "charging", "discharging")),
                (106, "battery_maintenance", ("not_needed", "due", "in_progress", "finished", "stopped", "conditions_not_met")),
                (161, "inverter_state", ("off", "off_grid", "bypass", "grid", "grid_charging", "grid_discharging", "fault",
                                         "off_grid_fault"))):
            self.assertEqual(rows(station_of(BIG))[key].options, names)
            for value, name in (*enumerate(names), (len(names), None)):
                self.assertEqual(read(station_of(BIG, **{f"r{reg}": value}), key), name)
        # Only a part of the register is the state.
        station = station_of(BIG, r161=0x0103, r106=0x0122)
        self.assertEqual((read(station, "inverter_state"), read(station, "battery_maintenance")), ("grid", "in_progress"))

    def test_registers_that_are_zero_in_the_golden_data(self):
        station = station_of(BIG, r140=61, r144=62, r150=63, r154=64, r1213=365, r1214=66, r1404=67, r1405=68, r1406=69, r1407=70,
                             r1408=71, r1409=72, r1315=73, r6112=74)
        wanted = {"dc_output_power": 61, "pv_power": 62, "dc_output_energy": 6.3, "pv_energy": 6.4, "pv_voltage": 36.5,
                  "pv_current": 6.6, "dc_5v_power": 67, "dc_5v_current": 6.8, "dc_12v_power": 69, "dc_12v_current": 7.0,
                  "dc_24v_power": 71, "dc_24v_current": 7.2, "grid_current": 7.3, "battery_current": 7.4}
        self.assertEqual({key: read(station, key) for key in wanted}, wanted)


class GoldenTest(unittest.TestCase):
    def test_every_value_of_both_models(self):
        for model, expected in EXPECTED.items():
            station = station_of(model)
            self.assertEqual(station.cells, GOLDEN[model]["cells"])
            missing = rows(station).keys() - expected.keys() - {"cloud", "connection", "last_report"}
            self.assertFalse([key for key in missing if not key.startswith(("cell_", "schedule_slot_"))])
            for key, value in expected.items():
                with self.subTest(model=model, key=key):
                    self.assertEqual(station.online if key == "online" else read(station, key), value)

    def test_every_register_of_the_table_is_sent_and_supported(self):
        for model in GOLDEN:
            station = station_of(model)
            for key, row in rows(station).items():
                regs = (row.reg,) if isinstance(row, registers.Control) else row.regs
                self.assertTrue(station.available(regs), (model, key))
                self.assertNotIn(404, [station.regs.get(reg) for reg in regs], (model, key))

    def test_identity_in_the_frames(self):
        for model, golden in GOLDEN.items():
            frame = next(regs for _, regs in map(payload, golden_frames(model)) if 110 in regs)
            self.assertEqual(p.identity(frame), (golden["text"], int(golden["serial"])))
            self.assertEqual(registers.MODELS[golden["text"]], model)

    def test_a_real_discharge(self):
        """Public capture: 94 % left, no grid, a small load. 0.94 x 1024 Wh / 933 min = 62 W."""
        station = fed(frames_of(DISCHARGE, SMALL), cells=16)
        for key, value in {
                "battery_level": 94, "charging_state": "discharging", "time_remaining": 933, "inverter_state": "off_grid",
                "battery_power": 64, "ac_output_power": 37, "dc_output_power": 16, "dc_12v_power": 16, "grid_power": 0, "grid": False,
                "grid_voltage": 0.0, "pv_input": False, "station_problem": False, "grid_energy": 59.3, "pv_energy": 0.1,
                "output_voltage": 119.8, "output_frequency": 60.0, "work_mode": "self_use", "soc_low": 100, "soc_high": 100,
                "firmware_arm": "2186.14", "firmware_dsp": "2200.13", "firmware_bms": "1083.07", "firmware_iot": "8024.11"}.items():
            self.assertEqual(read(station, key), value, key)

    def test_a_real_overload_is_not_reported_by_the_station(self):
        station = fed(frames_of(OVERLOAD, SMALL), cells=16)
        for key, value in {"battery_level": 91, "charging_state": "discharging", "time_remaining": 24, "ac_output_power": 2094,
                           "inverter_power": 2107, "battery_power": 2220, "station_problem": False}.items():
            self.assertEqual(read(station, key), value, key)


class ValueTest(unittest.TestCase):
    def test_404_and_implausible_values_are_unknown(self):
        cases = {"r2022": "soc_low", "r2016": "eco_dc_power", "r2020": "charging_mode", "r2011": "ac_output",
                 "r2214": "max_grid_current", "r2005": "work_mode", "r2029": "schedule"}
        station = station_of(BIG, **dict.fromkeys(cases, 404))
        for key in cases.values():
            self.assertIsNone(read(station, key), key)
        station = station_of(BIG, r102=101, r1314=9999, r6115=0, r6114=0, r6303=0, r11026=0, r143=9)
        for key in ("battery_level", "grid_voltage", "battery_temperature", "battery_health", "cell_voltage_min", "cell_2",
                    "wifi_signal", "ac_output_power"):
            self.assertIsNone(read(station, key), key)
        self.assertEqual(read(station, "cell_1"), 3329)

    def test_power_and_energy_of_404_are_real_values(self):
        station = station_of(BIG, r142=404, r150=404, r152=404, r154=404, r156=404)
        self.assertEqual(read(station, "ac_output_power"), 404)
        for key in ("dc_output_energy", "ac_output_energy", "pv_energy", "grid_energy"):
            self.assertEqual(read(station, key), 40.4)

    def test_404_is_unknown_where_no_real_value_can_be_404(self):
        """40.4 Hz and a battery of 404 mAh do not exist."""
        station = station_of(BIG, r1300=404, r1500=404, r6131=404)
        for key in ("grid_frequency", "output_frequency", "battery_capacity"):
            self.assertIsNone(read(station, key), key)
        self.assertEqual(read(station_of(BIG, r1300=405), "grid_frequency"), 40.5)
        station = station_of(BIG, r106=404, r6314=404, r6315=404, r11014=404, r11015=404)
        for key in ("battery_maintenance", *(f"battery_temperature_{i}" for i in range(1, 5)), "firmware_iot"):
            self.assertIsNone(read(station, key), key)

    def test_grid_current_limit_of_0(self):
        self.assertEqual(read(station_of(BIG, r2214=0), "max_grid_current"), 0)

    def test_charge_limits_outside_the_writable_range_are_shown(self):
        station = station_of(BIG, r2022=0, r2023=3)
        self.assertEqual((read(station, "soc_low"), read(station, "soc_high")), (0, 3))
        self.assertNotIn(4, p.WRITABLE[2022] | p.WRITABLE[2023])

    def test_32_bit_and_signed_values(self):
        station = station_of(BIG, r148=0xFFFF - 99, r149=0xFFFF, r152=1, r153=1)
        self.assertEqual(read(station, "inverter_power"), -100)
        self.assertEqual(read(station, "ac_output_energy"), 6553.7)

    def test_battery_power_is_a_magnitude(self):
        for current in (120, 0x10000 - 120):
            self.assertEqual(read(station_of(BIG, r100=4000, r101=current), "battery_power"), 480)
        self.assertIsNone(read(station_of(BIG, r101=0x7000), "battery_power"))

    def test_temperatures(self):
        for raw, celsius in ((0, None), (1, -39), (30, -10), (40, 0), (95, 55), (160, 120), (161, None), (404, None)):
            station = station_of(BIG, r6115=raw, r6120=raw, r6121=raw)
            for key in ("battery_temperature", "battery_temperature_min", "battery_temperature_max"):
                self.assertEqual(read(station, key), celsius, (raw, key))

    def test_temperature_sensors_are_one_byte_each(self):
        station = station_of(BIG, r6314=30 << 8 | 95, r6315=200 << 8 | 41, r6301=3)
        self.assertEqual([read(station, f"battery_temperature_{i}") for i in range(1, 5)], [-10, 55, None, None])
        self.assertEqual(read(station_of(BIG, r6315=41), "battery_temperature_4"), 1)

    def test_time_remaining_and_time_to_full(self):
        """One register for both directions. Public values of an Elite 300 at 25 % with +65 A: 103 = 1, 104 = 105 = 220
        (github.com/sambarlick/bluetti-local, MIT, tests/test_integration.py)."""
        idle, charging, discharging = 0, 1, 2
        for state, minutes, grid, to_empty, to_full in (
                (idle, 3984, 2300, None, None),      # nothing flows in or out: an estimate of nothing
                (idle, 3984, 0, 3984, None),         # a power cut with a small load is reported as idle
                (charging, 220, 2300, None, 220), (charging, 14, 0, None, 14),  # from the grid, from the sun
                (discharging, 933, 0, 933, None), (discharging, 933, 2300, 933, None),
                (discharging, 0, 0, None, None), (discharging, 1, 0, 1, None), (discharging, 5993, 0, 5993, None),
                (charging, 0, 2300, None, None), (charging, 1, 2300, None, 1), (charging, 5993, 2300, None, 5993),
                *((state, minutes, 0, None, None) for state in (idle, charging, discharging) for minutes in (5994, 9000)),
                (3, 14, 0, None, None)):             # a state that we do not know has no direction
            station = station_of(BIG, r103=state, r104=minutes, r124=16 if grid else 0)
            self.assertEqual((read(station, "time_remaining"), read(station, "time_to_full")), (to_empty, to_full),
                             (state, minutes, grid))
        # After a start block 100 comes before the grid voltage: no number that is taken back a moment later.
        self.assertIsNone(read(fed(golden_frames(SMALL)[:2], cells=16), "time_remaining"))

    def test_a_balancing_cell(self):
        for flag in (1 << 14, 1 << 15, 3 << 14):
            station = station_of(BIG, r6303=3400 | flag)
            self.assertEqual([read(station, key) for key in ("cell_2", "cell_voltage_max", "cell_voltage_min", "cell_voltage_spread")],
                             [3400, 3400, 3328, 72])

    def test_station_problem(self):
        for changes, on, codes in (
                ({}, False, []), ({"r126": 2}, True, ["E114"]), ({"r126": 1, "r129": 1 << 15}, True, ["E113", "E176"]),
                ({"r133": 1, "r137": 1, "r138": 1 << 15}, True, ["E1", "E65", "E96"]),
                ({"r134": 404}, True, ["E19", "E21", "E24", "E25"]), ({"r161": 6}, True, []), ({"r161": 7}, True, []),
                ({"r161": 0x0106}, True, []), ({"r161": 5}, False, []), ({"r130": 1, "r131": 1, "r132": 1, "r125": 1}, False, [])):
            station = station_of(BIG, **changes)
            self.assertIs(read(station, "station_problem"), on, changes)
            self.assertEqual(attributes(station, "station_problem"), {"codes": codes}, changes)
        # A whole group of 404: this station does not report its warnings, or its faults. The other group counts.
        warnings, faults = (dict.fromkeys((f"r{reg}" for reg in group), 404) for group in (range(126, 130), range(133, 139)))
        for changes, on, codes in (
                (warnings, False, []), (faults, False, []), ({**warnings, "r133": 1}, True, ["E1"]),
                ({**faults, "r126": 2}, True, ["E114"]), ({**warnings, "r126": 1}, True, None), ({**faults, "r138": 0}, True, None)):
            station = station_of(BIG, **changes)
            self.assertIs(read(station, "station_problem"), on, changes)
            if codes is not None:
                self.assertEqual(attributes(station, "station_problem"), {"codes": codes}, changes)
        # All ten words 404: this station does not report faults.
        nothing = dict.fromkeys(("r126", "r127", "r128", "r129", "r133", "r134", "r135", "r136", "r137", "r138"), 404)
        station = station_of(BIG, **nothing)
        self.assertIsNone(read(station, "station_problem"))
        self.assertEqual(attributes(station, "station_problem"), {"codes": []})
        station = station_of(BIG, **nothing, r161=6)
        self.assertIs(read(station, "station_problem"), True)
        self.assertEqual(attributes(station, "station_problem"), {"codes": []})

    def test_firmware_is_found_by_its_type(self):
        station = station_of(BIG, r1113=3, r1114=41275, r1115=1, r1116=1, r1117=21905, r1118=3, r1119=9)
        self.assertEqual([read(station, f"firmware_{name}") for name in ("arm", "dsp", "bms")], ["2185.13", None, "1068.11"])
        self.assertEqual(station.firmware, "2185.13")
        station = station_of(BIG, r1112=0x0102)  # the count is the low byte
        self.assertEqual([read(station, f"firmware_{name}") for name in ("arm", "dsp", "bms")], ["2185.11", "2184.09", None])
        station = station_of(BIG, r1114=0, r1115=0, r11014=0, r11015=0)
        self.assertEqual((read(station, "firmware_arm"), read(station, "firmware_iot"), station.firmware), (None, None, None))

    def test_schedule(self):
        """Six slots of action, start and end, with the hour in the high byte."""
        slots = (1, 0, 0x0700, 2, 0x0700, 0x1700, 1, 0x1700, 0x173B, 3, 0, 0, 0, 0, 0, 7, 0x0A05, 0x0B1E)
        station = station_of(BIG, r2029=0, **{f"r{reg}": value for reg, value in enumerate(slots, 2030)})
        self.assertIs(read(station, "schedule"), False)
        self.assertEqual(
            [(read(station, f"schedule_slot_{i}"), attributes(station, f"schedule_slot_{i}")["action"]) for i in range(1, 7)],
            [("00:00-07:00", "charge"), ("07:00-23:00", "discharge"), ("23:00-23:59", "charge"), ("00:00-00:00", "standby"),
             ("00:00-00:00", "off"), ("10:05-11:30", None)])
        for time in (0x1800, 0x013C, 404 << 4):
            self.assertIsNone(read(station_of(BIG, r2031=time), "schedule_slot_1"))
            self.assertIsNone(read(station_of(BIG, r2032=time), "schedule_slot_1"))

    def test_no_values_before_the_first_report(self):
        station = station_module.Station("1", BIG, Fast, cells=12)
        for key, row in rows(station).items():
            if key not in ("connection", "cloud"):
                self.assertIsNone(read(station, key), key)
            if getattr(row, "attributes", None):
                row.attributes(station)

    def test_charging_mode_4_is_shown_but_cannot_be_written(self):
        self.assertEqual(read(station_of(BIG, r2020=4), "charging_mode"), "custom")
        self.assertNotIn(4, p.WRITABLE[2020])

    def test_a_setting_outside_the_table_is_logged_once(self):
        with self.assertLogs(station_module.log, "WARNING") as logs:
            station = station_of(BIG, r2019=50, r2067=6)
            for value in (50, 51):
                station.feed(payload(report(2019, [value])))
        self.assertEqual((read(station, "eco_ac_power"), read(station, "screen_timeout")), (None, None))
        self.assertEqual([record.getMessage()[len(station.label):] for record in logs.records], [
            f": setting {key} (register {reg}) has the value {value}, which is not known here; it is shown as unknown"
            for key, reg, value in (("eco_ac_power", 2019, 50), ("screen_timeout", 2067, 6))])

    def test_ordinary_settings_are_not_logged(self):
        with self.assertNoLogs(station_module.log, "WARNING"):
            for model in GOLDEN:
                station_of(model)
            station_of(BIG, r2020=4, r2022=0, r2067=404)

    def test_keys_are_unique(self):
        for cells in registers.CELL_COUNTS:
            keys = [r.key for r in (*registers.READINGS, *registers.cell_readings(cells))]
            keys += [c.key for c in registers.CONTROLS]
            self.assertEqual(len(keys), len(set(keys)))

    def test_unverified_controls_become_read_only(self):
        self.assertTrue(all(control.verified for control in registers.CONTROLS))
        controls = [dataclasses.replace(c, verified=c.key not in ("eco_ac", "soc_low")) for c in registers.CONTROLS]
        station = station_of(BIG)
        with mock.patch.object(registers, "CONTROLS", controls):
            keys = {r.key for platform in ("sensor", "binary_sensor") for r in registers.readings_of(station, platform)}
            for control in controls:
                self.assertEqual(control.key in keys, not control.verified)
                self.assertEqual(control in registers.controls_of(station, control.platform), control.verified)


CODES = {"EL30V2": "Elite 30 V2", "PR30V2": "Premium 30 V2", "PR100V2": "Premium 100 V2", "PR200V2": "Premium 200 V2"}
# What an experimental station shows. Written out on purpose.
SHOWN = {
    "sensor": {
        "battery_level", "ac_output_power", "dc_output_power", "pv_power", "grid_power", "charging_state", "time_remaining",
        "time_to_full", "grid_voltage", "grid_current", "grid_frequency", "output_voltage", "output_current", "output_frequency",
        "pv_voltage", "pv_current", "wifi_signal", "firmware_arm", "firmware_dsp", "firmware_bms", "firmware_iot", "last_report",
        "charging_mode", "eco_dc_hours", "eco_dc_power", "eco_ac_hours", "eco_ac_power", "screen_timeout"},
    "binary_sensor": {"grid", "cloud", "connection", "ac_output", "dc_output", "eco_dc", "eco_ac", "power_lifting"},
}


class ExperimentalTest(unittest.TestCase):
    def test_the_models(self):
        self.assertEqual(registers.EXPERIMENTAL, set(CODES.values()))
        self.assertEqual({text: name for text, name in registers.MODELS.items() if name in registers.EXPERIMENTAL}, CODES)
        self.assertEqual(set(registers.MODELS.values()) - registers.EXPERIMENTAL, {BIG, SMALL})

    def test_the_shown_keys(self):
        self.assertEqual(registers.EXPERIMENTAL_KEYS, SHOWN["sensor"] | SHOWN["binary_sensor"])
        self.assertEqual(len(registers.EXPERIMENTAL_KEYS), 36)
        self.assertLessEqual(registers.EXPERIMENTAL_KEYS, ROWS.keys() | CONTROLS.keys())

    def test_an_experimental_station_is_only_read(self):
        """Whatever its number of cells is, and whether a write is proven on other models or not."""
        for verified in (True, False):
            controls = [dataclasses.replace(control, verified=verified) for control in registers.CONTROLS]
            with mock.patch.object(registers, "CONTROLS", controls):
                for model in CODES.values():
                    station = station_module.Station("1", model, Fast, cells=16)
                    self.assertTrue(station.experimental)
                    for platform in ("switch", "select", "number"):
                        self.assertEqual(registers.controls_of(station, platform), [])
                        self.assertEqual(registers.readings_of(station, platform), [])
                    for platform, keys in SHOWN.items():
                        found = registers.readings_of(station, platform)
                        self.assertEqual(sorted(row.key for row in found), sorted(keys))
                        self.assertTrue(all(row.diagnostic for row in found if row.key in CONTROLS))

    def test_a_tested_station_keeps_everything(self):
        for model in (BIG, SMALL):
            station = station_module.Station("1", model, Fast, cells=12)
            self.assertFalse(station.experimental)
            controls = [c.key for platform in ("switch", "select", "number") for c in registers.controls_of(station, platform)]
            self.assertEqual(sorted(controls), sorted(CONTROLS))
            readings = [r.key for platform in SHOWN for r in registers.readings_of(station, platform)]
            self.assertEqual(sorted(readings), sorted([*ROWS, *ROWS_12]))

    def test_only_settings_that_are_shown_are_logged(self):
        for model, regs in (("Elite 30 V2", {2020}), (BIG, {2005, 2020})):
            station = station_module.Station("1", model, Fast)
            with self.assertLogs(station_module.log, "WARNING") as logs:
                station.feed(payload(report(2005, [9])))  # work_mode, not shown
                station.feed(payload(report(2020, [7])))  # charging_mode
            self.assertEqual(station.odd, regs)
            self.assertEqual(len(logs.output), len(regs))


class ExperimentalGridTest(unittest.TestCase):
    """Bit 4 of 124 and the voltage in 1314 decide together. The times are the real ones, 5 and 90 s.

    Rows: 1-2 the bit alone, 3-6 bit and voltage, 7-9 after an event, 10-11 one of the two is missing, 12 solar input,
    13 no voltage, 14 brownout.
    """

    CUT, BACK = event("grid_sw=0"), event("grid_sw=1")
    BIT, NO_BIT = main_report(r124=0x041E), main_report(r124=0x041E - 16)

    def setUp(self):
        self.now = 1000
        clock = types.SimpleNamespace(monotonic=lambda: self.now, time=lambda: self.now)
        patch = mock.patch.object(station_module, "time", clock)
        patch.start()
        self.addCleanup(patch.stop)
        self.station = station_module.Station("1", "Elite 30 V2")

    def after(self, *steps):
        """Feed packets and let seconds pass. Returns what the entity shows, None for unavailable."""
        for step in steps:
            if isinstance(step, bytes):
                self.station.feed(payload(step))
            else:
                self.now += step
        return self.station.grid if self.station.available(("grid",)) else None

    @staticmethod
    def volts(value):
        return report(1300, [500, *[0] * 13, round(value * 10)])

    def test_rows_1_and_2_a_clear_bit_says_off_and_a_set_one_waits(self):
        self.assertIsNone(self.after(self.BIT))
        self.assertNotIn("grid", self.station.seen)
        self.assertIs(self.after(30, self.NO_BIT), False)
        self.assertIs(self.after(30, self.BIT), False)
        self.assertIs(self.after(1.5, self.volts(230)), True)
        self.assertIs(self.after(30, self.NO_BIT), False)

    def test_rows_3_and_4_the_voltage_decides(self):
        for volts, grid in ((230, True), (50, True), (49.9, False), (0, False), (300, True)):
            self.setUp()
            self.assertIs(self.after(self.BIT, 1.5, self.volts(volts)), grid, volts)

    def test_row_5_a_voltage_makes_no_statement_with_a_clear_bit(self):
        self.after(self.NO_BIT, 60, self.volts(230))
        self.assertIs(self.after(29), False)
        self.assertIsNone(self.after(1))                    # 90 s after the bit, not after the voltage

    def test_row_6_a_voltage_before_any_bit(self):
        self.assertIsNone(self.after(self.volts(230)))
        self.assertIsNone(self.after(1, self.volts(0)))
        self.assertNotIn("grid", self.station.seen)

    def test_row_7_the_event_wins_for_5_seconds(self):
        self.assertIs(self.after(self.BIT, 1, self.volts(230)), True)
        self.assertIs(self.after(self.CUT), False)
        self.assertIs(self.after(1, self.BIT, 1, self.volts(230)), False)
        self.assertIs(self.after(30, self.BACK, 1, self.NO_BIT, 1, self.volts(0)), True)

    def test_row_8_the_bit_stays_set_for_ever(self):
        self.after(self.BIT, 1.5, self.volts(230), self.CUT)
        for _ in range(10):
            self.assertIs(self.after(28.5, self.BIT), False)
            self.assertIs(self.after(1.5, self.volts(0)), False)

    def test_row_9_a_bit_from_before_the_event_or_its_5_seconds_is_not_used(self):
        self.assertIs(self.after(self.BIT, self.CUT, 10, self.volts(230)), False)
        self.assertIs(self.after(self.CUT, 4.5, self.BIT, 1.5, self.volts(230)), False)
        self.assertIs(self.after(30, self.BIT, 1.5, self.volts(230)), True)
        self.assertIs(self.after(self.BACK, 10, self.volts(0)), True)
        self.assertIs(self.after(self.BACK, 5, self.BIT, self.volts(0)), False)
        # A clear bit from before "the grid is back".
        self.assertIs(self.after(30, self.NO_BIT, self.BACK, 10, self.volts(230)), True)

    def test_row_10_a_bit_older_than_90_seconds_is_not_used(self):
        self.assertIs(self.after(self.BIT, 1, self.volts(230), 60, self.volts(230)), True)
        self.assertIs(self.after(30, self.volts(230)), True)
        self.assertIs(self.after(30, self.volts(230)), True)
        self.assertIsNone(self.after(30, self.volts(230)))  # 90 s after the last statement
        self.assertTrue(self.station.online)

    def test_row_10_a_reconnect(self):
        relay = relay_module.Relay()
        for pause, grid in ((60, True), (90, None)):
            self.setUp()
            self.after(self.BIT)
            session = types.SimpleNamespace(cloud_ok=None, warn_refused=lambda: None)
            relay.bind(session, self.station)               # a new connection, on which the voltage comes first
            self.assertIs(self.after(pause, self.volts(230)), grid)

    def test_row_11_the_voltage_never_comes(self):
        self.assertIs(self.after(self.BACK), True)
        self.assertIs(self.after(30, self.BIT, 30, self.BIT, 29), True)
        self.assertIsNone(self.after(1, self.BIT))
        self.assertTrue(self.station.online)

    def test_row_12_solar_input_is_the_bit_alone(self):
        self.after(main_report(r124=32))
        self.assertIs(self.station.pv, True)
        self.after(main_report(r124=16))
        self.assertIs(self.station.pv, False)

    def test_row_13_no_voltage_is_no_statement(self):
        for volts in (40.4, 300.1, 6553.5):                 # 404: not supported
            self.assertIsNone(self.after(self.BIT, 1.5, self.volts(volts)), volts)
        self.assertNotIn("grid", self.station.seen)

    def test_row_14_brownout(self):
        """The station runs on its battery, but the grid still has some voltage. The second case is wrong and accepted."""
        for bit, grid in ((self.NO_BIT, False), (self.BIT, True)):
            self.assertIs(self.after(30, self.CUT, 10, bit, 1.5, self.volts(150)), grid)

    def test_a_tested_station_goes_by_the_bit_alone(self):
        for model in (BIG, SMALL):
            self.station = station_module.Station("1", model)
            self.assertIs(self.after(self.BIT), True)
            self.assertIs(self.after(1.5, self.volts(0)), True)


class PrivacyTest(unittest.IsolatedAsyncioTestCase):
    def test_registers_whose_values_are_published(self):
        """Written out on purpose: a new entity must not publish a register by accident."""
        self.assertEqual(registers.PUBLISHED, {
            *range(100, 109), *range(123, 130), *range(133, 139), *range(140, 158), 160, 161, 169, 170,
            *range(1112, 1122), 1202, *range(1212, 1215), *range(1300, 1302), 1303, *range(1313, 1316), 1400, 1402,
            *range(1404, 1410), 1420, 1422, *range(1430, 1433), 1500, 1511, 2005, 2011, 2012, *range(2014, 2024),
            *range(2029, 2048), 2067, 2214, *range(6003, 6008), 6012, *range(6111, 6118), 6120, 6121, 6131, 6175,
            *range(6300, 6320), 11014, 11015, 11026} - {125})

    def test_a_private_register_is_never_published(self):
        """Not even if somebody makes an entity of it by mistake."""
        for reg in (0, 7, 11, 20, 110, 119, 1101, 1110, 2200, 2203, 6101, 6110, 11000, 11013, 11016, 11020, 11025, 11027, 11107,
                    11123, 11127, 12000, 12100, 12127, 12174, 13600, 13827, 13828, 20000, 65535):
            self.assertNotIn(reg, registers.publishable({reg, 102}), reg)
            self.assertIn(102, registers.publishable({reg, 102}))

    async def diagnostics_of(self, station, serial):
        diagnostics = importlib.import_module(f"{registers.__package__}.diagnostics")
        relay = relay_module.Relay()
        relay.stations[serial] = station
        entry = types.SimpleNamespace(data={"port": 1}, runtime_data=types.SimpleNamespace(relay=relay))
        return await diagnostics.async_get_config_entry_diagnostics(None, entry)

    async def test_an_unknown_block_is_published_without_its_values(self):
        """Other firmware may put anything there."""
        starts = (21, 1160, 2280, 3700, 7000, 8000, 10990)
        text = text_words("SN1234567890123")
        station = fed([*golden_frames(SMALL), *(report(start, text) for start in starts)])
        found = (await self.diagnostics_of(station, "1234567890123"))["stations"][0]
        self.assertFalse({str(reg) for start in starts for reg in range(start, start + len(text))} & found["registers"].keys())
        for start in starts:
            self.assertEqual(found["blocks"][start], len(text))
        self.assertEqual(found["blocks"][100], 100)
        self.assertEqual(list(found["blocks"]), sorted(found["blocks"]))
        self.assertFalse({word for word in text if word > 255} & set(found["registers"].values()))

    async def test_the_blocks_are_bounded(self):
        station = fed([report(start, [1]) for start in range(300)])
        self.assertEqual(len(station.blocks), 100)

    async def test_no_private_text_in_the_diagnostics(self):
        places = {start + i for start, text in PRIVATE.items() for i in range((len(text) + 1) // 2)} | set(range(110, 120))
        for model, golden in GOLDEN.items():
            for order in ("little", "big"):
                station = fed(frames_of(golden, model, order))
                self.assertEqual(set(places) - set(station.regs), set())  # the frames really hold the texts
                found = await self.diagnostics_of(station, golden["serial"])
                self.assertNotIn(golden["serial"], json.dumps(found))
                dump = found["stations"][0]["registers"]
                self.assertFalse(places & set(map(int, dump)))
                for data in (b"".join(value.to_bytes(2, way) for value in dump.values()) for way in ("little", "big")):
                    for text in PRIVATE.values():
                        self.assertNotIn(text[:4].encode(), data)
                self.assertEqual((dump["2005"], dump["11014"], dump["11015"]), (4, 15982, 12))


class StateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.station = station_module.Station("1", "Elite 200 V2", Fast)

    def feed(self, *packets):
        for pkt in packets:
            self.station.feed(payload(pkt))

    async def test_row15_event_wins_over_an_older_report(self):
        self.feed(event("grid_sw=0,ac_sw=0,soc=19"), main_report(r124=16, r102=20), report(2011, [1, 1]))
        self.assertEqual(self.station.regs[102], 19)
        self.assertEqual((self.station.grid, self.station.regs[2011], self.station.regs[2012]), (False, 0, 1))
        await asyncio.sleep(0.35)
        self.feed(main_report(r124=16, r102=18), report(2011, [1, 1]))
        self.assertEqual((self.station.grid, self.station.regs[2011], self.station.regs[102]), (True, 1, 18))

    async def test_echo_sets_a_setting_and_holds_old_reports(self):
        self.feed(report(2005, [4]), echo(2005, 2), report(2005, [4]))
        self.assertEqual(self.station.regs[2005], 2)
        await asyncio.sleep(0.35)
        self.feed(report(2005, [4]))
        self.assertEqual(self.station.regs[2005], 4)

    async def test_echo_of_an_output_or_an_unlisted_register_is_not_the_state(self):
        self.feed(report(2011, [1, 1]), echo(2011, 0), echo(2013, 1))
        self.assertEqual(self.station.regs[2011], 1)
        self.assertNotIn(2013, self.station.regs)

    async def test_a_block_that_stopped_coming_is_too_old(self):
        self.station.s = type("S", (Fast,), {"station_silence": 0.2})
        self.feed(report(6115, [70]), main_report())
        self.assertTrue(self.station.available((6115,)))
        await asyncio.sleep(0.25)
        self.feed(main_report())
        self.assertTrue(self.station.available((102,)))
        self.assertFalse(self.station.available((6115,)))
        self.assertFalse(self.station.available((102, 6115)))

    async def test_events_update_soc_pv_and_grid(self):
        self.feed(event("pv_sw=1,soc=55,grid_sw=1"))
        self.assertEqual((self.station.pv, self.station.regs[102], self.station.grid), (True, 55, True))
        self.assertTrue(self.station.available((102, "grid", "pv")))
        self.assertFalse(self.station.available((1314,)))  # an event carries no voltage

    async def test_an_event_does_not_make_an_old_voltage_fresh(self):
        self.station.s = type("S", (Fast,), {"station_silence": 0.2})
        self.feed(report(1314, [2342]))
        await asyncio.sleep(0.25)
        self.feed(event("grid_sw=0"))
        self.assertFalse(self.station.available((1314,)))
        self.assertTrue(self.station.available(regs_of("grid")))
        self.assertIs(self.station.grid, False)

    async def test_voltage_is_taken_during_the_hold_of_an_event(self):
        self.feed(report(1314, [2342]), event("grid_sw=0"), report(1314, [3]))
        self.assertEqual((self.station.grid, self.station.regs[1314]), (False, 3))

    def time_remaining_after(self, *packets):
        self.station.cells = 12                   # `read` builds the whole table
        self.feed(*packets)
        return read(self.station, "time_remaining")

    async def test_after_a_power_cut_the_estimate_from_the_time_on_the_grid_is_not_shown(self):
        """The event comes at once, the next report of 103 and 104 up to 30 s later."""
        after, on_the_grid = self.time_remaining_after, main_report(r103=0, r104=3984, r124=16)
        self.assertIsNone(after(on_the_grid))
        self.assertIsNone(after(event("grid_sw=0,soc=99")))
        await asyncio.sleep(0.05)
        self.assertIsNone(after(on_the_grid))                                         # built before the event (row 15)
        await asyncio.sleep(0.35)
        self.assertIsNone(after(event("grid_sw=0,soc=98")))
        self.assertEqual(after(main_report(r103=0, r104=2000)), 2000)                 # a small load
        self.assertEqual(after(event("grid_sw=0,soc=97")), 2000)                      # every event repeats grid_sw
        # The grid blinks. "Discharging" is never an estimate of nothing, so it counts at once.
        self.assertIsNone(after(event("grid_sw=1"), event("grid_sw=0")))
        self.assertEqual(after(main_report(r103=2, r104=500)), 500)
        self.assertEqual(after(event("grid_sw=1"), event("grid_sw=0")), 500)

    async def test_time_remaining_does_not_wait_when_the_grid_was_not_seen_to_go(self):
        after, small_load = self.time_remaining_after, main_report(r103=0, r104=2000)
        self.assertEqual(after(small_load), 2000)                                     # a start during the power cut
        self.assertEqual(after(event("grid_sw=0")), 2000)
        self.assertIsNone(after(event("grid_sw=1")))
        await asyncio.sleep(0.35)
        self.assertEqual(after(small_load), 2000)                                       # the event was lost

    async def test_grid_is_bit_4_of_124_and_stays_off_in_a_brownout(self):
        """The station has left the grid, but there is still some voltage: no "power is back" with every report."""
        self.assertIsNone(self.station.grid)
        self.feed(main_report(r124=0xFFFF - 16))
        self.assertIs(self.station.grid, False)
        self.feed(main_report(r124=16), report(1314, [1500]))
        self.assertIs(self.station.grid, True)
        self.feed(event("grid_sw=0"))
        await asyncio.sleep(0.35)
        self.feed(main_report(r124=0), report(1314, [1500]))
        self.assertIs(self.station.grid, False)

    async def test_solar_input_is_bit_5_of_124_and_an_event_wins(self):
        self.assertIsNone(self.station.pv)
        self.feed(main_report(r124=0xFFFF - 32))
        self.assertIs(self.station.pv, False)
        self.feed(event("pv_sw=1"), main_report(r124=0))
        self.assertIs(self.station.pv, True)
        await asyncio.sleep(0.35)
        self.feed(main_report(r124=0))  # the event pv_sw=0 was lost
        self.assertIs(self.station.pv, False)
        self.feed(main_report(r124=32))
        self.assertIs(self.station.pv, True)
        self.assertTrue(self.station.available(regs_of("pv_input")))

    async def test_connection_is_unknown_until_the_silence_limit(self):
        station = station_module.Station("1", "Elite 200 V2", type("S", (Fast,), {"station_silence": 0.2}))
        self.assertIsNone(station.online)
        self.assertIs(station.available(), False)
        await asyncio.sleep(0.25)
        self.assertIs(station.online, False)
        station.feed(payload(event("soc=5")))
        self.assertIs(station.online, True)
        await asyncio.sleep(0.25)
        self.assertIs(station.online, False)

    def test_label_tells_two_stations_of_one_model_apart(self):
        self.assertEqual(station_module.Station("1234567890123", "Elite 200 V2", Fast).label, "Elite 200 V2 0123")

    async def test_an_entity_error_does_not_reach_the_relay(self):
        calls = []
        self.station.listen(lambda: 1 / 0)
        remove = self.station.listen(lambda: calls.append(1))
        with self.assertLogs(station_module.log, "ERROR"):
            self.feed(event("soc=5"))
        self.assertEqual(calls, [1])
        remove()
        remove()
        self.assertEqual(len(self.station.listeners), 1)


if __name__ == "__main__":
    unittest.main()
