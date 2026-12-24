"""Numbers: only registers whose write is verified."""
from homeassistant.components.number import NumberDeviceClass, NumberEntity

from .entity import ControlEntity, add_entities
from .registers import controls_of

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the numbers of all stations."""
    add_entities(entry, async_add_entities,
                 lambda station: [BluettiNumber(station, row) for row in controls_of(station, "number")])


class BluettiNumber(ControlEntity, NumberEntity):
    """A whole number within the allowed range."""

    _attr_native_step = 1

    def __init__(self, station, row) -> None:
        """Take range and unit from the table."""
        super().__init__(station, row)
        self._attr_native_min_value, self._attr_native_max_value = min(row.values), max(row.values)
        self._attr_native_unit_of_measurement = row.unit
        self._attr_device_class = NumberDeviceClass(row.device_class) if row.device_class else None

    def _set_value(self, value) -> None:
        self._attr_native_value = value

    async def async_set_native_value(self, value: float) -> None:
        """Write the number; a fraction is refused."""
        await self._write(value)
