"""Tuya lokaal als alternatieve verbinding (in plaats van Modbus).

Voor pompen die alleen via wifi (Tuya) bereikbaar zijn. De DP-nummers en
schalen komen uit de Homey-app van HHI (org.hhi.adlar-heatpump,
lib/tuya/definitions/adlar-mapping.ts). De Tuya-waarden worden vertaald naar
dezelfde sleutels die de Modbus-uitlezing gebruikt, zodat COP/energie,
stooklijn, nachtstand, slimme regeling en diagnose ongewijzigd werken.

Niet beschikbaar via Tuya: P-/L-parameters, registerscan, losse foutbits
(alleen één storingscode), silent-grenzen (P88/P89), koel-/vloersetpoint en
geforceerde besturing.
"""
from __future__ import annotations

import logging

from .coordinator import BusUnreachable, NextCoordinator
from .const import (
    CURVE_OPTIONS,
    ELECTRIC_HEATER_REGISTERS,
    EXTRA_STATUS_REGISTERS,
    FAST_EXTRA_SENSOR_REGISTERS,
    FORCE_CONTROL_BITS,
    FORCE_VALUE_REGISTERS,
    NUMBER_REGISTERS,
    SELECT_REGISTERS,
    SENSOR_REGISTERS,
    SILENT_MODE_REGISTERS,
    SLOW_EXTRA_SENSOR_REGISTERS,
    STATUS_REGISTERS,
    UNIT_CONTROL_BITS,
)

_LOGGER = logging.getLogger(__name__)

CONF_CONNECTION = "connection"
CONNECTION_MODBUS = "modbus"
CONNECTION_TUYA = "tuya"
CONF_DEVICE_ID = "device_id"
CONF_LOCAL_KEY = "local_key"
CONF_PROTOCOL = "protocol_version"
PROTOCOL_VERSIONS = ["3.3", "3.4", "3.5"]

# Tuya-waarden → Modbus-namen
MODE_FROM_TUYA = {
    "cold": "Cooling", "heating": "Heating", "floor_heating": "Floor Heating",
    "hot_water": "Hot Water", "cold_and_hotwater": "Hot Water + Cooling",
    "heating_and_hot_water": "Hot Water + Heating",
    "floor_heatign_and_hot_water": "Hot Water + Floor Heating",  # spelling van Tuya
}
WORK_FROM_TUYA = {"ECO": "Eco", "Normal": "Standard Mode", "Boost": "Boost"}

# Modbus-registerwaarden → Tuya-waarden (voor schrijven)
_MODE_REG = dict(SELECT_REGISTERS[0][2])  # label → int
MODE_TO_TUYA = {_MODE_REG[label]: tuya for tuya, label in MODE_FROM_TUYA.items() if label in _MODE_REG}
WORK_TO_TUYA = {0: "Normal", 1: "Boost", 2: "ECO"}
CURVE_FROM_INT = {v: ("OFF" if k == "Off" else k) for k, v in CURVE_OPTIONS.items()}


def _num(scale: float = 1.0):
    def conv(v):
        try:
            return round(float(v) / scale, 3) if scale != 1 else float(v)
        except (TypeError, ValueError):
            return None
    return conv


def _sensor_temp(v):
    """Temperatuur van een voeler die kan ontbreken: -50 °C of lager = niet aangesloten."""
    try:
        t = float(v)
    except (TypeError, ValueError):
        return None
    return None if t <= -50 else t


