"""Constants of the Bluetti LAN integration."""
from .relay import CLOUD_HOSTS

DOMAIN = "bluetti_lan"
DEFAULT_PORT = 18760
CONF_CLOUD = "cloud"
CLOUDS = {host.split(".")[0]: host for host in CLOUD_HOSTS}  # as stored in the entry -> host name
ISSUE_TRACKER = "https://github.com/elgranat/ha-bluetti-lan/issues"
