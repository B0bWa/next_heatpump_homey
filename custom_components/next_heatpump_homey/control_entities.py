"""Homey-port fase 3: bedienbare entiteiten voor stooklijn en nachtstand.

Deze entiteiten bewaren hun waarde in de integratie zelf (niet in de pomp)
en blijven bedienbaar als de pomp even niet verbonden is.
"""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import device_info, DEVICE_NAME, DOMAIN
from .adaptive import MODES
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
        # Instelling gewijzigd → adaptieve regeling direct opnieuw laten rekenen
        if getattr(self.coordinator.controls, "adaptive", None) is not None:
            self.coordinator.controls.adaptive._last_cycle = 0
        self.async_write_ha_state()
        if self.coordinator.last_update_success:
            await self.coordinator.async_request_refresh()

    @property
    def device_info(self):
        return device_info(self.coordinator.config_entry.entry_id)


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

    def __init__(self, coordinator, key, name, icon, unit, mn, mx, step, temperature=False, object_id=None):
        super().__init__(coordinator, key, name, icon)
        if object_id:
            # Vaste entity_id: HA laat het minteken weg, waardoor "−5 °C" en "5 °C" anders botsen
            self.entity_id = f"number.next_homey_{object_id}"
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


class ControlSelect(_ControlBase, SelectEntity):
    def __init__(self, coordinator, key, name, icon, options):
        super().__init__(coordinator, key, name, icon)
        self._attr_options = list(options)

    @property
    def current_option(self):
        return self._settings.get(self._key)

    async def async_select_option(self, option: str) -> None:
        self._settings.set(self._key, option)
        await self._changed()


class AdaptiveSensor(_ControlBase, SensorEntity):
    """Fase 4: advies-setpoint van de adaptieve regeling, met alle tussenstappen."""
    _attr_native_unit_of_measurement = "°C"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        return self.coordinator.controls.adaptive.info.get("recommendation")

    @property
    def extra_state_attributes(self):
        return {k: v for k, v in self.coordinator.controls.adaptive.info.items() if k != "recommendation"}


class BuildingSensor(_ControlBase, SensorEntity):
    """Fase 4: eigenschappen van het geleerde gebouwmodel."""
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, key, name, icon, unit, info_key):
        super().__init__(coordinator, key, name, icon)
        self._attr_native_unit_of_measurement = unit
        self._info_key = info_key

    @property
    def native_value(self):
        adaptive = self.coordinator.controls.adaptive
        if self._info_key == "preheat_minutes":
            hours = adaptive.info.get("preheat_hours")
            return round(hours * 60) if hours is not None else None
        if not adaptive.model_info.get("ready"):
            return None
        return adaptive.model_info.get(self._info_key)

    @property
    def extra_state_attributes(self):
        if self._info_key == "time_constant_h":
            return dict(self.coordinator.controls.adaptive.model_info)
        return None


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


class BoilerSensor(_ControlBase, BinarySensorEntity):
    """Fase 4: kan de CV-ketel nu warmte leveren (leren pauzeert dan)."""
    _attr_device_class = BinarySensorDeviceClass.HEAT

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data or {}).get("Boiler Possibly Active"))

    @property
    def extra_state_attributes(self):
        return {"detection": (self.coordinator.data or {}).get("Boiler Detection")}


class HealthSensor(_ControlBase, SensorEntity):
    """Fase 5: samenvatting van de gezondheidscheck."""
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        issues = self.coordinator.diagnostics.issues
        warnings = [i for i in issues if i["level"] == "warning"]
        if warnings:
            return f"{len(warnings)} waarschuwing" + ("en" if len(warnings) > 1 else "")
        return "Opmerking" if issues else "OK"

    @property
    def extra_state_attributes(self):
        diag = self.coordinator.diagnostics
        return {"issues": diag.issues,
                "summary": "; ".join(i["message"] for i in diag.issues) or "Geen bijzonderheden",
                "connection_quality_pct": diag.connection_pct()}


