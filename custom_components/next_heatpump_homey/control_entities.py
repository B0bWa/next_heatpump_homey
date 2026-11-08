"""Homey-port fase 3: bedienbare entiteiten voor stooklijn en nachtstand.

Deze entiteiten bewaren hun waarde in de integratie zelf (niet in de pomp)
en blijven bedienbaar als de pomp even niet verbonden is.
"""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEVICE_NAME, DOMAIN
from .controls import _parse_time


class _ControlBase(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, key: str, name: str, icon: str | None = None) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_ctrl_{key}"
        self._attr_name = name
        if icon:
            self._attr_icon = icon

    @property
    def available(self) -> bool:
        return True  # instelling; ook bedienbaar als de pomp niet verbonden is

    @property
    def _settings(self):
        return self.coordinator.controls.settings

    async def _changed(self) -> None:
        self.async_write_ha_state()
        if self.coordinator.last_update_success:
            await self.coordinator.async_request_refresh()

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class ControlSwitch(_ControlBase, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return bool(self._settings.get(self._key))

    async def async_turn_on(self, **kwargs) -> None:
        self._settings.set(self._key, True)
        await self._changed()

    async def async_turn_off(self, **kwargs) -> None:
        self._settings.set(self._key, False)
        await self._changed()


class ControlNumber(_ControlBase, NumberEntity):
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, key, name, icon, unit, mn, mx, step, temperature=False):
        super().__init__(coordinator, key, name, icon)
        self._attr_native_unit_of_measurement = unit
        self._attr_native_min_value = mn
        self._attr_native_max_value = mx
        self._attr_native_step = step
        if temperature:
            self._attr_device_class = NumberDeviceClass.TEMPERATURE

    @property
    def native_value(self):
        return self._settings.get(self._key)

    async def async_set_native_value(self, value: float) -> None:
        self._settings.set(self._key, value if self._attr_native_step < 1 else int(value))
        await self._changed()


class ControlTime(_ControlBase, TimeEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def native_value(self):
        return _parse_time(self._settings.get(self._key))

    async def async_set_value(self, value) -> None:
        self._settings.set(self._key, value.strftime("%H:%M:%S"))
        await self._changed()


class CurveSetpointSensor(_ControlBase, SensorEntity):
    """Wat de stooklijn nu als aanvoertemperatuur berekent (ook als hij uit staat)."""
    _attr_native_unit_of_measurement = "°C"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        return self.coordinator.controls.curve_info.get("setpoint")

    @property
    def extra_state_attributes(self):
        return {k: v for k, v in self.coordinator.controls.curve_info.items() if k != "setpoint"}


class NightActiveSensor(_ControlBase, BinarySensorEntity):
    @property
    def is_on(self) -> bool:
        return bool(self._settings.get("night_active"))

    @property
    def extra_state_attributes(self):
        return {"saved_settings": self._settings.get("night_saved")}


class PumpConnectedSensor(_ControlBase, BinarySensorEntity):
    """Aan = HA (EW11A) praat met de pomp; uit = niet bereikbaar (bijv. TFT-stand)."""
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def extra_state_attributes(self):
        err = self.coordinator.last_exception
        return {"last_error": str(err) if err and not self.coordinator.last_update_success else None}


def control_switches(coordinator):
    return [
        ControlSwitch(coordinator, "curve_enabled", "Heating Curve Control", "mdi:chart-bell-curve"),
        ControlSwitch(coordinator, "night_enabled", "Night Mode", "mdi:weather-night"),
    ]


def control_numbers(coordinator):
    return [
        ControlNumber(coordinator, "curve_supply_at_minus10", "Heating Curve Supply at -10°C",
                      "mdi:thermometer-chevron-up", "°C", 25, 60, 1, True),
        ControlNumber(coordinator, "curve_supply_at_15", "Heating Curve Supply at 15°C",
                      "mdi:thermometer-chevron-down", "°C", 20, 50, 1, True),
        ControlNumber(coordinator, "curve_min", "Heating Curve Minimum", "mdi:arrow-collapse-down",
                      "°C", 20, 50, 1, True),
        ControlNumber(coordinator, "curve_max", "Heating Curve Maximum", "mdi:arrow-collapse-up",
                      "°C", 25, 60, 1, True),
        ControlNumber(coordinator, "wind_factor", "Heating Curve Wind Correction", "mdi:weather-windy",
                      "°C per 10 km/h", 0, 2, 0.1),
        ControlNumber(coordinator, "room_factor", "Heating Curve Room Correction", "mdi:home-thermometer",
                      "°C per °C", 0, 5, 0.5),
        ControlNumber(coordinator, "room_target", "Heating Curve Room Target", "mdi:home-thermometer-outline",
                      "°C", 15, 25, 0.5, True),
        ControlNumber(coordinator, "night_max_freq", "Night Mode Max Compressor Frequency",
                      "mdi:sine-wave", "Hz", 20, 70, 1),
        ControlNumber(coordinator, "night_max_fan", "Night Mode Max Fan Frequency",
                      "mdi:fan-chevron-down", "Hz", 0, 60, 1),
    ]


def control_times(coordinator):
    return [
        ControlTime(coordinator, "night_start", "Night Mode Start", "mdi:weather-sunset-down"),
        ControlTime(coordinator, "night_end", "Night Mode End", "mdi:weather-sunset-up"),
    ]


def control_sensors(coordinator):
    return [CurveSetpointSensor(coordinator, "curve_setpoint", "Heating Curve Setpoint", "mdi:chart-bell-curve")]


def control_binary_sensors(coordinator):
    return [
        NightActiveSensor(coordinator, "night_active", "Night Mode Active", "mdi:weather-night"),
        PumpConnectedSensor(coordinator, "connected", "Pump Connected", "mdi:lan-connect"),
    ]
