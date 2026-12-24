# Entities

**English** · [Русский](entities.ru.md) · [Back to the README](../README.md)

All entities of one station, with the names that Home Assistant shows. "Disabled" means that the entity exists, but you have to enable it on the page
of the device first.

- **Unavailable**: the station has sent nothing for 90 seconds, or not the part that belongs to this entity. Only **Connection** and **Last report** stay available.
- **Unknown**: the station is there, but there is no usable value. That is normal for **Connection**, **Cloud connection** and **Last report** shortly after a start (all
  others are unavailable until their part has come), for a value that the station marks as not
  supported or that is outside the plausible range, and for a setting after a command that was not confirmed, until the next report. The last column names
  what is normal beyond that.
- The entities of the single cells and the temperature sensors are created when the station has reported how many cells it has: 12 on the Elite 200 V2,
  16 on the Elite 100 V2.
- Elite 30 V2, Premium 30 V2, Premium 100 V2 and Premium 200 V2 have only the entities listed under [Experimental models](#experimental-models).
- Values are updated about every 30 seconds; the outputs, **Grid**, **Solar input** and **Battery level** also at once when the station reports a change.

## Controls

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| AC output | On / Off | Enabled | The AC output. **Off cuts the power of everything connected to it** |  |
| DC output | On / Off | Enabled | The DC output. **Off cuts the power of everything connected to it** |  |
| Work mode | Custom / Self-consumption / Backup / Savings | Enabled | The work mode as in the app. *Custom* follows the schedule that is set in the app | The station reports a mode that is not in this list |

## Settings

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| Charging mode | Standard / Silent / Turbo / Custom | Enabled | How fast the station charges from the grid. *Custom* is only shown: it can be set in the app only |  |
| DC eco mode | On / Off | Enabled | The station switches the DC output off by itself when its load stays below the threshold for the time of the delay |  |
| DC eco delay | 1 h / 2 h / 3 h / 4 h | Enabled | Delay of the DC eco mode |  |
| DC eco threshold | W | Enabled | Threshold of the DC eco mode, 5 to 20 W |  |
| AC eco mode | On / Off | Enabled | The same as the DC eco mode, for the AC output |  |
| AC eco delay | 1 h / 2 h / 3 h / 4 h | Enabled | Delay of the AC eco mode |  |
| AC eco threshold | W | Enabled | Threshold of the AC eco mode, 10 to 40 W |  |
| Power lifting | On / Off | Enabled | The function of the same name in the BLUETTI app |  |
| Lower charge limit | % | Enabled | Lower limit of the charge, 5 to 100 %, at least 5 % below the upper one |  |
| Upper charge limit | % | Enabled | Upper limit of the charge, 5 to 100 % |  |
| Screen timeout | 30 seconds / 1 minute / 5 minutes / Never | Enabled | When the screen of the station goes dark |  |

## Battery

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| Battery level | % | Enabled | Charge of the battery |  |
| Charging state | Idle / Charging / Discharging | Enabled | Whether the battery is being charged or discharged |  |
| Time remaining | min | Enabled | Time until the battery is empty, estimated by the station | While charging; while idle on the grid; from 99.9 hours up |
| Time to full | min | Enabled | Time until the battery is charged, estimated by the station | Always when the battery is not charging |
| Battery health | % | Enabled | Health of the battery as the station reports it |  |

## Outputs

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| AC output power | W | Enabled | Power taken from the AC output |  |
| DC output power | W | Enabled | Power taken from the DC output |  |
| Output voltage | V | Enabled | Voltage of the AC output |  |
| Output current | A | Enabled | Current of the AC output |  |
| Output frequency | Hz | Enabled | Frequency of the AC output |  |
| Inverter state | Off / Off-grid / Bypass / On grid / Charging from the grid / Discharging on grid / Fault / Off-grid fault | Enabled | What the inverter is doing. Most states have not been seen on these models yet | The station reports a state that is not in this list |

## Grid

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| Grid | On / Off | Enabled | *On* means that the station has the grid. The change to *Off* has not been checked on an Elite 200 V2 yet |  |
| Grid power | W | Enabled | Power taken from the grid |  |
| Grid voltage | V | Enabled | Voltage of the grid |  |
| Grid current | A | Enabled | Current taken from the grid |  |
| Grid frequency | Hz | Enabled | Frequency of the grid |  |

## Solar

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| Solar input | On / Off | Enabled | *On* means that the station reports solar input. Without sun it is *Off*, even if the panel still gives some voltage |  |
| Solar power | W | Enabled | Power from the solar panels |  |

## Energy

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| AC output energy | kWh | Enabled | Counter of the station: energy given out by the AC output |  |
| DC output energy | kWh | Enabled | Counter of the station: energy given out by the DC output |  |
| Solar energy | kWh | Enabled | Counter of the station: energy from the solar panels |  |
| Grid energy | kWh | Enabled | Counter of the station: all energy from the grid, including what goes straight through to the loads |  |

The energy counters belong to the station, so they do not start at 0. They can be used in the energy dashboard of Home Assistant.

## Diagnostics

| Entity | Unit or states | At first | Meaning | Also unknown |
|---|---|---|---|---|
| Connection | Connected / Disconnected | Enabled | *Connected* while the station sends data; always available | After a start, until the first data, for at most 90 seconds |
| Cloud connection | Connected / Disconnected | Enabled | *Connected* when the BLUETTI cloud has answered the station, *Disconnected* while Home Assistant answers it | Until the cloud has answered for the first time |
| Station fault | OK / Problem | Enabled | *Problem* when the station reports a fault or a warning; the attribute *Codes* has the numbers that the BLUETTI app shows, for example E114. An overload did not show here: *OK* is no proof that all is well | If the station marks all its fault registers as not supported |
| Wi-Fi signal | dBm | Enabled | Strength of the Wi-Fi at the station; closer to 0 is better |  |
| Last report | Time | Disabled | Time of the last report; stays available while the station is away | Until the first report after a start |
| Battery voltage | V | Enabled | Voltage of the battery |  |
| Battery current | A | Enabled | Current of the battery | If the station reports a negative number |
| Battery power | W | Disabled | Power of the battery, calculated from voltage and current, without a direction: see Charging state |  |
| Battery capacity | mAh | Enabled | Capacity of the battery as the station reports it |  |
| Battery maintenance | Not needed / Due / In progress / Finished / Stopped / Due, conditions not met | Disabled | Maintenance of the battery. The meaning is taken from another model; so far we have seen only *Not needed* |  |
| Battery temperature | °C | Enabled | Temperature of the battery. **The scale is not finally proven** |  |
| Lowest battery temperature | °C | Disabled | The coldest place of the battery, same scale |  |
| Highest battery temperature | °C | Disabled | The warmest place of the battery, same scale |  |
| Battery temperature sensor 1-4 | °C | Disabled | The single sensors, same scale | The station has fewer sensors |
| Lowest cell voltage | mV | Enabled | Voltage of the cell with the lowest one |  |
| Highest cell voltage | mV | Enabled | Voltage of the cell with the highest one |  |
| Cell voltage spread | mV | Enabled | Difference between these two |  |
| Cell 1, 2 and so on | mV | Disabled | Voltage of each cell |  |
| Solar voltage | V | Enabled | Voltage at the solar input |  |
| Solar current | A | Enabled | Current at the solar input |  |
| Inverter power | W | Disabled | Power of the inverter; can be negative |  |
| 5 V output power | W | Disabled | Power of the 5 V outputs |  |
| 5 V output current | A | Disabled | Current of the 5 V outputs |  |
| 12 V output power | W | Disabled | Power of the 12 V outputs |  |
| 12 V output current | A | Disabled | Current of the 12 V outputs |  |
| 24 V output power | W | Disabled | Power of the 24 V outputs |  |
| 24 V output current | A | Disabled | Current of the 24 V outputs |  |
| Grid current limit | A | Enabled | Limit of the current from the grid; only shown |  |
| Discharge current limit | A | Disabled | Limit of the discharge current; only shown |  |
| Schedule | On / Off | Disabled | Whether the schedule is on; only shown, change it in the app |  |
| Schedule slot 1-6 | Text | Disabled | Start and end, for example 23:00-07:00; the attribute *Action* says what the station does then |  |
| ARM firmware | Version | Enabled | Version of the main controller; also shown as the firmware of the device | The station does not report it |
| DSP firmware | Version | Enabled | Version of the DSP | The station does not report it |
| BMS firmware | Version | Enabled | Version of the battery management | The station does not report it |
| IoT firmware | Version | Enabled | Version of the Wi-Fi module |  |

## Experimental models

Elite 30 V2, Premium 30 V2, Premium 100 V2 and Premium 200 V2 have 36 entities, all of them read-only. The names and meanings are those of the tables above.

| Group | Entities |
|---|---|
| Battery | Battery level, Charging state, Time remaining, Time to full |
| Outputs | AC output power, DC output power, Output voltage, Output current, Output frequency |
| Grid | Grid, Grid power, Grid voltage, Grid current, Grid frequency |
| Solar | Solar power |
| Settings, only shown, under Diagnostics | AC output, DC output, Charging mode, DC eco mode, DC eco delay, DC eco threshold, AC eco mode, AC eco delay, AC eco threshold, Power lifting, Screen timeout |
| Diagnostics | Solar voltage, Solar current, Connection, Cloud connection, Wi-Fi signal, Last report (disabled at first), ARM firmware, DSP firmware, BMS firmware, IoT firmware |

- Not every value shown has been compared by an owner: grid frequency, output voltage, current and frequency, solar voltage and current, Wi-Fi signal and the firmware versions
  are taken over from the Elite 200 V2 and Elite 100 V2.
- The other entities are left out until an owner has compared their values. An energy counter, for example, would spoil the long-term statistics if it were wrong.
- An entity stays unavailable if the station does not send its register. This can happen with **Screen timeout**.
- An event of the station switches **Grid** at once, *On* or *Off*. A regular report needs two things to show *On*: the station reports the grid, and the grid voltage that it measures after that is at least 50 V. Below 50 V, or as soon as the
  station reports that the grid is gone, it is *Off*. If one of the two is no longer reported, it becomes unavailable, after three minutes at the latest.
- **Not certain:** if the mains voltage only sags and the station changes to its battery while 50 V or more are left, **Grid** can go back to *On*. Nobody has seen yet what these
  models report then.

What stands behind each entity: [Protocol](protocol.md#registers-used).
