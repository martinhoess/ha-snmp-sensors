"""A made-up SNMP device (the repo is public, no real hosts or values)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

from pysnmp.proto.rfc1902 import Integer32, ObjectName, OctetString
from pysnmp.proto.rfc1905 import PDU, NoSuchObject
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant

from custom_components.snmp_sensors.client import DOMAIN, SYS_DESCR

HOST = "192.0.2.10"
DATA = {"host": HOST, "community": "secret", "scan_interval": 5}
SYSTEM = "1.3.6.1.4.1.99999.1.0"
FIRMWARE = "1.3.6.1.4.1.99999.2.0"
NAMES = "1.3.6.1.4.1.99999.3.2"
TEMPS = "1.3.6.1.4.1.99999.3.6"
TABLE = {"type": "temperature", "oid": TEMPS, "name_oid": NAMES}


class FakeDevice:
    """Answers get and walk from a dict of OID -> value; offline and silent time out."""

    def __init__(self) -> None:
        """Four disks whose order in the table differs from their number."""
        self.offline = False
        self.silent = ""  # OIDs below this prefix get no answer
        self.broken = False  # every walk ends with an error status
        self.calls = 0
        self.on_get: Any = None  # called with the OID of every get
        self.oids: dict[str, int | str] = {SYS_DESCR: "Example NAS", SYSTEM: 45, FIRMWARE: "v7"}
        for index, (name, temp) in enumerate((("Disk 1", 31), ("Disk 3", 33), ("Disk 4", 34), ("Disk 2", 32))):
            self.oids[f"{NAMES}.{index}"] = name
            self.oids[f"{TEMPS}.{index}"] = temp

    def _mute(self, oid: str) -> bool:
        return self.offline or bool(self.silent and oid.startswith(self.silent))

    def _value(self, oid: str) -> Any:
        if (value := self.oids.get(oid)) is None:
            return NoSuchObject()
        return Integer32(value) if isinstance(value, int) else OctetString(value.encode())

    async def get(self, *args: Any) -> tuple[Any, ...]:
        """Stand in for pysnmp get_cmd."""
        self.calls += 1
        oid = args[-1]
        if self.on_get:
            self.on_get(oid)
        if self._mute(oid):
            return "No SNMP response received before timeout", 0, 0, ()
        return None, 0, 0, ((ObjectName(oid), self._value(oid)),)

    async def walk(self, *args: Any, **kwargs: Any) -> AsyncIterator[tuple[Any, ...]]:
        """Stand in for pysnmp bulk_walk_cmd."""
        self.calls += 1
        if self._mute(args[-1]):
            yield "No SNMP response received before timeout", 0, 0, ()
            return
        if self.broken:
            yield None, PDU().getComponentByName("error-status").clone(5), 1, ()
            return
        for oid in self.oids:
            if oid.startswith(f"{args[-1]}."):
                yield None, 0, 0, ((ObjectName(oid), self._value(oid)),)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/snmp_sensors."""


@pytest.fixture(autouse=True)
def device():
    """Replace the network, keep everything above it."""
    fake = FakeDevice()

    async def target(*args: Any, **kwargs: Any) -> None:
        return None

    client = "custom_components.snmp_sensors.client"
    with (
        patch(f"{client}.get_cmd", fake.get),
        patch(f"{client}.bulk_walk_cmd", fake.walk),
        patch(f"{client}.UdpTransportTarget.create", target),
        patch(f"{client}.async_get_snmp_engine", target),
        patch(f"{client}.ObjectIdentity", str),
        patch(f"{client}.ObjectType", lambda oid: oid),
    ):
        yield fake


def sub(title: str, data: dict[str, Any]) -> ConfigSubentryData:
    """Sensor subentry."""
    return ConfigSubentryData(subentry_type="sensor", title=title, unique_id=None, data=data)


@pytest.fixture
async def entry(hass: HomeAssistant) -> MockConfigEntry:
    """Device with a single temperature, a table and a text value."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="NAS", data=DATA,
        subentries_data=[
            sub("System", {"type": "temperature", "oid": SYSTEM}),
            sub("Disks", TABLE),
            sub("Firmware", {"type": "other", "oid": FIRMWARE}),
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
