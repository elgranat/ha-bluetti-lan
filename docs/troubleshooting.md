# Troubleshooting

**English** · [Русский](troubleshooting.ru.md) · [Back to the README](../README.md)

**Do not power-cycle the station to repair anything here.** It cuts the power of its loads, and no step on this page needs it.

## The station does not appear

Go through the steps in this order and stop at the first one that is not right.

**1. Is the integration running?**
Open **Settings** > **Devices & services** > **Bluetti LAN**. If you see *Port 18760 is already in use.*, another program has the port, for example a
second integration or container for BLUETTI stations. Stop it; Home Assistant then tries again by itself.

**2. Is there a repair issue?**
Look at **Settings** > **System** > **Repairs**.
- *Unknown BLUETTI model*: the station is connected, but the integration does not know its model. Elite 30 V2, Premium 30 V2, Premium 100 V2 and Premium 200 V2
  need [version 0.2.0b1 or newer](../README.md#experimental-readings-only). Please [report](https://github.com/elgranat/ha-bluetti-lan/issues/new/choose) any other model.
- *A BLUETTI station cannot be identified*: the station sends data, but for a minute nothing that says which one it is. Please report it.
- *The serial numbers of a BLUETTI station do not match* or *The serial number of a BLUETTI station cannot be used*: please report it, too.

**3. Does the DNS answer correctly?**
On a computer in the same network as the station:

```
nslookup iotde.bluettipower.com
```

Take the name of your region. The answer must be the address of Home Assistant. If not, go to [Network setup](network.md#4-check-with-nslookup).

**4. Does the station use this DNS server?**
The computer may be right and the station wrong. Check in the router:
- Is there a second DNS server in the DHCP settings, or another one announced over IPv6? Remove it.
- Is the station in a guest network, an IoT network or a VLAN with another DNS server?
- AdGuard Home and Pi-hole have a query log: does the station ask there, and for which name? That name must lead to Home Assistant. Without such a log add
  records for all [three names](network.md#1-which-names). If the station never asks there, it may [bypass your DNS server](network.md#6-common-pitfalls).

**5. Can Home Assistant be reached on the port?**
On a computer, best in the same network as the station. Windows, in PowerShell:

```
Test-NetConnection 192.168.1.10 -Port 18760
```

`TcpTestSucceeded` must be `True`. Linux or macOS: `nc -vz 192.168.1.10 18760`. If it fails: firewall, separate networks, or a container without host
networking.

**6. Has the station connected again since the change?**
An open connection to the cloud stays open; the station asks the DNS only when it connects again. Restart the router or the Wi-Fi access point, at the earliest
10 minutes after you have saved the records: BLUETTI's own DNS answer is valid for 5 minutes. The station should appear a few minutes after the Wi-Fi is
back. If it is not there after 10 minutes, restart the router or access point once more: the station has probably gone back to the BLUETTI cloud with the
old address, and waiting does not change that.

**7. Does anything arrive at Home Assistant?**
Open **Settings** > **Devices & services** > **Bluetti LAN**. In the three-dot menu of the entry *Bluetti LAN* in the list choose **Download diagnostics**, and look into
the file:

| In the file | Meaning |
|---|---|
| `"connections": 0` | Nobody has connected since the start of the integration. The cause is in steps 3 to 6 |
| `"connections"` is above 0, `"stations"` is empty | Something has connected: a station that has not sent its first report yet (wait a minute), the phone app, or your test of step 5 |
| `"rejected"` is not empty | A station is connected, but cannot be used; `reason` says why: `unknown_model`, `unidentified`, `serial_mismatch` or `unusable_serial` |
| `"registers"` in an entry of `"rejected"` | Only with `unknown_model`: the values that the station sends in the registers that we know from the supported models. On another model a number may mean something else |
| `"other_addresses"` in an entry of `"rejected"` | The station sends data in a form that the integration does not read. The file has only the first registers and lengths, no values. Please report it |
| `"raw_connections"` is above 0 | Something has connected that does not speak MQTT, for example the phone app with its encrypted connection. If it is above 0 although the app has stayed closed since the last reload, the station itself probably uses an encrypted connection: please report it |

Still nothing? [Open an issue](https://github.com/elgranat/ha-bluetti-lan/issues/new/choose) and attach this file. It shows values only of registers whose meaning is known on the supported
models: battery level, powers, energy counters, settings, versions and the like. Of every other block it holds only the first register and the length. **Read it before you publish it**,
above all with an unknown model: there a number may mean something else, perhaps something private.

## The BLUETTI app shows the station as offline

- **Cloud connection** shows *Connected*: the cloud answers. Check the region in the next point.
- **Cloud server** may be the wrong region. Change it in the three-dot menu of the entry *Bluetti LAN*: **Reconfigure**. The DNS records must fit the new choice.
- **Cloud connection** shows *Disconnected*. There are two possible causes:
  - Home Assistant does not reach the cloud. Is the internet up? May Home Assistant open TCP 18760 to the internet and ask 1.1.1.1 or 8.8.8.8 by UDP 53?
    A [warning in the log](#messages-in-the-log) about UDP 53 comes only once per start, and only while no address is known yet or the cloud itself can be
    reached. So its absence proves nothing: look for *no answer to the address lookup* in the [debug log](#debug-log).
  - The cloud refuses the login of the station or closes the connection. Check the region in this case, too. A refused login gives a warning in the log; the
    [debug log](#debug-log) names the reason after *local mode* when the station connects.
- After a failure the station goes back to the cloud at the earliest after 5 minutes, sometimes later.
- Is Home Assistant running? Without it the stations have no cloud.

## Values become unavailable

90 seconds after the last data the entities become unavailable. **Connection** then shows *Disconnected*, and the entity **Last report** (disabled at first) shows the
time of the last data. Usual causes are weak Wi-Fi (see **Wi-Fi signal**) or a router or access point that has restarted. The station comes back by itself.

For the first 90 seconds after a start of Home Assistant, **Connection** is unknown. That is normal. When other entities are normally unknown is in the list of
[entities](entities.md).

## A command fails

| Message | What it means |
|---|---|
| *The station is not connected, the command was not sent.* | Check **Connection** |
| *The previous command is not finished yet.* | Wait some seconds |
| *The station does not accept this value.* | The value is not allowed, or only the app can set it, such as the charging mode *Custom* |
| *The station does not have this setting.* | The station reports the setting as not supported |
| *The other charge limit is not known yet. Try again in half a minute.* | Usual shortly after the station has connected |
| *The lower charge limit must be at least 5 % below the upper one.* | Change the other limit first |
| *The station did not confirm the command. It may still have been carried out: check the state.* | Look at the entity or at the station before you try again |

There is no message at all, and nothing happens? The entity was unavailable. Home Assistant drops such commands without an error; automations must check the
state first.

## A station cannot be deleted

*The station is connected or was connected less than 90 seconds ago. Take it off the Wi-Fi, wait and try again.* A station that connects again comes back.

## Messages in the log

You find warnings under **Settings** > **System** > **Logs**. The texts are in English.

| Text | Meaning |
|---|---|
| *the public DNS servers give no usable address. Does the router answer DNS queries itself?* | The router catches the DNS queries of Home Assistant. Make an exception for it, otherwise there is no cloud |
| *no answer from the DNS servers 1.1.1.1 and 8.8.8.8 about the address of the cloud* | If the internet works, something in the network blocks UDP 53 from Home Assistant to these two. Allow at least one of them. Until then the last known address is used; without one the stations stay in local mode and the app does not reach them |
| *refuses the login of this station* | The BLUETTI cloud does not accept the station. Check the region: **Cloud server** must be the one in which the station is registered |
| *If the router redirects the port, it must leave out the connections of Home Assistant itself* | A port redirect sends the connections of Home Assistant back to it |
| *a frame of an unknown type* | The station sends something new. It is passed on, but there are no values until it connects again. Please report it |
| *has the value ..., which is not known here; it is shown as unknown* | A setting has a value that this integration does not know, probably from another firmware. Please report it |
| *was not confirmed* | A command without an answer, see above |
| *connected, but no usable data for 150 s; closing the connection* | The connection is started anew; no action needed if it stays rare |

### Debug log

The page **Logs** lists only warnings and errors. The debug log also has the lines *connected*, *disconnected* and *local mode* with the reason:

1. Open **Settings** > **Devices & services** > **Bluetti LAN** and choose **Enable debug logging** in the three-dot menu at the top right of the page.
2. For a problem with the connection or the cloud, choose **Reload** in the three-dot menu of the entry *Bluetti LAN*: the stations connect again, and the
   reason is written then. Wait a few minutes. While it is on, **Show logs** in the box *Debug logging enabled* shows only the lines of this integration.
3. Choose **Disable debug logging** and then **Download** in the box *Debug log ready*.

The downloaded file is the log of the **whole** Home Assistant. Before you publish anything, copy only the lines with `bluetti_lan`. They name a station by its model and
the last four digits of its serial number; replace the digits.
