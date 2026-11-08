"""Sensor platform for Next Heatpump."""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from homeassistant.const import EntityCategory

from .const import (
    DEVICE_NAME,
    DOMAIN,
    SENSOR_REGISTERS,
    get_heating_curve_target,
    FAST_EXTRA_SENSOR_REGISTERS,
    SLOW_EXTRA_SENSOR_REGISTERS,
    EXTRA_SENSORS_DISABLED_BY_DEFAULT,
)
from .coordinator import NextCoordinator
from .control_entities import control_sensors


def _safe_device_class(name: str | None):
    if name is None:
        return None
    try:
        return SensorDeviceClass(name)
    except ValueError:
        return None


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: NextCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities = [
        NextSensor(coordinator, address, name, unit, device_class)
        for address, name, unit, device_class, scale, signed, min_val, max_val in SENSOR_REGISTERS
    ]
    # Energy: state_class=TOTAL zodat HA dalingen (bijv. na reset) correct afhandelt
    entities.append(NextEnergySensor(coordinator))
    entities.append(NextSensor(coordinator, 0x0027, "Compressor Target Frequency", "Hz", "frequency"))
    entities.append(NextThermalPowerSensor(coordinator))
    entities.append(NextCOPSensor(coordinator))
    entities.append(NextCalculatedPowerSensor(coordinator))
    entities.append(NextRefrigerantSensor(coordinator))
    entities.append(NextHeatingCurveTargetSensor(coordinator))
    entities.append(NextActualControlledTempSensor(coordinator))
    entities.append(NextControlModeSensor(coordinator))
    entities.append(NextVersionSensor(coordinator, "Program Version", 0x0360, "mdi:chip"))
    entities.append(NextProductTypeSensor(coordinator))
    entities.append(NextProductTypeIdSensor(coordinator))
    entities.append(NextVersionSensor(coordinator, "Protocol Version", 0x0363, "mdi:transit-connection-variant"))

    # ── Homey-port: extra sensoren uit de HHI-registerkaart ──
    for address, name, unit, device_class, *_rest in (
        FAST_EXTRA_SENSOR_REGISTERS + SLOW_EXTRA_SENSOR_REGISTERS
    ):
        ent = NextSensor(coordinator, address, name, unit, device_class)
        if address in EXTRA_SENSORS_DISABLED_BY_DEFAULT:
            ent._attr_entity_registry_enabled_default = False
        if 0x00FA <= address <= 0x00FF:
            ent._attr_entity_category = EntityCategory.DIAGNOSTIC
        entities.append(ent)
    entities.append(NextActiveFaultsSensor(coordinator))
    # ── Homey-port fase 2: energie en COP ──
    entities += [NextDataSensor(coordinator, *spec) for spec in ENERGY_SENSORS]

    entities += control_sensors(coordinator)
    async_add_entities(entities)


class NextSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    def __init__(self, coordinator, address, name, unit, device_class):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{address:04X}"
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = _safe_device_class(device_class)
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._key = name

    @property
    def native_value(self):
        return self.coordinator.data.get(self._key)

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextEnergySensor(CoordinatorEntity, SensorEntity):
    """Totaal energieverbruik sensor.

    Gebruikt state_class=TOTAL zodat Home Assistant een daling (bijv. na reset
    van de interne teller) correct interpreteert als een reset en niet als fout.
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_005D"
        self._attr_name = "Unit Power Consumption"
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_icon = "mdi:counter"

    @property
    def native_value(self):
        return self.coordinator.data.get("Unit Power Consumption")

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextThermalPowerSensor(CoordinatorEntity, SensorEntity):
    """Thermal power output calculated from flow and delta-T."""
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_thermal_power"
        self._attr_name = "Thermal Power"
        self._attr_native_unit_of_measurement = "kW"
        self._attr_device_class = SensorDeviceClass.POWER
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:heat-wave"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        try:
            # Ontbrekende meting (mislukte Modbus-lezing) is NIET 0: met
            # T6 = 0 °C zou delta-T absurd hoog worden en een enorme
            # vermogenspiek geven, die een integratie/utility meter optelt.
            raw = [data.get("Water Flow"), data.get("Water Inlet Temp. T6"),
                   data.get("Water Outlet Temp. T7")]
            if any(v is None for v in raw):
                return None
            flow, t_in, t_out = (float(v) for v in raw)
            delta_t = t_out - t_in
            thermal_kw = flow * delta_t * 4.186 / 60
            return round(thermal_kw, 2)
        except (TypeError, ValueError):
            return None

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextCOPSensor(CoordinatorEntity, SensorEntity):
    """COP = Thermal Power / Electrical Power."""
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_cop"
        self._attr_name = "COP"
        self._attr_native_unit_of_measurement = None
        self._attr_device_class = None
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:lightning-bolt-circle"

    @property
    def native_value(self) -> float | None:
        # Homey-port fase 2: berekend in energy.py — gebruikt de externe
        # kWh-meter als die is ingesteld, negeert ontdooien en stilstand.
        return (self.coordinator.data or {}).get("COP")

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data or {}
        return {"method": data.get("COP Method"), "power_source": data.get("Electrical Power Source")}

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextCalculatedPowerSensor(CoordinatorEntity, SensorEntity):
    """Geschat vermogen = Unit Input Voltage x Unit Input Current (netspanning x totale toestelstroom, dus schijnbaar vermogen in VA)."""
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_calculated_power"
        self._attr_name = "Calculated Power"
        self._attr_native_unit_of_measurement = "W"
        self._attr_device_class = SensorDeviceClass.POWER
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:flash"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        try:
            voltage = float(data.get("Unit Input Voltage") or 0)
            current = float(data.get("Unit Input Current") or 0)
            if voltage <= 0:
                return None
            return round(voltage * current, 1)
        except (TypeError, ValueError):
            return None

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextRefrigerantSensor(CoordinatorEntity, SensorEntity):
    """Koelmiddeltype sensor — toont R32/R290/R410A op basis van P119 (0x0177)."""
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_refrigerant_type"
        self._attr_name = "Refrigerant Type"
        self._attr_native_unit_of_measurement = None
        self._attr_device_class = None
        self._attr_state_class = None
        self._attr_icon = "mdi:molecule"

    @property
    def native_value(self):
        return self.coordinator.data.get("Refrigerant Type")

    @property
    def extra_state_attributes(self):
        return {
            "p119_register": "0x0177",
        }

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextControlModeSensor(CoordinatorEntity, SensorEntity):
    """P116 Unit Temperature Control Mode (register 0x0174) — alleen-lezen.

    Bewust een sensor en GEEN select: dit is een fabrieksparameter die
    bepaalt of de unit op T6 (inlet) of T7 (outlet) regelt. Een select-
    entiteit suggereert ten onrechte dat dit een routinematige keuze is
    zoals Mode/Running Mode — vandaar hier alleen-lezen weergegeven.
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_control_mode"
        self._attr_name = "Unit Temperature Control Mode"
        self._attr_native_unit_of_measurement = None
        self._attr_device_class = None
        self._attr_state_class = None
        self._attr_icon = "mdi:tune-variant"

    @property
    def native_value(self):
        return self.coordinator.data.get("Unit Temperature Control Mode")

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextActualControlledTempSensor(CoordinatorEntity, SensorEntity):
    """Geeft altijd de watertemperatuur terug die de unit daadwerkelijk als
    regelreferentie gebruikt: T6 (inlet) of T7 (outlet), afhankelijk van de
    live waarde van P116 "Unit Temperature Control Mode" (register 0x0174,
    zie manual hfst. 2.8). Zo hoeft de rest van het dashboard (o.a. de
    stooklijn-vergelijking) niet zelf te kiezen tussen T6/T7 — dat kan
    immers per installatie (of na een parameterwijziging) verschillen.
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_actual_controlled_temp"
        self._attr_name = "Actual Controlled Water Temp"
        self._attr_native_unit_of_measurement = "°C"
        self._attr_device_class = SensorDeviceClass.TEMPERATURE
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:thermometer-check"

    @property
    def native_value(self):
        data = self.coordinator.data
        mode = data.get("Unit Temperature Control Mode")
        if mode == "Inlet (T6)":
            return data.get("Water Inlet Temp. T6")
        # Standaard/onbekend: Outlet (T7) — dit is ook de fabrieksdefault
        # (P116=1) volgens de manual, dus de veiligste fallback als de
        # modus-waarde onverwacht leeg/anders is.
        return data.get("Water Outlet Temp. T7")

    @property
    def extra_state_attributes(self):
        return {
            "control_mode": self.coordinator.data.get("Unit Temperature Control Mode"),
            "ambient_temp": self.coordinator.data.get("Ambient Temp. T1"),
        }

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextHeatingCurveTargetSensor(CoordinatorEntity, SensorEntity):
    """Doel-water-uitlaattemperatuur volgens de gekozen stooklijn
    (select.heating_setting_curve) en de actuele buitentemperatuur (T1).

    Gebruikt de HH1-8/HL1-8 tabellen uit de manual (hfst. 4.1.1), zie
    HEATING_CURVES in const.py. De volledige curve (alle breekpunten) wordt
    als attribuut meegegeven zodat je 'm desgewenst als grafiek kunt tonen
    (bijv. met een custom kaart), naast de huidige doelwaarde zelf.
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_heating_curve_target"
        self._attr_name = "Heating Curve Target"
        self._attr_native_unit_of_measurement = "°C"
        self._attr_device_class = SensorDeviceClass.TEMPERATURE
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:chart-bell-curve-cumulative"

    @property
    def native_value(self):
        data = self.coordinator.data
        curve_name = data.get("Heating Setting Curve")
        ambient = data.get("Ambient Temp. T1")
        if curve_name is None or ambient is None:
            return None
        try:
            return get_heating_curve_target(curve_name, float(ambient))
        except (TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self):
        from .const import HEATING_CURVES
        curve_name = self.coordinator.data.get("Heating Setting Curve")
        points = HEATING_CURVES.get(curve_name, [])
        return {
            "curve": curve_name,
            "ambient_temp": self.coordinator.data.get("Ambient Temp. T1"),
            # Breekpunten als (buitentemp_ondergrens, doeltemp) — bruikbaar
            # om de volledige curve te plotten. De laatste (open) bucket
            # gebruikt de min-waarde van de voorlaatste bucket min 1 als
            # benaderde x-as-ondergrens voor weergavedoeleinden.
            "curve_points": [
                {"ambient_from": p[0], "ambient_to": p[1], "target_temp": p[2]}
                for p in points
            ],
        }

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextVersionSensor(CoordinatorEntity, SensorEntity):
    """Program Version (0x0360) / Protocol Version (0x0363).

    Statische, read-only firmware-/protocolversie ("V1.00"-notatie, zie
    const.py voor de formattering). Verandert alleen na een firmware-update
    van het toestel.
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator, key: str, address: int, icon: str):
        super().__init__(coordinator)
        self._key = key
        self._raw_key = f"{key} Raw"
        self._address = address
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{address:04X}"
        self._attr_name = key
        self._attr_native_unit_of_measurement = None
        self._attr_device_class = None
        self._attr_state_class = None
        self._attr_icon = icon

    @property
    def native_value(self):
        return self.coordinator.data.get(self._key)

    @property
    def extra_state_attributes(self):
        return {
            "raw_value": self.coordinator.data.get(self._raw_key),
            "register": f"0x{self._address:04X}",
        }

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextProductTypeSensor(CoordinatorEntity, SensorEntity):
    """Product Type (0x0361) — zie PRODUCT_TYPE_MAP in const.py."""
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_0361"
        self._attr_name = "Product Type"
        self._attr_native_unit_of_measurement = None
        self._attr_device_class = None
        self._attr_state_class = None
        self._attr_icon = "mdi:information-outline"

    @property
    def native_value(self):
        return self.coordinator.data.get("Product Type")

    @property
    def extra_state_attributes(self):
        return {
            "raw_value": self.coordinator.data.get("Product Type Raw"),
            "register": "0x0361",
        }

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextProductTypeIdSensor(CoordinatorEntity, SensorEntity):
    """Product Type ID Number (0x0362) — betekenis hangt af van Product Type
    (0x0361), zie PRODUCT_TYPE_ID_MAP in const.py (incl. een gevlagde
    inconsistentie in de manual bij Product Type=2).
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_0362"
        self._attr_name = "Product Type ID Number"
        self._attr_native_unit_of_measurement = None
        self._attr_device_class = None
        self._attr_state_class = None
        self._attr_icon = "mdi:identifier"

    @property
    def native_value(self):
        return self.coordinator.data.get("Product Type ID Number")

    @property
    def extra_state_attributes(self):
        return {
            "raw_value": self.coordinator.data.get("Product Type ID Number Raw"),
            "product_type": self.coordinator.data.get("Product Type"),
            "register": "0x0362",
        }

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