class HealthProblemSensor(_ControlBase, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        return any(i["level"] == "warning" for i in self.coordinator.diagnostics.issues)


class DiagCounterSensor(_ControlBase, SensorEntity):
    """Fase 5: compressorstarts, draaiuren en verbindingskwaliteit."""

    def __init__(self, coordinator, key, name, icon, unit, state_class, diagnostic=False):
        super().__init__(coordinator, key, name, icon)
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = state_class
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return self._key == "Connection Quality" or self.coordinator.last_update_success

    @property
    def native_value(self):
        diag = self.coordinator.diagnostics
        if self._key == "Compressor Starts":
            return diag.c["compressor_starts"]
        if self._key == "Compressor Run Hours":
            return round(diag.c["compressor_seconds"] / 3600, 1)
        return diag.connection_pct()


class ProcessSchemaSensor(_ControlBase, SensorEntity):
    """Alle waarden voor de kaart custom:next-homey-schema-card (attribuut 'values')."""
    _unrecorded_attributes = frozenset({"values"})   # niet elke poll in de database

    @property
    def available(self) -> bool:
        return self.coordinator.data is not None

    def _values(self) -> dict:
        from .schema import schema_values  # noqa: PLC0415
        return schema_values(self.coordinator.data, self.coordinator.controls)

    @property
    def native_value(self):
        from .schema import schema_state  # noqa: PLC0415
        return schema_state(self._values())

    @property
    def extra_state_attributes(self):
        return {"values": self._values()}


class LastReportSensor(_ControlBase, SensorEntity):
    """Fase 5: het laatste prestatierapport (tekst in het attribuut 'markdown')."""
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"markdown"})   # niet elke keer in de database

    @property
    def native_value(self):
        from homeassistant.util import dt as dt_util  # noqa: PLC0415
        t = self.coordinator.diagnostics.last_report.get("time")
        return dt_util.parse_datetime(t) if t else None

    @property
    def extra_state_attributes(self):
        r = self.coordinator.diagnostics.last_report
        return {k: r.get(k) for k in ("start", "cop", "heat_kwh", "elec_kwh", "advice_count", "file", "markdown")}


class PhaseGuardSensor(_ControlBase, BinarySensorEntity):
    """Fasebewaking actief (warmtepomp zuiniger of uit)."""

    @property
    def is_on(self) -> bool:
        return bool(self._settings.get("pg_level"))

    @property
    def extra_state_attributes(self):
        info = dict(self.coordinator.controls.guard_info)
        info["level_name"] = {0: "vrij", 1: "zuinig", 2: "uit"}.get(info.get("level", 0))
        return info


class LoadShedSensor(_ControlBase, BinarySensorEntity):
    """Lastafschakeling: aan = de integratie heeft het apparaat uitgezet vanwege een piek."""

    @property
    def is_on(self) -> bool:
        return bool(self._settings.get("ls_active"))

    @property
    def extra_state_attributes(self):
        return dict(self.coordinator.controls.load_info)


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


