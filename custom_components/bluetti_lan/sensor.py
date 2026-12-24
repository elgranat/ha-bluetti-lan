"""Sensors."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.util import dt as dt_util

from .entity import ReadingEntity, add_entities
from .registers import readings_of

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the sensors of all stations."""
    add_entities(entry, async_add_entities,
                 lambda station: [BluettiSensor(station, row) for row in readings_of(station, "sensor")])


class BluettiSensor(ReadingEntity, SensorEntity):
    """A sensor."""

    def __init__(self, station, row) -> None:
        """Take class and unit from the table."""
        super().__init__(station, row)
        self._attr_device_class = SensorDeviceClass(row.device_class) if row.device_class else None
        self._attr_state_class = SensorStateClass(row.state_class) if row.state_class else None
        self._attr_native_unit_of_measurement = row.unit
        self._attr_suggested_display_precision = row.digits
        if row.options:
            self._attr_options = list(row.options)

    def _set_value(self, value) -> None:
        if value is not None and self.device_class is SensorDeviceClass.TIMESTAMP:
            value = dt_util.utc_from_timestamp(int(value))
        self._attr_native_value = value
