"""Read-only SNMP v2c access and the settings that describe a sensor."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import math
from typing import Any

from pyasn1.error import PyAsn1Error
from pyasn1.type.univ import Integer, Null, OctetString
from pysnmp.error import PySnmpError
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    UdpTransportTarget,
    bulk_walk_cmd,
    get_cmd,
)
from pysnmp.proto.rfc1902 import IpAddress, Opaque

from homeassistant.components.snmp import async_get_snmp_engine
from homeassistant.const import CONF_HOST, CONF_TYPE, CONF_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant

DOMAIN = "snmp_sensors"
SUBENTRY_SENSOR = "sensor"

CONF_COMMUNITY = "community"
CONF_NAME_OID = "name_oid"
CONF_OID = "oid"

TYPE_TEMPERATURE = "temperature"
TYPE_OTHER = "other"

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
# a mistyped column such as 1.3.6.1 would otherwise walk the whole device
MAX_ROWS = 500

type Value = int | float | str


class SnmpError(Exception):
    """The device did not answer."""


class SnmpTableError(SnmpError):
    """The device answered, but the table cannot be read completely."""


def normalize_oid(oid: str) -> str | None:
    """Numeric OID without leading dot, None if it is not one."""
    parts = oid.strip().removeprefix(".").split(".")
    if len(parts) < 2 or not all(p.isascii() and p.isdigit() and int(p) < 2**32 for p in parts):
        return None
    if int(parts[0]) > 2 or (int(parts[0]) < 2 and int(parts[1]) > 39):
        return None
    return ".".join(str(int(p)) for p in parts)


def is_numeric(sensor: Mapping[str, Any]) -> bool:
    """Temperatures and values with a unit are numbers, anything else may be text."""
    return sensor[CONF_TYPE] == TYPE_TEMPERATURE or bool(sensor.get(CONF_UNIT_OF_MEASUREMENT))


def to_number(value: Value) -> int | float | None:
    """Number from an SNMP value; some devices send numbers as text."""
    if isinstance(value, int):
        return value
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _plain(value: Any) -> Value | None:
    """Python value of an SNMP value, None if the device has none (noSuchObject and the like)."""
    if isinstance(value, Null):
        return None
    if isinstance(value, Integer):
        return int(value)
    if isinstance(value, OctetString) and not isinstance(value, (IpAddress, Opaque)):
        return bytes(value).decode("utf-8", "replace").strip("\0 \t\r\n")
    return value.prettyPrint()


class SnmpDevice:
    """One SNMP v2c device."""

    def __init__(self, hass: HomeAssistant, data: Mapping[str, Any]) -> None:
        """Take host and community from the config entry data."""
        self._hass = hass
        self._host = data[CONF_HOST]
        self._auth = CommunityData(data[CONF_COMMUNITY], mpModel=1)

    async def _args(self, oid: str) -> tuple[tuple[Any, ...], ObjectType]:
        # shortcut: IPv4 and port 161 only, add Udp6TransportTarget or a port field when a device needs it
        target = await UdpTransportTarget.create((self._host, 161), timeout=5, retries=1)
        engine = await async_get_snmp_engine(self._hass)
        return (engine, self._auth, target, ContextData()), ObjectType(ObjectIdentity(oid))

    async def async_get(self, oid: str) -> Value | None:
        """Value of one OID."""
        try:
            args, var = await self._args(oid)
            error, status, _, result = await get_cmd(*args, var)
        except (PySnmpError, PyAsn1Error, UnicodeError) as err:  # UnicodeError: malformed host name
            raise SnmpError(str(err)) from err
        if error:
            raise SnmpError(str(error))
        return None if status or not result else _plain(result[0][1])

    async def _async_walk(self, oid: str) -> dict[tuple[int, ...], Value]:
        """Column of a table: row index -> value. All or nothing, a part could hide duplicate names."""
        column = last = tuple(int(p) for p in oid.split("."))
        rows: dict[tuple[int, ...], Value] = {}
        try:
            args, var = await self._args(oid)
            async for error, status, _, result in bulk_walk_cmd(*args, 0, 25, var, lexicographicMode=False):
                if error:
                    raise SnmpError(str(error))
                if status:
                    raise SnmpTableError(f"{status.prettyPrint()} at {oid}")
                for name, value in result:
                    # pysnmp does not check this in bulk walks and would go round in circles forever
                    if (index := tuple(name)) <= last:
                        raise SnmpTableError(f"OID not increasing at {oid}")
                    last = index
                    if (plain := _plain(value)) is not None:
                        rows[index[len(column):]] = plain
                if len(rows) > MAX_ROWS:
                    raise SnmpTableError(f"more than {MAX_ROWS} rows at {oid}")
        except (PySnmpError, PyAsn1Error, UnicodeError) as err:
            raise SnmpError(str(err)) from err
        return rows

    async def async_read(self, sensor: Mapping[str, Any]) -> tuple[dict[str | None, Value], set[str]]:
        """Read a sensor: values by row name (None for a single value) and names used more than once.

        No value is better than one of the wrong row: rows with an ambiguous name are left out, and so
        are rows that were renumbered while the values were read.
        """
        if not (name_oid := sensor.get(CONF_NAME_OID)):
            value = await self.async_get(sensor[CONF_OID])
            return ({} if value is None else {None: value}), set()
        before = await self._async_walk(name_oid)
        values = await self._async_walk(sensor[CONF_OID])
        names = await self._async_walk(name_oid)
        count = Counter(str(name) for name in names.values() if name != "")
        return {
            str(name): values[row]
            for row, name in names.items()
            if row in values and before.get(row) == name and count[str(name)] == 1
        }, {name for name, number in count.items() if number > 1}
