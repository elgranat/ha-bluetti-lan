"""The integration in a real Home Assistant core, with fake stations and a fake cloud on localhost."""
import asyncio
import json
import pathlib
import socket
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "unit"))
from helpers import (  # noqa: E402
    CONNACK, CONNECT, GOLDEN, SERIAL, SERIAL_100, SUBACK, FakeCloud, Fast, closed, echo, event, expect, frames_of, golden_frames,
    login, main_report, p, registers, report, switched, topic, until)

from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.const import EVENT_HOMEASSISTANT_STOP  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.helpers import (  # noqa: E402
    area_registry as ar, device_registry as dr, entity_registry as er, issue_registry as ir)
from homeassistant.helpers.entity import Entity  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from pytest_homeassistant.common import MockConfigEntry, async_capture_events  # noqa: E402
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry  # noqa: E402

DOMAIN = "bluetti_lan"
STORE = f"{DOMAIN}.stations"
BIG, SMALL = "Elite 200 V2", "Elite 100 V2"
SECOND = "9876500001111"  # another Elite 200 V2
HOST = "iotde.bluettipower.com"
STORED = {"stations": {SERIAL: {"model": BIG, "cells": 12}}, "addresses": {}}
# An experimental station: invented, from the values of an Elite 100 V2, so it even reports 16 cells. Its block 2000 is
# shorter, as in a public capture, and leaves out the register of `screen_timeout`.
SERIAL_30 = "1122334455667"
ELITE_30 = {**GOLDEN[SMALL], "serial": SERIAL_30, "text": "EL30V2",
            "blocks": tuple((start, 67 if start == 2000 else size) for start, size in GOLDEN[SMALL]["blocks"])}
STORED_30 = {"stations": {SERIAL_30: {"model": "Elite 30 V2", "cells": 16}}, "addresses": {}}
SETTINGS_30 = {
    ("binary_sensor", "ac_output"), ("binary_sensor", "dc_output"), ("binary_sensor", "eco_dc"), ("binary_sensor", "eco_ac"),
    ("binary_sensor", "power_lifting"), ("sensor", "charging_mode"), ("sensor", "eco_dc_hours"), ("sensor", "eco_dc_power"),
    ("sensor", "eco_ac_hours"), ("sensor", "eco_ac_power"), ("sensor", "screen_timeout")}
SHOWN_30 = SETTINGS_30 | {("binary_sensor", key) for key in ("grid", "cloud", "connection")} | {("sensor", key) for key in (
    "battery_level", "ac_output_power", "dc_output_power", "pv_power", "grid_power", "charging_state", "time_remaining",
    "time_to_full", "grid_voltage", "grid_current", "grid_frequency", "output_voltage", "output_current", "output_frequency",
    "pv_voltage", "pv_current", "wifi_signal", "firmware_arm", "firmware_dsp", "firmware_bms", "firmware_iot", "last_report")}
pytestmark = pytest.mark.usefixtures("socket_enabled")


class Quick(Fast):
    station_silence = 0.6


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir):
    """The automations write their blueprints there; the folder of the tests is read-only."""
    return hass_tmp_config_dir


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def cloud():
    fake = FakeCloud()
    await fake.start()

    def create(settings, host, address, on_address):
        fake.host, fake.address, fake.on_address = host, address, on_address
        return fake
    with patch(f"custom_components.{DOMAIN}.Cloud", create), patch(f"custom_components.{DOMAIN}.Settings", Fast):
        yield fake
    await fake.close()


def new_entry(hass, port):
    entry = MockConfigEntry(domain=DOMAIN, title="Bluetti LAN", data={"port": port, "cloud": "iotde"})
    entry.add_to_hass(hass)
    return entry


def stored(data):
    return {"version": 1, "key": STORE, "data": data}


@pytest.fixture
async def entry(hass, cloud, port):
    entry = new_entry(hass, port)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.fixture
async def connect(port):
    writers = []

    async def open_station(model=BIG, frames=None, serial=None):
        golden = {**(ELITE_30 if model == "EL30V2" else GOLDEN[model]), **({"serial": serial} if serial else {})}
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writers.append(writer)
        writer.write(login(topic(serial=golden["serial"], model=model), model))
        await expect(reader, CONNACK + SUBACK * 2)
        writer.write(b"".join(frames_of(golden, model) if frames is None else frames))
        return reader, writer
    yield open_station
    for writer in writers:
        writer.close()


def state(hass, platform, key, serial=SERIAL):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{serial}_{key}")
    found = hass.states.get(entity_id) if entity_id else None
    return found.state if found else None


async def shows(hass, platform, key, value, serial=SERIAL):
    try:
        await until(lambda: state(hass, platform, key, serial) == value)
    except TimeoutError:
        pytest.fail(f"{key} is {state(hass, platform, key, serial)}, not {value}")


def entity(hass, platform, key, serial=SERIAL):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{serial}_{key}")


def set_value(hass, key, value):
    return hass.services.async_call(
        "number", "set_value", {"entity_id": entity(hass, "number", key), "value": value}, blocking=True)


def switch(hass, service, key="dc_output", serial=SERIAL):
    return hass.services.async_call("switch", service, {"entity_id": entity(hass, "switch", key, serial)}, blocking=True)


async def fails(call, reason):
    with pytest.raises(HomeAssistantError) as caught:
        await call
    assert (caught.value.translation_domain, caught.value.translation_key) == (DOMAIN, reason)


async def alarms(hass, **triggers):
    """Automations as a user makes them; returns the events they fire."""
    fired = async_capture_events(hass, "alarm")
    assert await async_setup_component(hass, "automation", {"automation": [
        {"alias": name, "triggers": trigger, "actions": {"event": "alarm", "event_data": {"name": name}}}
        for name, trigger in triggers.items()]})
    await hass.async_block_till_done()
    return lambda: [event.data["name"] for event in fired]


