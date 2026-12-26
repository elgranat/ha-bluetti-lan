# Changelog

The version numbers are those of `custom_components/bluetti_lan/manifest.json` and of the releases on GitHub.

## 0.2.0 (2026-12-26)

The same code as 0.2.0b2. New since 0.1.0:

- Four experimental models, readings only: Elite 30 V2, Premium 30 V2, Premium 100 V2 and Premium 200 V2.
- Two fixes that concern every station: #1 and #3.

The two pre-releases below have the details.

## 0.2.0b2 (2026-12-26)

- A client with another address that only names the serial number of a station that is connected and sends data no longer takes its place; it needs a main report
  with that number (#1). A station that comes back with a new address within 90 s is therefore used from its first main report on, usually within half a minute.
- If Home Assistant cannot unload the integration completely, the stations stay connected and keep their cloud (#3).
- The DC output and all settings of the Elite 100 V2 have been switched or changed and set back on a real station (#2). The README lists the firmware versions that were checked.

## 0.2.0b1 (2026-12-25)

A pre-release, to be checked by owners of the new models.

- Four experimental models, readings only: Elite 30 V2, Premium 30 V2, Premium 100 V2 and Premium 200 V2. None of them has been tested here. Nobody has seen the Wi-Fi link
  of the Premium 100 V2 and Premium 200 V2 yet. The README says what is known and how owners can help.
- On these four, **Grid** goes by the status bit and the grid voltage together.
- Diagnostics of a station of an unknown model now hold the values of the registers that are known from the supported models. A number may mean something else there,
  perhaps something private: look through the file before you publish it.
- Diagnostics show when a station sends its data under another Modbus address, which this integration does not read.
- Nothing changes for the Elite 200 V2 and Elite 100 V2.

If you go back to 0.1.0, an experimental station becomes an unknown model again: its entities have no values and its 11 read-only settings disappear. After the next
update they come back with the names and areas that you gave them.

## 0.1.0 (2026-12-24)

First version.

- BLUETTI Elite 200 V2 and Elite 100 V2 connect to Home Assistant over the local network. Home Assistant passes their traffic on to the
  BLUETTI cloud, so the phone app keeps working.
- Without the cloud, Home Assistant answers the stations itself: values and control stay available.
- Stations appear as devices by themselves, with sensors for power, energy, battery, cells, temperatures, grid and firmware.
- Control of the AC and DC outputs, work mode, charging mode, ECO modes, power lifting, charge limits and screen timeout. A command counts
  as done only when the station has confirmed it; otherwise Home Assistant shows an error.
- Repair issues for a station of an unknown model, for one that reports another serial number, and for one that cannot be identified.
- Diagnostics with values only of the registers whose meaning is known; serial numbers, passwords and network names are not in the file.
- A warning in the log if the address of the cloud cannot be looked up (UDP port 53 to 1.1.1.1 and 8.8.8.8), and if the cloud refuses a station.
- English and Russian.

Known limits:

- The controls were written and restored on a real Elite 200 V2. On the Elite 100 V2, which uses the same registers, only reading was checked.
- The exchange after a cold start of a station is known from another model (EL30V2). It has not been seen on the two supported models yet.
- The scale of the battery temperatures is not finally proven for these models.
- The loss of the grid and running on battery are known from an Elite 100 V2 of another project. They have not been checked on an Elite 200 V2.
