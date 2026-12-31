"""Processchema: waarden voor de kaart en de webapp."""
from pathlib import Path

from custom_components.next_heatpump_homey.schema import schema_state, schema_values

from .test_controls import _setup, realistic  # noqa: F401


def test_schema_values_basic():
    data = {
        "Ambient Temp. T1": 3, "Water Inlet Temp. T6": 32, "Water Outlet Temp. T7": 37,
        "Water Flow": 21, "Electrical Power Used": 1.2, "Electrical Power Source": "external",
        "Compressor Running Frequency": 48, "Running Status: Unit Operation": True,
        "DHW Tank Temp.": -50, "Mode": "Heating", "EVI Valve Open Step": 0,
        "Error: Fan Failure": False, "Drive error: Compressor drive": True,
    }
    v = schema_values(data)
    assert v["t1"] == 3 and v["dt"] == 5.0
    assert 7.0 < v["thermal_kw"] < 7.6                         # 21 L/min × 5 K ≈ 7,3 kW
    assert v["ambient_kw"] == round(v["thermal_kw"] - 1.2, 2)
    assert v["dhw"] is None and v["has_dhw"] is False          # -50 = geen tapwatervoeler
    assert v["has_evi"] is False
    assert v["faults"] == 1
    assert v["power_source"] == "external"
    assert schema_state(v) == "Storing"
    assert schema_state({"run": True, "comp_hz": 40}) == "In bedrijf"
    assert schema_state({}) == "Compressor uit"


def test_schema_values_empty():
    v = schema_values(None)
    assert v["thermal_kw"] is None and v["ambient_kw"] is None and v["faults"] == 0


def test_frontend_file_present():
    js = Path(__file__).parents[1] / "custom_components/next_heatpump_homey/frontend/next-homey-schema.js"
    text = js.read_text(encoding="utf-8")
    assert "next-homey-schema-card" in text and "NextHomeySchema" in text
    assert 'f(v.fan, 0, " Hz")' in text and "FAN_RPM_PER_HZ = 15" in text


async def test_schema_sensor(hass, fake_modbus):
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    st = hass.states.get("sensor.next_homey_process_schema")
    assert st is not None
    v = st.attributes["values"]
    assert v["t7"] is not None and "curve_points" in v and "room" in v
    assert st.state in {"In bedrijf", "Compressor uit", "Temperatuur bereikt", "Wacht op bedrijf",
                        "Ontdooien", "Olieretour", "Storing"}


async def test_frontend_registration(hass):
    from unittest.mock import AsyncMock, MagicMock
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
    from custom_components.next_heatpump_homey import SCHEMA_JS_URL, _async_register_frontend

    hass.http = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    urls = MagicMock()
    hass.data[DATA_EXTRA_MODULE_URL] = urls
    await _async_register_frontend(hass)
    await _async_register_frontend(hass)                      # tweede keer: niets dubbel
    cfg = hass.http.async_register_static_paths.call_args.args[0][0]
    assert cfg.url_path == SCHEMA_JS_URL and cfg.path.endswith("next-homey-schema.js")
    assert urls.add.call_count == 1 and urls.add.call_args.args[0].startswith(SCHEMA_JS_URL + "?v=")