async def test_flow(hass, cloud, port):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM and not result["errors"]
    assert result["data_schema"]({}) == {"port": 18760, "cloud": "iotde"}
    with socket.create_server(("0.0.0.0", port)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"port": port, "cloud": "iotus"})
        assert result["errors"] == {"base": "port_in_use"}
        assert result["data_schema"]({}) == {"port": port, "cloud": "iotus"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"port": port, "cloud": "iotus"})
    assert result["type"] is FlowResultType.CREATE_ENTRY and result["data"] == {"port": port, "cloud": "iotus"}
    await hass.async_block_till_done()
    assert (cloud.host, cloud.address) == ("iotus.bluettipower.com", None)
    second = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert second["reason"] == "single_instance_allowed"
    assert await hass.config_entries.async_unload(result["result"].entry_id)


async def test_the_port_check_takes_no_connection(hass, cloud, port):
    """A station that gets through to it would wait there for nothing."""
    create, checked = hass.loop.create_server, []

    async def create_server(*args, **options):
        server = await create(*args, **options)
        if not checked:  # the check comes first, then the relay itself
            checked.append(True)
            with pytest.raises(ConnectionRefusedError):
                await asyncio.open_connection("127.0.0.1", port)
        return server
    with patch.object(hass.loop, "create_server", create_server):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}, data={"port": port, "cloud": "iotde"})
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY and checked
    assert await hass.config_entries.async_unload(result["result"].entry_id)


async def reconfigure(hass, entry, **data):
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**entry.data, **data})
    await hass.async_block_till_done()
    return result


async def test_reconfigure_with_a_live_connection(hass, entry, cloud, connect):
    reader, writer = await connect()
    await shows(hass, "sensor", "battery_level", "100")
    # Nothing changed: the station does not notice.
    result = await reconfigure(hass, entry)
    assert (result["reason"], result["translation_domain"]) == ("reconfigure_successful", "homeassistant")
    writer.write(event("soc=99"))
    await shows(hass, "sensor", "battery_level", "99")
    # Another cloud server on the same port.
    assert (await reconfigure(hass, entry, cloud="iot"))["reason"] == "reconfigure_successful"
    assert await closed(reader)
    assert entry.state is ConfigEntryState.LOADED and cloud.host == "iot.bluettipower.com"
    assert state(hass, "sensor", "battery_level") == "unavailable"
    # Another port.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        new = s.getsockname()[1]
    assert (await reconfigure(hass, entry, port=new))["reason"] == "reconfigure_successful"
    assert entry.state is ConfigEntryState.LOADED and entry.runtime_data.relay.port == new
    assert entry.data == {"port": new, "cloud": "iot"}


async def test_port_in_use_is_retried(hass, cloud, port):
    entry = new_entry(hass, port)
    with socket.create_server(("0.0.0.0", port)):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY and str(port) in entry.reason
        # The present port is not ours: no "success" as long as somebody else has it.
        assert (await reconfigure(hass, entry))["errors"] == {"base": "port_in_use"}
    assert (await reconfigure(hass, entry))["reason"] == "reconfigure_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_devices_and_all_platforms(hass, entry, connect, caplog):
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    await connect(BIG)
    await connect(SMALL)
    await shows(hass, "sensor", "cell_12", "3328")
    await shows(hass, "sensor", "cell_16", "3420", SERIAL_100)
    await hass.async_block_till_done()
    devices = {d.serial_number: d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)}
    assert {serial: (d.name, d.model, d.sw_version, d.identifiers) for serial, d in devices.items()} == {
        SERIAL: ("Elite 200 V2 0123", BIG, "2185.11", {(DOMAIN, SERIAL)}),
        SERIAL_100: ("Elite 100 V2 4321", SMALL, "2186.18", {(DOMAIN, SERIAL_100)})}
    for (platform, key), value in {
            ("sensor", "battery_level"): "100", ("sensor", "grid_voltage"): "234.2", ("sensor", "ac_output_energy"): "100.3",
            ("sensor", "battery_temperature"): "32", ("sensor", "time_remaining"): "unknown", ("sensor", "time_to_full"): "unknown",
            ("sensor", "inverter_state"): "grid", ("sensor", "schedule_slot_1"): "00:00-00:00", ("sensor", "firmware_iot"): "8024.14",
            ("sensor", "charging_state"): "idle", ("select", "charging_mode"): "silent", ("number", "soc_high"): "80",
            ("sensor", "wifi_signal"): "-67", ("binary_sensor", "grid"): "on", ("switch", "ac_output"): "on",
            ("binary_sensor", "cloud"): "on", ("binary_sensor", "connection"): "on", ("binary_sensor", "pv_input"): "off",
            ("binary_sensor", "station_problem"): "off", ("switch", "dc_output"): "off", ("select", "work_mode"): "backup"}.items():
        assert state(hass, platform, key) == value, key
    assert state(hass, "sensor", "last_report").startswith("20")
    assert state(hass, "sensor", "cell_13") is None
    # Every row of the table became exactly one entity, and nothing unverified can be controlled.
    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for serial, cells in ((SERIAL, 12), (SERIAL_100, 16)):
        count = len(registers.READINGS) + len(registers.cell_readings(cells)) + len(registers.CONTROLS)
        assert len([e for e in entries if e.unique_id.startswith(serial)]) == count
    assert {e.unique_id.split("_", 1)[1] for e in entries if e.domain in ("switch", "select", "number")} == {
        control.key for control in registers.CONTROLS}
    # With a category the voice assistants would silently not get them.
    assert {e.unique_id.split("_", 1)[1] for e in entries if e.domain in ("switch", "select", "number")
            and e.entity_category is None} == {"ac_output", "dc_output", "work_mode"}
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")], caplog.text
    assert SERIAL not in "".join(r.getMessage() for r in caplog.records if r.name.startswith("custom_components"))