class NextActiveFaultsSensor(CoordinatorEntity, SensorEntity):
    """Homey-port: aantal actieve storingen, met de namen als attribuut.

    Vat alle foutbits samen (ook de vele die als losse binary_sensor
    standaard uit staan), zodat één entiteit genoeg is voor een melding.
    """
    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_active_faults"
        self._attr_name = "Active Faults"
        self._attr_icon = "mdi:alert-circle-outline"
        self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        faults = self.coordinator.data.get("Active Faults")
        return None if faults is None else len(faults)

    @property
    def extra_state_attributes(self):
        faults = self.coordinator.data.get("Active Faults") or []
        return {"faults": faults, "summary": ", ".join(faults) if faults else "Geen"}

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }


# (sleutel in coordinator.data, naam, eenheid, device_class, state_class, icoon, attributen)
ENERGY_SENSORS = [
    ("Electrical Power Used", "Electrical Power Used", "kW", SensorDeviceClass.POWER,
     SensorStateClass.MEASUREMENT, "mdi:flash", ("Electrical Power Source",)),
    ("Heat Produced", "Heat Produced", "kWh", SensorDeviceClass.ENERGY,
     SensorStateClass.TOTAL_INCREASING, "mdi:radiator", ()),
    ("Defrost Heat", "Defrost Heat", "kWh", SensorDeviceClass.ENERGY,
     SensorStateClass.TOTAL_INCREASING, "mdi:snowflake-melt", ()),
    ("Electrical Energy", "Electrical Energy", "kWh", SensorDeviceClass.ENERGY,
     SensorStateClass.TOTAL_INCREASING, "mdi:lightning-bolt", ("Electrical Power Source",)),
    ("COP 1h", "COP 1h", None, None, SensorStateClass.MEASUREMENT, "mdi:chart-line", ()),
    ("COP 24h", "COP 24h", None, None, SensorStateClass.MEASUREMENT, "mdi:chart-line", ()),
    ("COP 7d", "COP 7d", None, None, SensorStateClass.MEASUREMENT, "mdi:chart-line", ()),
    ("COP 30d", "COP 30d", None, None, SensorStateClass.MEASUREMENT, "mdi:chart-line", ()),
    ("COP Today", "COP Today", None, None, SensorStateClass.MEASUREMENT, "mdi:calendar-today", ()),
    ("SPF Season", "SPF Season", None, None, SensorStateClass.MEASUREMENT, "mdi:sun-snowflake-variant",
     ("Season Heat", "Season Electrical Energy")),
    ("SCOP", "SCOP (EN 14825)", None, None, SensorStateClass.MEASUREMENT, "mdi:certificate-outline",
     ("SCOP Bins",)),
    ("Defrost Count", "Defrost Count", None, None, SensorStateClass.TOTAL_INCREASING, "mdi:snowflake-alert", ()),
    ("Defrosts Today", "Defrosts Today", None, None, SensorStateClass.MEASUREMENT, "mdi:snowflake", ()),
    ("Defrost Time", "Defrost Time", "min", SensorDeviceClass.DURATION,
     SensorStateClass.TOTAL_INCREASING, "mdi:timer-snowflake", ()),
]


class NextDataSensor(CoordinatorEntity, SensorEntity):
    """Homey-port: sensor die een berekende waarde uit coordinator.data toont."""
    _attr_has_entity_name = True

    def __init__(self, coordinator, key, name, unit, device_class, state_class, icon, attr_keys):
        super().__init__(coordinator)
        slug = key.lower().replace(" ", "_")
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_energy_{slug}"
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_icon = icon
        self._key = key
        self._attr_keys = attr_keys

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get(self._key)

    @property
    def extra_state_attributes(self):
        if not self._attr_keys:
            return None
        data = self.coordinator.data or {}
        return {k.lower().replace(" ", "_"): data.get(k) for k in self._attr_keys}

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.config_entry.entry_id)},
            "name": DEVICE_NAME,
            "manufacturer": "Heative",
            "model": "",
        }
