<!-- ha-marketplace:exclude-start -->
<img src="custom_components/bluetti_lan/brand/icon.png" width="96" alt="Bluetti LAN icon">
<!-- ha-marketplace:exclude-end -->

# Bluetti LAN

**English** · [Русский](README.ru.md)

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/elgranat/ha-bluetti-lan)](https://github.com/elgranat/ha-bluetti-lan/releases)
[![Home Assistant 2026.12.3+](https://img.shields.io/badge/Home%20Assistant-2026.12.3%2B-18bcf2?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Validate](https://github.com/elgranat/ha-bluetti-lan/actions/workflows/validate.yml/badge.svg)](https://github.com/elgranat/ha-bluetti-lan/actions/workflows/validate.yml)
[![Tests](https://github.com/elgranat/ha-bluetti-lan/actions/workflows/tests.yml/badge.svg)](https://github.com/elgranat/ha-bluetti-lan/actions/workflows/tests.yml)
[![License](https://img.shields.io/github/license/elgranat/ha-bluetti-lan)](LICENSE)
<!-- ha-marketplace:exclude-end -->

See and control a BLUETTI Elite 200 V2 or Elite 100 V2 in Home Assistant over your own network. It keeps working when the internet is down, and the
BLUETTI app keeps working too.

No Bluetooth, no BLUETTI account in Home Assistant, no extra hardware and no MQTT broker. You do need to add one or two records to your home DNS.

<img src="docs/images/device.png" width="880" alt="Device page of an Elite 200 V2 in Home Assistant: controls, sensors and diagnostics">

> [!WARNING]
> - Switching **AC output** or **DC output** off cuts the power of everything connected there.
> - Never switch off the output that feeds Home Assistant, the router or the Wi-Fi access point. You lose the connection, and only the button on
>   the station brings it back. An eco mode can switch an output off by itself, too.
> - Port 18760 has no password and the traffic of the stations is not encrypted. Use it only in a trusted home network and never forward the port
>   from the internet.
> - While Home Assistant is down, the stations have no cloud either, and the app does not reach them.

## Supported devices

| Model | Readings | Controls | Checked on real stations | Firmware |
|---|---|---|---|---|
| Elite 200 V2 | Yes | Yes | Fully | ARM 2185.11, DSP 2184.09, BMS 1068.11, IoT 8024.14 |
| Elite 100 V2 | Yes | Yes | Fully | ARM 2186.18, DSP 2200.16, BMS 1083.08, IoT 8024.14 |

Checked with Home Assistant 2026.12.3. What nobody has seen on these models yet is under [Known limitations](README.md#known-limitations).

### Experimental, readings only

These four are shown, but cannot be switched or set from Home Assistant. We have none of them here; everything rests on what others have published.

| Model | What it rests on | What is not known |
|---|---|---|
| Elite 30 V2 | Several owners have read it over the same Wi-Fi link in other projects, a power cut included | Whether the bit with which it reports the grid goes out in a power cut |
| Premium 30 V2 | One owner has read it over the same link in another project, for more than a month | A power cut: nobody has published one. Its grid bit is a guess, too |
| Premium 100 V2 | The registers, but only over Bluetooth. One owner's station has the firmware versions of our Elite 100 V2 | Its Wi-Fi link: nobody has seen it. If it differs, no device appears. Its grid bit is a guess, too |
| Premium 200 V2 | The registers, but only over Bluetooth. One owner's station fits the Elite 200 V2 | Its Wi-Fi link: nobody has seen it. If it differs, no device appears. Its grid bit is a guess, too |

Not every value has been compared by an owner: grid frequency, output voltage, current and frequency, solar voltage and current, Wi-Fi signal and the firmware versions
are taken over from the Elite 200 V2 and Elite 100 V2.

- **They need version 0.2.0b1 or newer.** That is a pre-release, so a normal installation can still give you 0.1.0, which reports an *Unknown BLUETTI model*. Take the
  source code of 0.2.0b2, marked *Pre-release*, from the [releases](https://github.com/elgranat/ha-bluetti-lan/releases) (the one marked *Latest* is still 0.1.0)
  and copy the folder by hand, see [Installation](README.md#installation).
- **Grid** follows the events of the station at once. A regular report shows *On* only if the station reports the grid and also measures at least 50 V
  there. If the mains voltage only sags and the station changes to its battery, **Grid** can still show *On*. The plug test below does not show this case, so do not let
  anything important depend on **Grid** on these models.
- They have fewer entities: [Experimental models](docs/entities.md#experimental-models).

**You have one of them? Please check it:**

1. **No device appears?** That is an important result too, above all for the Premium 100 V2 and Premium 200 V2. Go through steps 1 to 6 of
   [The station does not appear](docs/troubleshooting.md#the-station-does-not-appear). Then close the BLUETTI app on the phone, choose **Reload** in the three-dot menu of the
   entry *Bluetti LAN*, wait 10 minutes, and only then download the diagnostics (step 7 there) and send them. The app connects to the same port, and the file counts all
   connections since the last start or reload.
2. **Look at Grid first, with the station on the mains.** If it shows *Off*, or is still unavailable after two minutes, please report that at once: this model probably marks
   the grid in another way (bit 4 of register 124). In any case [download the diagnostics](docs/troubleshooting.md#the-station-does-not-appear) now (step 7 there).
3. Compare the values with the BLUETTI app, above all those named above as not compared: on the mains, on battery with a load that you know, and with sun if you have a panel.
4. Pull the mains plug of the charged station for two minutes. **Grid** must change to *Off* within seconds, stay *Off*, and come back when you plug it in again.
   At the end of the two minutes, **at least one minute after you pulled the plug and before you plug it in again**, download the diagnostics a second time. An earlier file still
   holds the values from before.
5. Note the four firmware versions in the app (**My Devices** > three dots > **Upgrade**), and look through both files before you send them.

Send the results, good ones too, with the form [New model](https://github.com/elgranat/ha-bluetti-lan/issues/new/choose) or in a new issue.

### Any other model

The station stays connected to the BLUETTI cloud, but gets no device. Home Assistant then shows a repair issue; please send its text and the diagnostics with the form
[New model](https://github.com/elgranat/ha-bluetti-lan/issues/new/choose). The file then holds the battery level, powers, energy counters, settings and versions that the
station reports. On an unknown model a number may mean something else, perhaps something private, so look through the file first.

## Before you start

- **Home Assistant 2026.12.3 or newer**, as Home Assistant OS or as a container with host networking.
- **A fixed IP address** for Home Assistant.
- **A DNS server at home where you can add a record**: many routers can do it, otherwise AdGuard Home or Pi-hole. See [Network setup](docs/network.md).
- **TCP port 18760** of Home Assistant can be reached by the stations and is not used by another program.
- **Home Assistant can reach the internet** on TCP 18760, and 1.1.1.1 or 8.8.8.8 on UDP 53. Without this the BLUETTI app does not work.
- The station is already connected to your Wi-Fi with the BLUETTI app.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=elgranat&repository=ha-bluetti-lan&category=integration)

The Marketplace is a part of Home Assistant and has replaced HACS. It needs a connection to a free GitHub account and asks for it. The first time it also shows a warning, which you have to read and accept before anything can be installed; each user of Home Assistant does this once. Use the button, or do it by hand:

1. Open **Settings** > **Marketplace** and select **Add from link**.
2. Enter `elgranat/ha-bluetti-lan` and select **Add**.
3. Open **Bluetti LAN** in the list and select **Install**.
4. Restart Home Assistant if it asks for it.

Without the Marketplace: copy `custom_components/bluetti_lan` into the folder `custom_components` of your configuration and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Setup

**1. Add the integration.** Do this before the DNS step, so that somebody is there when the stations come.

[![Open your Home Assistant instance and start setting up Bluetti LAN.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=bluetti_lan)

By hand: **Settings** > **Devices & services** > **Add integration** > **Bluetti LAN**.

| Field | What to enter |
|---|---|
| **Cloud server** | The region in which the stations are registered: *Europe (iotde.bluettipower.com)*, *United States (iotus.bluettipower.com)* or *No region (iot.bluettipower.com)*. Not sure? See [Which names](docs/network.md#1-which-names) |
| **Port** | Leave 18760 |

<img src="docs/images/config-flow.png" width="560" alt="Setup dialog of Bluetti LAN with the fields Cloud server and Port">

**2. Add the DNS records.** The name of the chosen server and `iot.bluettipower.com` must both lead to the address of Home Assistant. Leave
`gw.bluettipower.com` alone, and use no wildcard. Steps for each router: [Network setup](docs/network.md).

**3. Check them** on a computer: `nslookup iotde.bluettipower.com` (or the name of the server you chose) and `nslookup iot.bluettipower.com` must give the address of Home Assistant, for example 192.168.1.10.

**4. Let the station connect again.** Wait about 10 minutes after you have saved the records: BLUETTI's own DNS answer is valid for 5. Then restart the
router or the Wi-Fi access point, for example on its own web page. That ends the old connection.

**5. Wait a few minutes.** The station appears by itself, named after its model and the last four digits of its serial number, for example
*Elite 200 V2 0123*. Not there 10 minutes after the Wi-Fi is back? It has probably gone back to the BLUETTI cloud with the old address, and waiting does not
change that: restart the router or access point once more. **Do not power-cycle the station**: that cuts the power of its loads.

<img src="docs/images/integration.png" width="880" alt="Page of the Bluetti LAN integration with the connected stations">

**All is well** if **Connection** and **Cloud connection** show *Connected* on the device page and the BLUETTI app still shows the station.

## Entities

| Group | What you get |
|---|---|
| Controls | AC output, DC output, Work mode |
| Settings | Charging mode, eco modes for AC and DC, Power lifting, Lower charge limit, Upper charge limit, Screen timeout |
| Battery | Battery level, Charging state, Time remaining, Time to full, Battery health |
| Outputs | Power of the AC and DC outputs; voltage, current and frequency; Inverter state |
| Grid | Grid, Grid power, Grid voltage, Grid current, Grid frequency |
| Solar | Solar input, Solar power |
| Energy | AC output energy, DC output energy, Solar energy, Grid energy |
| Diagnostics | Connection, Cloud connection, Station fault, Wi-Fi signal, firmware versions, details of the battery and its cells; many are disabled at first |

The experimental models have only a part of these, and all of it read-only. All names, units and meanings: [Entities](docs/entities.md).

## How it works

The station finds the BLUETTI cloud by its name, and your DNS leads it to Home Assistant instead. Home Assistant connects to the real cloud, passes the traffic
on in both directions and reads the reports of the station. When a station connects, it first subscribes to `PUBLIC/<model>/POWER` and then to
`SUB/<model>/<serial>`; the second name tells Home Assistant which station it is.

- **Updates**: the station reports about every 30 seconds; switching an output shows at once. After 90 seconds without data its entities become unavailable.
- **Commands** count as done only when the station has confirmed them. Otherwise you see an error, with one exception: a command to an unavailable entity,
  see [Example automation](README.md#example-automation).
- **Without the internet** Home Assistant answers the station itself, usually within a minute. Values and control go on, **Cloud connection** changes to
  *Disconnected*, and the app has no connection. A station that connects during the outage is served as well, even if it has never been here before.
- **When the cloud is back**, the station returns to it by itself, at the earliest 5 minutes after the failure. For this it connects once more.

Details: [Protocol](docs/protocol.md).

## Example automation

**Check the state first.** Home Assistant drops a command to an unavailable entity without any error. That is the same with every integration.

This example switches the DC output off in a power cut when the battery is below 30 %, and tells you if that did not work. Use your own entity ids, and not
a station whose DC output feeds the router or Home Assistant. **Try it before you rely on it**: pull the mains plug of the charged station once and check
that **Grid** changes to *Off*.

```yaml
alias: Save the battery in a power cut
triggers:
  - trigger: state
    entity_id: binary_sensor.elite_200_v2_0123_grid
    to: "off"
  - trigger: numeric_state
    entity_id: sensor.elite_200_v2_0123_battery_level
    below: 30
conditions:
  - condition: state
    entity_id: binary_sensor.elite_200_v2_0123_grid
    state: "off"
  - condition: numeric_state
    entity_id: sensor.elite_200_v2_0123_battery_level
    below: 30
  - condition: state # "on" also means: not unavailable
    entity_id: switch.elite_200_v2_0123_dc_output
    state: "on"
actions:
  - action: switch.turn_off
    target:
      entity_id: switch.elite_200_v2_0123_dc_output
    continue_on_error: true
  - if:
      - condition: not
        conditions:
          - condition: state
            entity_id: switch.elite_200_v2_0123_dc_output
            state: "off"
    then:
      - action: persistent_notification.create
        data:
          message: The DC output of the station could not be switched off.
```

## Known limitations

- **The loss of the grid and running on battery** (Grid *Off*, Charging state *Discharging*, Time remaining) are known from an Elite 100 V2 of another
  project. We have not checked them on an Elite 200 V2.
- Taken from other projects and not yet seen on an Elite 200 V2 or Elite 100 V2: the exchange after a cold start, values during a recharge (**Time to full**), solar input
  with sun, and most states of **Inverter state**.
- The scale of the battery temperatures is not finally proven.
- **Station fault** does not report everything: an overload did not show there. *OK* is no proof that all is well.
- An Elite 30 V2 reconnects often on weak Wi-Fi, as another project reports. More about the [experimental models](README.md#experimental-readings-only).
- One region for all stations of one Home Assistant. Firmware updates and the schedule stay in the BLUETTI app.

## Troubleshooting

<details><summary>The station does not appear</summary>

Check the DNS answer with `nslookup`, then restart the router or access point once more. All steps in order:
[The station does not appear](docs/troubleshooting.md#the-station-does-not-appear).
</details>
<details><summary>The BLUETTI app shows the station as offline</summary>

Look at **Cloud connection**, the internet and the region: [The BLUETTI app shows the station as offline](docs/troubleshooting.md#the-bluetti-app-shows-the-station-as-offline).
</details>
<details><summary>Values become unavailable, or a command fails</summary>

See [Values become unavailable](docs/troubleshooting.md#values-become-unavailable) and [A command fails](docs/troubleshooting.md#a-command-fails).
</details>

## Removal

1. **Remove the DNS records first.** Otherwise the stations have no cloud and the app does not find them.
2. Check with `nslookup` that a public address comes back for every name you had redirected, for example `iotde.bluettipower.com` and `iot.bluettipower.com`.
3. Delete **Bluetti LAN** under **Settings** > **Devices & services**, then uninstall it in the Marketplace. Installed by hand: delete the folder
   `custom_components/bluetti_lan` and restart Home Assistant.

The stations go back to the cloud by themselves when they connect again and the lifetime (TTL) of your own record has run out. On a MikroTik without a `ttl` that is
one day. Do the same if you only disable the integration for a longer time.

## Other ways to connect a BLUETTI station

- [BLUETTI, official](https://github.com/bluetti-official/bluetti-home-assistant): through the BLUETTI account and cloud, many models, among them the
  Elite 200 V2 and Elite 100 V2, no change to the network. If it does what you need, it is the simpler choice.
- [BLUETTI Modbus](https://www.home-assistant.io/integrations/bluetti_modbus), built in, and its
  [community edition](https://github.com/bluetti-community/hassio-bluetti-modbus): local, for other models.
- [hassio-bluetti-bt](https://github.com/Patrick762/hassio-bluetti-bt): Bluetooth; its [library](https://github.com/Patrick762/bluetti-bt-lib) lists readings
  of the Elite 100 V2, but not the Elite 200 V2.
- [ha-bluetti-local](https://github.com/citroale90/ha-bluetti-local): the same way as here, for Elite 30 V2 and Premium 30 V2, read-only.

All of this is what their own pages said in December 2026.

## Credits and disclaimer

The code is our own, but it builds on what others have found out and published: citroale90/ha-bluetti-local, Patrick762/bluetti-bt-lib,
bluetti-community/bluetti-registers, JordiGrasvi/bluetti-elite200v2-mqtt, bluetti-official/bluetti-home-assistant, mikemccllstr/voltkeeper,
Ellmondo/bluetti-bt-connect-lib, vitaliy-shatskiy/bluetti-watcher, sambarlick/bluetti-local, Tscherno/bluetti-ups-emulator and nlimper/bluetti-bt-lib. Details are in [NOTICE](NOTICE). Thank you!

This is an unofficial project. It is not affiliated with, endorsed by or supported by BLUETTI. BLUETTI, its logo and the names of its products are trademarks of
their owner. [MIT License](LICENSE), not covering the BLUETTI mark in the icon, without any warranty: you use it at your own risk. See also the [changelog](CHANGELOG.md) and
[how to contribute](CONTRIBUTING.md).