async def test_two_stations_of_one_model(hass, entry, connect, caplog):
    other, _ = await connect(serial=SECOND)
    await shows(hass, "switch", "dc_output", "off", SECOND)
    reader, _ = await connect()
    await shows(hass, "switch", "dc_output", "off")
    # The order of arrival does not matter: names and ids carry the last digits of the serial.
    for serial, end in ((SERIAL, "0123"), (SECOND, "1111")):
        entity_id = entity(hass, "switch", "dc_output", serial)
        assert entity_id == f"switch.elite_200_v2_{end}_dc_output"
        assert hass.states.get(entity_id).name == f"Elite 200 V2 {end} DC output"
    call = hass.async_create_task(switch(hass, "turn_on", serial=SECOND))
    await expect(other, p.write_command(topic(serial=SECOND), 2012, 1))
    await fails(call, "unconfirmed")
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(reader.read(1), 0.1)
    assert [r.getMessage()[:17] for r in caplog.records if "was not confirmed" in r.getMessage()] == ["Elite 200 V2 1111"]


def entities_of(hass, entry, serial):
    """Return {(platform, key): registry entry} of one station."""
    return {(e.domain, e.unique_id.split("_", 1)[1]): e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if e.unique_id.startswith(serial)}


async def test_an_experimental_station_is_only_read(hass, entry, connect, hass_storage, hass_client, caplog):
    await connect("EL30V2")
    await shows(hass, "sensor", "wifi_signal", "-66", SERIAL_30)
    await until(lambda: 13727 in entry.runtime_data.relay.stations[SERIAL_30].blocks)  # the last one
    await hass.async_block_till_done()
    found = entities_of(hass, entry, SERIAL_30)
    assert found.keys() == SHOWN_30 and len(found) == 36
    assert {key for key, known in found.items() if known.disabled_by} == {("sensor", "last_report")}
    assert all(found[key].entity_category == "diagnostic" for key in SETTINGS_30)
    for (platform, key), value in {
            ("sensor", "battery_level"): "100", ("sensor", "ac_output_power"): "123", ("sensor", "grid_voltage"): "231.0",
            ("binary_sensor", "grid"): "on", ("binary_sensor", "connection"): "on", ("binary_sensor", "ac_output"): "on",
            ("binary_sensor", "eco_ac"): "off", ("sensor", "charging_mode"): "standard", ("sensor", "eco_dc_hours"): "4",
            ("sensor", "eco_ac_power"): "10", ("sensor", "screen_timeout"): "unavailable"}.items():
        assert state(hass, platform, key, SERIAL_30) == value, key
    # Only the device page says that the model is experimental.
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL_30), entry.entry_id)
    assert (device.name, device.model) == ("Elite 30 V2 5667", "Elite 30 V2 (experimental)")
    assert hass_storage[STORE]["data"] == STORED_30
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert [(s["model"], s["cells"]) for s in data["stations"]] == [("Elite 30 V2", 16)]
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")], caplog.text


async def test_an_experimental_station_is_restored(hass, cloud, port, connect, hass_storage):
    hass_storage[STORE] = stored(STORED_30)
    entry = new_entry(hass, port)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entities_of(hass, entry, SERIAL_30).keys() == SHOWN_30
    assert state(hass, "sensor", "battery_level", SERIAL_30) == "unavailable"
    await connect("EL30V2")
    await shows(hass, "sensor", "battery_level", "100", SERIAL_30)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("in_store", [True, False])
async def test_the_forms_of_a_control_are_decided_for_each_station(hass, cloud, port, connect, hass_storage, in_store):
    """Without the store the entries of a station stay as they are until it reports."""
    if in_store:
        hass_storage[STORE] = stored({"stations": {**STORED["stations"], **STORED_30["stations"]}, "addresses": {}})
    entry = new_entry(hass, port)
    registry = er.async_get(hass)
    area = ar.async_get(hass).async_create("Cellar")

    def add(platform, key, serial):
        return registry.async_get_or_create(platform, DOMAIN, f"{serial}_{key}", config_entry=entry).entity_id
    settings = {add(platform, key, SERIAL_30) for platform, key in SETTINGS_30}
    for entity_id in settings:
        registry.async_update_entity(entity_id, name=f"My {entity_id}", area_id=area.id)
    disabled = entity(hass, "sensor", "eco_ac_power", SERIAL_30)
    registry.async_update_entity(disabled, disabled_by=er.RegistryEntryDisabler.USER)
    others = [add("switch", "ac_output", SERIAL_30), add("number", "soc_low", SERIAL_30),   # writable, experimental
              add("binary_sensor", "ac_output", SERIAL), add("sensor", "soc_low", SERIAL)]  # read-only, tested

    def check():
        for entity_id in settings:
            known = registry.async_get(entity_id)
            assert (known.name, known.area_id) == (f"My {entity_id}", area.id)
            assert known.disabled_by == (er.RegistryEntryDisabler.USER if entity_id == disabled else None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    check()
    assert [bool(registry.async_get(entity_id)) for entity_id in others] == [not in_store] * 4
    await connect("EL30V2")
    await shows(hass, "sensor", "battery_level", "100", SERIAL_30)
    assert [bool(registry.async_get(entity_id)) for entity_id in others] == [False, False, not in_store, not in_store]
    await connect()
    await shows(hass, "switch", "ac_output", "on")
    assert not any(registry.async_get(entity_id) for entity_id in others)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    check()
    assert entities_of(hass, entry, SERIAL_30).keys() == SHOWN_30
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_station_stored_under_a_tested_name_loses_its_controls(hass, cloud, port, connect, hass_storage):
    hass_storage[STORE] = stored({"stations": {SERIAL_30: {"model": SMALL, "cells": 16}}, "addresses": {}})
    entry = new_entry(hass, port)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert ("switch", "ac_output") in entities_of(hass, entry, SERIAL_30)
    await connect("EL30V2")
    await shows(hass, "binary_sensor", "ac_output", "on", SERIAL_30)
    await hass.async_block_till_done()
    found = entities_of(hass, entry, SERIAL_30)
    # The other readings of the tested model stay until the owner deletes the device.
    assert SHOWN_30 <= found.keys() and not {key for key in found if key[0] in ("switch", "select", "number")}
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL_30), entry.entry_id)
    assert (device.name, device.model) == ("Elite 30 V2 5667", "Elite 30 V2 (experimental)")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass_storage[STORE]["data"]["stations"][SERIAL_30]["model"] == "Elite 30 V2"


