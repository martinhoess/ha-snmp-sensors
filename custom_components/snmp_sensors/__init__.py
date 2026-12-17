"""Sensors from SNMP devices, set up in the UI."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import CONF_NAME_OID, DOMAIN, SYS_DESCR, SnmpDevice, SnmpError, Value

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# (subentry id, row name or None for a single value) -> value
type SnmpData = dict[tuple[str, str | None], Value]
type SnmpConfigEntry = ConfigEntry[DataUpdateCoordinator[SnmpData]]


async def async_setup_entry(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Set up one device with its sensors."""
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    _remove_stale_entities(hass, entry)
    device = SnmpDevice(hass, entry.data)
    failed: set[str] = set()

    async def update() -> SnmpData:
        data: SnmpData = {}
        for subentry_id, subentry in entry.subentries.items():
            try:
                values, _ = await device.async_read(subentry.data)
            except SnmpError as err:
                # one broken table must not take the other sensors down, a dead device does
                try:
                    await device.async_get(SYS_DESCR)
                except SnmpError:
                    raise UpdateFailed(str(err)) from err
                if subentry_id not in failed:
                    _LOGGER.warning("%s: %s cannot be read: %s", entry.title, subentry.title, err)
                failed.add(subentry_id)
                continue
            failed.discard(subentry_id)
            data.update({(subentry_id, name): value for name, value in values.items()})
        return data

    coordinator = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=entry, name=entry.title, update_method=update,
        update_interval=timedelta(minutes=entry.data[CONF_SCAN_INTERVAL]),
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Device or sensors changed."""
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


def _remove_stale_entities(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Remove entities of deleted sensors and of sensors switched between single value and table.

    Home Assistant only does this for entities tied to a subentry. Ours are not, because a device
    belongs to exactly one subentry and all sensors shall share the device.
    """
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        subentry_id, _, row = entity.unique_id.partition("_")
        subentry = entry.subentries.get(subentry_id)
        if subentry is None or bool(row) != bool(subentry.data.get(CONF_NAME_OID)):
            registry.async_remove(entity.entity_id)