# ── Fase 6: weersverwachting, lerende COP, radiatorvertraging, ontdooien, inzichten ──
class LearningSensor(_ControlBase, SensorEntity):
    """Uitkomsten van learning.py als sensor; de details staan in de attributen."""
    _unrecorded_attributes = frozenset({"hours", "buckets", "insights", "fit_quality"})

    def __init__(self, coordinator, key, name, icon, unit=None, device_class=None, state_class=None):
        super().__init__(coordinator, key, name, icon)
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class

    @property
    def _l(self):
        return self.coordinator.controls.learning

    @property
    def available(self) -> bool:
        return self._l is not None

    @property
    def native_value(self):
        l = self._l
        if self._key == "forecast":
            return l.forecast_info.get("min_24h")
        if self._key == "weather_advice":
            return (l.advice.get("status") or "")[:250] or None
        if self._key == "cop_advice":
            return l.cop_info.get("best_supply")
        if self._key == "emitter_delay":
            return l.delay_min
        if self._key == "insights":
            return len([i for i in l.insights if i.get("advice")])
        if self._key == "defrost_forecast":
            return l.defrost_info.get("expected_24h")
        return None

    @property
    def extra_state_attributes(self):
        l = self._l
        if self._key == "forecast":
            return l.forecast_info
        if self._key == "weather_advice":
            return l.advice
        if self._key == "cop_advice":
            return l.cop_info
        if self._key == "emitter_delay":
            return {"learned": l.delay_fit.get("status") == "geleerd", **l.delay_fit}
        if self._key == "insights":
            top = [i for i in l.insights if i.get("advice")]
            return {"summary": top[0]["advice"] if top else (l.insights[0]["text"] if l.insights else None),
                    "insights": l.insights}
        if self._key == "defrost_forecast":
            return l.defrost_info
        return None


def _phase_guard_used(coordinator) -> bool:
    return bool(coordinator.controls.phase_entity)


def _load_shed_used(coordinator) -> bool:
    return bool(coordinator.controls.load_entity)


def control_switches(coordinator):
    extra = []
    if _phase_guard_used(coordinator):
        extra += [
            ControlSwitch(coordinator, "pg_enabled", "Phase Guard", "mdi:current-ac"),
            ControlSwitch(coordinator, "pg_manual", "Phase Guard Manual Economy", "mdi:hand-back-left"),
            ControlSwitch(coordinator, "pg_allow_off", "Phase Guard Allow Switch Off", "mdi:power-plug-off"),
        ]
    if _load_shed_used(coordinator):
        extra.append(ControlSwitch(coordinator, "ls_enabled", "Load Guard", "mdi:water-boiler-off"))
    return extra + [
        ControlSwitch(coordinator, "curve_enabled", "Heating Curve Control", "mdi:chart-bell-curve"),
        ControlSwitch(coordinator, "night_enabled", "Night Mode", "mdi:weather-night"),
        ControlSwitch(coordinator, "price_enabled", "Price Optimization", "mdi:cash-clock"),
        ControlSwitch(coordinator, "follow_thermostat", "Follow Thermostat Setpoint", "mdi:thermostat"),
        ControlSwitch(coordinator, "report_enabled", "Weekly Report", "mdi:file-chart-outline"),
        ControlSwitch(coordinator, "cop_optimize", "Adaptive COP Optimization", "mdi:leaf"),
    ]


def control_selects(coordinator):
    return [ControlSelect(coordinator, "adaptive_mode", "Adaptive Control", "mdi:brain", MODES)]


