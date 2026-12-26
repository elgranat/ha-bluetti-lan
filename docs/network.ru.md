# Настройка сети

[English](network.md) · **Русский** · [Назад к описанию](../README.ru.md)

Станции находят облако BLUETTI по имени. Нужно, чтобы ваш DNS-сервер отвечал на это имя адресом Home Assistant.

Во всех примерах Home Assistant это **192.168.1.10**, а роутер **192.168.1.1**. Подставьте свои адреса.

1. [Какие имена](#1-какие-имена)
2. [Постоянный адрес для Home Assistant](#2-постоянный-адрес-для-home-assistant)
3. [Добавить записи](#3-добавить-записи): [Keenetic](#keenetic) · [MikroTik](#mikrotik-routeros) · [OpenWrt](#openwrt) · [pfSense](#pfsense) ·
   [OPNsense](#opnsense) · [UniFi](#unifi-со-шлюзом-unifi) · [ASUS с Merlin](#asus-с-asuswrt-merlin) · [FRITZ!Box](#fritzbox) ·
   [AdGuard Home](#adguard-home) · [Pi-hole](#pi-hole-версия-6) · [другой роутер](#роутер-так-не-умеет)
4. [Проверка через nslookup](#4-проверка-через-nslookup)
5. [Безопасность: какой должна быть сеть](#5-безопасность-какой-должна-быть-сеть)
6. [Частые ошибки](#6-частые-ошибки)

## 1. Какие имена

| Имя | Что делать |
|---|---|
| **Сервер облака**, выбранный в интеграции: `iotde.bluettipower.com` (Европа), `iotus.bluettipower.com` (США) или `iot.bluettipower.com` (без региона) | Направить на Home Assistant |
| `iot.bluettipower.com` | Тоже направить на Home Assistant |
| `gw.bluettipower.com` | **Не трогать.** Это HTTPS-шлюз BLUETTI (службы приложения, файлы, в том числе прошивки, официальная интеграция), и Home Assistant ответить за него не может |

- Поэтому не перенаправляйте весь домен и не используйте маску вида `*.bluettipower.com`.
- На каждое имя достаточно одной записи типа **A** (IPv4). В декабре 2026 года IPv6-адресов у этих имён не было.
- В примерах указан `iotde`. Для другого региона пишите `iotus`, а для варианта «Без региона» хватит одной записи для `iot`.
- **Не знаете свой регион?** В журнале запросов AdGuard Home, Pi-hole или роутера видно, какое имя спрашивает станция. Если такого журнала нет, добавьте записи для
  `iotde`, `iotus` и `iot`: тогда станция придёт в любом случае. Если её не увидит приложение BLUETTI, выберите потом другой **Сервер облака**
  (**Bluetti LAN**, меню с тремя точками у записи, **Перенастроить**).

## 2. Постоянный адрес для Home Assistant

Если адрес Home Assistant однажды сменится, запись станет бесполезной. Закрепите адрес в роутере (резервирование DHCP, постоянный IP для
устройства) или задайте его в самом Home Assistant: **Настройки** > **Система** > **Сеть**. Второй способ есть только в Home Assistant OS; если у вас контейнер,
закрепите адрес в роутере или задайте его на самом компьютере.

## 3. Добавить записи

Шаги взяты из документации или исходного кода производителей, декабрь 2026 года. Большинство из них **не** проверено со станцией, а меню меняются от
версии к версии. Пункты меню названы по-английски, как в документации. Если что-то не так, напишите нам.

### Keenetic

В командной строке роутера (в браузере `http://192.168.1.1/a` либо Telnet/SSH):

```
ip host iotde.bluettipower.com 192.168.1.10
ip host iot.bluettipower.com 192.168.1.10
system configuration save
```

Проверить: `show dns-proxy`. Чтобы отменить, указывайте и имя, **и** адрес: без них команда не ограничена одной записью.

```
no ip host iotde.bluettipower.com 192.168.1.10
no ip host iot.bluettipower.com 192.168.1.10
system configuration save
```

Источник: [Keenetic](https://support.keenetic.com/titan/kn-1811/en/45307.html)

### MikroTik (RouterOS)

```
/ip/dns/static/add name=iotde.bluettipower.com address=192.168.1.10 ttl=5m
/ip/dns/static/add name=iot.bluettipower.com address=192.168.1.10 ttl=5m
/ip/dns/cache/flush
```

- Обязательно задайте короткий `ttl`: по умолчанию он равен суткам, и если вы потом измените или удалите запись, станция может столько же помнить старый ответ.
  Параметр `match-subdomain` не включайте.
- Роутер должен отвечать домашней сети: `/ip/dns/set allow-remote-requests=yes`. Порт 53 при этом должен быть закрыт со стороны интернета;
  стандартный файрвол это делает.
- `dns-server` в `/ip/dhcp-server/network` должен быть адресом роутера.

Источник: [MikroTik](https://manual.mikrotik.com/docs/network-management/dns)

### OpenWrt

В LuCI: **Network** > **DNS** > **DNS Records** > **Hostnames** (в 24.10: **Network** > **DHCP and DNS** > **DNS Records** > **Hostnames**). Добавьте две
записи: **Hostname** `iotde.bluettipower.com` и `iot.bluettipower.com`, **IP address** `192.168.1.10`. Сохраните и примените.

В файле `/etc/config/dhcp` это выглядит так:

```
config domain
	option name 'iotde.bluettipower.com'
	option ip '192.168.1.10'

config domain
	option name 'iot.bluettipower.com'
	option ip '192.168.1.10'
```

Изменив файл, выполните `/etc/init.d/dnsmasq reload`.

Защита от DNS rebinding в OpenWrt эти записи не трогает. Если же OpenWrt спрашивает другой домашний DNS-сервер, где лежат записи, внесите имена в
**Filter** > **Domain whitelist**.

Источник: [LuCI](https://github.com/openwrt/luci), [OpenWrt](https://github.com/openwrt/openwrt)

### pfSense

**Services** > **DNS Resolver** > **Host Overrides**, две записи, затем сохранить и применить:

| Host | Domain | IP Address |
|---|---|---|
| `iotde` | `bluettipower.com` | `192.168.1.10` |
| `iot` | `bluettipower.com` | `192.168.1.10` |

В настройках DHCP оставьте **DNS Servers** пустым: тогда pfSense выдаёт устройствам себя.

Источник: [Netgate](https://docs.netgate.com/pfsense/en/latest/services/dns/resolver-host-overrides.html)

### OPNsense

**Services** > **Unbound DNS** > **Overrides**, две записи для хостов, затем сохранить и применить:

| Host | Domain | Type | IP address | TTL (seconds) |
|---|---|---|---|---|
| `iotde` | `bluettipower.com` | A | `192.168.1.10` | 300 |
| `iot` | `bluettipower.com` | A | `192.168.1.10` | 300 |

Не указывайте `*` в поле Host.

Источник: [OPNsense](https://docs.opnsense.org/manual/unbound.html)

### UniFi, со шлюзом UniFi

- Network 9.4: **Settings** > **Policy Table** > **Create New Policy** > **DNS**
- Network 9.3: **Settings** > **Policy Engine** > **DNS** > **Create DNS Record**

Тип **Host (A)**, **Domain Name** `iotde.bluettipower.com`, **IP Address** `192.168.1.10`; вторая такая же запись для `iot.bluettipower.com`. Устройства должны
использовать шлюз как DNS-сервер. Если DNS-сервер у вас другой, обратите внимание на **Content Filtering**: эта функция перенаправляет DNS-запросы на шлюз.

Источник: [Ubiquiti](https://help.ui.com/hc/en-us/articles/15179064940439)

### ASUS с Asuswrt-Merlin

1. **Administration** > **System**: включите **JFFS custom scripts and configs** и SSH.
2. Добавьте строку в `/jffs/configs/dnsmasq.conf.add`:

   ```
   address=/iotde.bluettipower.com/iot.bluettipower.com/192.168.1.10
   ```

3. Выполните `service restart_dnsmasq`.
4. **LAN** > **DHCP Server**: в **DNS Server 1** адрес роутера, **Advertise router's IP in addition to user-specified DNS** выключено.

Не пишите `address=/bluettipower.com/...`: под это правило попадёт и `gw`. Функция **LAN** > **DNS Director** может отправлять устройства к другому
DNS-серверу, мимо этих записей. Обычную прошивку ASUS мы не проверяли.

Источник: [вики Asuswrt-Merlin](https://github.com/RMerl/asuswrt-merlin.ng/wiki/Custom-domains-with-dnsmasq)

### FRITZ!Box

Описанного способа добавить такую запись в самом FRITZ!Box мы не нашли. Используйте [AdGuard Home](#adguard-home) или
[Pi-hole](#pi-hole-версия-6), а FRITZ!Box пусть сообщает его устройствам: впишите его адрес в поле **Local DNS server** в разделе **Home Network** >
**Network** > **Network Settings**, настройки IPv4 (нужен расширенный вид). В гостевой сети FRITZ!Box всегда выдаёт DNS-сервером себя.

Источник: [руководство Pi-hole для FRITZ!Box](https://docs.pi-hole.net/routers/fritzbox/)

### AdGuard Home

Есть и как приложение для Home Assistant OS.

1. **Filters** > **DNS rewrites** > **Add DNS rewrite**: домен `iotde.bluettipower.com`, ответ `192.168.1.10`.
2. То же для `iot.bluettipower.com`. Без `*.` в начале.
3. Роутер должен выдавать всем устройствам адрес AdGuard Home как **единственный** DNS-сервер (настройки DHCP роутера).

Приложению нужны статический адрес **и** статические внешние DNS-серверы (например, вашего провайдера) для самого Home Assistant. И то и другое задаётся в разделе
**Настройки** > **Система** > **Сеть**. Адреса, который только закреплён в роутере, здесь недостаточно. Если AdGuard Home работает на одной машине с
Home Assistant, то при её остановке весь дом остаётся без DNS.

Источник: [AdGuard Home](https://github.com/AdguardTeam/AdGuardHome) и его [настройка](https://adguard-dns.io/kb/adguard-home/configuration/),
[приложение](https://github.com/hassio-addons/app-adguard-home/blob/main/adguard/DOCS.md)

### Pi-hole, версия 6

**Settings** > **Local DNS Records** > **List of local DNS records**: домен `iotde.bluettipower.com`, IP `192.168.1.10`, кнопка **+**. То же для
`iot.bluettipower.com`. Запись CNAME не подходит. Роутер должен выдавать всем устройствам адрес Pi-hole как **единственный** DNS-сервер.

Источник: [страница настроек Pi-hole](https://github.com/pi-hole/web/blob/master/settings-dnsrecords.lp), [`dns.hosts`](https://docs.pi-hole.net/ftldns/configfile/)

### Роутер так не умеет

1. Запустите дома AdGuard Home или Pi-hole и укажите его единственным DNS-сервером в настройках DHCP роутера.
2. Если такого поля нет, выключите DHCP-сервер роутера и включите его в AdGuard Home или Pi-hole. Оба сразу работать не должны.
3. Крайний случай: перенаправление порта на роутере, только TCP 18760. Правило **не должно действовать на сам Home Assistant**, иначе его соединения с
   облаком вернутся к нему же. Проверенного рецепта у нас нет.

## 4. Проверка через nslookup

На компьютере в той же сети (Windows, macOS, Linux):

```
nslookup iotde.bluettipower.com
nslookup iot.bluettipower.com
nslookup gw.bluettipower.com
```

| Имя | Правильный ответ |
|---|---|
| `iotde` (или ваш регион), `iot` | `192.168.1.10`, то есть адрес Home Assistant, и больше ничего |
| `gw` | Внешний адрес, **не** Home Assistant |

Ответ неверный? Спросите напрямую тот DNS-сервер, где лежат записи: `nslookup iotde.bluettipower.com 192.168.1.1`, если это роутер. Если это AdGuard Home или
Pi-hole, укажите в конце его адрес.

- Так верно, а без адреса в конце нет: компьютер пользуется другим DNS-сервером, и станция, возможно, тоже. Смотрите «Частые ошибки» ниже.
- Неверно в обоих случаях: записи нет, в ней опечатка или её не применили.

В Windows старые ответы сбрасывает `ipconfig /flushdns`. Не проверяйте с телефона, где включён **частный DNS**, и через браузер с DNS over HTTPS: они
спрашивают другой сервер.

## 5. Безопасность: какой должна быть сеть

- **У порта 18760 нет пароля.** Любой, кто до него дотянется и знает серийный номер станции, может выдать себя за неё. Пока станция на связи и присылает
  данные, одного номера мало, но поддельного отчёта с ним достаточно. Хватит и номера,
  если у клиента тот же адрес, что у станции (NAT или перенаправление с подменой адреса). Порт должен быть доступен только из
  доверенной домашней сети: не из гостевой и **ни в коем случае не из интернета**. Не делайте для него проброс.
- **Данные не шифруются**, включая вход станции в облако: ни до Home Assistant, ни от него до облака BLUETTI. Так устроена сама станция, с этой
  интеграцией или без неё.
- **Станции должны доставать до Home Assistant.** Если они в отдельной сети (IoT, VLAN), разрешите оттуда TCP 18760 к Home Assistant.
- **Home Assistant нужен интернет**, чтобы работало приложение: TCP 18760 к облаку BLUETTI и UDP 53 к 1.1.1.1 или 8.8.8.8. У этих двух серверов он напрямую
  узнаёт настоящий адрес облака и принимает только внешний. Если молчат оба, в журнале появится одно
  предупреждение за запуск, но только пока адрес ещё неизвестен или само облако доступно.
- **Никаких TCP-прокси посередине** (nginx stream, socat, Docker Desktop). Прокси может доставить команду позже, когда Home Assistant уже сообщил об ошибке.
  Контейнер запускайте с сетью хоста.
- Пока Home Assistant или интеграция выключены, у станций нет и облака. **Уберите записи DNS, прежде чем удалять интеграцию.**

## 6. Частые ошибки

- **Второй DNS-сервер** в настройках DHCP, например 8.8.8.8. Устройства могут спросить любой из них, и станция уйдёт мимо Home Assistant. Выдавайте
  только тот сервер, где есть записи.
- **IPv6**: роутер или провайдер может сообщать устройствам другой DNS-сервер по IPv6. Пусть сообщает тот же или никакой.
- **Роутер перехватывает все DNS-запросы**, в том числе запросы Home Assistant к 1.1.1.1. Тогда интеграция не находит адрес облака, а в журнале появляется
  *the public DNS servers give no usable address. Does the router answer DNS queries itself?* Сделайте для Home Assistant исключение.
- **Роутер или файрвол блокирует UDP 53 к 1.1.1.1 и 8.8.8.8**, например чтобы все пользовались домашним DNS. Тогда интеграция не находит
  адрес облака или продолжает использовать последний известный. Разрешите Home Assistant хотя бы один из этих серверов.
- **Старые ответы**: прежний ответ DNS от BLUETTI действует 5 минут. Станция, которая подключится раньше, уйдёт в облако BLUETTI по старому адресу и там
  останется; ждать бесполезно. Сохранив записи, подождите около 10 минут, затем перезагрузите роутер или точку доступа, если нужно, ещё раз. Саму станцию не
  выключайте.
- **Станция обращается к другому DNS-серверу в обход вашего**: другой проект сообщает, что некоторые устройства BLUETTI иногда обращаются напрямую к публичному серверу 114.114.114.114. Мы
  этого не проверяли. Запись DNS тогда не поможет: нужно правило в роутере, которое перенаправит запросы к 114.114.114.114 на ваш DNS-сервер.
- **Гостевая сеть**: оттуда Home Assistant часто вообще не виден.

Всё верно, а станции нет? [Решение проблем](troubleshooting.ru.md)
