"""Config flow for Next Heatpump."""
from __future__ import annotations

import logging
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL
from homeassistant.core import callback

from .const import (
    DOMAIN, DEFAULT_PORT, DEFAULT_SLAVE, DEFAULT_SCAN_INTERVAL,
    CONF_EXPERT_MODE, CONF_PARAM_INTERVAL, DEFAULT_PARAM_INTERVAL,
    CONF_EXT_POWER, CONF_EXT_ENERGY, CONF_WEATHER, CONF_ROOM, CONF_PRICE, CONF_SOLAR, CONF_PHASE_CURRENT,
    CONF_LOAD_SWITCH, CONF_LOAD_POWER,
)
from homeassistant.helpers import entity_registry as er, selector
from .tuya import (
    CONF_CONNECTION, CONNECTION_MODBUS, CONNECTION_TUYA,
    CONF_DEVICE_ID, CONF_LOCAL_KEY, CONF_PROTOCOL, PROTOCOL_VERSIONS,
)

_LOGGER = logging.getLogger(__name__)

CONF_SLAVE = "slave"


class NextConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Next Heatpump."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Kies de verbindingssoort."""
        return self.async_show_menu(step_id="user", menu_options=["modbus", "tuya"])

    async def async_step_tuya(self, user_input=None):
        """Tuya lokaal: IP, device ID, local key en protocolversie."""
        errors = {}
        if user_input is not None:
            def _check():
                import tinytuya  # noqa: PLC0415
                dev = tinytuya.Device(user_input[CONF_DEVICE_ID], address=user_input[CONF_HOST],
                                      local_key=user_input[CONF_LOCAL_KEY],
                                      version=float(user_input[CONF_PROTOCOL]))
                dev.set_socketTimeout(5)
                result = dev.status()
                return isinstance(result, dict) and isinstance(result.get("dps"), dict)

            try:
                ok = await self.hass.async_add_executor_job(_check)
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                errors["base"] = "cannot_connect_tuya"
            else:
                await self.async_set_unique_id(user_input[CONF_DEVICE_ID])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Next Heatpump Homey-port Tuya ({user_input[CONF_HOST]})",
                    data={**user_input, CONF_CONNECTION: CONNECTION_TUYA},
                )
        schema = vol.Schema({
            vol.Required(CONF_HOST): str,
            vol.Required(CONF_DEVICE_ID): str,
            vol.Required(CONF_LOCAL_KEY): str,
            vol.Required(CONF_PROTOCOL, default="3.4"): vol.In(PROTOCOL_VERSIONS),
            vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): int,
        })
        return self.async_show_form(step_id="tuya", data_schema=schema, errors=errors)

    async def async_step_modbus(self, user_input=None):
        errors = {}

        if user_input is not None:
            def _check():
                # Lazy import here too
                from pymodbus.client import ModbusTcpClient
                client = ModbusTcpClient(
                    host=user_input[CONF_HOST], port=user_input[CONF_PORT]
                )
                connected = client.connect()
                client.close()
                return connected

            try:
                ok = await self.hass.async_add_executor_job(_check)
                if not ok:
                    errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "cannot_connect"

            if not errors:
                return self.async_create_entry(
                    title=f"Next Heatpump Homey-port ({user_input[CONF_HOST]})",
                    data={**user_input, CONF_CONNECTION: CONNECTION_MODBUS},
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                vol.Required(CONF_SLAVE, default=DEFAULT_SLAVE): int,
                vol.Required(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): int,
            }
        )

        return self.async_show_form(
            step_id="modbus",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input=None):
        """Adres van de gateway (of pomp) wijzigen zonder instellingen en geleerde gegevens te verliezen."""
        entry = self._get_reconfigure_entry()
        tuya = entry.data.get(CONF_CONNECTION) == CONNECTION_TUYA
        errors = {}
        if user_input is not None:
            data = {**entry.data, **user_input}

            def _check():
                if tuya:
                    import tinytuya  # noqa: PLC0415
                    dev = tinytuya.Device(data[CONF_DEVICE_ID], address=data[CONF_HOST],
                                          local_key=data[CONF_LOCAL_KEY], version=float(data[CONF_PROTOCOL]))
                    dev.set_socketTimeout(5)
                    result = dev.status()
                    return isinstance(result, dict) and isinstance(result.get("dps"), dict)
                from pymodbus.client import ModbusTcpClient  # noqa: PLC0415
                client = ModbusTcpClient(host=data[CONF_HOST], port=data[CONF_PORT])
                connected = client.connect()
                client.close()
                return connected

            try:
                ok = await self.hass.async_add_executor_job(_check)
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                errors["base"] = "cannot_connect_tuya" if tuya else "cannot_connect"
            else:
                title = (f"Next Heatpump Homey-port Tuya ({data[CONF_HOST]})" if tuya
                         else f"Next Heatpump Homey-port ({data[CONF_HOST]})")
                return self.async_update_reload_and_abort(entry, data_updates=user_input, title=title)

        d = entry.data
        if tuya:
            schema = vol.Schema({
                vol.Required(CONF_HOST, default=d.get(CONF_HOST, "")): str,
                vol.Required(CONF_LOCAL_KEY, default=d.get(CONF_LOCAL_KEY, "")): str,
                vol.Required(CONF_PROTOCOL, default=d.get(CONF_PROTOCOL, "3.4")): vol.In(PROTOCOL_VERSIONS),
            })
        else:
            schema = vol.Schema({
                vol.Required(CONF_HOST, default=d.get(CONF_HOST, "")): str,
                vol.Required(CONF_PORT, default=d.get(CONF_PORT, DEFAULT_PORT)): int,
                vol.Required(CONF_SLAVE, default=d.get(CONF_SLAVE, DEFAULT_SLAVE)): int,
            })
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return NextOptionsFlow(config_entry)


