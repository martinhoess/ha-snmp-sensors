"""client.py with the real pysnmp against a small SNMP agent on the loopback interface."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

from pyasn1.codec.ber import decoder, encoder
from pyasn1.error import PyAsn1Error
from pysnmp.proto import api
from pysnmp.proto.rfc1902 import Integer32, OctetString
from pysnmp.proto.rfc1905 import endOfMibView, noSuchObject
import pytest

from homeassistant.components.snmp import async_get_snmp_engine
from homeassistant.core import HomeAssistant

from custom_components.snmp_sensors import client
from custom_components.snmp_sensors.client import MAX_ROWS, SnmpDevice, SnmpError, SnmpTableError

NAMES = "1.3.6.1.4.1.99999.3.2"
TEMPS = "1.3.6.1.4.1.99999.3.6"
TABLE = {"type": "temperature", "oid": TEMPS, "name_oid": NAMES}
DATA = {"host": "127.0.0.1", "community": "secret"}
V2C = api.PROTOCOL_MODULES[api.SNMP_VERSION_2C]
create_target = client.UdpTransportTarget.create


def oid(text: str) -> tuple[int, ...]:
    """OID as tuple."""
    return tuple(int(part) for part in text.split("."))


class Agent(asyncio.DatagramProtocol):
    """Answers GET and GETBULK; can loop, fail in the middle of a walk, or swap rows between two walks."""

    def __init__(self) -> None:
        """Start empty."""
        self.oids: dict[tuple[int, ...], Any] = {}
        self.loop = self.error = False
        self.on_request: Any = None

    def rows(self, *rows: tuple[str, int]) -> None:
        """Fill the table."""
        for index, (name, temp) in enumerate(rows):
            self.oids[oid(f"{NAMES}.{index}")] = OctetString(name.encode())
            self.oids[oid(f"{TEMPS}.{index}")] = Integer32(temp)

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Keep the transport."""
        self.transport = transport

    def datagram_received(self, data: bytes, addr: Any) -> None:
        """Answer one request."""
        message, _ = decoder.decode(data, asn1Spec=V2C.Message())
        if bytes(V2C.apiMessage.get_community(message)) != b"secret":
            return
        response = V2C.apiMessage.get_response(message)
        pdu, answer = V2C.apiMessage.get_pdu(message), V2C.apiMessage.get_pdu(response)
        bulk = pdu.isSameTypeWith(V2C.GetBulkRequestPDU())
        asked = tuple((V2C.apiBulkPDU if bulk else V2C.apiPDU).get_varbinds(pdu)[0][0])
        if self.on_request:
            self.on_request(asked)
        if not bulk:
            varbinds = [(asked, self.oids.get(asked, noSuchObject))]
        elif self.error and asked not in (oid(NAMES), oid(TEMPS)):
            V2C.apiPDU.set_error_status(answer, 5)
            V2C.apiPDU.set_error_index(answer, 1)
            varbinds = [(asked, V2C.Null(""))]
        else:
            start = asked[: len(oid(NAMES))] if self.loop else asked
            count = int(V2C.apiBulkPDU.get_max_repetitions(pdu))
            varbinds = [(k, self.oids[k]) for k in sorted(self.oids) if k > start][:count] or [(asked, endOfMibView)]
            if self.loop:
                varbinds = [v for v in varbinds if v[0][: len(start)] == start]
        V2C.apiPDU.set_varbinds(answer, varbinds)
        self.transport.sendto(encoder.encode(response), addr)


@pytest.fixture(autouse=True)
def device() -> None:
    """Switch off the fake device of conftest.py."""


@pytest.fixture
async def agent(hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[Agent]:
    """Agent on a free port."""
    agent = Agent()
    agent.rows(("Disk 1", 31), ("Disk 3", 33), ("Disk 2", 32))
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: agent, local_addr=("127.0.0.1", 0)
    )
    port = transport.get_extra_info("sockname")[1]

    async def create(address: tuple[str, int], **kwargs: Any) -> Any:
        return await create_target((address[0], port), timeout=0.3, retries=0)

    with patch.object(client.UdpTransportTarget, "create", create):
        yield agent
    transport.close()
    (await async_get_snmp_engine(hass)).close_dispatcher()
    await asyncio.sleep(0)


