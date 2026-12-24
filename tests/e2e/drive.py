"""Fake stations against a throwaway Home Assistant, with the real time limits. Everything goes through its public API.

Runs in the test image on an internal docker network (no internet), see run.sh. Phases: `first`, then `second` after the
container of Home Assistant has been killed and started again. `stations` only keeps the fake stations alive for a look in a browser.
"""
import asyncio
import json
import pathlib
import subprocess
import sys
import time

import aiohttp

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "unit"))
from helpers import (  # noqa: E402
    CONNECT, GOLDEN, PING, PRIVATE, SERIAL, SERIAL_100, echo, event, frames_of, login, main_report, p, refusal, subscribe,
    topic)

HA, PORT = "ha", 18760
URL = f"http://{HA}:8123"
CLIENT = f"{URL}/"
TOKEN = pathlib.Path("/state/token.json")
BIG, SMALL = "Elite 200 V2", "Elite 100 V2"
SECOND = "9876500001111"
STRANGER = "5550001112223"
failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)
    if not ok:
        failures.append(name)


class Station:
    """Talks like a real one: login, all blocks every 10 s, echo and event after a write, a new connection after a loss."""

    def __init__(self, model, serial, address=None):
        self.model, self.serial, self.changes = model, serial, {}
        self.mode = "ok"       # ok, refuse, mute (no answer to a write), silent (sends nothing)
        self.writes, self.connections, self.writer = [], 0, None
        self.address = address  # an address of its own, for `wifi`
        self.task = asyncio.create_task(self.run())

    async def run(self):
        while True:
            try:
                reader, self.writer = await asyncio.open_connection(HA, PORT, local_addr=self.address and (self.address, 0))
                self.connections += 1
                self.writer.write(login(topic("SUB", self.serial, self.model), self.model))
                sender = asyncio.create_task(self.send_blocks())
                try:
                    await self.receive(reader)
                finally:
                    sender.cancel()
                    self.writer.close()
            except OSError as error:
                print(f"     {self.model} {self.serial[-4:]}: {error!r}", flush=True)
            self.writer = None
            await asyncio.sleep(2)

    async def receive(self, reader):
        buf = bytearray()
        while data := await reader.read(4096):
            buf += data
            for pkt in p.split_packets(buf):
                if pkt[0] >> 4 == p.PUBLISH:
                    self.command(p.parse_publish(pkt)[2][10:])

    def wifi(self, on):
        """Without its address the station gets no packet and sends none; no side is told."""
        subprocess.run(["ip", "address", "add" if on else "del", f"{self.address}/24", "dev", "eth0"], check=True)

    def command(self, modbus):
        if modbus[1] != 6 or self.mode == "mute":
            return
        reg, value = int.from_bytes(modbus[2:4], "big"), int.from_bytes(modbus[4:6], "big")
        self.writes.append((reg, value))
        where = {"serial": self.serial, "model": self.model}
        if self.mode == "refuse":
            self.writer.write(refusal(reg, **where))
            return
        self.changes[f"r{reg}"] = value
        self.writer.write(echo(reg, value, **where))
        if reg in (p.AC_ON, p.DC_ON):
            self.writer.write(event(f"{'ac_sw' if reg == p.AC_ON else 'dc_sw'}={value}", **where))
        else:
            self.blocks()

    def blocks(self):
        golden = {**GOLDEN[self.model], "serial": self.serial}
        for frame in frames_of(golden, self.model, **self.changes):
            self.writer.write(frame)

    async def send_blocks(self):
        while True:
            if self.mode != "silent":
                self.blocks()
                self.writer.write(PING)
            await asyncio.sleep(10)

    def event(self, text):
        self.writer.write(event(text, serial=self.serial, model=self.model))