class NextOptionsFlow(config_entries.OptionsFlow):
    """Scaninterval, parameter-interval en expertmodus."""

    def __init__(self, config_entry):
        self._config_entry = config_entry

    def _current(self, key, default):
        return self._config_entry.options.get(key, self._config_entry.data.get(key, default))

    def _check_load_options(self, user_input: dict) -> dict:
        """De af te schakelen schakelaar moet een ander apparaat zijn, en de fasestroom moet bekend zijn."""
        errors = {}
        load = user_input.get(CONF_LOAD_SWITCH)
        if not load:
            return errors
        entry = er.async_get(self.hass).async_get(load)
        if (entry is not None and entry.platform == DOMAIN) or load.startswith("switch.next_homey_"):
            errors[CONF_LOAD_SWITCH] = "load_own_entity"
        elif not user_input.get(CONF_PHASE_CURRENT):
            errors[CONF_LOAD_SWITCH] = "load_needs_phase"
        return errors

    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            errors = self._check_load_options(user_input)
            if not errors:
                return self.async_create_entry(title="", data=user_input)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=self._current(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(int, vol.Range(min=10, max=600)),
                vol.Required(
                    CONF_PARAM_INTERVAL,
                    default=self._current(CONF_PARAM_INTERVAL, DEFAULT_PARAM_INTERVAL),
                ): vol.All(int, vol.Range(min=5, max=1440)),
                vol.Required(
                    CONF_EXPERT_MODE,
                    default=self._current(CONF_EXPERT_MODE, False),
                ): bool,
                # Externe kWh-meter: leeg laten = interne meting van de pomp
                vol.Optional(
                    CONF_EXT_POWER,
                    description={"suggested_value": self._config_entry.options.get(CONF_EXT_POWER)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CONF_EXT_ENERGY,
                    description={"suggested_value": self._config_entry.options.get(CONF_EXT_ENERGY)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="energy")
                ),
                # Stooklijn-correcties (fase 3)
                vol.Optional(
                    CONF_WEATHER,
                    description={"suggested_value": self._config_entry.options.get(CONF_WEATHER)},
                ): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather")),
                vol.Optional(
                    CONF_ROOM,
                    description={"suggested_value": self._config_entry.options.get(CONF_ROOM)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        filter=[
                            selector.EntityFilterSelectorConfig(domain="sensor", device_class="temperature"),
                            selector.EntityFilterSelectorConfig(domain="climate"),
                        ]
                    )
                ),
                # Adaptieve regeling (fase 4)
                vol.Optional(
                    CONF_SOLAR,
                    description={"suggested_value": self._config_entry.options.get(CONF_SOLAR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CONF_PRICE,
                    description={"suggested_value": self._config_entry.options.get(CONF_PRICE)},
                ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
                # Fasebewaking
                vol.Optional(
                    CONF_PHASE_CURRENT,
                    description={"suggested_value": self._config_entry.options.get(CONF_PHASE_CURRENT)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="current")
                ),
                # Lastafschakeling: leeg laten = niet gebruiken
                vol.Optional(
                    CONF_LOAD_SWITCH,
                    description={"suggested_value": self._config_entry.options.get(CONF_LOAD_SWITCH)},
                ): selector.EntitySelector(selector.EntitySelectorConfig(domain="switch")),
                vol.Optional(
                    CONF_LOAD_POWER,
                    description={"suggested_value": self._config_entry.options.get(CONF_LOAD_POWER)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
