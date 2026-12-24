"""Binary sensors."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import ReadingEntity, add_entities
from .registers import readings_of

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the binary sensors of all stations."""
    add_entities(entry, async_add_entities,
                 lambda station: [BluettiBinarySensor(station, row) for row in readings_of(station, "binary_sensor")])


class BluettiBinarySensor(ReadingEntity, BinarySensorEntity):
    """A binary sensor."""

    def __init__(self, station, row) -> None:
        """Take the class from the table."""
        super().__init__(station, row)
        self._attr_device_class = BinarySensorDeviceClass(row.device_class) if row.device_class else None

    def _set_value(self, value) -> None:
        self._attr_is_on = value