async def test_a_model_that_is_no_longer_experimental_gets_its_controls(hass, entry, connect):
    await connect("EL30V2")
    await shows(hass, "binary_sensor", "ac_output", "on", SERIAL_30)
    await until(lambda: entry.runtime_data.relay.stations[SERIAL_30].cells)
    await hass.async_block_till_done()
    with patch(f"custom_components.{DOMAIN}.station.EXPERIMENTAL", frozenset()):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        found = entities_of(hass, entry, SERIAL_30).keys()
        assert not found & SETTINGS_30 and {(c.platform, c.key) for c in registers.CONTROLS} <= found
        await connect("EL30V2")
        await shows(hass, "switch", "ac_output", "on", SERIAL_30)
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_an_experimental_station_beside_a_tested_one(hass, entry, connect):
    await connect("EL30V2")
    await shows(hass, "sensor", "battery_level", "100", SERIAL_30)
    reader, writer = await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    await hass.async_block_till_done()
    assert entities_of(hass, entry, SERIAL_30).keys() == SHOWN_30
    found = entities_of(hass, entry, SERIAL)
    assert len(found) == len(registers.READINGS) + len(registers.cell_readings(12)) + len(registers.CONTROLS)
    controls = {key for key in found if key[0] in ("switch", "select", "number")}
    assert controls == {(c.platform, c.key) for c in registers.CONTROLS} and len(controls) == 14
    call = hass.async_create_task(switch(hass, "turn_on"))
    await expect(reader, p.write_command(topic(), 2012, 1))
    writer.write(switched(2012, 1))
    await call
    assert state(hass, "switch", "dc_output") == "on"


async def test_every_control_works_once_it_is_verified(hass, cloud, port, connect, hass_storage, caplog):
    """Also: the read-only entity of the former platform disappears."""
    entry = new_entry(hass, port)
    hass_storage[STORE] = stored(STORED)
    old = er.async_get(hass).async_get_or_create("sensor", DOMAIN, f"{SERIAL}_soc_low", config_entry=entry)
    for control in registers.CONTROLS:
        object.__setattr__(control, "was", control.verified)
        object.__setattr__(control, "verified", True)
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert er.async_get(hass).async_get(old.entity_id) is None
        reader, writer = await connect()
        await shows(hass, "number", "soc_low", "20")
        for domain, service, key, data, reg, value in (
                ("switch", "turn_off", "ac_output", {}, 2011, 0), ("switch", "turn_on", "eco_ac", {}, 2017, 1),
                ("select", "select_option", "charging_mode", {"option": "turbo"}, 2020, 2),
                ("select", "select_option", "eco_dc_hours", {"option": "2"}, 2015, 2),
                ("select", "select_option", "screen_timeout", {"option": "never"}, 2067, 5),
                ("number", "set_value", "soc_low", {"value": 30}, 2022, 30),
                ("number", "set_value", "eco_ac_power", {"value": 40}, 2019, 40)):
            call = hass.async_create_task(hass.services.async_call(
                domain, service, {"entity_id": entity(hass, domain, key), **data}, blocking=True))
            await expect(reader, p.write_command(topic(), reg, value))
            writer.write(switched(reg, value) if reg == 2011 else echo(reg, value))
            await call
        await shows(hass, "number", "soc_low", "30")
        await fails(set_value(hass, "soc_low", 80), "soc_order")
        await fails(set_value(hass, "soc_low", 30.5), "refused")
        # An option of the app alone: shown, not selectable.
        await asyncio.sleep(0.35)
        writer.write(report(2020, [4]))
        await shows(hass, "select", "charging_mode", "custom")
        assert "custom" in hass.states.get(entity(hass, "select", "charging_mode")).attributes["options"]
        await fails(hass.services.async_call("select", "select_option", {
            "entity_id": entity(hass, "select", "charging_mode"), "option": "custom"}, blocking=True), "refused")
        writer.write(report(2020, [1]) + report(2017, [404]))
        await shows(hass, "select", "charging_mode", "silent")
        assert "custom" not in hass.states.get(entity(hass, "select", "charging_mode")).attributes["options"]
        await shows(hass, "switch", "eco_ac", "unknown")
        await fails(switch(hass, "turn_on", "eco_ac"), "unsupported")
        await connect(frames=[main_report()])
        await until(lambda: entry.runtime_data.relay.stations[SERIAL].fresh)
        await fails(set_value(hass, "soc_low", 35), "not_ready")
        # Refused before it reached the station object: nobody is told about a value that nobody has entered.
        assert "is not allowed" not in caplog.text
        assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        for control in registers.CONTROLS:
            object.__setattr__(control, "verified", control.was)


async def test_commands_and_their_errors(hass, entry, connect):
    reader, writer = await connect()
    await shows(hass, "switch", "dc_output", "off")

    call = hass.async_create_task(switch(hass, "turn_on"))
    await expect(reader, p.write_command(topic(), 2012, 1))
    assert state(hass, "switch", "dc_output") == "off"  # never an assumed state
    await fails(switch(hass, "turn_on"), "busy")
    writer.write(echo(2012, 1) + event("dc_sw=1"))
    await call
    assert state(hass, "switch", "dc_output") == "on"
    call = hass.async_create_task(hass.services.async_call("select", "select_option", {
        "entity_id": entity(hass, "select", "work_mode"), "option": "self_use"}, blocking=True))
    await expect(reader, p.write_command(topic(), 2005, 2))
    with pytest.raises(HomeAssistantError) as caught:
        await call
    assert caught.value.translation_key == "unconfirmed" and "may still have been carried out" in str(caught.value)
    await until(lambda: not entry.runtime_data.relay.sessions)
    await fails(switch(hass, "turn_off"), "offline")


async def test_a_reload_during_a_command_does_not_say_that_it_was_not_sent(hass, entry, connect):
    reader, _ = await connect()
    await shows(hass, "switch", "dc_output", "off")
    call = hass.async_create_task(switch(hass, "turn_on"))
    await expect(reader, p.write_command(topic(), 2012, 1))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await fails(call, "unconfirmed")


