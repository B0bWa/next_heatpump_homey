"""Homey-port: P- en L-parameters als number/select-entiteiten.

Alle parameters uit de HHI-registerkaart die nog geen eigen entiteit in de
oorspronkelijke integratie hebben. Ze staan standaard UIT (inschakelen per
entiteit via Instellingen → Entiteiten) en zijn alleen schrijfbaar als de
expertmodus in de opties van de integratie aan staat.
"""
from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DEVICE_NAME,
    DOMAIN,
    PARAMETERS,
    EXISTING_PARAM_ADDRESSES,
    READ_ONLY_PARAMS,
    param_key,
)


def parameter_list(with_options: bool) -> list[dict]:
    return [
        p for addr, p in sorted(PARAMETERS.items())
        if addr not in EXISTING_PARAM_ADDRESSES and bool(p["options"]) == with_options
    ]


class _ParamBase(CoordinatorEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator, param: dict):
        super().__init__(coordinator)
        self._param = param
        self._address = param["address"]
        self._key = param_key(self._address)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_param_{self._address:04X}"
        self._attr_name = f"{param['code']} {param['name']}".strip()
        self._attr_icon = "mdi:tune-variant" if param["group"] == "P" else "mdi:tune-vertical"

    @property
    def extra_state_attributes(self):
        attrs = {
            "register": f"0x{self._address:04X}",
            "parameter": self._param["code"],
            "writable": self.coordinator.expert_mode and self._address not in READ_ONLY_PARAMS,
        }
        if self._param.get("default") is not None:
            attrs["default"] = self._param["default"]
        if self._param.get("desc"):
            attrs["description"] = self._param["desc"]
        return attrs

    @property
    def _raw(self):
        return self.coordinator.data.get(self._key)

    async def _write(self, value: int) -> None:
        if not self.coordinator.expert_mode:
            raise HomeAssistantError(
                "Expertmodus staat uit. Zet hem aan via Instellingen → Apparaten & diensten → "
                "Next Heatpump (Homey-port) → Configureren."
            )
        if self._address in READ_ONLY_PARAMS:
            raise HomeAssistantError(f"{self._param['code']} is bewust niet schrijfbaar.")
        result = await self.hass.async_add_executor_job(
            self.coordinator.write_param, self._address, value
        )
        if result is None:
            raise HomeAssistantError(
                f"Schrijven van {self._param['code']} mislukt (zie het logboek)."
            )
        self.coordinator.data[self._key] = result
        self.coordinator.async_update_listeners()

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class ParamNumber(_ParamBase, NumberEntity):
    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator, param: dict):
        super().__init__(coordinator, param)
        unit = param.get("unit")
        self._attr_native_unit_of_measurement = unit
        if unit == "°C":
            self._attr_device_class = NumberDeviceClass.TEMPERATURE
        self._attr_native_min_value = param["min"] if param["min"] is not None else 0
        self._attr_native_max_value = param["max"] if param["max"] is not None else 65535
        self._attr_native_step = 1

    @property
    def native_value(self):
        return self._raw

    async def async_set_native_value(self, value: float) -> None:
        await self._write(int(round(value)))


class ParamSelect(_ParamBase, SelectEntity):
    _attr_has_entity_name = True
    def __init__(self, coordinator, param: dict):
        super().__init__(coordinator, param)
        self._value_to_label = {v: f"{v}: {label}" for v, label in param["options"].items()}
        self._label_to_value = {label: v for v, label in self._value_to_label.items()}
        self._attr_options = list(self._label_to_value)

    @property
    def current_option(self):
        return self._value_to_label.get(self._raw)

    @property
    def extra_state_attributes(self):
        attrs = super().extra_state_attributes
        if self._raw is not None and self._raw not in self._value_to_label:
            attrs["raw_value"] = self._raw
        return attrs

    async def async_select_option(self, option: str) -> None:
        await self._write(self._label_to_value[option])
