"""Bluetti LAN: BLUETTI power stations connect to Home Assistant, which relays them to the cloud."""
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PORT, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.helpers.storage import Store

from .const import CLOUDS, CONF_CLOUD, DOMAIN, ISSUE_TRACKER
from .registers import CELL_COUNTS, CONTROLS, MODELS, is_writable
from .relay import CLOUD_HOSTS, Cloud, Relay
from .station import Settings, Station

ISSUES = ("unknown_model", "serial_mismatch", "unusable_serial", "unidentified")
PLATFORMS = [Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]


def _store(hass: HomeAssistant) -> Store:
    return Store(hass, 1, f"{DOMAIN}.stations", private=True)


def _checked(saved) -> dict:
    """Take what is usable from the store. It only holds what the stations and the DNS will tell again."""
    def part(name):
        found = saved.get(name) if isinstance(saved, dict) else None
        return found if isinstance(found, dict) else {}

    stations = {}
    for serial, known in part("stations").items():
        if isinstance(known, dict) and (model := known.get("model")) in MODELS.values():
            cells = known.get("cells")
            stations[serial] = {"model": model, "cells": cells if type(cells) is int and cells in CELL_COUNTS else None}
    addresses = {host: address for host, address in part("addresses").items()
                 if host in CLOUD_HOSTS and isinstance(address, str)}
    return {"stations": stations, "addresses": addresses}


@dataclass
class BluettiData:
    """What the platforms share."""

    hass: HomeAssistant
    entry: ConfigEntry
    store: Store
    saved: dict                     # as in the store
    addresses: dict[str, str]       # cloud host -> last good address
    relay: Relay = field(init=False)
    platforms: list = field(default_factory=list)

    @callback
    def subscribe(self, sync):
        """Call `sync` for every station, now and when there is something new about it."""
        self.platforms.append(sync)
        for station in list(self.relay.stations.values()):
            sync(station)
        return lambda: self.platforms.remove(sync)

    @callback
    def update(self, station: Station) -> None:
        """A new station, or its cell count or version became known."""
        self.save()
        _remove_other_forms(self.hass, self.entry, station)  # it may not have been in the store
        if station.firmware:
            registry = dr.async_get(self.hass)
            device = registry.async_get_device_by_identifier((DOMAIN, station.serial), self.entry.entry_id)
            if device and device.sw_version != station.firmware:
                registry.async_update_device(device.id, sw_version=station.firmware)
        if self.entry.state in (ConfigEntryState.UNLOAD_IN_PROGRESS, ConfigEntryState.FAILED_UNLOAD):
            return  # a platform that is gone takes no entities
        for sync in list(self.platforms):
            sync(station)

    @callback
    def save(self) -> None:
        """Keep the stations, so that their entities exist right after a restart, and the cloud addresses."""
        stations = {s.serial: {"model": s.model, "cells": s.cells} for s in self.relay.stations.values()}
        data = {"stations": stations, "addresses": dict(self.addresses)}
        if data != self.saved:
            self.saved = data
            self.entry.async_create_task(self.hass, self.store.async_save(data))

    @callback
    def new_address(self, host: str, address: str) -> None:
        """The cloud has another address now."""
        self.addresses[host] = address
        self.save()

    @callback
    def show_issues(self) -> None:
        """One repair issue for each reason why stations cannot be used."""
        for reason in ISSUES:
            models = sorted({known["model"] or "?" for known in self.relay.rejected.values() if known["reason"] == reason})
            if models:
                ir.async_create_issue(
                    self.hass, DOMAIN, reason, is_fixable=False, learn_more_url=ISSUE_TRACKER,
                    severity=ir.IssueSeverity.WARNING, translation_key=reason,
                    translation_placeholders={"models": ", ".join(models)})
            else:
                ir.async_delete_issue(self.hass, DOMAIN, reason)

    @callback
    def delete_issues(self) -> None:
        """Without the relay nobody knows whether the cause is still there."""
        for reason in ISSUES:
            ir.async_delete_issue(self.hass, DOMAIN, reason)


type BluettiConfigEntry = ConfigEntry[BluettiData]


@callback
def _remove_other_forms(hass: HomeAssistant, entry: BluettiConfigEntry, station: Station) -> None:
    """A control changes its platform when its write or its model gets verified: remove the entity of the former platform."""
    unused = {(c.read_only_platform if is_writable(station, c) else c.platform, f"{station.serial}_{c.key}") for c in CONTROLS}
    registry = er.async_get(hass)
    for known in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (known.domain, known.unique_id) in unused:
            registry.async_remove(known.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> None:
    """Open the port and create the entities of the known stations."""
    store = _store(hass)
    saved = await store.async_load()
    known = _checked(saved)
    data = BluettiData(hass, entry, store, saved, known["addresses"])
    host = CLOUDS[entry.data[CONF_CLOUD]]
    cloud = Cloud(Settings, host, data.addresses.get(host), data.new_address)
    data.relay = relay = Relay(Settings, cloud, data.update, data.show_issues)
    for serial, station in known["stations"].items():
        _remove_other_forms(hass, entry, relay.add(serial, station["model"], station["cells"]))
    entry.async_on_unload(data.delete_issues)
    entry.runtime_data = data
    port = entry.data[CONF_PORT]
    try:
        await relay.start(port)
    except OSError as err:
        await relay.stop()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="port_in_use", translation_placeholders={"port": str(port)}
        ) from err
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await relay.stop()
        raise

    async def stop(_event) -> None:
        await relay.stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))


async def async_unload_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> None:
    """Remove the entities, then close the port. If the first fails, the stations keep their cloud."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.relay.stop()


async def async_remove_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> None:
    """Forget all stations."""
    if data := getattr(entry, "runtime_data", None):  # the unload has failed
        await data.relay.stop()
    await _store(hass).async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: BluettiConfigEntry, device: dr.AnyDeviceEntry
) -> bool:
    """Allow to delete a station that is not connected; it comes back if it connects again."""
    data = getattr(entry, "runtime_data", None)
    if data is None:
        return False
    if not all(data.relay.forget(serial) for domain, serial in device.identifiers if domain == DOMAIN):
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="still_connected")
    data.save()
    return True