def control_numbers(coordinator):
    extra = []
    if _phase_guard_used(coordinator):
        extra += [
            ControlNumber(coordinator, "pg_limit", "Phase Guard Limit", "mdi:current-ac", "A", 5, 63, 0.5),
            ControlNumber(coordinator, "pg_release", "Phase Guard Release", "mdi:current-ac", "A", 5, 63, 0.5),
            ControlNumber(coordinator, "pg_freq", "Phase Guard Compressor Limit", "mdi:sine-wave", "Hz", 20, 60, 1),
        ]
    if _load_shed_used(coordinator):
        extra += [
            ControlNumber(coordinator, "ls_limit", "Load Guard Off Above", "mdi:arrow-up-bold", "A", 5, 63, 0.5),
            ControlNumber(coordinator, "ls_delay", "Load Guard Delay", "mdi:timer-outline", "s", 0, 120, 5),
            ControlNumber(coordinator, "ls_release", "Load Guard On Below", "mdi:arrow-down-bold", "A", 0, 63, 0.5),
            ControlNumber(coordinator, "ls_wait", "Load Guard Wait", "mdi:timer-sand", "min", 1, 30, 1),
            ControlNumber(coordinator, "ls_max_off", "Load Guard Max Off", "mdi:timer-off-outline", "min", 5, 240, 5),
        ]
    return extra + [
        ControlNumber(coordinator, "curve_supply_at_minus10", "Heating Curve Supply at -10°C",
                      "mdi:thermometer-chevron-up", "°C", 25, 60, 1, True),
        ControlNumber(coordinator, "curve_supply_at_minus5", "Heating Curve Supply at Minus 5°C",
                      "mdi:chart-line-variant", "°C", 0, 60, 1, True, "heating_curve_supply_at_minus_5degc"),
        ControlNumber(coordinator, "curve_supply_at_0", "Heating Curve Supply at 0°C",
                      "mdi:chart-line-variant", "°C", 0, 60, 1, True, "heating_curve_supply_at_0degc"),
        ControlNumber(coordinator, "curve_supply_at_5", "Heating Curve Supply at Plus 5°C",
                      "mdi:chart-line-variant", "°C", 0, 60, 1, True, "heating_curve_supply_at_plus_5degc"),
        ControlNumber(coordinator, "curve_supply_at_10", "Heating Curve Supply at Plus 10°C",
                      "mdi:chart-line-variant", "°C", 0, 60, 1, True, "heating_curve_supply_at_plus_10degc"),
        ControlNumber(coordinator, "curve_supply_at_15", "Heating Curve Supply at 15°C",
                      "mdi:thermometer-chevron-down", "°C", 20, 50, 1, True),
        ControlNumber(coordinator, "curve_min", "Heating Curve Minimum", "mdi:arrow-collapse-down",
                      "°C", 20, 50, 1, True),
        ControlNumber(coordinator, "curve_max", "Heating Curve Maximum", "mdi:arrow-collapse-up",
                      "°C", 25, 60, 1, True),
        ControlNumber(coordinator, "curve_outdoor_avg_h", "Heating Curve Outdoor Averaging", "mdi:timer-sand",
                      "h", 0.5, 6, 0.5),
        ControlNumber(coordinator, "wind_factor", "Heating Curve Wind Correction", "mdi:weather-windy",
                      "°C per 10 km/h", 0, 2, 0.1),
        ControlNumber(coordinator, "room_factor", "Heating Curve Room Correction", "mdi:home-thermometer",
                      "°C per °C", 0, 5, 0.5),
        ControlNumber(coordinator, "room_target", "Comfort Temperature", "mdi:home-thermometer-outline",
                      "°C", 15, 25, 0.5, True),
        ControlNumber(coordinator, "setback_temp", "Setback Temperature", "mdi:home-thermometer",
                      "°C", 12, 25, 0.5, True),
        ControlNumber(coordinator, "pi_kp", "Adaptive Gain (Kp)", "mdi:tune", "K/K", 0.5, 10, 0.5),
        ControlNumber(coordinator, "pi_ti", "Adaptive Integral Time", "mdi:timer-cog-outline", "h", 0.5, 24, 0.5),
        ControlNumber(coordinator, "coast_threshold", "Adaptive Coast Threshold", "mdi:thermometer-minus",
                      "°C", 0, 3, 0.1),
        ControlNumber(coordinator, "price_boost", "Price Cheap Hours Boost", "mdi:cash-plus", "°C", 0, 2, 0.1),
        ControlNumber(coordinator, "price_reduce", "Price Expensive Hours Reduction", "mdi:cash-minus",
                      "°C", 0, 2, 0.1),
        ControlNumber(coordinator, "price_fraction", "Price Cheap/Expensive Share", "mdi:percent",
                      "%", 5, 45, 5),
        ControlNumber(coordinator, "night_max_freq", "Night Mode Max Compressor Frequency",
                      "mdi:sine-wave", "Hz", 20, 70, 1),
        ControlNumber(coordinator, "night_max_fan", "Night Mode Max Fan Frequency",
                      "mdi:fan-chevron-down", "Hz", 0, 60, 1),
        ControlNumber(coordinator, "forecast_lead_h", "Heating Curve Forecast Lead", "mdi:weather-partly-cloudy",
                      "h", 0, 12, 1),
    ]


