"""Rooktest: setup, nieuwe entiteiten, foutsamenvatting en expertmodus."""
from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey.const import DOMAIN, CONF_EXPERT_MODE

DATA = {"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30}


async def _setup(hass, options=None):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _eid(hass, entry, unique_suffix):
    reg = er.async_get(hass)
    return reg.async_get_entity_id(
        *_platform_for(unique_suffix), f"{entry.entry_id}_{unique_suffix}"
    )


def _platform_for(suffix):
    if suffix.startswith("param_"):
        return ("number", DOMAIN)
    return ("sensor", DOMAIN)


async def test_setup_and_new_entities(hass, fake_modbus):
    entry = await _setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    data = coordinator.data

    # Oorspronkelijke waarden blijven werken
    assert data["Water Outlet Temp. T7"] == 20
    assert data["Unit Input Power"] == 1.2
    assert data["Running Status: Unit Operation"] is True
    assert data["Electric Heater Allow Start Temp."] == -7

    # Nieuw: AC-ingangsspanning, setpoint-grenzen, P/L-parameters
    assert data["AC Input Voltage"] == 20
    assert data["Heating Temp Upper Limit"] == 50
    assert data["param_0105"] == 1          # P05
    assert data["param_0810"] == 1          # L27 DIY-stooklijn

    # Niet-ondersteunde blokken worden netjes overgeslagen
    assert data.get("Zone 2 Temp") is None
    assert 0x0072 in coordinator._unsupported_blocks
    assert 0x0019 in coordinator._unsupported_blocks

    # Storingssamenvatting
    state = hass.states.get("sensor.next_homey_active_faults")
    assert state is not None and state.state == "1"
    assert "Plate HX temp" in state.attributes["summary"]

    # Parameter-entiteiten bestaan maar staan standaard uit
    reg = er.async_get(hass)
    p05 = reg.async_get_entity_id("select", DOMAIN, f"{entry.entry_id}_param_0105")
    assert p05 is not None
    assert reg.async_get(p05).disabled_by is not None
    # Bestaande entiteit (0x0116) krijgt géén dubbele parameter-entiteit
    assert reg.async_get_entity_id("number", DOMAIN, f"{entry.entry_id}_param_0116") is None


async def test_param_write_requires_expert_mode(hass, fake_modbus):
    entry = await _setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    from custom_components.next_heatpump_homey.parameter_entities import ParamNumber
    from custom_components.next_heatpump_homey.const import PARAMETERS

    ent = ParamNumber(coordinator, PARAMETERS[0x0811])   # L28
    ent.hass = hass
    with pytest.raises(HomeAssistantError):
        await ent.async_set_native_value(5)
    assert (0x0811, 5) not in fake_modbus.writes


async def test_param_write_in_expert_mode(hass, fake_modbus):
    entry = await _setup(hass, {CONF_EXPERT_MODE: True})
    coordinator = hass.data[DOMAIN][entry.entry_id]
    from custom_components.next_heatpump_homey.parameter_entities import ParamNumber
    from custom_components.next_heatpump_homey.const import PARAMETERS

    p = PARAMETERS[0x0811]
    ent = ParamNumber(coordinator, p)
    ent.hass = hass
    target = p["min"] + 1
    await ent.async_set_native_value(target)
    assert (0x0811, target & 0xFFFF) in fake_modbus.writes
    assert coordinator.data["param_0811"] == target

    # Buiten bereik → geweigerd
    with pytest.raises(HomeAssistantError):
        await ent.async_set_native_value(p["max"] + 100)

    # Modbus-adres (P45) blijft altijd geblokkeerd
    p45 = ParamNumber(coordinator, PARAMETERS[0x012D])
    p45.hass = hass
    with pytest.raises(HomeAssistantError):
        await p45.async_set_native_value(2)


async def test_climate_temperatures(hass, fake_modbus):
    """De klimaat-entiteit toont huidige en doeltemperatuur (vroeger altijd leeg)."""
    fake_modbus.regs[0x004F] = 31   # T6 retourwater
    fake_modbus.regs[0x0304] = 1    # Heating
    fake_modbus.regs[0x0305] = 1    # aan
    await _setup(hass)
    state = hass.states.get("climate.next_homey")
    assert state is not None
    assert state.state == "heat"
    assert state.attributes["current_temperature"] == 31
    assert state.attributes["temperature"] == 45


@pytest.mark.parametrize(("raw", "preset"), [(0, "none"), (1, "boost"), (2, "eco")])
async def test_climate_preset_readback(hass, fake_modbus, raw, preset):
    """Running Mode (0x0307) wordt teruggelezen als het juiste preset (Eco gaf 'none')."""
    fake_modbus.regs[0x0304] = 1
    fake_modbus.regs[0x0305] = 1
    fake_modbus.regs[0x0307] = raw
    await _setup(hass)
    state = hass.states.get("climate.next_homey")
    assert state.attributes["preset_mode"] == preset
