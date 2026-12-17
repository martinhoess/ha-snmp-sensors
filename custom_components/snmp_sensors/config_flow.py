"""Config flow for SNMP Sensors: device entry, sensors as subentries."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    CONF_TYPE,
    CONF_UNIT_OF_MEASUREMENT,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import (
    CONF_COMMUNITY,
    CONF_NAME_OID,
    CONF_OID,
    DOMAIN,
    SUBENTRY_SENSOR,
    SYS_DESCR,
    TYPE_OTHER,
    TYPE_TEMPERATURE,
    SnmpDevice,
    SnmpError,
    SnmpTableError,
    is_numeric,
    normalize_oid,
    to_number,
)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
INTERVAL = {
    vol.Required(CONF_SCAN_INTERVAL, default=5): vol.All(
        NumberSelector(
            NumberSelectorConfig(
                min=1, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement=UnitOfTime.MINUTES
            )
        ),
        vol.Coerce(int),
    )
}
DEVICE = {vol.Required(CONF_NAME): str, vol.Required(CONF_HOST): str}
USER_SCHEMA = vol.Schema({**DEVICE, vol.Required(CONF_COMMUNITY): PASSWORD, **INTERVAL})
# the stored community is not sent to the browser, an empty field keeps it
RECONFIGURE_SCHEMA = vol.Schema({**DEVICE, vol.Optional(CONF_COMMUNITY): PASSWORD, **INTERVAL})
SENSOR_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Required(CONF_TYPE, default=TYPE_TEMPERATURE): SelectSelector(
            SelectSelectorConfig(options=[TYPE_TEMPERATURE, TYPE_OTHER], translation_key="type")
        ),
        vol.Required(CONF_OID): str,
        vol.Optional(CONF_NAME_OID): str,
        vol.Optional(CONF_UNIT_OF_MEASUREMENT): str,
    }
)


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    """Trim text and leave out empty fields."""
    stripped = {k: v.strip() if isinstance(v, str) else v for k, v in user_input.items()}
    return {k: v for k, v in stripped.items() if v != ""}


@callback
def _retry_now(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply a change at once if setup failed: the update listener is gone then."""
    if entry.state is ConfigEntryState.SETUP_RETRY:
        hass.config_entries.async_schedule_reload(entry.entry_id)


class SnmpConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry per device."""

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        """Sensors are subentries."""
        return {SUBENTRY_SENSOR: SensorSubentryFlow}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add a device."""
        return await self._step("user", USER_SCHEMA, user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change name, host, community or interval."""
        return await self._step("reconfigure", RECONFIGURE_SCHEMA, user_input)

    async def _step(self, step_id: str, schema: vol.Schema, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry() if step_id == "reconfigure" else None
        errors: dict[str, str] = {}
        suggested = user_input
        if user_input is not None:
            cleaned = _clean(user_input)
            errors = {k: "required" for k in (CONF_NAME, CONF_HOST) if k not in cleaned}
            if entry is None and CONF_COMMUNITY not in cleaned:
                errors[CONF_COMMUNITY] = "required"
            if not errors:
                name = cleaned.pop(CONF_NAME)
                data = {**(entry.data if entry else {}), **cleaned}
                self._async_abort_entries_match({CONF_HOST: data[CONF_HOST]})
                try:
                    # any answer will do, a wrong community gets none
                    await SnmpDevice(self.hass, data).async_get(SYS_DESCR)
                except SnmpError:
                    errors["base"] = "cannot_connect"
                else:
                    if entry is None:
                        return self.async_create_entry(title=name, data=data)
                    # the update listener reloads a loaded entry
                    result = self.async_update_and_abort(entry, title=name, data=data)
                    _retry_now(self.hass, entry)
                    return result
        elif entry is not None:
            suggested = {
                CONF_NAME: entry.title,
                **{k: entry.data[k] for k in (CONF_HOST, CONF_SCAN_INTERVAL)},
            }
        return self.async_show_form(
            step_id=step_id, data_schema=self.add_suggested_values_to_schema(schema, suggested), errors=errors
        )


class SensorSubentryFlow(ConfigSubentryFlow):
    """Single value or table."""

    @callback
    def async_remove(self) -> None:
        """Dialog is done; only now a new sensor is stored."""
        # the entry may have been deleted while the dialog was open
        if entry := self.hass.config_entries.async_get_entry(self._entry_id):
            _retry_now(self.hass, entry)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a sensor."""
        return await self._step("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change a sensor."""
        return await self._step("reconfigure", user_input)

    async def _step(self, step_id: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        current = self._get_reconfigure_subentry() if step_id == "reconfigure" else None
        errors: dict[str, str] = {}
        suggested = user_input
        if user_input is not None:
            data = _clean(user_input)
            name = data.pop(CONF_NAME, None)
            errors = await self._check(data)
            if name is None:
                errors[CONF_NAME] = "required"
            if not errors:
                if current is None:
                    return self.async_create_entry(title=name, data=data)
                return self.async_update_and_abort(self._get_entry(), current, title=name, data=data)
        elif current is not None:
            suggested = {CONF_NAME: current.title, **current.data}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(SENSOR_SCHEMA, suggested),
            errors=errors,
        )

    async def _check(self, data: dict[str, Any]) -> dict[str, str]:
        """Normalize the OIDs in data and read the sensor once."""
        errors: dict[str, str] = {}
        for key in (CONF_OID, CONF_NAME_OID):
            if key in data or key == CONF_OID:
                if (oid := normalize_oid(data.get(key, ""))) is None:
                    errors[key] = "invalid_oid"
                else:
                    data[key] = oid
        if data[CONF_TYPE] == TYPE_TEMPERATURE and CONF_UNIT_OF_MEASUREMENT in data:
            errors[CONF_UNIT_OF_MEASUREMENT] = "unit_not_allowed"
        if errors:
            return errors
        try:
            values, duplicates = await SnmpDevice(self.hass, self._get_entry().data).async_read(data)
        except SnmpTableError:
            return {"base": "table_unreadable"}
        except SnmpError:
            return {"base": "cannot_connect"}
        if not values:
            if duplicates:
                return {CONF_NAME_OID: "names_not_unique"}
            return {"base": "no_rows" if CONF_NAME_OID in data else "no_value"}
        if is_numeric(data) and all(to_number(value) is None for value in values.values()):
            return {CONF_OID: "not_numeric"}
        return {}