class Api:
    def __init__(self, session, token=None):
        self.session, self.headers = session, {"Authorization": f"Bearer {token}"} if token else {}

    async def call(self, method, path, body=None):
        async with self.session.request(method, URL + path, json=body, headers=self.headers) as answer:
            text = await answer.text()
            try:
                return answer.status, json.loads(text)
            except ValueError:
                return answer.status, text

    async def ws(self, *commands):
        """Send websocket commands, return their answers."""
        async with self.session.ws_connect(f"{URL}/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": self.headers["Authorization"][7:]})
            await ws.receive_json()
            answers = []
            for number, command in enumerate(commands, 1):
                await ws.send_json({"id": number, **command})
                answers.append(await ws.receive_json())
            return answers

    async def states(self):
        """Entity id -> state, for the entities of the integration."""
        entities = (await self.ws({"type": "config/entity_registry/list"}))[0]["result"]
        ours = {e["entity_id"] for e in entities if e["platform"] == "bluetti_lan"}
        return {s["entity_id"]: s["state"] for s in (await self.call("GET", "/api/states"))[1] if s["entity_id"] in ours}

    async def entity(self, serial, key):
        """Entity id by its unique id, as names may change."""
        entities = (await self.ws({"type": "config/entity_registry/list"}))[0]["result"]
        found = [e["entity_id"] for e in entities if e["platform"] == "bluetti_lan" and e["unique_id"] == f"{serial}_{key}"]
        assert found, (serial, key)
        return found[0]

    async def state(self, entity):
        return (await self.call("GET", f"/api/states/{entity}"))[1].get("state")

    async def wait(self, name, entity, wanted, timeout=20):
        started = time.monotonic()
        while (state := await self.state(entity)) != wanted and time.monotonic() - started < timeout:
            await asyncio.sleep(0.1)
        check(name, state == wanted, f"{state} after {time.monotonic() - started:.1f} s")

    async def service(self, domain, service, **data):
        return await self.ws({"type": "call_service", "domain": domain, "service": service, "service_data": data})


async def up(session):
    for _ in range(180):
        try:
            async with session.get(f"{URL}/manifest.json") as answer:
                if answer.status == 200:
                    return
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(1)
    raise SystemExit("Home Assistant does not start")


async def token(session, code=None):
    if code:
        body = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT}
    else:
        body = {"grant_type": "refresh_token", "refresh_token": json.loads(TOKEN.read_text())["refresh_token"], "client_id": CLIENT}
    async with session.post(f"{URL}/auth/token", data=body) as answer:
        result = await answer.json()
    if code:
        TOKEN.write_text(json.dumps(result))
    return result["access_token"]


async def onboard(session):
    api = Api(session)
    status, user = await api.call("POST", "/api/onboarding/users", {
        "client_id": CLIENT, "name": "test", "username": "test", "password": "throwaway", "language": "ru"})
    api = Api(session, await token(session, user["auth_code"]))
    for step, body in (("core_config", {}), ("analytics", {}), ("integration", {"client_id": CLIENT, "redirect_uri": CLIENT})):
        await api.call("POST", f"/api/onboarding/{step}", body)
    return api


async def error_of(api, *args, **kwargs):
    answer = (await api.service(*args, **kwargs))[0]
    return None if answer["success"] else (answer["error"].get("translation_key"), answer["error"].get("message"))