async def test_time_remaining_raises_no_alarm_when_the_grid_returns(hass, entry, connect):
    _, writer = await connect(frames=golden_frames(BIG, r103=2, r104=300, r124=0))
    await shows(hass, "sensor", "time_remaining", "300")
    fired = await alarms(hass, low={
        "trigger": "numeric_state", "entity_id": entity(hass, "sensor", "time_remaining"), "below": 15})
    for idle in (0, 3984, 5994):
        writer.write(event("grid_sw=1") + b"".join(golden_frames(BIG, r104=idle)))  # the event comes at once
        await shows(hass, "sensor", "time_remaining", "unknown")
        writer.write(event("grid_sw=0") + b"".join(golden_frames(BIG, r103=2, r104=300, r124=0)))
        await shows(hass, "sensor", "time_remaining", "300")
    for minutes in (120, 14, 3):  # after a real discharge it is charged first, and 104 counts down to "full"
        writer.write(event("grid_sw=1") + b"".join(golden_frames(BIG, r103=1, r104=minutes)))
        await shows(hass, "sensor", "time_to_full", str(minutes))
        assert state(hass, "sensor", "time_remaining") == "unknown"
    await hass.async_block_till_done()
    assert fired() == []
    writer.write(event("grid_sw=0") + b"".join(golden_frames(BIG, r103=2, r104=14, r124=0)))
    await shows(hass, "sensor", "time_remaining", "14")
    await hass.async_block_till_done()
    assert fired() == ["low"]


async def test_state_is_written_only_when_it_changes(hass, entry, connect):
    _, writer = await connect()
    await shows(hass, "sensor", "wifi_signal", "-67")
    await hass.async_block_till_done()
    written = []
    original = Entity.async_write_ha_state

    def write(self):
        written.append(self.entity_id)
        original(self)
    with patch.object(Entity, "async_write_ha_state", write):
        writer.write(b"".join(golden_frames(BIG)) + b"".join(golden_frames(BIG, r102=99)))
        await shows(hass, "sensor", "battery_level", "99")
        await asyncio.sleep(0.1)
        await hass.async_block_till_done()
    assert set(written) == {entity(hass, "sensor", "battery_level")} and len(written) == 1


async def test_restore_after_restart_and_unavailability(hass, cloud, port, connect, hass_storage):
    hass_storage[STORE] = stored(STORED)
    entry = new_entry(hass, port)
    with patch(f"custom_components.{DOMAIN}.Settings", Quick):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "sensor", "battery_level") == "unavailable"
    assert state(hass, "sensor", "cell_voltage_min") == "unavailable"
    assert state(hass, "binary_sensor", "connection") == "unknown"
    await shows(hass, "binary_sensor", "connection", "off")  # nobody came
    _, writer = await connect()
    await shows(hass, "sensor", "battery_level", "100")
    await shows(hass, "binary_sensor", "connection", "on")
    writer.close()
    await shows(hass, "sensor", "battery_level", "unavailable")
    await shows(hass, "binary_sensor", "connection", "off")
    await connect()
    await shows(hass, "sensor", "battery_level", "100")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_the_version_of_a_known_station_follows_its_reports(hass, cloud, port, connect, hass_storage):
    hass_storage[STORE] = stored(STORED)
    entry = new_entry(hass, port)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def version():
        return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id).sw_version
    assert version() is None  # it is not in the store
    _, writer = await connect()
    await until(lambda: version() == "2185.11")
    writer.write(b"".join(golden_frames(BIG, r1114=GOLDEN[BIG]["regs"][1114] + 1)))  # after a firmware update
    await until(lambda: version() == "2185.12")
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("data", [
    [SERIAL], {}, {"stations": [SERIAL], "addresses": [HOST]}, {"stations": None, "addresses": {HOST: 5}},
    *({"stations": {SERIAL: station}} for station in (
        None, [], {"model": BIG}, {"model": [BIG]}, {"model": "AC300", "cells": 12}, *(
            {"model": BIG, "cells": cells} for cells in (13, "12", 12.0, [12]))))])
async def test_a_damaged_store_is_repaired(hass, cloud, port, connect, hass_storage, caplog, data):
    hass_storage[STORE] = stored(data)
    entry = new_entry(hass, port)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entity(hass, "sensor", "cell_voltage_min") is None and cloud.address is None
    await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    await hass.async_block_till_done()
    assert entity(hass, "sensor", "cell_13") is None
    assert hass_storage[STORE]["data"] == STORED
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")], caplog.text
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_the_last_good_cloud_address_is_kept_for_each_server(hass, entry, cloud, connect, hass_storage):
    await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    cloud.on_address(HOST, "47.0.0.1")
    await hass.async_block_till_done()
    assert hass_storage[STORE]["data"] == {**STORED, "addresses": {HOST: "47.0.0.1"}}
    await reconfigure(hass, entry, cloud="iotus")
    assert (cloud.host, cloud.address) == ("iotus.bluettipower.com", None)
    cloud.on_address("iotus.bluettipower.com", "47.0.0.2")
    await reconfigure(hass, entry, cloud="iotde")
    assert (cloud.host, cloud.address) == (HOST, "47.0.0.1")
    assert hass_storage[STORE]["data"] == {**STORED, "addresses": {HOST: "47.0.0.1", "iotus.bluettipower.com": "47.0.0.2"}}


async def test_the_real_cloud_link(hass, port, connect, hass_client):
    """Without the fake class: address lookup, storage and use of the stored address after a restart."""
    fake, original, found = FakeCloud(), asyncio.open_connection, "47.0.0.1"
    await fake.start()

    async def dial(host, port):
        if host != "127.0.0.1":
            assert (host, port) == ("47.0.0.1", 18760)
            port = fake.port
        return await original("127.0.0.1", port)
    entry = new_entry(hass, port)
    with patch.object(asyncio, "open_connection", dial), patch(f"custom_components.{DOMAIN}.Settings", Fast), \
            patch(f"custom_components.{DOMAIN}.relay.query_public_dns", lambda name, server: found):
        assert await hass.config_entries.async_setup(entry.entry_id)
        for source in ("lookup", "stored"):
            await connect()
            await shows(hass, "binary_sensor", "cloud", "on")
            data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
            assert (data["cloud"]["host"], data["cloud"]["address"], data["cloud"]["source"]) == (HOST, "47.0.0.1", source)
            assert (data["cloud"]["lookup_age"] is None) == (source == "stored")
            found = None  # the DNS does not answer after the restart
            assert await hass.config_entries.async_reload(entry.entry_id)
        assert await hass.config_entries.async_unload(entry.entry_id)
    await fake.close()


