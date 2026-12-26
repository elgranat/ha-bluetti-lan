"""Common part of all entities."""
from weakref import WeakKeyDictionary

from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .registers import CONTROLS, Control, Reading
from .station import CommandError, Station


def add_entities(entry, async_add_entities, build) -> None:
    """Add what `build(station)` returns, and later whatever it returns in addition."""
    added = WeakKeyDictionary()

    @callback
    def sync(station: Station) -> None:
        entities, known = build(station), added.setdefault(station, set())
        # A control that went away may come back; the other entities are only not updated and still there.
        known -= {f"{station.serial}_{control.key}" for control in CONTROLS} - {entity.unique_id for entity in entities}
        new = [entity for entity in entities if entity.unique_id not in known]
        known.update(entity.unique_id for entity in new)
        if new:
            async_add_entities(new)

    entry.async_on_unload(entry.runtime_data.subscribe(sync))


class BluettiEntity(Entity):
    """An entity that writes its state only when its value or availability has changed."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _always_available = False

    def __init__(self, station: Station, row: Reading | Control) -> None:
        """Take one row of the register table."""
        self.station, self.row = station, row
        self._last = None
        self._attr_unique_id = f"{station.serial}_{row.key}"
        self._attr_translation_key = row.key

    @property
    def device_info(self) -> DeviceInfo:
        """Describe the station."""
        info = {"sw_version": version} if (version := self.station.firmware) else {}
        return DeviceInfo(
            identifiers={(DOMAIN, self.station.serial)}, manufacturer="BLUETTI",
            model=f"{self.station.model} (experimental)" if self.station.experimental else self.station.model,
            name=self.station.label, serial_number=self.station.serial, **info)

    async def async_added_to_hass(self) -> None:
        """Start to follow the station. Home Assistant writes the first state after this."""
        self._take()
        self.async_on_remove(self.station.listen(self._refresh))

    @callback
    def _refresh(self) -> None:
        if self._take():
            self.async_write_ha_state()

    def _take(self) -> bool:
        available = self._always_available or self.station.available(self._regs)
        state = (available, *(self._read() if available else (None, None)))
        if state == self._last:
            return False
        self._last = state
        self._attr_available = available
        self._set_value(state[1])
        if state[2] is not None:
            self._attr_extra_state_attributes = state[2]
        return True

    def _set_value(self, value) -> None:
        raise NotImplementedError


class ReadingEntity(BluettiEntity):
    """A read-only value."""

    def __init__(self, station: Station, row: Reading) -> None:
        """Take the category and so on from the table."""
        super().__init__(station, row)
        self._regs, self._always_available = row.regs, row.always_available
        self._attr_translation_key = row.translation_key or row.key
        self._attr_translation_placeholders = row.placeholders
        self._attr_entity_category = EntityCategory.DIAGNOSTIC if row.diagnostic else None
        self._attr_entity_registry_enabled_default = row.enabled

    def _read(self):
        return self.row.value(self.station), self.row.attributes(self.station) if self.row.attributes else None


class ControlEntity(BluettiEntity):
    """A setting that can be written."""

    def __init__(self, station: Station, row: Control) -> None:
        """Take the category from the table."""
        super().__init__(station, row)
        self._regs = (row.reg,)
        self._attr_entity_category = EntityCategory.CONFIG if row.config else None

    def _read(self):
        return self.row.read(self.station), None

    async def _write(self, value: float | None) -> None:
        """Send a value and wait for the confirmation of the station."""
        if value not in self.row.values:  # also a fraction, and None for an option that only the app can set
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="refused")
        try:
            await self.station.command(self.row.reg, int(value))
        except CommandError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key=err.reason) from err