async def first(session):
    api = await onboard(session)
    status, flow = await api.call("POST", "/api/config/config_entries/flow", {"handler": "bluetti_lan"})
    check("form", flow.get("step_id") == "user", [field["name"] for field in flow.get("data_schema", [])])
    status, done = await api.call("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", {"cloud": "iotde", "port": PORT})
    check("entry created", done.get("type") == "create_entry", done.get("title"))
    station_a = Station(BIG, SERIAL, "10.237.0.200")  # in the network of run.sh
    station_a.wifi(True)
    station_b, station_c = Station(SMALL, SERIAL_100), Station(BIG, SECOND)
    await asyncio.sleep(12)

    devices = [d for d in (await api.ws({"type": "config/device_registry/list"}))[0]["result"]
               if any(i[0] == "bluetti_lan" for i in d["identifiers"])]
    check("three devices", len(devices) == 3, [(d["name"], d["model"], d["sw_version"]) for d in devices])
    states = await api.states()
    per = {d["name"]: 0 for d in devices}
    entities = (await api.ws({"type": "config/entity_registry/list"}))[0]["result"]
    names = {d["id"]: d["name"] for d in devices}
    for e in entities:
        if e["device_id"] in names:
            per[names[e["device_id"]]] += 1
    check("entities", all(n > 60 for n in per.values()), per)
    empty = sorted(e for e, s in states.items() if s in ("unknown", "unavailable"))
    print("     without a value:", empty)
    check("nothing unavailable", not any(states[e] == "unavailable" for e in empty))

    dc, mode = await api.entity(SERIAL, "dc_output"), await api.entity(SERIAL, "work_mode")
    before = await api.state(dc)
    wanted = "off" if before == "on" else "on"
    started = time.monotonic()
    error = await error_of(api, "switch", f"turn_{wanted}", entity_id=dc)
    check("DC switched", error is None, f"{error} in {time.monotonic() - started:.2f} s")
    await api.wait("DC state follows", dc, wanted, 2)
    check("only this station got the write", station_a.writes and not station_b.writes and not station_c.writes, station_a.writes)
    options = (await api.call("GET", f"/api/states/{mode}"))[1]["attributes"]["options"]
    now = await api.state(mode)
    target = next(o for o in options if o != now)
    error = await error_of(api, "select", "select_option", entity_id=mode, option=target)
    check("work mode set", error is None, error)
    await api.wait("work mode follows", mode, target, 2)
    writes = len(station_a.writes)

    station_a.mode = "refuse"
    error = await error_of(api, "switch", "toggle", entity_id=dc)
    check("refused write gives an error", bool(error), error)
    check("state unchanged after a refusal", await api.state(dc) == wanted)
    station_a.mode = "mute"
    started, connections = time.monotonic(), station_a.connections
    error = await error_of(api, "switch", "toggle", entity_id=dc)
    check("unanswered write gives an error", bool(error), f"{error} in {time.monotonic() - started:.1f} s")
    station_a.mode = "ok"
    await asyncio.sleep(6)
    check("unanswered write: new connection, not sent again", station_a.connections == connections + 1 and len(station_a.writes) == writes + 1,
          (station_a.connections - connections, station_a.writes[writes:]))
    await api.wait("state is back", dc, wanted, 15)
    writes = len(station_a.writes)
    station_a.mode = "silent"  # sending without an address would end its connection, and nothing could arrive late
    station_a.wifi(False)
    error = await error_of(api, "switch", "toggle", entity_id=dc)
    check("write to a station without Wi-Fi gives an error", bool(error), error)
    station_a.wifi(True)
    await asyncio.sleep(20)  # longer than the pause between two attempts of the kernel
    check("it does not arrive late", len(station_a.writes) == writes, station_a.writes[writes:])
    station_a.mode = "ok"
    await api.wait("state is back again", dc, wanted, 15)

    grid, soc = await api.entity(SERIAL_100, "grid"), await api.entity(SERIAL_100, "battery_level")
    station_b.changes.update(r124=0, r1314=0, r103=2, r104=300, r102=87)
    station_b.event("grid_sw=0")
    await api.wait("power cut by the event", grid, "off", 1)
    await api.wait("charge level", soc, "87", 15)
    await api.wait("time remaining", await api.entity(SERIAL_100, "time_remaining"), "300", 15)
    station_b.changes.update(r124=16, r1314=2300, r103=1, r104=120)
    station_b.event("grid_sw=1")
    await api.wait("grid is back", grid, "on", 1)
    await api.wait("time to full", await api.entity(SERIAL_100, "time_to_full"), "120", 15)
    await api.wait("no time remaining while charging", await api.entity(SERIAL_100, "time_remaining"), "unknown", 5)

    connection = await api.entity(SECOND, "connection")
    soc_c = await api.entity(SECOND, "battery_level")
    station_c.mode = "silent"
    started = time.monotonic()
    await api.wait("silent station: connection off", connection, "off", 110)
    await api.wait("silent station: unavailable", soc_c, "unavailable", 5)
    check("the others are not affected", await api.state(soc) == "87")
    station_c.mode = "ok"
    await api.wait("silent station is back", connection, "on", 90)

    reader, writer = await asyncio.open_connection(HA, PORT)
    writer.write(CONNECT + subscribe(topic("SUB", STRANGER, "AC300")) + main_report("AC300", STRANGER))
    await asyncio.sleep(2)
    issues = (await api.ws({"type": "repairs/list_issues"}))[0]["result"]["issues"]
    ours = [i for i in issues if i["domain"] == "bluetti_lan"]
    check("unknown model: repair issue", len(ours) == 1, [(i["translation_key"], i["translation_placeholders"]) for i in ours])
    writer.close()
    await secrets(api)

    entry = await entry_id(api)
    connections = [s.connections for s in (station_a, station_b, station_c)]
    status, _ = await api.call("POST", f"/api/config/config_entries/entry/{entry}/reload")
    check("reload", status == 200, status)
    await api.wait("after a reload", dc, wanted, 20)
    for serial in (SERIAL, SERIAL_100, SECOND):
        await api.wait("after a reload: connected", await api.entity(serial, "connection"), "on", 30)
    again = [s.connections - c for s, c in zip((station_a, station_b, station_c), connections)]
    check("reload: every station connected exactly once", again == [1, 1, 1], again)