async def test_the_former_form_of_a_control_disappears_without_the_store(hass, cloud, port, connect):
    entry = new_entry(hass, port)
    registry = er.async_get(hass)
    old, kept = (registry.async_get_or_create("binary_sensor", DOMAIN, f"{SERIAL}_{key}", config_entry=entry)
                 for key in ("dc_output", "grid"))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await connect()
    await shows(hass, "switch", "dc_output", "off")
    assert registry.async_get(old.entity_id) is None and registry.async_get(kept.entity_id)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_reload_is_no_loss_of_the_station_or_the_cloud(hass, entry, connect):
    await connect()
    await shows(hass, "binary_sensor", "connection", "on")
    await shows(hass, "binary_sensor", "cloud", "on")
    fired = await alarms(hass, **{key: {
        "trigger": "state", "entity_id": entity(hass, "binary_sensor", key), "to": "off"} for key in ("connection", "cloud")})
    with patch(f"custom_components.{DOMAIN}.Settings", Quick):
        assert await hass.config_entries.async_reload(entry.entry_id)
    assert state(hass, "binary_sensor", "connection") == "unknown"
    _, writer = await connect()
    await shows(hass, "binary_sensor", "connection", "on")
    await shows(hass, "binary_sensor", "cloud", "on")
    await hass.async_block_till_done()
    assert fired() == []
    writer.close()
    await shows(hass, "binary_sensor", "connection", "off")
    await hass.async_block_till_done()
    assert fired() == ["connection"]  # of the cloud nobody has heard anything else


async def test_the_cloud_is_lost_and_back_only_when_it_is(hass, entry, cloud, connect):
    """The relay itself sends the station away when the cloud is back, and a router that restarts takes both away."""
    async def reconnect(mode, writer=None):
        cloud.mode = mode
        if writer:
            writer.close()
        await until(lambda: not entry.runtime_data.relay.sessions, 5)
        await hass.async_block_till_done()
        _, writer = await connect()
        await hass.async_block_till_done()
        return writer
    _, writer = await connect()
    await shows(hass, "binary_sensor", "cloud", "on")
    fired = await alarms(hass, **{name: {
        "trigger": "state", "entity_id": entity(hass, "binary_sensor", "cloud"), "from": old, "to": new}
        for name, old, new in (("lost", "on", "off"), ("back", "off", "on"))})
    writer = await reconnect("ok", writer)  # a weak Wi-Fi
    assert fired() == [] and state(hass, "binary_sensor", "cloud") == "on"
    await reconnect("refuse", writer)       # the router restarts: the station is there before the internet
    await shows(hass, "binary_sensor", "cloud", "off")
    await reconnect("silent")               # a cloud that takes connections but does not answer is not back
    assert fired() == ["lost"] and state(hass, "binary_sensor", "cloud") == "off"
    await reconnect("ok")
    await shows(hass, "binary_sensor", "cloud", "on")
    await hass.async_block_till_done()
    assert fired() == ["lost", "back"]


async def test_reload_unload_and_stop_with_a_live_connection(hass, entry, connect, hass_storage):
    reader, _ = await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    assert hass_storage[STORE]["data"] == STORED
    async with asyncio.timeout(5):
        assert await hass.config_entries.async_reload(entry.entry_id)
    assert await closed(reader)
    assert state(hass, "sensor", "cell_voltage_min") == "unavailable"
    reader, _ = await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    relay = entry.runtime_data.relay
    async with asyncio.timeout(5):
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()
    assert await closed(reader) and not relay.sessions
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_a_failed_unload_leaves_the_stations_their_connection(hass, entry, connect):
    reader, writer = await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    relay = entry.runtime_data.relay
    with patch.object(hass.config_entries, "async_unload_platforms", return_value=False):
        assert not await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    assert relay.sessions and not relay.stopping
    writer.write(switched(2011, 0))
    await shows(hass, "switch", "ac_output", "off")
    await connect("EL30V2")  # a new station is served, but gets no entities any more
    await until(lambda: SERIAL_30 in relay.stations)
    await hass.async_block_till_done()
    assert not entities_of(hass, entry, SERIAL_30)
    await relay.stop()


def failing(hass, name):
    """One platform cannot be unloaded, the others really are."""
    real = hass.config_entries.async_forward_entry_unload

    async def forward(entry, platform):
        return False if platform == name else await real(entry, platform)
    return patch.object(hass.config_entries, "async_forward_entry_unload", forward)


def switch_id(hass):
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{SERIAL}_ac_output")


async def test_controls_are_back_when_the_main_report_has_corrected_the_model(hass, entry, connect, port):
    _, writer = await connect()
    await until(lambda: state(hass, "switch", "ac_output") in ("on", "off"))
    relay = entry.runtime_data.relay
    writer.close()
    await until(lambda: relay.stations[SERIAL].session is None)
    # A client that knows only the serial names an experimental model and sends one event.
    reader, other = await asyncio.open_connection("127.0.0.1", port, local_addr=("127.0.0.2", 0))
    other.write(login(topic(model="EL30V2"), "EL30V2"))
    await expect(reader, CONNACK + SUBACK * 2)
    other.write(event("ac_sw=1"))
    await until(lambda: switch_id(hass) is None)  # one event of a client with only the serial: the controls are gone
    removed = True
    other.close()
    await connect()
    try:
        await until(lambda: not relay.stations[SERIAL].experimental)
    except TimeoutError:
        pytest.fail(f"switch removed by the client: {removed}; the station stays experimental")
    await hass.async_block_till_done()
    now = switch_id(hass) is not None
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert now, f"switch removed by the client: {removed}; not back after the main report; after a reload: {switch_id(hass) is not None}"


