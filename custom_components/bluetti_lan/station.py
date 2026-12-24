"""State and commands of one station. No Home Assistant imports. Row numbers refer to docs/protocol.md, "Local mode"."""
import asyncio
import logging
import time

from . import protocol as p
from .registers import ARM, CELL_COUNTS, CONTROLS, EXPERIMENTAL, EXPERIMENTAL_KEYS, firmware, number

log = logging.getLogger(__name__)

NEVER = float("-inf")
OUTPUTS = (p.AC_ON, p.DC_ON)                      # confirmed by an event or a report
SETTINGS = frozenset(p.WRITABLE) - {*OUTPUTS}     # confirmed by the echo of the station
SOC_PAIR = {p.SOC_LOW: p.SOC_HIGH, p.SOC_HIGH: p.SOC_LOW}
SOC_GAP = 5                                       # least distance of the two charge limits, percent
MAX_BLOCKS = 100                                  # remembered for the diagnostics; a real station has about 20
LEAST_GRID_VOLTS = 50                             # an experimental station with less than that has no grid


class Settings:
    """Time limits in seconds; tests replace them."""

    connect_timeout = 3
    lookup_wait = 1              # the first cloud connection waits so long for the address lookup
    cloud_reply_timeout = 4      # row 3
    cloud_retry = 60             # row 1: after a failure do not try the cloud for this long
    local_min = 300              # row 4
    first_byte = 10              # a connection that has sent nothing is closed after this
    station_silence = 90         # row 7: unavailable
    station_dead = 150           # row 7: close TCP; also when only pings and no usable data come,
    dead_pause = 900             # but then not again for this long
    raw_max = 300                # row 13: a station in raw mode is asked to connect again,
    raw_pause = 3600             # but then not again for this long
    identify = 60                # row 16: a station that has not said by then which one it is gets a repair issue
    rejected_max = 7 * 86400     # an unusable station that has stayed away for so long is forgotten
    event_priority = 5           # row 15, and reports of a setting after its write
    confirm_timeout = 5          # row 11
    tick = 5                     # how often availability is checked
    max_backlog = 256 * 1024     # bytes
    max_pending = 64             # requests of one client that the cloud has not answered
    max_sessions = 32
    burst = 10                   # so many connections within this time are a loop