def _version(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return f"V{v // 100}.{v % 100:02d}"


def _curve(v):
    if v in (None, ""):
        return None
    return "Off" if str(v).upper() == "OFF" else str(v)


def _dhw_curve(v):
    if v in (None, ""):
        return None
    s = str(v).upper()
    return "Off" if s == "OFF" else s.lstrip("H")


# DP → (sleutel in coordinator.data, omzetting)
READ_MAP: dict[int, tuple[str, object]] = {
    1: ("ON/OFF", bool),
    2: ("Mode", lambda v: MODE_FROM_TUYA.get(v, f"Unknown ({v})")),
    4: ("Temp. Set Heating", _num()),
    5: ("Running Mode", lambda v: WORK_FROM_TUYA.get(v, f"Unknown ({v})")),
    10: ("Unit Temperature Control Mode", lambda v: {0: "Inlet (T6)", 1: "Outlet (T7)"}.get(int(v), None)
         if str(v).lstrip("-").isdigit() else None),
    11: ("Hot Water Setting Curve", _dhw_curve),
    13: ("Heating Setting Curve", _curve),
    14: ("Program Version", _version),
    16: ("EEV Open Step", _num()),
    20: ("Compressor Running Frequency", _num()),
    21: ("Water Inlet Temp. T6", _num()),
    22: ("Water Outlet Temp. T7", _num()),
    23: ("Outer Coil Temp. T2", _num()),
    24: ("Exhaust Temp. T5", _num()),
    25: ("EVI Valve Open Step", _num()),
    26: ("Ambient Temp. T1", _num()),
    33: ("Running Status: System Frosting", bool),
    35: ("High Pressure Saturation Temp.", _num()),
    36: ("Low Pressure Saturation Temp.", _num()),
    37: ("Inner Coil Temp. T3", _num()),
    38: ("DHW Tank Temp.", _sensor_temp),         # -50 = geen tapwatervoeler
    39: ("Water Flow", _num()),
    40: ("Fan Running Speed", _num()),
    41: ("Suction Temp. T4", _num()),
    101: ("Temp.Set Hot Water", _num()),
    102: ("Unit Input Current", _num(1000)),
    103: ("Unit Input Voltage", _num(10)),         # 2340 → 234,0 V (gemeten op een Next R290)
    104: ("Unit Input Power", _num(10000)),        # W/10 → kW
    105: ("Unit Power Consumption", _num(100)),
    107: ("Economizer Inlet Temp. T8", _num()),
    108: ("Economizer Outlet Temp. T9", _num()),
    109: ("B Phase Input Current", _num(1000)),
    110: ("C Phase Input Current", _num(1000)),
    111: ("B Phase Input Voltage", _num(10)),
    112: ("C Phase Input Voltage", _num(10)),
}

# Afgeleide sleutels die de Tuya-uitlezing ook vult
DERIVED_KEYS = {"Running Status: Unit Operation", "Active Faults", "Fault Code"}
TUYA_KEYS = {key for key, _ in READ_MAP.values()} | DERIVED_KEYS

# Schrijven: Modbus-adres → (DP, omzetting van de registerwaarde)
WRITE_MAP: dict[int, tuple[int, object]] = {
    0x0305: (1, lambda v: bool(v)),
    0x0304: (2, lambda v: MODE_TO_TUYA.get(int(v))),
    0x0301: (4, int),
    0x0307: (5, lambda v: WORK_TO_TUYA.get(int(v))),
    0x0302: (101, int),
    0x0314: (13, lambda v: CURVE_FROM_INT.get(int(v))),
    0x0315: (11, lambda v: "OFF" if int(v) == 0 else f"H{int(v)}"),
}


def _register_keys() -> set[str]:
    keys = {spec[1] for spec in SENSOR_REGISTERS + FAST_EXTRA_SENSOR_REGISTERS + SLOW_EXTRA_SENSOR_REGISTERS}
    keys |= {name for _reg, bits in STATUS_REGISTERS for _m, name in bits}
    keys |= {name for _reg, _kind, bits in EXTRA_STATUS_REGISTERS for _m, name in bits}
    keys |= {name for _m, name in UNIT_CONTROL_BITS + FORCE_CONTROL_BITS}
    keys |= {spec[1] for spec in NUMBER_REGISTERS + SILENT_MODE_REGISTERS + ELECTRIC_HEATER_REGISTERS
             + FORCE_VALUE_REGISTERS}
    keys |= {spec[1] for spec in SELECT_REGISTERS}
    keys |= {"ON/OFF", "Compressor Target Frequency", "Refrigerant Type", "Program Version",
             "Protocol Version", "Product Type", "Product Type ID Number", "Unit Power Consumption",
             "Unit Temperature Control Mode"}
    return keys


# Sleutels die alleen via Modbus bestaan
MODBUS_ONLY_KEYS = _register_keys() - TUYA_KEYS


class TuyaCoordinator(NextCoordinator):
    """Zelfde gegevens als NextCoordinator, maar via Tuya lokaal (tinytuya)."""

    transport = CONNECTION_TUYA

    def __init__(self, hass, host, device_id, local_key, protocol, scan_interval, **kwargs) -> None:
        super().__init__(hass, host=host, port=6668, slave=1, scan_interval=scan_interval, **kwargs)
        self.device_id = device_id
        self.local_key = local_key
        self.protocol = float(protocol)
        self._device = None
        self.expert_mode = False   # P-/L-parameters bestaan niet via Tuya

    # ── verbinding ──
    def _get_device(self):
        if self._device is None:
            import tinytuya  # noqa: PLC0415

            dev = tinytuya.Device(self.device_id, address=self.host, local_key=self.local_key,
                                  version=self.protocol)
            dev.set_socketTimeout(5)
            dev.set_socketRetryLimit(1)
            self._device = dev
        return self._device

    def _status(self) -> dict:
        last = None
        for _attempt in range(2):
            try:
                with self._lock:
                    result = self._get_device().status()
            except Exception as err:  # noqa: BLE001
                last = str(err)
                self._device = None
                continue
            if isinstance(result, dict) and isinstance(result.get("dps"), dict):
                return result["dps"]
            last = (result or {}).get("Error") if isinstance(result, dict) else str(result)
            self._device = None
        raise BusUnreachable(f"Tuya: {last}")

    # ── uitlezen (vervangt de Modbus-cyclus) ──
    def _fetch_cycle(self, slow: bool) -> dict:
        dps = self._status()
        data: dict = {}
        for dp_raw, value in dps.items():
            try:
                dp = int(dp_raw)
            except (TypeError, ValueError):
                continue
            if dp not in READ_MAP:
                continue
            key, conv = READ_MAP[dp]
            try:
                data[key] = conv(value) if value is not None else None
            except (TypeError, ValueError):
                data[key] = None
        freq = data.get("Compressor Running Frequency")
        data["Running Status: Unit Operation"] = bool(freq) if freq is not None else None
        fault = dps.get("15", dps.get(15))
        try:
            code = int(fault) if fault is not None else None
        except (TypeError, ValueError):
            code = None
        data["Fault Code"] = code
        data["Active Faults"] = None if code is None else ([] if code == 0 else [f"Storingscode {code}"])
        return data

    # ── schrijven ──
    def can_write(self, address: int) -> bool:
        return address in WRITE_MAP

    def write_register(self, address: int, value: int) -> bool:
        entry = WRITE_MAP.get(address)
        if entry is None:
            _LOGGER.debug("Register 0x%04X is niet schrijfbaar via Tuya", address)
            return False
        dp, conv = entry
        tuya_value = conv(value)
        if tuya_value is None:
            _LOGGER.warning("Waarde %s voor 0x%04X heeft geen Tuya-equivalent", value, address)
            return False
        try:
            with self._lock:
                result = self._get_device().set_value(dp, tuya_value)
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("Tuya-schrijffout DP %s = %s: %s", dp, tuya_value, err)
            self._device = None
            return False
        if isinstance(result, dict) and result.get("Error"):
            _LOGGER.error("Tuya weigerde DP %s = %s: %s", dp, tuya_value, result.get("Error"))
            return False
        self._force_slow = True
        return True

    def write_bit(self, register: int, mask: int, state: bool) -> bool:
        return False

    def write_param(self, address: int, value: int):
        return None

    def _read_raw(self, start_address: int, count: int):
        raise BusUnreachable("Registerscan is alleen mogelijk via Modbus")


def supports_entity(coordinator, entity) -> bool:
    """Hoort deze entiteit bij de verbindingssoort van de coordinator?"""
    if getattr(coordinator, "transport", CONNECTION_MODBUS) != CONNECTION_TUYA:
        return True
    if getattr(entity, "_modbus_only", False):
        return False
    key = getattr(entity, "_key", None)
    if not isinstance(key, str):
        return True
    if key.startswith("param_"):
        return False
    return key not in MODBUS_ONLY_KEYS
