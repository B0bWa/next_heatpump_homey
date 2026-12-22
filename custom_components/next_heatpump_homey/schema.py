"""Waarden voor het processchema (HA-kaart en webapp).

Eén plek die uit de pompdata en de regelingen een platte dict maakt met korte
sleutels. De HA-integratie zet die in het attribuut ``values`` van
``sensor.next_homey_process_schema``; de webapp stuurt hem mee in de state.
Het tekenen gebeurt in ``frontend/next-homey-schema.js``.
"""
from __future__ import annotations

from .energy import EnergyTracker

SCHEMA_VERSION = 1

# korte sleutel → sleutel in coordinator.data
_DATA_KEYS = {
    "t1": "Ambient Temp. T1",
    "t2": "Outer Coil Temp. T2",
    "t3": "Inner Coil Temp. T3",
    "t4": "Suction Temp. T4",
    "t5": "Exhaust Temp. T5",
    "t6": "Water Inlet Temp. T6",
    "t7": "Water Outlet Temp. T7",
    "t8": "Economizer Inlet Temp. T8",
    "t9": "Economizer Outlet Temp. T9",
    "plate": "Plate HX Exhaust Temp.",
    "hp_sat": "High Pressure Saturation Temp.",
    "lp_sat": "Low Pressure Saturation Temp.",
    "ipm": "Compressor IPM Temp.",
    "comp_hz": "Compressor Running Frequency",
    "comp_target": "Compressor Target Frequency",
    "phase_a": "Compressor Phase Current",
    "fan": "Fan Running Speed",
    "eev": "EEV Open Step",
    "evi": "EVI Valve Open Step",
    "flow": "Water Flow",
    "pump_pwm": "Water Pump Speed PWM",
    "dhw": "DHW Tank Temp.",
    "mode": "Mode",
    "running_mode": "Running Mode",
    "set_heating": "Temp. Set Heating",
    "set_dhw": "Temp.Set Hot Water",
    "aux_start": "Electric Heater Allow Start Temp.",
    "power_kw": "Electrical Power Used",
    "power_source": "Electrical Power Source",
    "cop": "COP",
    "cop_24h": "COP 24h",
    "cop_today": "COP Today",
    "scop": "SCOP",
    "spf": "SPF Season",
    "defrosts_today": "Defrosts Today",
    "firmware": "Program Version",
    "protocol": "Protocol Version",
    "refrigerant": "Refrigerant Type",
}

# korte sleutel → binaire status in coordinator.data
_FLAG_KEYS = {
    "run": "Running Status: Unit Operation",
    "waiting": "Running Status: Unit Waiting for Operation",
    "reached": "Running Status: Shutdown after Reaching Temp.",
    "defrost": "Running Status: System Frosting",
    "oil_return": "Running Status: System Oil Return",
    "antifreeze1": "Running Status: Primary Anti-freeze",
    "antifreeze2": "Running Status: Secondary Anti-freeze",
    "fault": "Running Status: Fault Alarm",
    "aux_heater": "Output: AC eheating",
}


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    return None


def schema_values(data: dict | None, controls=None) -> dict:
    """Alles wat het processchema toont, als platte dict (JSON-geschikt)."""
    data = data or {}
    out: dict = {"v": SCHEMA_VERSION}
    for short, key in _DATA_KEYS.items():
        val = data.get(key)
        out[short] = val if isinstance(val, str) else _num(val)
    for short, key in _FLAG_KEYS.items():
        val = data.get(key)
        out[short] = None if val is None else bool(val)

    # Geen tapwatervoeler: -50 of lager
    if out.get("dhw") is not None and out["dhw"] <= -40:
        out["dhw"] = None
    out["has_dhw"] = "Hot Water" in str(out.get("mode") or "") and out.get("dhw") is not None
    out["has_evi"] = bool(out.get("evi"))

    thermal = EnergyTracker.thermal_kw(data)
    out["thermal_kw"] = round(thermal, 2) if thermal is not None else None
    power = out.get("power_kw")
    if thermal is not None and power is not None and thermal > 0 and power > 0:
        out["ambient_kw"] = round(max(0.0, thermal - power), 2)
    else:
        out["ambient_kw"] = None
    t6, t7 = out.get("t6"), out.get("t7")
    out["dt"] = round(t7 - t6, 1) if t6 is not None and t7 is not None else None

    out["faults"] = sum(
        1 for k, v in data.items()
        if v is True and (k.startswith("Error") or k.startswith("Drive error"))
    )

    if controls is not None:
        s = controls.settings
        info = dict(getattr(controls, "curve_info", {}) or {})
        out["curve_enabled"] = bool(s.get("curve_enabled"))
        out["curve_setpoint"] = info.get("setpoint")
        out["curve_status"] = info.get("status")
        out["curve_points"] = info.get("curve_points")
        out["curve_min"] = _num(s.get("curve_min"))
        out["curve_max"] = _num(s.get("curve_max"))
        out["outdoor_avg"] = info.get("outdoor_avg")
        out["outdoor_effective"] = info.get("outdoor_effective")
        try:
            out["room"] = _num(controls._room_temperature())
        except Exception:  # noqa: BLE001 — geen kamervoeler is geen fout
            out["room"] = None
        ad = getattr(controls, "adaptive", None)
        a_info = dict(getattr(ad, "info", {}) or {}) if ad else {}
        m_info = dict(getattr(ad, "model_info", {}) or {}) if ad else {}
        out["adaptive_mode"] = a_info.get("mode") or s.get("adaptive_mode")
        out["room_target"] = _num(a_info.get("target_indoor") or s.get("room_target"))
        out["model_ready"] = m_info.get("ready")
        out["model_samples"] = m_info.get("samples")
        out["model_needed"] = m_info.get("samples_needed")
        out["tau_h"] = _num(m_info.get("time_constant_h"))
        out["capacity_kwh_k"] = _num(m_info.get("heat_capacity_kwh_per_k"))
        out["ua_w_k"] = _num(m_info.get("heat_loss_w_per_k"))
        out["night_active"] = bool(s.get("night_active"))
        out["guard_level"] = s.get("pg_level") or 0
        lrn = getattr(controls, "learning", None)
        if lrn is not None:
            f = dict(getattr(lrn, "forecast_info", {}) or {})
            out["forecast_min"] = _num(f.get("min_24h"))
            out["forecast_max"] = _num(f.get("max_24h"))
    return out


def schema_state(v: dict) -> str:
    """Korte toestand voor de status van de schema-sensor."""
    if v.get("fault") or v.get("faults"):
        return "Storing"
    if v.get("defrost"):
        return "Ontdooien"
    if v.get("oil_return"):
        return "Olieretour"
    if v.get("run") and (v.get("comp_hz") or 0) > 0:
        return "In bedrijf"
    if v.get("reached"):
        return "Temperatuur bereikt"
    if v.get("waiting"):
        return "Wacht op bedrijf"
    return "Compressor uit"