class CommandError(Exception):
    """A command that failed.

    `reason`: offline, busy, refused (by the write guard or by the station), unsupported (the station reports 404 for this
    setting), not_ready (the other charge limit is not known yet), soc_order, unconfirmed (it may have been carried out).
    """

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Station:
    """Last known state of one station."""

    def __init__(self, serial, model, settings=Settings, cells=None):
        self.serial, self.model, self.s, self.cells = serial, model, settings, cells
        self.label = f"{model} {serial[-4:]}"     # in the log and as the device name; never the whole serial
        self.created = time.monotonic()
        self.session = None
        self.cloud = None                         # whether the cloud serves it: the last answer, kept through a reconnect
        self.regs = {}
        self.blocks = {}                          # first register -> length of each block that the station sends
        self.odd = set()                          # settings with an unknown value that have been logged
        self.seen = {}                            # register, "grid" or "pv" -> time when the station last sent it
        self.fresh = set()                        # registers received on this connection and since the last command
        self.grid = self.pv = None
        self.last_data = NEVER
        self.last_report = None                   # wall clock of the last main report, seconds
        self.hold = {}                            # register, "grid" or "pv" -> reports are ignored until this time
        self.outage = NEVER                       # the grid went away: reports up to this time may still be from before
        self.waiting = {}                         # register -> (value, future) of the command under way
        self.echoed = {}                          # register -> value echoed since the last command about it
        self.tasks = set()
        self.listeners = []

    def correct(self, name):
        """The store has an experimental station under a tested name, for example from a copy changed by hand: no controls."""
        if name in EXPERIMENTAL and self.model != name:
            self.model, self.label = name, f"{name} {self.serial[-4:]}"

    @property
    def experimental(self):
        """True for a model that nobody has tested here: it is only read."""
        return self.model in EXPERIMENTAL

    @property
    def online(self):
        """True while data keeps coming, whatever happens to single TCP connections. None: not known yet after a start."""
        now = time.monotonic()
        if self.last_data == NEVER and now - self.created < self.s.station_silence:
            return None
        return now - self.last_data < self.s.station_silence

    @property
    def raw(self):
        """True if the station sends something we do not understand: its bytes are only passed on (row 13)."""
        return bool(self.session and self.session.raw)

    @property
    def firmware(self):
        """Version of the main controller (ARM), None until reported."""
        return firmware(self.regs, ARM)

    def available(self, regs=()):
        """True if the station is online and every given register was received lately."""
        oldest = time.monotonic() - self.s.station_silence
        return bool(self.online) and all(self.seen.get(reg, NEVER) > oldest for reg in regs)

    def listen(self, callback):
        """Call `callback` after every change; returns the function that ends it."""
        self.listeners.append(callback)

        def remove():
            if callback in self.listeners:
                self.listeners.remove(callback)
        return remove

    def notify(self):
        """Tell the listeners. Their errors must never reach the relay."""
        for callback in list(self.listeners):
            try:
                callback()
            except Exception:
                log.exception("%s: update of an entity failed", self.label)

    def feed(self, decoded):
        """Take one decoded frame."""
        kind, values = decoded
        now = time.monotonic()
        self.last_data = now
        if kind == "regs":
            self._report(values, now)
        elif kind == "echo":
            self._echo(values, now)
        elif kind == "refused":
            self._refused(*values)
        else:
            self._event(values, now)
        self.notify()

    def _report(self, values, now):
        self.seen.update(dict.fromkeys(values, now))
        if values and len(self.blocks) < MAX_BLOCKS:
            self.blocks[min(values)] = len(values)
        self._log_unknown_settings(values)
        if p.SOC in values:
            self.last_report = time.time()
        # Row 15: a report built before the event or the write may arrive after it.
        values = {reg: value for reg, value in values.items() if now >= self.hold.get(reg, NEVER)}
        self.regs.update(values)
        self.fresh.update(values)
        if p.STATUS_BITS in values:  # not the voltage: in a brownout the station leaves a grid that still has some
            on_grid = bool(values[p.STATUS_BITS] & p.GRID_INPUT)
            if not (on_grid and self.experimental):
                self._derive("grid", on_grid, now)
            self._derive("pv", bool(values[p.STATUS_BITS] & p.PV_INPUT), now)
        if p.GRID_V in values and self.experimental:
            self._grid_from_voltage(now)
        if self.cells is None and values.get(p.CELL_COUNT) in CELL_COUNTS:
            self.cells = values[p.CELL_COUNT]
        for reg in OUTPUTS:
            if reg in values:
                self._confirm(reg, values[reg])

    def _grid_from_voltage(self, now):
        """Nobody has seen the grid bit of an experimental model go out in a power cut, so a set bit needs a voltage as well.

        The voltage comes after the bit, which may be older than the last event or have stopped coming: then it says nothing.
        """
        bit_at, volts = self.seen.get(p.STATUS_BITS, NEVER), number(self.regs, p.GRID_V, 0, 300, scale=10)
        if (self.regs.get(p.STATUS_BITS, 0) & p.GRID_INPUT and volts is not None and self.regs[p.GRID_V] != p.NOT_SUPPORTED
                and bit_at >= self.hold.get("grid", NEVER) and now - bit_at < self.s.station_silence):
            self._derive("grid", volts >= LEAST_GRID_VOLTS, now)

    def _log_unknown_settings(self, values):
        """Other firmware may know more values than the table. Without this nobody could tell why the entity is unknown."""
        for control in CONTROLS:
            if self.experimental and control.key not in EXPERIMENTAL_KEYS:
                continue
            value, known = values.get(control.reg), (*control.values, *control.readable, *control.names)
            if value not in (None, p.NOT_SUPPORTED, *known) and control.reg not in self.odd:
                self.odd.add(control.reg)
                log.warning("%s: setting %s (register %s) has the value %s, which is not known here; it is shown as unknown",
                            self.label, control.key, control.reg, value)

    def _derive(self, name, value, now, event=False):
        """Set `grid` or `pv`, from an event or from a report. An event wins for some seconds (row 15)."""
        if event:
            self.hold[name] = now + self.s.event_priority
        elif now < self.hold.get(name, NEVER):
            return
        setattr(self, name, value)
        self.seen[name] = now

    def _echo(self, values, now):
        self.echoed.update(values)
        for reg, value in values.items():
            # An echo means "accepted". Outputs report the real switching by an event; settings have only this.
            if reg in SETTINGS:
                self._set(reg, value, now)
            if self.regs.get(reg) == value:  # an output that already had this value sends no event
                self._confirm(reg, value)

    def _refused(self, reg):
        wanted, future = self.waiting.get(reg, (None, None))
        if future and not future.done():
            self.hold.pop(reg, None)
            # Some models refuse a value that is already set.
            future.set_result(None if self.regs.get(reg) == wanted else "refused")

    def _event(self, values, now):
        for name, reg in (("ac_sw", p.AC_ON), ("dc_sw", p.DC_ON)):
            if name in values:
                self._set(reg, values[name], now)
                self._confirm(reg, values[name])
        if "soc" in values:
            self._set(p.SOC, values["soc"], now)
        if "grid_sw" in values:
            if self.grid and not values["grid_sw"]:  # only the change: every event repeats all values
                self.outage = now + self.s.event_priority
            self._derive("grid", bool(values["grid_sw"]), now, event=True)
        if "pv_sw" in values:
            self._derive("pv", bool(values["pv_sw"]), now, event=True)

    def _set(self, reg, value, now):
        self.regs[reg] = value
        self.seen[reg] = now
        self.fresh.add(reg)
        self.hold[reg] = now + self.s.event_priority

    def _confirm(self, reg, value):
        wanted, future = self.waiting.get(reg, (None, None))
        # Without the echo the command may still be on its way: something else has switched the output.
        if future and value == wanted == self.echoed.get(reg) and not future.done():
            future.set_result(None)

    async def command(self, reg, value):
        """Write one register and wait until the station confirms it. Raises CommandError; never queues."""
        if self.experimental:  # it has no controls either; this must hold by itself
            raise CommandError("refused")
        try:
            p.check_write(reg, value)
        except p.WriteRefused as e:
            log.error("%s: %s", self.label, e)
            raise CommandError("refused") from e
        if SOC_PAIR.get(reg) in self.waiting:
            await asyncio.wait(self.tasks)  # a scene sets both limits at once; all checks come after this
            if self.experimental:  # known only since then, see `correct`
                raise CommandError("refused")
        session = self.session
        if not self.online or not session or not session.can_command:
            raise CommandError("offline")
        if reg in self.waiting:
            raise CommandError("busy")
        if self.regs.get(reg) == p.NOT_SUPPORTED:
            raise CommandError("unsupported")
        if reg in self.fresh and self.regs.get(reg) == value:
            return
        if reg in SOC_PAIR:
            self._check_soc_order(reg, value)
        self.echoed.pop(reg, None)
        self.fresh.discard(reg)
        future = asyncio.get_running_loop().create_future()
        self.waiting[reg] = value, future
        if reg in SETTINGS:
            self.hold[reg] = time.monotonic() + self.s.event_priority
        log.debug("%s: command %s=%s", self.label, reg, value)
        session.command(reg, value)
        # A task of its own: a cancelled script must not cancel the check that nothing arrives late.
        task = asyncio.create_task(self._watch(session, reg, value, future))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        if reason := await asyncio.shield(task):
            raise CommandError(reason)

    def _check_soc_order(self, reg, value):
        other = SOC_PAIR[reg]
        if other in self.waiting:
            raise CommandError("busy")
        limit = self.regs.get(other)
        if other not in self.fresh or limit > 100:  # a value from before a reconnect may be wrong
            raise CommandError("not_ready")
        low, high = (value, limit) if reg == p.SOC_LOW else (limit, value)
        if high - low < SOC_GAP:
            raise CommandError("soc_order")

    async def _watch(self, session, reg, value, future):
        """Return None when confirmed, else the reason of the failure."""
        try:
            # Not asyncio.timeout: it would cancel the future, and an answer that came while the loop was blocked were lost.
            await asyncio.wait([future], timeout=self.s.confirm_timeout)
            if future.done():
                return future.result()
            self.hold.pop(reg, None)
            delivered = self.echoed.get(reg) == value
            log.warning("%s: register %s=%s was not confirmed%s", self.label, reg, value,
                        "" if delivered else ", dropping the connection so it cannot arrive later")
            if not delivered:
                session.kill()
            if reg not in self.fresh:
                self.regs.pop(reg, None)  # it may have been carried out: unknown until the station reports it
            elif self.regs.get(reg) == value:
                return None               # the wanted state is there, whoever switched it
            return "unconfirmed"
        finally:
            self.waiting.pop(reg, None)
            self.notify()

    async def stop(self):
        """End commands under way: their callers get an error."""
        for _, future in self.waiting.values():
            if not future.done():
                future.set_result("unconfirmed")
        if self.tasks:
            await asyncio.wait(self.tasks)
