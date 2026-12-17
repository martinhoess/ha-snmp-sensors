"""Sensors: mapping by name, failures, cleanup."""

from __future__ import annotations

from datetime import timedelta

from pysnmp.proto.rfc1902 import Counter64, Integer32, IpAddress, OctetString
from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.snmp_sensors.client import DOMAIN, _plain, normalize_oid, to_number

from .conftest import DATA, FIRMWARE, NAMES, SYSTEM, TABLE, TEMPS, sub


async def poll(hass: HomeAssistant, minutes: int = 6) -> None:
    """Let the next poll happen."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
    await hass.async_block_till_done(wait_background_tasks=True)


def temps(hass: HomeAssistant) -> dict[str, str]:
    """State of every disk."""
    return {n: hass.states.get(f"sensor.nas_disks_disk_{n}_temperature").state for n in "1234"}


async def test_table_is_mapped_by_name(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The row order of the device (1, 3, 4, 2) must not matter."""
    assert temps(hass) == {"1": "31", "2": "32", "3": "33", "4": "34"}
    state = hass.states.get("sensor.nas_disks_disk_2_temperature")
    assert state.name == "NAS Disks Disk 2 temperature"
    assert state.attributes["unit_of_measurement"] == "°C"
    assert state.attributes["device_class"] == "temperature"
    assert state.attributes["state_class"] == "measurement"