async def test_read(hass: HomeAssistant, agent: Agent) -> None:
    """Single value, table, missing OID."""
    device = SnmpDevice(hass, DATA)
    assert await device.async_read(TABLE) == ({"Disk 1": 31, "Disk 2": 32, "Disk 3": 33}, set())
    assert await device.async_read({"oid": f"{TEMPS}.1"}) == ({None: 33}, set())
    assert await device.async_read({"oid": TEMPS}) == ({}, set())


async def test_several_packets(hass: HomeAssistant, agent: Agent) -> None:
    """A table longer than one response."""
    agent.rows(*((f"Port {n}", n) for n in range(90)))
    values, _ = await SnmpDevice(hass, DATA).async_read(TABLE)
    assert values == {f"Port {n}": n for n in range(90)}


async def test_wrong_community(hass: HomeAssistant, agent: Agent) -> None:
    """A wrong community gets no answer."""
    with pytest.raises(SnmpError) as err:
        await SnmpDevice(hass, {**DATA, "community": "wrong"}).async_get(client.SYS_DESCR)
    assert not isinstance(err.value, SnmpTableError)


async def test_looping_device(hass: HomeAssistant, agent: Agent) -> None:
    """A device that repeats its rows must not keep the walk going forever."""
    agent.loop = True
    async with asyncio.timeout(3):
        with pytest.raises(SnmpTableError, match="not increasing"):
            await SnmpDevice(hass, DATA).async_read(TABLE)


async def test_error_in_the_middle(hass: HomeAssistant, agent: Agent) -> None:
    """Half a name column could hide a duplicate, so there is no partial result."""
    agent.rows(*((f"Port {n}", n) for n in range(90)))
    agent.error = True
    with pytest.raises(SnmpTableError, match="genErr"):
        await SnmpDevice(hass, DATA).async_read(TABLE)


async def test_too_many_rows(hass: HomeAssistant, agent: Agent) -> None:
    """Same for a table that is too long."""
    agent.rows(*((f"Port {n}", n) for n in range(MAX_ROWS + 1)))
    with pytest.raises(SnmpTableError, match="more than"):
        await SnmpDevice(hass, DATA).async_read(TABLE)


async def test_rows_swapped_while_reading(hass: HomeAssistant, agent: Agent) -> None:
    """The device renumbers Disk 1 and 3 after the names were read: no value instead of the wrong one."""

    def swap(asked: tuple[int, ...]) -> None:
        if asked[: len(oid(TEMPS))] == oid(TEMPS):
            agent.rows(("Disk 3", 33), ("Disk 1", 31), ("Disk 2", 32))

    agent.on_request = swap
    assert await SnmpDevice(hass, DATA).async_read(TABLE) == ({"Disk 2": 32}, set())


async def test_duplicate_without_value(hass: HomeAssistant, agent: Agent) -> None:
    """Two rows named Disk 1, only one with a value: still ambiguous."""
    agent.rows(("Disk 1", 31), ("Disk 1", 33), ("Disk 2", 32))
    del agent.oids[oid(f"{TEMPS}.0")]
    assert await SnmpDevice(hass, DATA).async_read(TABLE) == ({"Disk 2": 32}, {"Disk 1"})


@pytest.mark.parametrize(
    "error", [UnicodeEncodeError("idna", "nas..local", 4, 5, "label empty"), PyAsn1Error("malformed")]
)
async def test_library_errors(hass: HomeAssistant, error: Exception) -> None:
    """A host name that cannot be encoded ("nas..local") or broken data is an ordinary connection error."""
    with patch.object(client.UdpTransportTarget, "create", side_effect=error), pytest.raises(SnmpError):
        await SnmpDevice(hass, {**DATA, "host": "nas..local"}).async_get(client.SYS_DESCR)
