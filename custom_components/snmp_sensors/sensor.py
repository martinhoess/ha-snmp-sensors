"""SNMP sensors."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_TYPE, CONF_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SnmpConfigEntry
from .client import DOMAIN, TYPE_TEMPERATURE, is_numeric, to_number

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SnmpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a sensor per value, also for table rows that show up later."""
    coordinator = entry.runtime_data
    known: set[tuple[str, str | None]] = set()

    @callback
    def add_new() -> None:
        # a sensor deleted during the poll is still in the data until the reload that follows
        new = [key for key in coordinator.data if key not in known and key[0] in entry.subentries]
        known.update(new)
        for subentry_id, row in new:
            async_add_entities(
                [SnmpSensor(entry, entry.subentries[subentry_id], row)], config_subentry_id=subentry_id
            )

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class SnmpSensor(CoordinatorEntity, SensorEntity):
    """Single value or one row of a table."""

    _attr_has_entity_name = True

    def __init__(self, entry: SnmpConfigEntry, subentry: ConfigSubentry, row: str | None) -> None:
        """Initialize the sensor."""
        super().__init__(entry.runtime_data)
        self._key = (subentry.subentry_id, row)
        self._numeric = is_numeric(subentry.data)
        self._attr_unique_id = f"{subentry.subentry_id}_{row}" if row else subentry.subentry_id
        # a device per subentry: Home Assistant shows only devices below a subentry, and one belongs to one of them
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)}, name=f"{entry.title} {subentry.title}"
        )
        if self._numeric:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        if subentry.data[CONF_TYPE] == TYPE_TEMPERATURE:
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            # a single value gets its name from the device class
            if row:
                self._attr_translation_key = "temperature"
                self._attr_translation_placeholders = {"name": row}
        else:
            self._attr_native_unit_of_measurement = subentry.data.get(CONF_UNIT_OF_MEASUREMENT)
            self._attr_name = row  # None: named like the device

    @property
    def available(self) -> bool:
        """Unavailable while the device does not report this value."""
        return super().available and self._key in self.coordinator.data

    @property
    def native_value(self) -> int | float | str | None:
        """Value of the last poll."""
        if (value := self.coordinator.data.get(self._key)) is None:
            return None
        if self._numeric:
            return to_number(value)
        return value[:255] if isinstance(value, str) else value