def control_times(coordinator):
    return [
        ControlTime(coordinator, "night_start", "Night Mode Start", "mdi:weather-sunset-down"),
        ControlTime(coordinator, "night_end", "Night Mode End", "mdi:weather-sunset-up"),
        ControlTime(coordinator, "comfort_start", "Comfort Start", "mdi:home-clock"),
        ControlTime(coordinator, "comfort_end", "Comfort End", "mdi:home-clock-outline"),
    ]


def control_sensors(coordinator):
    return [
        CurveSetpointSensor(coordinator, "curve_setpoint", "Heating Curve Setpoint", "mdi:chart-bell-curve"),
        AdaptiveSensor(coordinator, "adaptive_setpoint", "Adaptive Setpoint", "mdi:brain"),
        BuildingSensor(coordinator, "building_tau", "Building Time Constant", "mdi:home-clock", "h",
                       "time_constant_h"),
        BuildingSensor(coordinator, "building_ua", "Building Heat Loss", "mdi:home-export-outline", "W/K",
                       "heat_loss_w_per_k"),
        BuildingSensor(coordinator, "preheat", "Preheat Duration", "mdi:timer-sand", "min", "preheat_minutes"),
        HealthSensor(coordinator, "health", "Health Status", "mdi:stethoscope"),
        DiagCounterSensor(coordinator, "Compressor Starts", "Compressor Starts", "mdi:restart",
                          None, SensorStateClass.TOTAL_INCREASING),
        DiagCounterSensor(coordinator, "Compressor Run Hours", "Compressor Run Hours", "mdi:timer-outline",
                          "h", SensorStateClass.TOTAL_INCREASING),
        DiagCounterSensor(coordinator, "Connection Quality", "Connection Quality", "mdi:lan-check",
                          "%", SensorStateClass.MEASUREMENT, diagnostic=True),
        LastReportSensor(coordinator, "last_report", "Last Report", "mdi:file-chart-outline"),
        ProcessSchemaSensor(coordinator, "process_schema", "Process Schema", "mdi:sitemap-outline"),
        LearningSensor(coordinator, "forecast", "Weather Forecast Minimum 24h", "mdi:weather-partly-snowy",
                       "°C", SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT),
        LearningSensor(coordinator, "weather_advice", "Weather Advice", "mdi:weather-cloudy-clock"),
        LearningSensor(coordinator, "cop_advice", "COP Best Supply Temperature", "mdi:leaf",
                       "°C", SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT),
        LearningSensor(coordinator, "emitter_delay", "Emitter Delay", "mdi:radiator", "min",
                       None, SensorStateClass.MEASUREMENT),
        LearningSensor(coordinator, "insights", "Building Insights", "mdi:lightbulb-on-outline"),
        LearningSensor(coordinator, "defrost_forecast", "Defrost Forecast 24h", "mdi:snowflake-melt",
                       None, None, SensorStateClass.MEASUREMENT),
    ]


def control_binary_sensors(coordinator):
    extra = []
    if _phase_guard_used(coordinator):
        extra.append(PhaseGuardSensor(coordinator, "phase_guard", "Phase Guard Active", "mdi:shield-alert-outline"))
    if _load_shed_used(coordinator):
        extra.append(LoadShedSensor(coordinator, "load_shed", "Load Guard Active", "mdi:water-boiler-off"))
    return extra + [
        NightActiveSensor(coordinator, "night_active", "Night Mode Active", "mdi:weather-night"),
        PumpConnectedSensor(coordinator, "connected", "Pump Connected", "mdi:lan-connect"),
        BoilerSensor(coordinator, "boiler", "Boiler Possibly Active", "mdi:fire"),
        HealthProblemSensor(coordinator, "health_problem", "Health Problem", "mdi:alert-decagram-outline"),
    ]
