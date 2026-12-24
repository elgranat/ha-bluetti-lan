"""Config flow: the port and the cloud server. Stations are found by themselves."""
import asyncio

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PORT
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .const import CLOUDS, CONF_CLOUD, DEFAULT_PORT, DOMAIN


async def _port_is_free(port: int) -> bool:
    try:
        # Without listening: a station must not get connected to this.
        server = await asyncio.get_running_loop().create_server(asyncio.Protocol, "0.0.0.0", port, start_serving=False)
    except OSError:
        return False
    server.close()
    await server.wait_closed()
    return True


class BluettiConfigFlow(ConfigFlow, domain=DOMAIN):
    """One step for the setup and one to change it."""

    VERSION = 1

    def _form(self, step: str, values: dict, errors: dict[str, str]) -> ConfigFlowResult:
        schema = vol.Schema({
            vol.Required(CONF_CLOUD, default=values[CONF_CLOUD]): SelectSelector(
                SelectSelectorConfig(options=list(CLOUDS), translation_key=CONF_CLOUD)),
            vol.Required(CONF_PORT, default=values[CONF_PORT]): vol.All(int, vol.Range(min=1024, max=65535)),
        })
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        """Set up the integration."""
        errors = {}
        if user_input is not None:
            if await _port_is_free(user_input[CONF_PORT]):
                return self.async_create_entry(title="Bluetti LAN", data=user_input)
            errors["base"] = "port_in_use"
        return self._form("user", user_input or {CONF_CLOUD: next(iter(CLOUDS)), CONF_PORT: DEFAULT_PORT}, errors)

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        """Change the port or the cloud server."""
        entry, errors = self._get_reconfigure_entry(), {}
        if user_input is not None:
            # A port that this very integration has open is not free, but all right.
            own = user_input[CONF_PORT] == entry.data[CONF_PORT] and entry.state is ConfigEntryState.LOADED
            if own or await _port_is_free(user_input[CONF_PORT]):
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input, reload_even_if_entry_is_unchanged=not own)
            errors["base"] = "port_in_use"
        return self._form("reconfigure", user_input or entry.data, errors)
