"""Selects: only registers whose write is verified."""
from homeassistant.components.select import SelectEntity

from .entity import ControlEntity, add_entities
from .registers import controls_of

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the selects of all stations."""
    add_entities(entry, async_add_entities,
                 lambda station: [BluettiSelect(station, row) for row in controls_of(station, "select")])


class BluettiSelect(ControlEntity, SelectEntity):
    """A choice. An option that only the app can set is listed while it is the current one."""

    def __init__(self, station, row) -> None:
        """Prepare the options."""
        super().__init__(station, row)
        self._writable = {row.names[value]: value for value in row.values}
        self._attr_options = list(self._writable)

    def _set_value(self, value) -> None:
        extra = [value] if value is not None and value not in self._writable else []
        self._attr_options = [*self._writable, *extra]
        self._attr_current_option = value

    async def async_select_option(self, option: str) -> None:
        """Write the option; an option of the app alone is refused."""
        await self._write(self._writable.get(option))
