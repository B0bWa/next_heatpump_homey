"""Tuya lokaal als verbinding: uitlezen, schrijven, entiteiten en instelscherm."""
from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey.const import DOMAIN

TUYA_DATA = {"host": "192.0.2.20", "device_id": "bf1234567890abcdef", "local_key": "0123456789abcdef",
             "protocol_version": "3.4", "scan_interval": 30, "connection": "tuya"}


class FakeTuyaDevice:
    dps: dict = {}
    writes: list = []
    fail = False

    def __init__(self, dev_id, address=None, local_key=None, version=None):
        self.dev_id = dev_id

    def set_socketTimeout(self, s):
        pass

    def set_socketRetryLimit(self, n):
        pass

    def status(self):
        if FakeTuyaDevice.fail:
            return {"Error": "Network Error: Device Unreachable", "Err": "905"}
        return {"dps": dict(FakeTuyaDevice.dps)}

    def set_value(self, dp, value):
        FakeTuyaDevice.writes.append((dp, value))
        FakeTuyaDevice.dps[str(dp)] = value
        return {"dps": {str(dp): value}}


@pytest.fixture
def fake_tuya(monkeypatch):
    import tinytuya
    monkeypatch.setattr(tinytuya, "Device", FakeTuyaDevice)
    FakeTuyaDevice.writes = []
    FakeTuyaDevice.fail = False
    FakeTuyaDevice.dps = {
        "1": True, "2": "heating", "4": 40, "5": "Normal", "10": 1, "11": "OFF", "13": "H4", "14": 425,
        "15": 0, "16": 240, "20": 55, "21": 30, "22": 35, "23": -1, "24": 60, "25": 0, "26": 5,
        "27": True, "33": False, "35": 37, "36": -5, "37": 33, "38": 48, "39": 20, "40": 45, "41": 0,
        "101": 50, "102": 6420, "103": 230000, "104": 14600, "105": 38112, "107": 10, "108": 12,
    }
    return FakeTuyaDevice


async def _setup(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=TUYA_DATA, unique_id=TUYA_DATA["device_id"])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data[DOMAIN][entry.entry_id]


async def test_read_and_entities(hass, fake_tuya):
    entry, coordinator = await _setup(hass)
    d = coordinator.data
    assert coordinator.transport == "tuya"
    assert d["Water Outlet Temp. T7"] == 35 and d["Water Inlet Temp. T6"] == 30
    assert d["Unit Input Power"] == pytest.approx(1.46)
    assert d["Unit Input Voltage"] == pytest.approx(230)
    assert d["Unit Power Consumption"] == pytest.approx(381.12)
    assert d["Mode"] == "Heating" and d["Running Mode"] == "Standard Mode"
    assert d["Heating Setting Curve"] == "H4" and d["Hot Water Setting Curve"] == "Off"
    assert d["Program Version"] == "V4.25"
    assert d["Active Faults"] == []
    assert d["COP"] == pytest.approx(20 / 60 * 4.186 * 5 / 1.46, abs=0.01)

    reg = er.async_get(hass)
    ids = {e.entity_id for e in reg.entities.values() if e.config_entry_id == entry.entry_id}
    # Beschikbaar via Tuya
    for eid in ("sensor.next_homey_water_outlet_temp_t7", "climate.next_homey", "select.next_homey_mode",
                "select.next_homey_running_mode", "number.next_homey_temp_set_heating",
                "switch.next_homey_heatpump_on_off", "sensor.next_homey_cop", "switch.next_homey_night_mode",
                "binary_sensor.next_homey_running_status_system_frosting", "sensor.next_homey_active_faults"):
        assert eid in ids, eid
    # Alleen via Modbus — hoort er niet te zijn
    for eid in ("number.next_homey_silent_mode_compressor_max_frequency", "switch.next_homey_compressor_forced_control",
                "sensor.next_homey_refrigerant_type", "sensor.next_homey_compressor_target_frequency",
                "binary_sensor.next_homey_running_status_fault_alarm", "number.next_homey_temp_set_cooling"):
        assert eid not in ids, eid
    assert not any("_param_" in e.unique_id for e in reg.entities.values())


async def test_writes(hass, fake_tuya):
    entry, coordinator = await _setup(hass)
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.next_homey_mode", "option": "Hot Water + Heating"},
                                   blocking=True)
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.next_homey_temp_set_heating", "value": 42}, blocking=True)
    await hass.services.async_call("switch", "turn_off",
                                   {"entity_id": "switch.next_homey_heatpump_on_off"}, blocking=True)
    assert (2, "heating_and_hot_water") in fake_tuya.writes
    assert (4, 42) in fake_tuya.writes
    assert (1, False) in fake_tuya.writes
    assert coordinator.write_register(0x0158, 30) is False     # P88 bestaat niet via Tuya


async def test_night_mode_via_tuya(hass, fake_tuya):
    entry, coordinator = await _setup(hass)
    s = coordinator.controls.settings
    s.set("night_start", "00:00:00")
    s.set("night_end", "00:00:00")
    s.set("night_enabled", True)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert (5, "ECO") in fake_tuya.writes
    s.set("night_enabled", False)
    await coordinator.async_refresh()
    assert (5, "Normal") in fake_tuya.writes


async def test_unreachable_and_scan(hass, fake_tuya):
    entry, coordinator = await _setup(hass)
    fake_tuya.fail = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    fake_tuya.fail = False
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "register_scan", {}, blocking=True, return_response=True)


async def test_config_flow_tuya(hass, fake_tuya):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "menu"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "tuya"})
    assert result["step_id"] == "tuya"
    user = {k: v for k, v in TUYA_DATA.items() if k != "connection"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user)
    assert result["type"] == "create_entry"
    assert result["data"]["connection"] == "tuya"


async def test_config_flow_modbus_still_works(hass, fake_modbus):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "modbus"})
    assert result["step_id"] == "modbus"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30})
    assert result["type"] == "create_entry"
    assert result["data"]["connection"] == "modbus"
