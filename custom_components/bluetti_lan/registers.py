"""The one table that drives all platforms. No Home Assistant imports: classes and units are plain strings here.

A setting of 404 or a value outside the plausible range is shown as unknown, never as a number.
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import protocol as p

# Model text in registers 110-115 -> name of the device.
MODELS = {
    "Elite 200 V2": "Elite 200 V2", "EL200V2": "Elite 200 V2",
    "Elite 100 V2": "Elite 100 V2", "EL100V2": "Elite 100 V2",
    "EL30V2": "Elite 30 V2", "PR30V2": "Premium 30 V2", "PR100V2": "Premium 100 V2", "PR200V2": "Premium 200 V2",
}
# Nobody has tried these with this integration: they can only be read, and only a part of the values is shown.
EXPERIMENTAL = frozenset({"Elite 30 V2", "Premium 30 V2", "Premium 100 V2", "Premium 200 V2"})
# What is shown, not what is hidden: a new entity must not appear on these models untested.
EXPERIMENTAL_KEYS = frozenset((
    "battery_level ac_output_power dc_output_power pv_power grid_power charging_state time_remaining time_to_full "
    "grid_voltage grid_current grid_frequency output_voltage output_current output_frequency pv_voltage pv_current "
    "wifi_signal firmware_arm firmware_dsp firmware_bms firmware_iot last_report grid cloud connection "
    # Settings, read-only here.
    "ac_output dc_output charging_mode eco_dc eco_dc_hours eco_dc_power eco_ac eco_ac_hours eco_ac_power power_lifting "
    "screen_timeout").split())
CELL_COUNTS = (12, 16)
SENSOR_COUNT = 6301  # temperature sensors of the battery, 4 on both models
FIRST_CELL = 6302

# These hold or may hold serials, passwords, addresses and the Wi-Fi name. Their values never get into the diagnostics, whatever
# the tables below say; of the other registers only those in PUBLISHED do.
MASKED = (range(21), range(110, 120), range(1101, 1111), range(2200, 2204), range(6101, 6111), range(11000, 11014),
          range(11016, 11026), range(11027, 0x10000))


def is_masked(reg):
    """True for a register that may hold something private."""
    return any(reg in block for block in MASKED)


def publishable(regs):
    """Return those of the registers whose values may be shown to others."""
    return frozenset(reg for reg in regs if not is_masked(reg))


@dataclass(frozen=True, kw_only=True)
class Reading:
    """A read-only value: a sensor or a binary sensor."""

    key: str
    platform: str = "sensor"
    regs: tuple[int | str, ...] = ()        # numbers, "grid", "pv"; the value is unavailable when these are older than 90 s
    value: Callable[[Any], Any]             # gets the Station
    device_class: str | None = None
    unit: str | None = None
    state_class: str | None = None
    diagnostic: bool = False
    enabled: bool = True
    always_available: bool = False
    options: tuple[str, ...] | None = None
    digits: int | None = None
    translation_key: str | None = None      # the same as key when None
    placeholders: dict[str, str] = field(default_factory=dict)
    attributes: Callable[[Any], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class Control:
    """A writable register. Created as a control only when `verified`, else as a read-only diagnostic entity."""

    key: str
    platform: str                           # switch, select, number
    reg: int
    values: tuple[int, ...]                 # what may be written; checked again by protocol.WRITABLE
    readable: tuple[int, ...] = ()          # shown as well, but never written
    names: dict[int, str] = field(default_factory=dict)  # select: register value -> option, may hold read-only ones
    device_class: str | None = None
    unit: str | None = None
    config: bool = True
    verified: bool = False

    def read(self, station):
        """Return True/False, the option or the number; None when unknown."""
        raw = station.regs.get(self.reg)
        if self.platform == "select":
            return self.names.get(raw)
        if raw not in (*self.values, *self.readable):
            return None
        return bool(raw) if self.platform == "switch" else raw

    @property
    def read_only_platform(self):
        """Platform used until the write is proven."""
        return "binary_sensor" if self.platform == "switch" else "sensor"

    def as_reading(self):
        """Return the read-only form."""
        return Reading(
            key=self.key, platform=self.read_only_platform, regs=(self.reg,), value=self.read, diagnostic=True,
            device_class="enum" if self.names else self.device_class if self.platform == "number" else None,
            unit=self.unit, options=tuple(self.names.values()) or None)


def number(regs, reg, low, high, *, scale=1, wide=False, signed=False):
    """Read one plausible number from the registers, None if there is none."""
    value = regs.get(reg)
    if value is None:
        return None
    bits = 16
    if wide:  # low word first
        if (upper := regs.get(reg + 1)) is None:
            return None
        value, bits = value | upper << 16, 32
    if signed and value >> bits - 1:
        value -= 1 << bits
    if scale != 1:
        value = value / scale
    return value if low <= value <= high else None


def _sensor(key, reg, low, high, device_class=None, unit=None, state_class="measurement", *,
            scale=1, wide=False, signed=False, never_404=False, **extra):
    """`never_404`: no real value can be 404, so it means "not supported". Not for energy, power, voltage and current."""
    def value(station):
        if never_404 and station.regs.get(reg) == p.NOT_SUPPORTED:
            return None
        return number(station.regs, reg, low, high, scale=scale, wide=wide, signed=signed)
    return Reading(
        key=key, regs=(reg, reg + 1) if wide else (reg,), device_class=device_class, unit=unit, state_class=state_class,
        value=value, **extra)


def _power(key, reg, *, low=0, **extra):
    return _sensor(key, reg, low, 10_000, "power", "W", **extra)


def _current(key, reg, high=100, **extra):
    return _sensor(key, reg, 0, high, "current", "A", scale=10, digits=1, **extra)


def _energy(key, reg):
    return _sensor(key, reg, 0, 1_000_000, "energy", "kWh", "total_increasing", scale=10, wide=True, digits=1)


def _temperature(key, regs, raw, **extra):
    """`raw` gets the registers and returns degrees Celsius plus 40, or None."""
    def celsius(station):
        value = raw(station.regs)
        return value - 40 if value and value <= 160 else None
    return Reading(key=key, regs=regs, value=celsius, device_class="temperature", unit="°C", state_class="measurement",
                   digits=0, diagnostic=True, **extra)


def _battery_temperature(key, reg, **extra):
    return _temperature(key, (reg,), lambda regs: regs.get(reg), **extra)


def _enum(key, reg, names, mask=0xFFFF, **extra):
    def value(station):
        raw = station.regs.get(reg)
        return None if raw in (None, p.NOT_SUPPORTED) else names.get(raw & mask)
    return Reading(key=key, regs=(reg,), value=value, device_class="enum", options=tuple(names.values()), **extra)


CHARGING_STATES = {0: "idle", 1: "charging", 2: "discharging"}
INVERTER_STATES = {0: "off", 1: "off_grid", 2: "bypass", 3: "grid", 4: "grid_charging", 5: "grid_discharging", 6: "fault",
                   7: "off_grid_fault"}
MAINTENANCE_STATES = {0: "not_needed", 1: "due", 2: "in_progress", 3: "finished", 4: "stopped", 5: "conditions_not_met"}


def _time_remaining(station):
    """Time to empty. 104 holds one estimate, its direction is in 103; 5994 = 99.9 h is the ceiling."""
    state = station.regs.get(103)
    # "Idle" with the grid: an estimate of nothing. Without the grid it is a small load, below about 0.5 A.
    small_load = state == 0 and station.grid is False and station.seen[103] > station.outage
    return number(station.regs, 104, 1, 5993) if state == 2 or small_load else None


def _time_to_full(station):
    return number(station.regs, 104, 1, 5993) if station.regs.get(103) == 1 else None


def _battery_power(station):
    volts, amperes = (number(station.regs, reg, -300, 300, scale=scale, signed=True) for reg, scale in ((100, 100), (101, 10)))
    return None if None in (volts, amperes) else round(abs(volts * amperes))


# Register of 16 alarm bits -> number of the code of its lowest bit, as in the BLUETTI app: E1... faults, E113... warnings.
# The table of the stations with 1 in register 122; big stations (3) have other codes, beginning with B.
FAULTS, WARNINGS = {133 + i: 1 + 16 * i for i in range(6)}, {126 + i: 113 + 16 * i for i in range(4)}
ALARMS = {**FAULTS, **WARNINGS}
INVERTER_STATE = 161
INVERTER_FAULTS = (6, 7)


def _alarm_words(station):
    """Return {code of the lowest bit: word}. A group that is 404 throughout is one that this station does not report."""
    return {first: station.regs[reg] for group in (FAULTS, WARNINGS) if {station.regs[reg] for reg in group} != {p.NOT_SUPPORTED}
            for reg, first in group.items()}


def _problem(station):
    """An overload was not reported in these registers: "off" does not prove that all is well."""
    inverter = station.regs.get(INVERTER_STATE)
    if inverter is None or any(station.regs.get(reg) is None for reg in ALARMS):
        return None
    if inverter & 0xFF in INVERTER_FAULTS:
        return True
    words = _alarm_words(station)
    return any(words.values()) if words else None


def _problem_codes(station):
    words = _alarm_words(station) if _problem(station) else {}
    return {"codes": [f"E{first + bit}" for first, word in sorted(words.items()) for bit in range(16) if word >> bit & 1]}


# From 1113 up to three entries: type, version (low word, high word). Their number is in the low byte of 1112.
FIRMWARE_REGS = tuple(range(1112, 1122))
ARM, DSP, BMS = 1, 2, 3


def _version(regs, reg):
    value = number(regs, reg, 1, 0xFFFFFFFF, wide=True)
    return None if value is None else f"{value // 100}.{value % 100:02d}"


def firmware(regs, kind):
    """Return the firmware version of one controller as the BLUETTI app shows it, or None."""
    for i in range(min(regs.get(1112, 0) & 0xFF, 3)):
        if regs.get(1113 + 3 * i) == kind:
            return _version(regs, 1114 + 3 * i)
    return None


def _firmware(name, kind):
    return Reading(key=f"firmware_{name}", regs=FIRMWARE_REGS, value=lambda s: firmware(s.regs, kind), diagnostic=True)


ACTIONS = {0: "off", 1: "charge", 2: "discharge", 3: "standby"}


def _slot(i):
    """One of six periods of the "custom" work mode: action, start, end; the hour is in the high byte."""
    action, *times = regs = tuple(range(2027 + 3 * i, 2030 + 3 * i))

    def value(station):
        found = [divmod(station.regs.get(reg, 0xFFFF), 256) for reg in times]
        if any(hour > 23 or minute > 59 for hour, minute in found):
            return None
        return "-".join(f"{hour:02d}:{minute:02d}" for hour, minute in found)
    return Reading(key=f"schedule_slot_{i}", regs=regs, value=value, diagnostic=True, enabled=False,
                   translation_key="schedule_slot", placeholders={"number": str(i)},
                   attributes=lambda s: {"action": ACTIONS.get(s.regs.get(action))})


READINGS = (
    _sensor("battery_level", p.SOC, 0, 100, "battery", "%"),
    _power("ac_output_power", 142, wide=True),
    _power("dc_output_power", 140, wide=True),
    _power("pv_power", 144, wide=True),
    _power("grid_power", 146, wide=True),
    _enum("charging_state", 103, CHARGING_STATES),
    _enum("inverter_state", INVERTER_STATE, INVERTER_STATES, 0xFF),
    Reading(key="time_remaining", regs=(103, 104), value=_time_remaining, device_class="duration", unit="min"),
    Reading(key="time_to_full", regs=(103, 104), value=_time_to_full, device_class="duration", unit="min"),
    _sensor("grid_voltage", p.GRID_V, 0, 300, "voltage", "V", scale=10, digits=1),
    _current("grid_current", 1315),
    _sensor("grid_frequency", 1300, 0, 70, "frequency", "Hz", scale=10, digits=1, never_404=True),
    _sensor("output_voltage", 1431, 0, 300, "voltage", "V", scale=10, digits=1),
    _current("output_current", 1432),
    _sensor("output_frequency", 1500, 0, 70, "frequency", "Hz", scale=10, digits=1, never_404=True),
    _energy("ac_output_energy", 152),
    _energy("dc_output_energy", 150),
    _energy("pv_energy", 154),
    _energy("grid_energy", 156),            # all energy from the grid, what is passed through included
    _sensor("battery_health", 6114, 1, 100, None, "%"),

    _sensor("battery_voltage", 6111, 10, 100, "voltage", "V", scale=100, digits=2, diagnostic=True),
    _current("battery_current", 6112, 200, diagnostic=True),
    Reading(key="battery_power", regs=(100, 101), value=_battery_power, device_class="power", unit="W",
            state_class="measurement", digits=0, diagnostic=True, enabled=False),
    _battery_temperature("battery_temperature", 6115),
    _battery_temperature("battery_temperature_min", 6120, enabled=False),
    _battery_temperature("battery_temperature_max", 6121, enabled=False),
    _sensor("battery_capacity", 6131, 1, 0xFFFF, None, "mAh", None, never_404=True, diagnostic=True),
    _enum("battery_maintenance", 106, MAINTENANCE_STATES, 0xF, diagnostic=True, enabled=False),
    _sensor("pv_voltage", 1213, 0, 200, "voltage", "V", scale=10, digits=1, diagnostic=True),
    _current("pv_current", 1214, diagnostic=True),
    _power("inverter_power", 148, low=-10_000, wide=True, signed=True, diagnostic=True, enabled=False),
    _power("dc_5v_power", 1404, diagnostic=True, enabled=False),
    _current("dc_5v_current", 1405, diagnostic=True, enabled=False),
    _power("dc_12v_power", 1406, diagnostic=True, enabled=False),
    _current("dc_12v_current", 1407, diagnostic=True, enabled=False),
    _power("dc_24v_power", 1408, diagnostic=True, enabled=False),
    _current("dc_24v_current", 1409, diagnostic=True, enabled=False),
    _sensor("max_grid_current", 2214, 0, 100, "current", "A", None, diagnostic=True),
    _sensor("max_discharge_current", 6012, 0, 200, "current", "A", None, scale=10, digits=1, diagnostic=True, enabled=False),
    _sensor("wifi_signal", 11026, -120, -1, "signal_strength", "dBm", signed=True, diagnostic=True),
    _firmware("arm", ARM),
    _firmware("dsp", DSP),
    _firmware("bms", BMS),
    Reading(key="firmware_iot", regs=(11014, 11015), diagnostic=True,
            value=lambda s: None if s.regs.get(11014) == s.regs.get(11015) == p.NOT_SUPPORTED else _version(s.regs, 11014)),
    *(_slot(i) for i in range(1, 7)),
    Reading(key="last_report", value=lambda s: s.last_report, device_class="timestamp", diagnostic=True, enabled=False,
            always_available=True),  # most useful while the station is away

    Reading(key="grid", platform="binary_sensor", regs=("grid",), value=lambda s: s.grid, device_class="power"),
    Reading(key="pv_input", platform="binary_sensor", regs=("pv",), value=lambda s: s.pv, device_class="power"),
    Reading(key="cloud", platform="binary_sensor", value=lambda s: s.cloud, device_class="connectivity", diagnostic=True),
    Reading(key="connection", platform="binary_sensor", value=lambda s: s.online, device_class="connectivity",
            diagnostic=True, always_available=True),
    Reading(key="station_problem", platform="binary_sensor", regs=(*sorted(ALARMS), INVERTER_STATE), value=_problem,
            device_class="problem", diagnostic=True, attributes=_problem_codes),
    Reading(key="schedule", platform="binary_sensor", regs=(2029,), value=lambda s: {0: False, 1: True}.get(s.regs.get(2029)),
            diagnostic=True, enabled=False),
)


def cell_readings(count):
    """Return the readings that depend on the number of cells (12 or 16): cells and temperature sensors."""
    regs = tuple(range(FIRST_CELL, FIRST_CELL + count))

    def millivolts(station, reg):
        value = station.regs.get(reg, 0) & 0x3FFF  # the upper two bits say that the cell is being balanced
        return value if 1000 <= value <= 5000 else None

    def of_all(function):
        def value(station):
            cells = [millivolts(station, reg) for reg in regs]
            return None if None in cells else function(cells)
        return value

    def cell(key, regs, value, **extra):
        return Reading(key=key, regs=regs, value=value, device_class="voltage", unit="mV", state_class="measurement",
                       digits=0, diagnostic=True, **extra)

    def sensor(i):
        """One byte each after the cells, the high byte first."""
        reg, shift = FIRST_CELL + count + (i - 1) // 2, 8 * (i % 2)
        return _temperature(
            f"battery_temperature_{i}", (SENSOR_COUNT, reg),
            lambda regs: None if i > regs.get(SENSOR_COUNT, 0) or regs.get(reg) == p.NOT_SUPPORTED
            else regs.get(reg, 0) >> shift & 0xFF,
            enabled=False, translation_key="battery_temperature_sensor", placeholders={"number": str(i)})

    return (
        cell("cell_voltage_min", regs, of_all(min)),
        cell("cell_voltage_max", regs, of_all(max)),
        cell("cell_voltage_spread", regs, of_all(lambda cells: max(cells) - min(cells))),
        *(cell(f"cell_{i}", (reg,), lambda s, reg=reg: millivolts(s, reg), enabled=False,
               translation_key="cell", placeholders={"number": str(i)})
          for i, reg in enumerate(regs, 1)),
        *(sensor(i) for i in range(1, 5)),
    )


ON_OFF = (0, 1)
HOURS = {1: "1", 2: "2", 3: "3", 4: "4"}

# `verified` is set only after one write and restore on a real station.
CONTROLS = (
    Control(key="ac_output", verified=True, platform="switch", reg=p.AC_ON, values=ON_OFF, device_class="outlet",
            config=False),
    Control(key="dc_output", platform="switch", reg=p.DC_ON, values=ON_OFF, device_class="outlet", config=False,
            verified=True),
    Control(key="work_mode", platform="select", reg=p.WORK_MODE, values=(1, 2, 4, 5), config=False, verified=True,
            names={1: "custom", 2: "self_use", 4: "backup", 5: "savings"}),
    # 4 (custom) can be set only in the app: shown, not selectable.
    Control(key="charging_mode", verified=True, platform="select", reg=2020, values=(0, 1, 2),
            names={0: "standard", 1: "silent", 2: "turbo", 4: "custom"}),
    Control(key="eco_dc", verified=True, platform="switch", reg=2014, values=ON_OFF),
    Control(key="eco_dc_hours", verified=True, platform="select", reg=2015, values=tuple(HOURS), names=HOURS),
    Control(key="eco_dc_power", verified=True, platform="number", reg=2016, values=tuple(range(5, 21)),
            device_class="power", unit="W"),
    Control(key="eco_ac", verified=True, platform="switch", reg=2017, values=ON_OFF),
    Control(key="eco_ac_hours", verified=True, platform="select", reg=2018, values=tuple(HOURS), names=HOURS),
    Control(key="eco_ac_power", verified=True, platform="number", reg=2019, values=tuple(range(10, 41)),
            device_class="power", unit="W"),
    Control(key="power_lifting", verified=True, platform="switch", reg=2021, values=ON_OFF),
    Control(key="soc_low", verified=True, platform="number", reg=p.SOC_LOW, values=tuple(range(5, 101)),
            readable=tuple(range(5)), unit="%"),
    Control(key="soc_high", verified=True, platform="number", reg=p.SOC_HIGH, values=tuple(range(5, 101)),
            readable=tuple(range(5)), unit="%"),
    Control(key="screen_timeout", verified=True, platform="select", reg=2067, values=(2, 3, 4, 5),
            names={2: "30_seconds", 3: "1_minute", 4: "5_minutes", 5: "never"}),
)


# Registers without an entity whose meaning is known. Most repeat a value that has one.
KNOWN = (
    p.STATUS_BITS, 123,                     # status bits
    105,                                    # = 104
    107, 108,                               # number of battery packs
    160,                                    # charging mode, = 2020
    169, 170,                               # rated voltage and frequency
    1202, 1303, 1402, 1422,                 # energies, = 154, 156, 150, 152
    1212, 1301, 1313, 1400, 1420, 1430,     # powers, = 144, 146, 146, 140, 142, 142
    1511,                                   # a voltage: output or grid, unclear
    *range(6003, 6008),                     # battery, = 6111-6115
    6113,                                   # charge level of the battery
    6116, 6117,                             # lowest and highest cell
    6175,                                   # version of the BMS firmware
    p.CELL_COUNT,
)
# The only registers whose values get into the diagnostics, which users attach to public issues. A block that nobody has decoded
# may hold a serial or a password on some model or firmware: of everything else only the first register and the length are shown.
PUBLISHED = publishable({
    *KNOWN, *(control.reg for control in CONTROLS),
    *(reg for row in (*READINGS, *cell_readings(max(CELL_COUNTS))) for reg in row.regs if isinstance(reg, int))})


def readings_of(station, platform):
    """All read-only values of a station for one platform, the controls that cannot be written included."""
    rows = [*READINGS, *(cell_readings(station.cells) if station.cells else ())]
    rows += [control.as_reading() for control in CONTROLS if not is_writable(station, control)]
    return [row for row in rows if row.platform == platform and (not station.experimental or row.key in EXPERIMENTAL_KEYS)]


def controls_of(station, platform):
    """Controls of a station for one platform."""
    return [control for control in CONTROLS if is_writable(station, control) and control.platform == platform]


def is_writable(station, control):
    """True for a proven write on a tested model."""
    return control.verified and not station.experimental
