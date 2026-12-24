"""Diagnostics: what the stations sent, without identifiers."""
import time

from .registers import PUBLISHED


async def async_get_config_entry_diagnostics(hass, entry) -> dict:
    """Return raw registers. Stations are numbered, never named by serial."""
    now = time.monotonic()
    relay = entry.runtime_data.relay
    age = relay.cloud.lookup_age
    return {
        "port": entry.data["port"],
        "cloud": {
            "host": relay.cloud.host,
            "address": relay.cloud.address,
            "source": relay.cloud.source,
            "lookup_age": None if age is None else round(age),
            "retry_after": round(max(relay.back_in.values(), default=relay.s.local_min)),
        },
        "connections": relay.connections,
        "raw_connections": relay.raw_connections,
        "sessions": len(relay.sessions),
        "rejected": list(relay.rejected.values()),
        "stations": [{
            "number": number,
            "model": station.model,
            "cells": station.cells,
            "online": station.online,
            "cloud": station.cloud if station.session else None,
            "raw": station.raw,
            "seconds_since_data": round(now - station.last_data) if station.regs else None,
            "grid": station.grid,
            "pv": station.pv,
            "blocks": dict(sorted(station.blocks.items())),  # all of them: first register and length
            "registers": {str(reg): value for reg, value in sorted(station.regs.items()) if reg in PUBLISHED},
        } for number, station in enumerate(relay.stations.values(), 1)],
    }