async def test_after_a_failed_unload_and_removal_the_integration_can_be_added_again(hass, entry, connect, port):
    await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    relay = entry.runtime_data.relay
    with failing(hass, "switch"):
        assert not await hass.config_entries.async_unload(entry.entry_id)
    assert (await hass.config_entries.async_remove(entry.entry_id))["require_restart"]
    try:
        flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"cloud": "iotde", "port": port})
        assert done["type"] is FlowResultType.CREATE_ENTRY, f"{done.get('errors')}, sessions {len(relay.sessions)}"
    finally:
        await relay.stop()
        for left in hass.config_entries.async_entries(DOMAIN):
            if left.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(left.entry_id)


async def test_after_the_removal_nothing_is_stored_again(hass, entry, connect, hass_storage):
    await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    relay = entry.runtime_data.relay
    with failing(hass, "switch"):
        assert not await hass.config_entries.async_unload(entry.entry_id)
    await hass.config_entries.async_remove(entry.entry_id)
    assert STORE not in hass_storage
    try:
        await connect("EL30V2")
        await until(lambda: SERIAL_30 in relay.stations)
    except OSError:
        pass  # the port is closed
    await hass.async_block_till_done()
    await relay.stop()
    assert STORE not in hass_storage, f"stored again: {len(hass_storage[STORE]['data']['stations'])} serials"


async def test_one_platform_fails_the_rest_goes_on_and_a_stop_ends_it(hass, entry, connect, caplog):
    reader, writer = await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    relay = entry.runtime_data.relay
    with failing(hass, "switch"):
        assert not await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    assert hasattr(entry, "runtime_data")
    assert state(hass, "sensor", "cell_voltage_min") == "unavailable"
    writer.write(switched(2011, 0))
    await shows(hass, "switch", "ac_output", "off")
    call = hass.async_create_task(
        hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True))
    await expect(reader, p.write_command(topic(), 2011, 1))
    writer.write(switched(2011, 1))
    await call
    await connect("EL30V2")
    await until(lambda: SERIAL_30 in relay.stations and relay.stations[SERIAL_30].firmware)
    await hass.async_block_till_done()
    assert not entities_of(hass, entry, SERIAL_30)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await until(lambda: relay.stopping and not relay.sessions)
    bad = [r.getMessage() for r in caplog.records if r.levelname in ("ERROR", "CRITICAL") and "unloading entry" not in r.getMessage()]
    assert not bad, bad


