"""Fase 3: verbinding, stooklijn, nachtstand en registerscan."""
from __future__ import annotations

from datetime import datetime, time as dtime

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey.const import DOMAIN, CONF_ROOM, CONF_WEATHER
from custom_components.next_heatpump_homey.controls import in_window

DATA = {"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30}


def realistic(unit):
    unit.regs[0x004A] = 0      # buiten 0 °C
    unit.regs[0x0158] = 50     # P88
    unit.regs[0x0159] = 40     # P89
    unit.regs[0x0163] = 5
    unit.regs[0x0164] = 30
    unit.regs[0x0204] = 90
    unit.regs[0x0300] = 12
    unit.regs[0x0301] = 45     # setpoint verwarming
    unit.regs[0x0302] = 50
    unit.regs[0x0303] = 35
    unit.regs[0x0304] = 1      # Heating
    unit.regs[0x0307] = 0      # Standard
    unit.regs[0x0314] = 1      # pomp-stooklijn H1


async def _setup(hass, options=None):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data[DOMAIN][entry.entry_id]


async def _refresh(hass, coordinator):
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def test_window():
    assert in_window(datetime(2026, 1, 1, 23, 0), dtime(22), dtime(6))
    assert in_window(datetime(2026, 1, 1, 5, 59), dtime(22), dtime(6))
    assert not in_window(datetime(2026, 1, 1, 6, 0), dtime(22), dtime(6))
    assert in_window(datetime(2026, 1, 1, 13, 0), dtime(12), dtime(14))
    assert in_window(datetime(2026, 1, 1, 13, 0), dtime(17), dtime(17))   # 24-uursbedrijf


async def test_pump_not_answering(hass, fake_modbus, monkeypatch):
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    assert hass.states.get("binary_sensor.next_homey_pump_connected").state == "on"

    # Schakelaar op TFT: EW11A heeft geen spanning → verbindingsfout
    import pymodbus.client

    def boom(self, *a, **kw):
        raise ConnectionError("EW11A onbereikbaar")

    monkeypatch.setattr(pymodbus.client.ModbusTcpClient, "read_holding_registers", boom)
    await _refresh(hass, coordinator)
    assert hass.states.get("binary_sensor.next_homey_pump_connected").state == "off"
    assert "TFT" in str(coordinator.last_exception)
    # Instellingen blijven bedienbaar
    assert hass.states.get("switch.next_homey_night_mode").state == "off"

    monkeypatch.undo()
    import pymodbus.client as pc
    from tests.conftest import FakeClient
    monkeypatch.setattr(pc, "ModbusTcpClient", FakeClient)
    await _refresh(hass, coordinator)
    assert hass.states.get("binary_sensor.next_homey_pump_connected").state == "on"


async def test_bus_silent_stops_fast(hass, fake_modbus, monkeypatch):
    """EW11A aan maar geen antwoord van de pomp → één poging, dan stoppen."""
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    calls = []
    from tests.conftest import _Result
    import pymodbus.client

    def silent(self, address, count=1, **kw):
        calls.append(address)
        return _Result(error=True)

    monkeypatch.setattr(pymodbus.client.ModbusTcpClient, "read_holding_registers", silent)
    await _refresh(hass, coordinator)
    assert coordinator.last_update_success is False
    assert len(calls) <= 6          # niet tientallen registers laten verlopen


async def test_heating_curve(hass, fake_modbus):
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    # Stooklijn: -10 °C → 45, 15 °C → 30 (standaard). Bij 0 °C: 45 - 0,6×10 = 39
    await hass.services.async_call("switch", "turn_on",
                                   {"entity_id": "switch.next_homey_heating_curve_control"}, blocking=True)
    await _refresh(hass, coordinator)
    assert (0x0314, 0) in fake_modbus.writes            # pomp-stooklijn uit
    assert (0x0301, 39) in fake_modbus.writes           # setpoint
    state = hass.states.get("sensor.next_homey_heating_curve_setpoint")
    assert state.state == "39"
    assert state.attributes["status"] == "actief"

    # Uit → stooklijn van de pomp terug op H1
    await hass.services.async_call("switch", "turn_off",
                                   {"entity_id": "switch.next_homey_heating_curve_control"}, blocking=True)
    await _refresh(hass, coordinator)
    assert fake_modbus.regs[0x0314] == 1


async def test_heating_curve_corrections(hass, fake_modbus):
    realistic(fake_modbus)
    hass.states.async_set("sensor.woonkamer", "19.5", {"device_class": "temperature"})
    hass.states.async_set("weather.thuis", "cloudy", {"wind_speed": 20, "wind_speed_unit": "km/h"})
    entry, coordinator = await _setup(hass, {CONF_ROOM: "sensor.woonkamer", CONF_WEATHER: "weather.thuis"})
    s = coordinator.controls.settings
    s.set("room_factor", 2.0)      # 1 °C te koud → +2 °C
    s.set("wind_factor", 0.5)      # 20 km/h → 1 °C 'kouder'
    info = coordinator.controls.calculate_curve(coordinator.data, dt_util.now())
    # 45 - 0,6 × (−1 + 10) = 39,6 ; + 2 = 41,6 → 42
    assert info["outdoor_effective"] == -1.0
    assert info["room_correction"] == 2.0
    assert info["setpoint"] == 42


async def test_curve_waits_outside_heating_mode(hass, fake_modbus):
    realistic(fake_modbus)
    fake_modbus.regs[0x0304] = 2   # alleen tapwater
    entry, coordinator = await _setup(hass)
    coordinator.controls.settings.set("curve_enabled", True)
    await _refresh(hass, coordinator)
    assert not any(a == 0x0301 for a, _ in fake_modbus.writes)


async def test_night_mode(hass, fake_modbus):
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    s = coordinator.controls.settings
    s.set("night_start", "00:00:00")
    s.set("night_end", "00:00:00")          # 24-uursbedrijf → nu actief
    s.set("night_max_freq", 32)
    s.set("night_max_fan", 28)
    await hass.services.async_call("switch", "turn_on",
                                   {"entity_id": "switch.next_homey_night_mode"}, blocking=True)
    await _refresh(hass, coordinator)
    assert fake_modbus.regs[0x0307] == 2
    assert fake_modbus.regs[0x0158] == 32
    assert fake_modbus.regs[0x0159] == 28
    assert hass.states.get("binary_sensor.next_homey_night_mode_active").state == "on"
    assert s.get("night_saved") == {"running_mode": 0, "p88": 50, "p89": 40}

    # Iemand zet hem op het display terug → wordt opnieuw toegepast
    fake_modbus.regs[0x0307] = 0
    coordinator._force_slow = True
    await _refresh(hass, coordinator)
    assert fake_modbus.regs[0x0307] == 2

    await hass.services.async_call("switch", "turn_off",
                                   {"entity_id": "switch.next_homey_night_mode"}, blocking=True)
    await _refresh(hass, coordinator)
    assert fake_modbus.regs[0x0307] == 0
    assert fake_modbus.regs[0x0158] == 50
    assert fake_modbus.regs[0x0159] == 40
    assert hass.states.get("binary_sensor.next_homey_night_mode_active").state == "off"


async def test_register_scan_and_compare(hass, fake_modbus, tmp_path, monkeypatch):
    realistic(fake_modbus)
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    entry, coordinator = await _setup(hass)
    from custom_components.next_heatpump_homey import controls
    monkeypatch.setattr(controls, "SCAN_RANGES", [(0x0300, 0x031F)])

    r1 = await hass.services.async_call(DOMAIN, "register_scan", {"name": "voor"},
                                        blocking=True, return_response=True)
    fake_modbus.regs[0x0309] = 1234                      # "nachtmodus" gaat aan
    await hass.services.async_call(DOMAIN, "register_scan", {"name": "na"},
                                   blocking=True, return_response=True)
    result = await hass.services.async_call(DOMAIN, "compare_scans", {},
                                            blocking=True, return_response=True)
    assert r1["registers_read"] > 0
    diffs = result["differences"]
    assert [d["register"] for d in diffs] == ["0x0309"]
    assert diffs[0]["after"] == 1234


def test_curve_points_straight_line_by_default():
    from custom_components.next_heatpump_homey.controls import DEFAULTS, curve_points, curve_value
    pts = curve_points(DEFAULTS)
    assert pts == [(-10.0, 45.0), (15.0, 30.0)]          # tussenpunten op 0 = niet gebruikt
    assert curve_value(pts, 0.0) == (39.0, -0.6)          # zelfde als de oude rechte lijn
    assert round(curve_value(pts, -15.0)[0], 1) == 48.0   # doorgetrokken buiten −10 °C
    assert round(curve_value(pts, 20.0)[0], 1) == 27.0    # en buiten 15 °C


def test_curve_points_with_extra_point():
    from custom_components.next_heatpump_homey.controls import DEFAULTS, curve_points, curve_value
    s = dict(DEFAULTS, curve_supply_at_0=41)              # knik: bij 0 °C 41 in plaats van 39
    pts = curve_points(s)
    assert pts == [(-10.0, 45.0), (0.0, 41.0), (15.0, 30.0)]
    assert curve_value(pts, 0.0)[0] == 41.0
    value, slope = curve_value(pts, -5.0)                 # halverwege 45 en 41
    assert value == 43.0 and slope == -0.4
    value, slope = curve_value(pts, 7.5)                  # halverwege 41 en 30
    assert value == 35.5 and round(slope, 3) == -0.733
    assert round(curve_value(pts, -12.0)[0], 1) == 45.8   # buitenste stuk doorgetrokken


async def test_curve_point_entities(hass, fake_modbus):
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    for obj in ("minus_5degc", "0degc", "plus_5degc", "plus_10degc"):
        assert hass.states.get(f"number.next_homey_heating_curve_supply_at_{obj}").state == "0"
    assert hass.states.get("number.next_homey_heating_curve_supply_at_10degc").state == "45"   # −10 °C bleef
    await hass.services.async_call("number", "set_value", {
        "entity_id": "number.next_homey_heating_curve_supply_at_0degc", "value": 41}, blocking=True)
    info = coordinator.controls.calculate_curve({"Ambient Temp. T1": 0.0}, dt_util.now())
    assert info["curve_value"] == 41.0
    assert info["curve_points"] == [[-10.0, 45.0], [0.0, 41.0], [15.0, 30.0]]


def test_outdoor_window_setting():
    from custom_components.next_heatpump_homey.controls import DEFAULTS, outdoor_window_seconds
    assert outdoor_window_seconds(DEFAULTS) == 1800                       # standaard ongewijzigd
    assert outdoor_window_seconds({"curve_outdoor_avg_h": 1.5}) == 5400
    assert outdoor_window_seconds({"curve_outdoor_avg_h": 10}) == 6 * 3600  # begrensd
    assert outdoor_window_seconds({"curve_outdoor_avg_h": 0}) == 1800


async def test_outdoor_averaging_longer_window(hass, fake_modbus):
    from datetime import timedelta
    realistic(fake_modbus)
    entry, coordinator = await _setup(hass)
    ctl = coordinator.controls
    t0 = dt_util.now()
    ctl._outdoor.clear()
    ctl.calculate_curve({"Ambient Temp. T1": 0.0}, t0)
    ctl.calculate_curve({"Ambient Temp. T1": 10.0}, t0 + timedelta(minutes=50))
    assert ctl.calculate_curve({"Ambient Temp. T1": 10.0}, t0 + timedelta(minutes=60))["outdoor_avg"] == 10.0  # 30 min: 0 °C is weg
    await hass.services.async_call("number", "set_value", {
        "entity_id": "number.next_homey_heating_curve_outdoor_averaging", "value": 1.5}, blocking=True)
    ctl._outdoor.clear()
    ctl.calculate_curve({"Ambient Temp. T1": 0.0}, t0)
    ctl.calculate_curve({"Ambient Temp. T1": 10.0}, t0 + timedelta(minutes=50))
    info = ctl.calculate_curve({"Ambient Temp. T1": 10.0}, t0 + timedelta(minutes=60))
    assert round(info["outdoor_avg"], 1) == 6.7 and info["outdoor_avg_hours"] == 1.5   # 1,5 uur: 0 °C telt mee
