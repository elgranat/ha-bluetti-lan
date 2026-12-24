"""Switches: only registers whose write is verified."""
from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity

from .entity import ControlEntity, add_entities
from .registers import controls_of

PARALLEL_UPDATES = 0  # AC and DC may be switched together; one command per register is ensured by the station


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the switches of all stations."""
    add_entities(entry, async_add_entities,
                 lambda station: [BluettiSwitch(station, row) for row in controls_of(station, "switch")])


class BluettiSwitch(ControlEntity, SwitchEntity):
    """A switch that shows only what the station has reported."""

    def __init__(self, station, row) -> None:
        """Take the class from the table."""
        super().__init__(station, row)
        self._attr_device_class = SwitchDeviceClass(row.device_class) if row.device_class else None

    def _set_value(self, value) -> None:
        self._attr_is_on = value

    async def async_turn_on(self, **kwargs) -> None:
        """Switch on."""
        await self._write(1)

    async def async_turn_off(self, **kwargs) -> None:
        """Switch off."""
        await self._write(0)