async def test_a_new_station_between_the_platforms_and_the_relay_is_there_after_the_reload(hass, entry, connect, caplog):
    await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    relay = entry.runtime_data.relay
    stop, states = relay.stop, []

    async def late():
        states.append(entry.state)
        await connect("EL30V2")
        await until(lambda: SERIAL_30 in relay.stations and relay.stations[SERIAL_30].firmware)
        await stop()
    relay.stop = late
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert states == [ConfigEntryState.UNLOAD_IN_PROGRESS] and entry.state is ConfigEntryState.LOADED
    assert SERIAL_30 in entry.runtime_data.relay.stations and entities_of(hass, entry, SERIAL_30)
    bad = [r.getMessage() for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")]
    assert not bad, bad


def errors(caplog):
    return [r.getMessage()[:230] for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")]


def ids(hass, entry):
    return {(e.domain, e.unique_id) for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


async def flip(hass, entry, connect, port):
    """The station works and leaves; a client with only its serial names an experimental model; the station comes back."""
    _, writer = await connect()
    await until(lambda: state(hass, "switch", "ac_output") in ("on", "off"))
    await hass.async_block_till_done()
    before = ids(hass, entry)
    relay = entry.runtime_data.relay
    writer.close()
    await until(lambda: relay.stations[SERIAL].session is None)
    reader, other = await asyncio.open_connection("127.0.0.1", port, local_addr=("127.0.0.2", 0))
    other.write(login(topic(model="EL30V2"), "EL30V2"))
    await expect(reader, CONNACK + SUBACK * 2)
    other.write(event("ac_sw=1"))
    await until(lambda: switch_id(hass) is None)
    other.close()
    await connect()
    await until(lambda: not relay.stations[SERIAL].experimental)
    await hass.async_block_till_done()
    return before


async def test_flip_and_back_logs_no_errors(hass, entry, connect, port, caplog):
    await flip(hass, entry, connect, port)
    found = errors(caplog)
    assert not found, f"{len(found)} errors, the first: {found[0]}"


async def test_flip_and_back_all_entities_are_there_and_work(hass, entry, connect, port):
    before = await flip(hass, entry, connect, port)
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    after = ids(hass, entry)
    assert before == after, (sorted(before - after)[:5], sorted(after - before)[:5])
    gone = [e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if e.disabled_by is None and hass.states.get(e.entity_id) is None]
    assert not gone, gone[:5]


async def test_removal_while_the_port_is_taken(hass, entry, port, caplog):
    """runtime_data is there although the setup has failed, so the relay is stopped a second time."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    server = await asyncio.start_server(lambda r, w: w.close(), "0.0.0.0", port)
    try:
        await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        had_data = hasattr(entry, "runtime_data")
        done = await hass.config_entries.async_remove(entry.entry_id)
    finally:
        server.close()
    assert not done["require_restart"] and not hass.config_entries.async_entries(DOMAIN)
    bad = errors(caplog)
    assert not bad, (had_data, bad[:3])


async def test_removal_of_a_station_and_of_the_entry(hass, entry, connect, hass_storage, hass_ws_client):
    entry.runtime_data.relay.s = Quick
    assert await async_setup_component(hass, "config", {})
    _, writer = await connect()
    await shows(hass, "sensor", "cell_voltage_min", "3328")
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    client = await hass_ws_client(hass)
    response = await client.remove_device(device.id)
    assert not response["success"] and response["error"]["translation_key"] == "still_connected"
    writer.close()
    await shows(hass, "binary_sensor", "connection", "off")
    assert (await client.remove_device(device.id))["success"]
    await hass.async_block_till_done()
    assert hass_storage[STORE]["data"] == {"stations": {}, "addresses": {}} and entity(hass, "sensor", "battery_level") is None
    await connect()  # it comes back when it connects again
    await shows(hass, "sensor", "battery_level", "100")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert STORE not in hass_storage


async def test_a_station_that_cannot_be_used_is_a_repair_issue(hass, entry, connect, port):
    def issue(reason):
        return ir.async_get(hass).async_get_issue(DOMAIN, reason)

    writers = []
    for model, serial in (("AC300", "5550001112223"), ("EP 5[x](y)", "5550001112224")):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writers.append(writer)
        writer.write(CONNECT + main_report(model, serial))
        await until(lambda: len(entry.runtime_data.relay.rejected) == len(writers))
    found = issue("unknown_model")
    assert found.translation_placeholders == {"models": "AC300, EP 5xy"} and not found.is_fixable and not found.is_persistent
    assert found.learn_more_url == "https://github.com/elgranat/ha-bluetti-lan/issues"
    assert issue("serial_mismatch") is None and entry.state is ConfigEntryState.LOADED
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    for reason, serial, frame in (("unusable_serial", "EL1234567", b""), ("unidentified", "5550001112225", report(2000, [1] * 30))):
        entry.runtime_data.relay.s = type("Soon", (Fast,), {"identify": 0.1})
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writers.append(writer)
        writer.write(login(topic(serial=serial)) + frame.replace(SERIAL.encode(), serial.encode()))
        await until(lambda reason=reason: issue(reason))
        assert issue(reason).translation_placeholders == {"models": BIG}
    entry.runtime_data.relay.s = Fast

    _, writer = await connect(frames=[main_report(serial=SECOND, topic_serial=SERIAL)])
    writers.append(writer)
    await until(lambda: issue("serial_mismatch"))
    assert issue("serial_mismatch").translation_placeholders == {"models": BIG}
    await connect()  # the same station, all right now
    await shows(hass, "sensor", "battery_level", "100")
    assert issue("serial_mismatch") is None and issue("unknown_model")
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert issue("unknown_model") is None
    for writer in writers:
        writer.close()


async def test_the_issue_goes_when_the_station_stays_away(hass, entry, port):
    """Not at every disconnect: that would undo the "Ignore" of the user and empty the diagnostics that the issue asks for."""
    relay = entry.runtime_data.relay

    def issue():
        return ir.async_get(hass).async_get_issue(DOMAIN, "unknown_model")

    async def visit():
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(CONNECT + main_report("AC300", "5550001112223"))
        await until(lambda: any(session.rejected for session in relay.sessions))
        writer.close()
        await until(lambda: not relay.sessions)
    await visit()
    ir.async_ignore_issue(hass, DOMAIN, "unknown_model", True)
    await visit()
    assert issue().dismissed_version and [r["count"] for r in relay.rejected.values()] == [2]
    relay.s = type("Soon", (Fast,), {"rejected_max": 0.1})
    await until(lambda: issue() is None)
    assert not relay.rejected


async def test_diagnostics_without_identifiers(hass, entry, cloud, connect, hass_client):
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (data["connections"], data["sessions"], data["stations"], data["rejected"]) == (0, 0, [], [])
    assert data["cloud"]["retry_after"] == 1
    cloud.address, cloud.source, cloud.lookup_age = "47.0.0.1", "lookup", 61.7
    await connect(BIG)
    await connect(SMALL)
    await connect(frames=[main_report("AC300", "5550001112223")], serial="5550001112223")
    await shows(hass, "sensor", "wifi_signal", "-67")
    await shows(hass, "sensor", "wifi_signal", "-66", SERIAL_100)
    await until(lambda: entry.runtime_data.relay.rejected)
    await until(lambda: all(13727 in station.blocks for station in entry.runtime_data.relay.stations.values()))  # the last one
    entry.runtime_data.relay.back_in.update({SECOND: 7.2, "5550001112224": 1.2})  # the longest is shown, without its serial
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (data["connections"], data["sessions"]) == (3, 3)
    assert data["cloud"] == {"host": HOST, "address": "47.0.0.1", "source": "lookup", "lookup_age": 62, "retry_after": 7}
    assert data["raw_connections"] == 0 and "masked_registers" not in data
    assert data["rejected"] == [{
        "reason": "unknown_model", "model": "AC300", "count": 1, "blocks": {"100": 78},
        "registers": {str(reg): 50 if reg == 102 else 0 for reg in range(100, 178) if reg in registers.PUBLISHED}}]
    assert [(s["number"], s["model"], s["online"], s["raw"]) for s in data["stations"]] == [
        (1, BIG, True, False), (2, SMALL, True, False)]
    assert data["stations"][0]["registers"]["2005"] == 4
    found = {int(reg) for s in data["stations"] for reg in s["registers"]}
    assert min(found) == 100 and found <= registers.PUBLISHED
    assert not found & {110, 119, 1101, 1110, 2200, 2203, 3701, 6101, 6110, 7000}
    # Of everything else only where a block begins and how long it is.
    assert [s["blocks"] for s in data["stations"]] == [
        {str(start): length for start, length in GOLDEN[model]["blocks"]} for model in (BIG, SMALL)]
    assert {reg for reg in found if reg >= 11000} == {11014, 11015, 11026}
    text = json.dumps(data)
    for serial in (SERIAL, SERIAL_100, "5550001112223", SECOND, "5550001112224"):
        assert serial not in text and f'V2 {serial[-4:]}' not in text


async def test_diagnostics_show_a_raw_connection(hass, entry, cloud, connect, hass_client):
    _, writer = await connect()
    await shows(hass, "sensor", "battery_level", "100")
    cloud.mode = "silent"  # the fake one cannot read what follows
    writer.write(b"\0\x09\0\0")
    await until(lambda: entry.runtime_data.relay.stations[SERIAL].raw)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (data["stations"][0]["raw"], data["stations"][0]["cloud"], data["raw_connections"]) == (True, True, 1)
    writer.close()
    await until(lambda: not entry.runtime_data.relay.sessions)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (data["stations"][0]["raw"], data["stations"][0]["cloud"]) == (False, None)  # not connected now