async def test_reordered_rows_keep_their_sensor(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """Same names at other indexes: every sensor follows its name."""
    for index, (name, temp) in enumerate((("Disk 4", 44), ("Disk 2", 42), ("Disk 1", 41), ("Disk 3", 43))):
        device.oids[f"{NAMES}.{index}"] = name
        device.oids[f"{TEMPS}.{index}"] = temp
    await poll(hass)
    assert temps(hass) == {"1": "41", "2": "42", "3": "43", "4": "44"}


async def test_single_value_and_text(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Temperature by OID, text without unit; one device per sensor or table."""
    assert hass.states.get("sensor.nas_system_temperature").state == "45"
    text = hass.states.get("sensor.nas_firmware")
    assert text.state == "v7"
    assert "state_class" not in text.attributes
    assert text.name == "NAS Firmware"
    devices = {d.id: d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)}
    assert {d.name for d in devices.values()} == {"NAS System", "NAS Disks", "NAS Firmware"}
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 6
    for entity in entities:
        device = devices[entity.device_id]
        assert entity.config_subentry_id == device.config_subentry_id
        assert device.name == f"NAS {entry.subentries[device.config_subentry_id].title}"


async def test_missing_row_and_new_row(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """A pulled disk is unavailable, a new one shows up without reload."""
    del device.oids[f"{NAMES}.3"], device.oids[f"{TEMPS}.3"]
    device.oids[f"{NAMES}.7"], device.oids[f"{TEMPS}.7"] = "Disk 5", 35
    await poll(hass)
    assert temps(hass) == {"1": "31", "2": "unavailable", "3": "33", "4": "34"}
    assert hass.states.get("sensor.nas_disks_disk_5_temperature").state == "35"


async def test_duplicate_and_empty_names_give_no_wrong_value(
    hass: HomeAssistant, entry: MockConfigEntry, device
) -> None:
    """Two rows called Disk 1: none is trusted, even if one has no value. Rows without name are skipped."""
    device.oids[f"{NAMES}.1"] = "Disk 1"
    device.oids[f"{NAMES}.2"] = ""
    del device.oids[f"{TEMPS}.0"]
    await poll(hass)
    assert temps(hass) == {"1": "unavailable", "2": "32", "3": "unavailable", "4": "unavailable"}


async def test_offline_and_back(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """No answer: unavailable, afterwards normal again."""
    device.offline = True
    await poll(hass)
    assert hass.states.get("sensor.nas_system_temperature").state == "unavailable"
    device.offline = False
    device.oids[SYSTEM] = 46
    await poll(hass, 12)
    assert hass.states.get("sensor.nas_system_temperature").state == "46"


async def test_offline_at_start_retries(hass: HomeAssistant, device) -> None:
    """Device off while Home Assistant starts."""
    device.offline = True
    entry = MockConfigEntry(
        domain=DOMAIN, title="NAS", data=DATA, subentries_data=[sub("System", {"type": "temperature", "oid": SYSTEM})]
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize(("interval", "polled"), [(5, True), (30, False)])
async def test_interval_per_device(hass: HomeAssistant, device, interval: int, polled: bool) -> None:
    """scan_interval of the entry is the polling interval."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="NAS", data={**DATA, "scan_interval": interval},
        subentries_data=[sub("System", {"type": "temperature", "oid": SYSTEM})],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device.calls = 0
    await poll(hass)
    assert bool(device.calls) is polled


async def test_removed_sensor_leaves_no_entities(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Deleting the table removes its device and four entities, nothing else."""
    table = next(s for s in entry.subentries.values() if s.title == "Disks")
    hass.config_entries.async_remove_subentry(entry, table.subentry_id)
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {e.entity_id for e in entities} == {"sensor.nas_system_temperature", "sensor.nas_firmware"}
    assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 2


async def test_sensor_removed_during_the_first_poll(
    hass: HomeAssistant, entry: MockConfigEntry, device, caplog: pytest.LogCaptureFixture
) -> None:
    """Two sensors deleted in a row: the second one goes while the reload after the first one reads the device."""
    system = next(s for s in entry.subentries.values() if s.title == "System")

    def remove(oid: str) -> None:
        if oid == FIRMWARE:  # System has been read by now
            device.on_get = None
            hass.config_entries.async_remove_subentry(entry, system.subentry_id)

    device.on_get = remove
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert device.on_get is None
    assert "Error while setting up" not in caplog.text
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.nas_system_temperature") is None
    assert temps(hass)["2"] == "32"


async def test_long_text_is_cut(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """Home Assistant takes at most 255 characters."""
    device.oids[FIRMWARE] = "x" * 300
    await poll(hass)
    assert hass.states.get("sensor.nas_firmware").state == "x" * 255


async def test_table_to_single_value(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Switching the kind removes the row entities."""
    table = next(s for s in entry.subentries.values() if s.data == TABLE)
    hass.config_entries.async_update_subentry(entry, table, title="Board", data={"type": "temperature", "oid": SYSTEM})
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {e.entity_id for e in entities} == {
        "sensor.nas_system_temperature", "sensor.nas_firmware", "sensor.nas_board_temperature",
    }


async def test_broken_table_leaves_the_rest_alone(
    hass: HomeAssistant, entry: MockConfigEntry, device, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the sensors of the table go, with one warning per failure, and they come back."""
    device.silent = NAMES
    await poll(hass)
    await poll(hass, 12)
    assert temps(hass) == dict.fromkeys("1234", "unavailable")
    assert hass.states.get("sensor.nas_system_temperature").state == "45"
    assert caplog.text.count("Disks cannot be read") == 1
    device.silent = ""
    await poll(hass, 18)
    assert temps(hass)["2"] == "32"
    device.silent = NAMES
    await poll(hass, 24)
    assert caplog.text.count("Disks cannot be read") == 2


async def test_broken_table_at_start(hass: HomeAssistant, device) -> None:
    """The entry loads without the table, its sensors follow as soon as it can be read."""
    device.silent = NAMES
    entry = MockConfigEntry(
        domain=DOMAIN, title="NAS", data=DATA,
        subentries_data=[sub("Disks", TABLE), sub("System", {"type": "temperature", "oid": SYSTEM})],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("sensor") == ["sensor.nas_system_temperature"]
    device.silent = ""
    await poll(hass)
    assert temps(hass)["2"] == "32"


async def test_two_columns_share_the_row_names(hass: HomeAssistant, device) -> None:
    """The devices tell them apart, for temperatures as well."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="NAS", data=DATA,
        subentries_data=[
            *(sub(title, {**TABLE, "type": "other"}) for title in ("Health", "Bad sectors")),
            *(sub(title, TABLE) for title in ("Now", "Maximum")),
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.nas_health_disk_2").state == "32"
    assert hass.states.get("sensor.nas_bad_sectors_disk_2").name == "NAS Bad sectors Disk 2"
    assert hass.states.get("sensor.nas_maximum_disk_2_temperature").state == "32"
    assert len(hass.states.async_all("sensor")) == 16


async def test_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Unload in the 2026.12 style."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


def test_values() -> None:
    """pysnmp types to Python values."""
    assert _plain(Integer32(-1)) == -1
    assert _plain(Counter64(2**40)) == 2**40
    assert _plain(OctetString(b"Disk 1\x00")) == "Disk 1"
    assert _plain(IpAddress("192.0.2.1")) == "192.0.2.1"
    assert [_plain(v) for v in (NoSuchObject(), NoSuchInstance(), EndOfMibView())] == [None] * 3
    assert [to_number(v) for v in (5, "5.5", "nan", "n/a")] == [5, 5.5, None, None]


@pytest.mark.parametrize(
    ("oid", "result"),
    [
        (" .1.3.6.1.2 ", "1.3.6.1.2"), ("1.3.06", "1.3.6"), ("", None), ("1", None), ("1.3..6", None),
        ("sysDescr.0", None), ("3.1", None), ("1.40", None), ("1.3.4294967296", None), ("1.3.\u00b2", None),
    ],
)
def test_normalize_oid(oid: str, result: str | None) -> None:
    """Only numeric OIDs get through."""
    assert normalize_oid(oid) == result