async def entry_id(api):
    entries = (await api.call("GET", "/api/config/config_entries/entry?domain=bluetti_lan"))[1]
    return entries[0]["entry_id"]


async def secrets(api):
    """The diagnostics must not hold a serial or a private text in any byte order."""
    status, data = await api.call("GET", f"/api/diagnostics/config_entry/{await entry_id(api)}")
    text = json.dumps(data["data"] if isinstance(data, dict) else data)
    check("diagnostics", status == 200 and len(text) > 5000, f"{len(text)} characters")
    words = [SERIAL, SERIAL_100, SECOND, STRANGER, *PRIVATE.values()]
    words += ["".join(a + b for b, a in zip(w[::2], w[1::2])) for w in PRIVATE.values()]
    check("diagnostics without private data", not [w for w in words if w in text])


async def second(session):
    """After a kill of Home Assistant: everything is there before the stations are, and they come by themselves."""
    api = Api(session, await token(session))
    while (await api.call("GET", "/api/config"))[1].get("state") != "RUNNING":  # the web server is up earlier
        await asyncio.sleep(0.2)
    soc, dc = await api.entity(SERIAL, "battery_level"), await api.entity(SERIAL, "dc_output")
    check("after a kill: entities exist without stations", bool(soc and dc) and await api.state(soc) in ("unknown", "unavailable"),
          await api.state(soc))
    stations = [Station(BIG, SERIAL), Station(SMALL, SERIAL_100), Station(BIG, SECOND)]
    await api.wait("after a kill: values", soc, "100", 20)
    now = await api.state(dc)
    error = await error_of(api, "switch", "toggle", entity_id=dc)
    check("after a kill: control", error is None and await api.state(dc) != now, error)

    devices = {i[1]: d["id"] for d in (await api.ws({"type": "config/device_registry/list"}))[0]["result"]
               for i in d["identifiers"] if i[0] == "bluetti_lan"}
    remove = {"type": "config/device_registry/remove_config_entry", "config_entry_id": await entry_id(api)}
    answer = (await api.ws({**remove, "device_id": devices[SECOND]}))[0]
    check("a connected station cannot be removed", not answer["success"], answer.get("error", {}).get("message"))
    stations[2].task.cancel()
    await asyncio.sleep(100)
    answer = (await api.ws({**remove, "device_id": devices[SECOND]}))[0]
    check("a station that has left can be removed", answer["success"], answer.get("error"))
    left = [e for e in (await api.ws({"type": "config/entity_registry/list"}))[0]["result"]
            if e["platform"] == "bluetti_lan" and e["unique_id"].startswith(SECOND)]
    check("its entities are gone", not left, len(left))

    status, _ = await api.call("DELETE", f"/api/config/config_entries/entry/{await entry_id(api)}")
    check("integration removed", status == 200 and not await api.states(), status)
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(HA, PORT), 3)
        writer.close()
        closed = False
    except OSError:
        closed = True
    check("the port is closed", closed)


async def main(phase):
    async with aiohttp.ClientSession() as session:
        await up(session)
        if phase == "stations":
            stations = [Station(BIG, SERIAL), Station(SMALL, SERIAL_100), Station(BIG, SECOND)]
            await asyncio.gather(*(s.task for s in stations))
        await {"first": first, "second": second}[phase](session)
    print(f"{phase}: {len(failures)} failed", failures or "", flush=True)
    return bool(failures)


sys.exit(asyncio.run(main(sys.argv[1])))
