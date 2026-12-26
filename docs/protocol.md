# Protocol

What this integration knows about the Wi-Fi protocol of the Elite 200 V2 and Elite 100 V2, and how it behaves. What is different for the
experimental models is in [a section of its own](#experimental-models). For the curious and for people who want to add a model.
The code is the last word: `protocol.py` (frames), `registers.py` (meaning of the registers), `station.py` and `relay.py` (behaviour).

[Back to the README](../README.md)

## Connection

- The station opens a TCP connection to port 18760 of its cloud server and speaks plain MQTT 3.1.1: no TLS, QoS 0, keepalive 50 s.
- After the login it first subscribes to `PUBLIC/<model>/POWER`, in a packet of its own, and a few milliseconds later to `SUB/<model>/<serial>`, where it listens
  for commands. It publishes on `PUB/<model>/<serial>`.
- So the first topic holds no serial number. Whoever answers a station must not take it for an unknown client at that point. The order was seen on an Elite 200 V2;
  [citroale90/ha-bluetti-local](https://github.com/citroale90/ha-bluetti-local) has recorded the same with the topic `PUBLIC/IOT/POWER/V2` on an Elite 30 V2.
- Nothing is encrypted, the login of the station included. The integration never logs payloads or serial numbers; a station is named by its model and
  the last four digits.

The DNS server of the home sends the station to Home Assistant. Home Assistant opens a connection of its own to the real cloud server and passes the
bytes on in both directions. It asks 1.1.1.1 and 8.8.8.8 directly for the real address, both at the same time, because the home DNS would lead back to
itself.

## Frame

The payload of an MQTT message:

| Bytes | Content |
|---|---|
| 0-1 | `01 F8` |
| 2-9 | Header. In answers and commands, bytes 3-4 hold the first register |
| 10-... | A Modbus RTU frame: address `01`, function, data, CRC16 (low byte first) |

| Function | Meaning |
|---|---|
| `10` | Report of a block of registers: first register, count, number of bytes, values. Sent without being asked, about every 30 s |
| `03` | Answer to a read request; the first register is only in the header. Used only if it comes from an Elite 200 V2 or Elite 100 V2: other models may leave the first register out there, and a private block would pass for another one |
| `06` | Write of one register; the station repeats it as confirmation |
| `49` | Event, a text |
| `86` | A write is refused. Known from other models, not yet seen on an Elite 200 V2 or Elite 100 V2 |

Registers are 16 bits wide, high byte first. A 32-bit value takes two registers, **low word first**. 404 in a setting, and in the unused energy
registers 162, 164 and 165, means "not supported"; so does a group of alarm registers (126-129 or 133-138) that is 404 throughout. In the energy counters
150-157 it is an ordinary value (40.4 kWh), and a power, voltage or current can have it, too. Where no real value can look like that, the integration
shows 404 as unknown as well: 1300 and 1500 (frequencies), 6131 (battery capacity), 6314-6319 (temperature sensors), 106 (battery maintenance) and
11014/11015 (IoT firmware). Register 124 (grid) is a field of bits, so 404 is taken as it is. A frame with a wrong CRC is passed on, but not used.

The command "DC output on" (register 2012 = 1):

```
01 F8 0F 07 DC 00 00 00 00 00   01 06 07 DC 00 01 88 84
```

## Events

The station sends an event at once when something changes, always with all values:

```
"ac_sw=1,dc_sw=0,pv_sw=0,grid_sw=1,soc=100"
```

`ac_sw` and `dc_sw` are the outputs, `pv_sw` the solar input, `grid_sw` the grid, `soc` the charge level. A report that was built before the event may
arrive after it. So reports of these values are ignored for 5 s after an event.

We have not seen an event with `grid_sw=0` on our own stations yet; others have, on an Elite 100 V2 and an Elite 30 V2. Nor have we seen register 124 without the grid on
an Elite 200 V2.

## Registers used

### Identity

| Register | Content |
|---|---|
| 110-115 | Model as text, two characters per register, low byte first: `Elite 200 V2` or `EL200V2`, `Elite 100 V2` or `EL100V2`; experimental: `EL30V2`, `PR30V2`, `PR100V2`, `PR200V2` |
| 116-119 | Serial number, a 64-bit number, low word first |

A device is created only if the model is known and this serial number equals the one in the topic.

### Readings

| Register | Entity | Scale |
|---|---|---|
| 102 | Battery level | % |
| 103 | Charging state | 0 idle, 1 charging, 2 discharging |
| 104 | Time remaining or Time to full; 103 says which | min, unknown for 0 and from 5994 up |
| 100, 101 | Battery power (product of both) | 0.01 V, 0.1 A |
| 106 | Battery maintenance | low 4 bits |
| 124 | Status bits: bit 4 Grid (on the [experimental models](#experimental-models) together with 1314), bit 5 Solar input | |
| 126-129, 133-138 | Station fault, attribute with the codes (E1-E96 and E113-E176) | one bit each |
| 140, 142, 144, 146 | DC output power, AC output power, Solar power, Grid power | 32 bit, W |
| 148 | Inverter power | 32 bit with sign, W |
| 150, 152, 154, 156 | DC output, AC output, Solar and Grid energy | 32 bit, 0.1 kWh |
| 161, low byte | Inverter state | 0 off, 1 off-grid, 2 bypass, 3 on grid, 4 charging from the grid, 5 discharging on grid, 6 fault, 7 off-grid fault |
| 1112-1121 | ARM, DSP and BMS firmware: count, then type and version (32 bit) | divided by 100 |
| 1213, 1214 | Solar voltage, Solar current | 0.1 V, 0.1 A |
| 1300, 1314, 1315 | Grid frequency, Grid voltage, Grid current | 0.1 |
| 1404-1409 | 5 V, 12 V, 24 V output: power, current in turn | W, 0.1 A |
| 1431, 1432, 1500 | Output voltage, Output current, Output frequency | 0.1 |
| 2029 | Schedule | 0, 1 |
| 2030-2047 | Schedule slots 1-6: action, start, end | hour in the high byte, minute in the low byte |
| 2214 | Grid current limit | A |
| 6012 | Discharge current limit | 0.1 A |
| 6111, 6112 | Battery voltage, Battery current | 0.01 V, 0.1 A |
| 6114 | Battery health | % |
| 6115, 6120, 6121 | Battery temperature, lowest, highest | value - 40 °C, **not finally proven** |
| 6131 | Battery capacity | mAh |
| 6300 | Number of cells: 12 or 16 are accepted. An Elite 30 V2 has 5; experimental models get no cell entities | |
| 6301 | Number of temperature sensors | |
| from 6302 | Cell voltages; the upper two bits are not a part of the voltage | mV |
| after the cells | Temperature sensors, one byte each, high byte first | value - 40 °C, **not finally proven** |
| 11014-11015 | IoT firmware (32 bit) | divided by 100 |
| 11026 | Wi-Fi signal | dBm with sign |

### Settings

These are the only registers that the integration can write, and only with these values (`WRITABLE` in `protocol.py`).

| Register | Entity | Allowed values |
|---|---|---|
| 2005 | Work mode | 1 custom, 2 self-consumption, 4 backup, 5 savings |
| 2011, 2012 | AC output, DC output | 0, 1 |
| 2014, 2017 | DC eco mode, AC eco mode | 0, 1 |
| 2015, 2018 | DC eco delay, AC eco delay | 1-4 h |
| 2016, 2019 | DC eco threshold, AC eco threshold | 5-20 W, 10-40 W |
| 2020 | Charging mode | 0 standard, 1 silent, 2 turbo (4 custom is shown, but only the app can set it) |
| 2021 | Power lifting | 0, 1 |
| 2022, 2023 | Lower charge limit, Upper charge limit | 5-100 %, at least 5 apart |
| 2067 | Screen timeout | 2 = 30 seconds, 3 = 1 minute, 4 = 5 minutes, 5 = never |

2006 (control event), 2013 (power off), 2206 (factory reset) and 2246 (generator) are never written.

### Known, but without an entity

| Register | Content |
|---|---|
| 105 | The same as 104 |
| 107, 108 | Number of battery packs |
| 123 | Status bits |
| 160 | Charging mode, the same as 2020 |
| 169, 170 | Rated voltage and frequency |
| 1202, 1303, 1402, 1422 | Energies, the same as 154, 156, 150, 152. 1303 and 1422 stay 0 on the Elite 100 V2 |
| 1212, 1301, 1313, 1400, 1420, 1430 | Powers, the same as 144, 146, 146, 140, 142, 142 |
| 1511 | A voltage: output or grid, unclear. On an Elite 100 V2 of another project it followed the grid |
| 6003-6007 | Battery, the same as 6111-6115 |
| 6113 | Charge level of the battery |
| 6116, 6117 | Lowest and highest cell |
| 6175 | BMS firmware |

### Private registers

0-20, 110-119, 1101-1110, 2200-2203, 6101-6110 and everything from 11000 up except 11014, 11015 and 11026 hold or may hold serial numbers, passwords,
addresses and the Wi-Fi name. Never publish a raw capture.

The diagnostics work the other way round, with an allow list (`PUBLISHED` in `registers.py`): they show the values only of the registers in the tables above,
and never those of a private one. Of every block that a station sends under the address `01` they show the first register and the length, so an unknown block can be seen, but not read.

Of a station that gets no device they show:

| Key | Content | When |
|---|---|---|
| `reason`, `model`, `count` | Why the station cannot be used, its model text (six or more digits in a row replaced by dots, at most 24 characters), number of connections | Always |
| `blocks` | First register and length of each block | Always |
| `registers` | The last values of the registers on the allow list, taken from the reports only, not from answers to read requests | The model is unknown, and the serial number in 116-119 equals the one in the topic |
| `other_addresses` | By Modbus address: first register and length of reports that are not used because their address is not `01`. No values | The model is unknown, or the station cannot be identified |

The equal serial number proves the place of 110-119 and nothing else. On an unknown model any other number may mean something else, in the worst case something private.

## Experimental models

Elite 30 V2, Premium 30 V2, Premium 100 V2 and Premium 200 V2 are read with the same tables. Their differences here:

- Only the entities [in this list](entities.md#experimental-models) exist (`EXPERIMENTAL_KEYS` in `registers.py`). Settings are read-only, and every command is refused before anything is sent.
- The main registers of the Elite 30 V2 and Premium 30 V2 have been compared over this kind of link by others, those of the Premium 100 V2 and Premium 200 V2 only over Bluetooth.
- **Grid** is not decided by bit 4 of register 124 alone. Nobody has seen this bit go out on an Elite 30 V2 or Premium 30 V2, but on an Elite 30 V2 1314 was 0 after a power cut.

| Situation | Grid |
|---|---|
| Report with 124, bit 4 clear | Off |
| Report with 124, bit 4 set | No change; the next report with 1314 decides |
| Report with 1314, bit 4 set before: 50 V or more / less | On / Off; 404 or more than 300 V decides nothing |
| The last 124 is from before an event or from the 5 s after it, or older than 90 s | 1314 decides nothing |
| Event | `grid_sw` decides at once, as on the other models |
| Nothing has decided for 90 s | Unavailable |

If the station leaves a grid that still has 50 V or more, and the bit stays set, **Grid** goes back to On although the station runs on its battery. On the Elite 200 V2 and Elite 100 V2
the bit alone decides, because of just this case. Bit 4 has been seen set on the mains on the Elite 30 V2; for the other three that is a guess.

## Commands

A command goes to the `SUB` topic of the station. It counts as done when

- for the AC and DC outputs: the station has repeated the command **and** has reported the wanted state;
- for all other settings: the station has repeated the command.

If that does not happen within 5 s, Home Assistant shows an error. If the station has not even repeated the command, the connection is reset as well, so
that the command cannot arrive later. Commands are never queued.

If the station does not repeat the command but reports the wanted state within these 5 s, it counts as done as well; the connection is reset all the same. A value
that the station has already reported on this connection is not sent at all.

## Cold start

After a full restart a station first sends two short frames that are not MQTT. They were found by
[citroale90/ha-bluetti-local](https://github.com/citroale90/ha-bluetti-local) on an Elite 30 V2.

| Frame of the station | Answer |
|---|---|
| `00 01 <length:2> <module serial>`, before the MQTT login | `00 01 00 04` and 4 bytes: Unix time minus 8 hours |
| `00 02 <length:2> <model>&<serial>`, after it | `00 02 00 01 01` |

With the cloud, the cloud answers; without it, Home Assistant does. **This exchange has not been seen on an Elite 200 V2 or Elite 100 V2 yet.**

## Local mode

Without the cloud Home Assistant answers the station itself: login, subscription, keepalive and the frames above. Nothing else is needed; the station
goes on with its reports and accepts commands.

It does not matter whether the connection is old or new. A station can also connect for the first time during an internet outage: it is served then, and gets a
device after its first complete report if its model is known. Both have been checked on a real Elite 200 V2 and
a real Elite 100 V2.

The numbers are those that comments in the code refer to; 6 and 10 are not used.

| # | Situation | Behaviour |
|---|---|---|
| 1 | Cloud cannot be reached when a station connects | Local mode. For 60 s after a failure nobody waits for the cloud again. Without any known address of the cloud: local mode too, and one warning in the log if neither public DNS server answers |
| 2 | Cloud closes the connection or refuses the login | The same connection of the station goes on in local mode. A refused login gives a warning in the log |
| 3 | Internet disappears silently | A request that is not answered for 4 s means that the cloud is gone, then as 2 |
| 4 | Cloud is back | After at least 5 min in local mode the connection of the station is closed, so that it connects again through the cloud. If that does not last, the next attempt comes later, at the latest every hour |
| 5 | Home Assistant restarts | The stations connect again by themselves. For the first 90 s *Connection* is unknown, not off |
| 7 | Station silent | Unavailable after 90 s, TCP connection closed after 150 s. A connection that has sent nothing is closed after 10 s |
| 8 | Station connects while the old connection is still open | From the same address: the new one replaces the old one at once. From another address: only when its main report shows the serial number of the topic in 116-119, or when the old one has sent no data for 90 s. Until then its data are not used and it gets no commands; of several such connections from one address only the newest stays |
| 9 | Command while the station is offline | Refused with an error. After 90 s without data Home Assistant itself drops the command, without an error |
| 11 | Command not confirmed | An error; the entity shows the real state or unknown, never an assumed one |
| 12 | Wrong CRC or unknown payload | Passed on, not used |
| 13 | The stream is not MQTT any more | Passed on without looking at it, no commands, one warning. After 5 min the connection is reset, at most once an hour. Without the cloud: closed |
| 14 | Phone app or unknown client | Passed on, its content is never logged. Without the cloud: closed |
| 15 | A report was built before an event or a write | Ignored for 5 s for the values concerned |
| 16 | Unknown model, the serial number does not match the topic or cannot be used, or the station sends data for 60 s without saying which one it is | Passed on, no device, no commands, a repair issue, a record in the [diagnostics](#private-registers). The issue goes away when the station turns out to be all right, or after a week without a connection |
| 17 | A port redirect sends the connections of Home Assistant back to it | At most 32 connections; a loop is recognised by many connections to the cloud within 10 s or by a station that connects twice within a second, then 60 s without the cloud and one warning |
