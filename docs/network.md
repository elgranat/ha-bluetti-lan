# Network setup

**English** · [Русский](network.ru.md) · [Back to the README](../README.md)

The stations find the BLUETTI cloud by its name. Your DNS server has to answer this name with the address of Home Assistant.

In all examples Home Assistant is **192.168.1.10** and the router is **192.168.1.1**. Put in your own addresses.

1. [Which names](#1-which-names)
2. [A fixed address for Home Assistant](#2-a-fixed-address-for-home-assistant)
3. [Add the records](#3-add-the-records): [Keenetic](#keenetic) · [MikroTik](#mikrotik-routeros) · [OpenWrt](#openwrt) · [pfSense](#pfsense) ·
   [OPNsense](#opnsense) · [UniFi](#unifi-with-a-unifi-gateway) · [ASUS with Merlin](#asus-with-asuswrt-merlin) · [FRITZ!Box](#fritzbox) ·
   [AdGuard Home](#adguard-home) · [Pi-hole](#pi-hole-version-6) · [another router](#the-router-cannot-do-it)
4. [Check with nslookup](#4-check-with-nslookup)
5. [Security: what the network must look like](#5-security-what-the-network-must-look-like)
6. [Common pitfalls](#6-common-pitfalls)

## 1. Which names

| Name | What to do |
|---|---|
| The **Cloud server** chosen in the integration: `iotde.bluettipower.com` (Europe), `iotus.bluettipower.com` (United States) or `iot.bluettipower.com` (no region) | Lead it to Home Assistant |
| `iot.bluettipower.com` | Lead it to Home Assistant as well |
| `gw.bluettipower.com` | **Leave it alone.** It is BLUETTI's HTTPS gateway (app services, files such as firmware, the official integration), and Home Assistant cannot answer it |

- So never redirect the whole domain, and use no wildcard such as `*.bluettipower.com`.
- One record of type **A** (IPv4) for each name is enough. In December 2026 these names had no IPv6 address.
- The examples use `iotde`. For another region put in `iotus`; for "No region" one record for `iot` is all you need.
- **You do not know the region?** The query log of AdGuard Home, Pi-hole or your router shows which name the station asks for. Without such a log add records for
  `iotde`, `iotus` and `iot`: then the station comes in any case. If the BLUETTI app does not see it, choose another **Cloud server** later
  (**Bluetti LAN**, three-dot menu of the entry, **Reconfigure**).

## 2. A fixed address for Home Assistant

The record is useless if Home Assistant gets another address some day. Either reserve the address in the router (often called DHCP reservation or static
lease), or set it in Home Assistant under **Settings** > **System** > **Network**. The second way exists only in Home Assistant OS; with a container reserve the
address in the router or set it on the host.

## 3. Add the records

These steps come from the documentation or the source code of the makers, December 2026. Most of them have **not** been tried with a station, and menus
change with versions. Corrections are welcome.

### Keenetic

In the command line of the router (web version at `http://192.168.1.1/a`, or Telnet/SSH):

```
ip host iotde.bluettipower.com 192.168.1.10
ip host iot.bluettipower.com 192.168.1.10
system configuration save
```

Check with `show dns-proxy`. To undo, always with name **and** address, because without them the command is not limited to one record:

```
no ip host iotde.bluettipower.com 192.168.1.10
no ip host iot.bluettipower.com 192.168.1.10
system configuration save
```

Source: [Keenetic](https://support.keenetic.com/titan/kn-1811/en/45307.html)

### MikroTik (RouterOS)

```
/ip/dns/static/add name=iotde.bluettipower.com address=192.168.1.10 ttl=5m
/ip/dns/static/add name=iot.bluettipower.com address=192.168.1.10 ttl=5m
/ip/dns/cache/flush
```

- Set the short `ttl`: the default is one day, and when you change or remove the record later, a station may keep its old answer for that long. Leave
  `match-subdomain` off.
- The router must answer the home network: `/ip/dns/set allow-remote-requests=yes`. Then port 53 must be closed towards the internet; the default
  firewall does that.
- `dns-server` in `/ip/dhcp-server/network` must be the address of the router.

Source: [MikroTik](https://manual.mikrotik.com/docs/network-management/dns)

### OpenWrt

In LuCI: **Network** > **DNS** > **DNS Records** > **Hostnames** (24.10: **Network** > **DHCP and DNS** > **DNS Records** > **Hostnames**). Add two
entries with **Hostname** `iotde.bluettipower.com` and `iot.bluettipower.com`, **IP address** `192.168.1.10`, then save and apply.

In `/etc/config/dhcp` the same looks like this:

```
config domain
	option name 'iotde.bluettipower.com'
	option ip '192.168.1.10'

config domain
	option name 'iot.bluettipower.com'
	option ip '192.168.1.10'
```

After editing the file run `/etc/init.d/dnsmasq reload`.

The rebind protection of OpenWrt does not touch these entries. If OpenWrt asks another DNS server in your home that holds the records, add the names there
under **Filter** > **Domain whitelist**.

Source: [LuCI](https://github.com/openwrt/luci), [OpenWrt](https://github.com/openwrt/openwrt)

### pfSense

**Services** > **DNS Resolver** > **Host Overrides**, two entries, then save and apply:

| Host | Domain | IP Address |
|---|---|---|
| `iotde` | `bluettipower.com` | `192.168.1.10` |
| `iot` | `bluettipower.com` | `192.168.1.10` |

Leave **DNS Servers** empty in the DHCP settings; then pfSense gives itself to the devices.

Source: [Netgate](https://docs.netgate.com/pfsense/en/latest/services/dns/resolver-host-overrides.html)

### OPNsense

**Services** > **Unbound DNS** > **Overrides**, two host overrides, then save and apply:

| Host | Domain | Type | IP address | TTL (seconds) |
|---|---|---|---|---|
| `iotde` | `bluettipower.com` | A | `192.168.1.10` | 300 |
| `iot` | `bluettipower.com` | A | `192.168.1.10` | 300 |

Do not use `*` as host.

Source: [OPNsense](https://docs.opnsense.org/manual/unbound.html)

### UniFi, with a UniFi gateway

- Network 9.4: **Settings** > **Policy Table** > **Create New Policy** > **DNS**
- Network 9.3: **Settings** > **Policy Engine** > **DNS** > **Create DNS Record**

Type **Host (A)**, **Domain Name** `iotde.bluettipower.com`, **IP Address** `192.168.1.10`; a second one for `iot.bluettipower.com`. The devices must use the
gateway as their DNS server. If you use another DNS server at home, look at **Content Filtering**: it redirects DNS traffic to the gateway.

Source: [Ubiquiti](https://help.ui.com/hc/en-us/articles/15179064940439)

### ASUS with Asuswrt-Merlin

1. **Administration** > **System**: enable **JFFS custom scripts and configs** and SSH.
2. Add this line to `/jffs/configs/dnsmasq.conf.add`:

   ```
   address=/iotde.bluettipower.com/iot.bluettipower.com/192.168.1.10
   ```

3. Run `service restart_dnsmasq`.
4. **LAN** > **DHCP Server**: **DNS Server 1** is the router, **Advertise router's IP in addition to user-specified DNS** is off.

Never write `address=/bluettipower.com/...`: that would catch `gw` as well. **LAN** > **DNS Director** can send devices to another DNS server and so past
these records. We have not checked the original ASUS firmware.

Source: [Asuswrt-Merlin wiki](https://github.com/RMerl/asuswrt-merlin.ng/wiki/Custom-domains-with-dnsmasq)

### FRITZ!Box

We have found no documented way to add such a record in a FRITZ!Box. Use [AdGuard Home](#adguard-home) or [Pi-hole](#pi-hole-version-6), and let the
FRITZ!Box announce it: enter its address as **Local DNS server** under **Home Network** > **Network** > **Network Settings**, in the IPv4 settings (with the
advanced view). In the guest network a FRITZ!Box always gives itself as DNS server.

Source: [Pi-hole guide for the FRITZ!Box](https://docs.pi-hole.net/routers/fritzbox/)

### AdGuard Home

Also available as an app for Home Assistant OS.

1. **Filters** > **DNS rewrites** > **Add DNS rewrite**: domain `iotde.bluettipower.com`, answer `192.168.1.10`.
2. The same for `iot.bluettipower.com`. No `*.` in front.
3. The router must give the address of AdGuard Home to all devices as their **only** DNS server (DHCP settings of the router).

As an app it needs a static address **and** static external DNS servers (for example those of your provider) for Home Assistant itself, both set under
**Settings** > **System** > **Network**. An address that is only reserved in the router is not enough here. If AdGuard Home runs on the same machine as Home
Assistant, the whole home has no DNS while that machine is down.

Source: [AdGuard Home](https://github.com/AdguardTeam/AdGuardHome) and its [configuration](https://adguard-dns.io/kb/adguard-home/configuration/),
[app](https://github.com/hassio-addons/app-adguard-home/blob/main/adguard/DOCS.md)

### Pi-hole, version 6

**Settings** > **Local DNS Records** > **List of local DNS records**: domain `iotde.bluettipower.com`, IP `192.168.1.10`, **+**. The same for
`iot.bluettipower.com`. Do not use a CNAME record. The router must give the address of Pi-hole to all devices as their **only** DNS server.

Source: [Pi-hole settings page](https://github.com/pi-hole/web/blob/master/settings-dnsrecords.lp), [`dns.hosts`](https://docs.pi-hole.net/ftldns/configfile/)

### The router cannot do it

1. Run AdGuard Home or Pi-hole at home, and enter it as the only DNS server in the DHCP settings of the router.
2. If the router has no such field, switch its DHCP server off and use the one of AdGuard Home or Pi-hole. Never run both.
3. Last resort: a port redirect in the router, TCP 18760 only. It **must leave out Home Assistant itself**, or its own connections to the cloud
   come back to it. We have no tested recipe.

## 4. Check with nslookup

On a computer in the same network (Windows, macOS, Linux):

```
nslookup iotde.bluettipower.com
nslookup iot.bluettipower.com
nslookup gw.bluettipower.com
```

| Name | Right answer |
|---|---|
| `iotde` (or your region), `iot` | `192.168.1.10`, the address of Home Assistant, and nothing else |
| `gw` | A public address, **not** Home Assistant |

Wrong answer? Ask the DNS server that holds the records directly: `nslookup iotde.bluettipower.com 192.168.1.1` if that is the router. If it is AdGuard Home or
Pi-hole, put its address at the end instead.

- Right now, but wrong without the address at the end: the computer uses another DNS server, and perhaps the station does too. See the pitfalls below.
- Wrong in both cases: the record is missing, has a typing error or has not been applied.

On Windows, `ipconfig /flushdns` clears old answers. A phone with **Private DNS** or a browser with DNS over HTTPS asks somebody else: do not test with them.

## 5. Security: what the network must look like

- **Port 18760 has no password.** Whoever can reach it and knows the serial number of a station can pass for it. The number alone is not enough while the
  station is connected and sends data, but a forged report with it is, and so is the number
  from a client that has the same address as the station (NAT, or a redirect with masquerading). The port must be reachable only from the trusted
  home network: not from guest networks, and **never from the internet**. Do not add a port forwarding for it.
- **The traffic is not encrypted**, the login of the station included: neither to Home Assistant nor from there to the BLUETTI cloud. The station itself
  does it that way, with or without this integration.
- **The stations must reach Home Assistant**: if they are in another network (IoT, VLAN), allow TCP 18760 from there to Home Assistant.
- **Home Assistant must reach the internet** for the app to work: TCP 18760 to the BLUETTI cloud, and UDP 53 to 1.1.1.1 or 8.8.8.8. It asks these two
  directly for the real address of the cloud and accepts only a public one. If both are silent, there is one warning in the log per
  start, but only while no address is known yet or the cloud itself can be reached.
- **No TCP proxy in between** (nginx stream, socat, Docker Desktop). It can deliver a command later that Home Assistant has reported as failed. Run a
  container with host networking.
- While Home Assistant or the integration is off, the stations have no cloud either. **Remove the DNS records before you remove the integration.**

## 6. Common pitfalls

- **A second DNS server** such as 8.8.8.8 in the DHCP settings. Devices may ask either of them, so a station can still go past Home Assistant. Give out only the
  server with the records.
- **IPv6**: the router or the provider may announce another DNS server over IPv6. Let it announce the same server, or none.
- **The router catches all DNS queries**, also those of Home Assistant to 1.1.1.1. Then the integration finds no address of the cloud, and the log says *the
  public DNS servers give no usable address. Does the router answer DNS queries itself?* Make an exception for Home Assistant.
- **The router or a firewall blocks UDP 53 to 1.1.1.1 and 8.8.8.8**, for example to make everybody use the home DNS server. The integration then finds no address
  of the cloud, or keeps using the last one it knew. Allow at least one of the two for Home Assistant.
- **Old answers**: BLUETTI's own DNS answer is valid for 5 minutes. A station that connects again before that goes back to the BLUETTI cloud with the old address
  and stays there; waiting does not help. Wait about 10 minutes after saving the records, then restart the router or access point, once more if necessary. Do
  not power-cycle the station.
- **A station that bypasses your DNS server**: another project reports that some BLUETTI devices now and then ask the public server 114.114.114.114 directly. We have not
  checked it. A DNS record does not help then; the router needs a rule that redirects the queries to 114.114.114.114 to your own DNS server.
- **Guest network**: devices there often cannot reach Home Assistant at all.

Everything is right and still no station? [Troubleshooting](troubleshooting.md)
