# Changelog

The version numbers are those of `custom_components/bluetti_lan/manifest.json` and of the releases on GitHub.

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
