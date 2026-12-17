"""Dialogs: device, reconfigure, sensors."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.snmp_sensors.client import DOMAIN

from .conftest import DATA, FIRMWARE, HOST, NAMES, SYSTEM, TABLE, TEMPS

USER = {"name": "NAS", "host": f" {HOST} ", "community": "secret", "scan_interval": 5}


async def start(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, Any]:
    """Open the device dialog and send it."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def add_sensor(hass: HomeAssistant, entry: MockConfigEntry, user_input: dict[str, Any]) -> dict[str, Any]:
    """Open the sensor dialog and send it."""
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "sensor"), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.subentries.async_configure(result["flow_id"], user_input)


async def test_add_device(hass: HomeAssistant, device) -> None:
    """Failed connection first, then the entry."""
    device.offline = True
    result = await start(hass, USER)
    assert result["errors"] == {"base": "cannot_connect"}
    device.offline = False
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "NAS"
    assert result["data"] == DATA
    assert isinstance(result["data"]["scan_interval"], int)


async def test_add_device_blank_fields(hass: HomeAssistant) -> None:
    """Blanks are not accepted."""
    result = await start(hass, {**USER, "name": " ", "host": " ", "community": ""})
    assert result["errors"] == {"name": "required", "host": "required", "community": "required"}


async def test_same_host_twice(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """One entry per host."""
    result = await start(hass, USER)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_keeps_community_and_sensors(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """New host and interval; the empty community field keeps the old one and is never shown."""
    result = await entry.start_reconfigure_flow(hass)
    shown = {str(k): (k.description or {}).get("suggested_value") for k in result["data_schema"].schema}
    assert shown == {"name": "NAS", "host": HOST, "community": None, "scan_interval": 5}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Storage", "host": "192.0.2.11", "scan_interval": 10}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.title == "Storage"
    assert entry.data == {"host": "192.0.2.11", "community": "secret", "scan_interval": 10}
    assert entry.runtime_data.update_interval.total_seconds() == 600
    assert hass.states.get("sensor.nas_disks_disk_2_temperature").state == "32"


async def test_add_table(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """OIDs are stored normalized, entities appear after the reload."""
    result = await add_sensor(
        hass, entry, {"name": "Copy", "type": "other", "oid": f".{TEMPS}", "name_oid": NAMES, "unit_of_measurement": "K"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"type": "other", "oid": TEMPS, "name_oid": NAMES, "unit_of_measurement": "K"}
    await hass.async_block_till_done()
    state = hass.states.get("sensor.nas_copy_disk_2")
    assert (state.state, state.attributes["unit_of_measurement"]) == ("32", "K")


@pytest.mark.parametrize(
    ("sensor", "errors"),
    [
        ({"oid": "sysDescr.0"}, {"oid": "invalid_oid"}),
        ({"oid": TEMPS, "name_oid": "x"}, {"name_oid": "invalid_oid"}),
        ({"oid": SYSTEM, "unit_of_measurement": "K"}, {"unit_of_measurement": "unit_not_allowed"}),
        ({"oid": "1.3.6.1.4.1.99999.9.0"}, {"base": "no_value"}),
        ({"oid": "1.3.6.1.4.1.99999.9", "name_oid": NAMES}, {"base": "no_rows"}),
        ({"oid": FIRMWARE}, {"oid": "not_numeric"}),
        ({"oid": SYSTEM, "name": " "}, {"name": "required"}),
    ],
)
async def test_sensor_errors(
    hass: HomeAssistant, entry: MockConfigEntry, sensor: dict[str, Any], errors: dict[str, str]
) -> None:
    """Every input is checked against the device before it is stored."""
    result = await add_sensor(hass, entry, {"name": "Test", "type": "temperature", **sensor})
    assert result["errors"] == errors
    assert len(entry.subentries) == 3


async def test_sensor_duplicate_names_and_offline(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """At least one name must tell its row apart."""
    for index in range(4):
        device.oids[f"{NAMES}.{index}"] = "Disk 1"
    result = await add_sensor(hass, entry, {"name": "Test", **TABLE})
    assert result["errors"] == {"name_oid": "names_not_unique"}
    device.offline = True
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"name": "Test", **TABLE})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_table_with_some_unusable_rows(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """Two rows of the same name and one without a number do not stop the rest."""
    device.oids[f"{NAMES}.1"] = "Disk 1"
    device.oids[f"{TEMPS}.2"] = "n/a"
    result = await add_sensor(hass, entry, {"name": "Copy", **TABLE})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("sensor.nas_copy_disk_1_temperature") is None
    assert hass.states.get("sensor.nas_copy_disk_2_temperature").state == "32"
    assert hass.states.get("sensor.nas_copy_disk_4_temperature").state == "unknown"


async def test_unreadable_table(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """The device answers with an error: not the same as no connection."""
    device.broken = True
    result = await add_sensor(hass, entry, {"name": "Test", **TABLE})
    assert result["errors"] == {"base": "table_unreadable"}


async def test_entry_deleted_while_dialog_is_open(
    hass: HomeAssistant, entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    """Closing the dialog afterwards is not an error."""
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "sensor"), context={"source": SOURCE_USER}
    )
    await hass.config_entries.async_remove(entry.entry_id)
    hass.config_entries.subentries.async_abort(result["flow_id"])
    assert "Error removing" not in caplog.text


async def test_changes_apply_at_once_while_setup_retries(hass: HomeAssistant, device) -> None:
    """Setup failed, device is back: new host or new sensor must not wait for the next retry."""
    entry = MockConfigEntry(domain=DOMAIN, title="NAS", data=DATA)
    entry.add_to_hass(hass)

    async def fail() -> None:
        device.offline = True
        hass.config_entries.async_update_entry(entry, data={**entry.data})
        await hass.config_entries.async_reload(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        device.offline = False

    broken = {"name": "System", "type": "temperature", "oid": SYSTEM}
    await hass.config_entries.async_setup(entry.entry_id)
    result = await add_sensor(hass, entry, broken)
    await hass.async_block_till_done()
    await fail()
    result = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "NAS", "host": "192.0.2.11", "scan_interval": 5}
    )
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    await fail()
    await add_sensor(hass, entry, {**broken, "name": "Board"})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.nas_board_temperature").state == "45"


async def test_reconfigure_sensor(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Current values are shown, the change is stored."""
    subentry = next(s for s in entry.subentries.values() if s.title == "Firmware")
    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    shown = {str(k): (k.description or {}).get("suggested_value") for k in result["data_schema"].schema}
    assert shown["name"] == "Firmware"
    assert shown["oid"] == FIRMWARE
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Version", "type": "other", "oid": FIRMWARE}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert hass.states.get("sensor.nas_firmware").name == "NAS Version"
