"""Lastafschakeling: ander apparaat op dezelfde fase uit bij een piek, daarna weer aan."""
from __future__ import annotations

from datetime import timedelta

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey.const import (
    CONF_LOAD_POWER, CONF_LOAD_SWITCH, CONF_PHASE_CURRENT, DOMAIN,
)

from .test_phase_guard import clock, realistic  # noqa: F401 - fixture

BOILER = "switch.close_in_boiler"
PHASE = "sensor.stroom_l1"


def _fake_switch(hass, calls):
    hass.states.async_set(BOILER, "on")

    async def handle(call):
        on = call.service == "turn_on"
        calls.append(on)
        hass.states.async_set(BOILER, "on" if on else "off")

    hass.services.async_register("switch", "turn_on", handle)
    hass.services.async_register("switch", "turn_off", handle)


async def _setup(hass, options):
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "192.0.2.10", "port": 502, "slave": 1,
                                                 "scan_interval": 30}, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.data[DOMAIN][entry.entry_id]


async def _amps(hass, clock, amps, seconds):  # noqa: F811
    clock.now += timedelta(seconds=seconds)
    hass.states.async_set(PHASE, str(amps), {"unit_of_measurement": "A", "device_class": "current"},
                          force_update=True)
    await hass.async_block_till_done()


async def test_entities_only_when_chosen(hass, fake_modbus):
    realistic(fake_modbus)
    await _setup(hass, {})
    assert hass.states.get("switch.next_homey_load_guard") is None
    assert hass.states.get("switch.next_homey_phase_guard") is None


async def test_load_shedding_cycle(hass, fake_modbus, clock):  # noqa: F811
    realistic(fake_modbus)
    calls: list[bool] = []
    hass.states.async_set("sensor.boiler_power", "2000", {"unit_of_measurement": "W", "device_class": "power"})
    coordinator = await _setup(hass, {CONF_PHASE_CURRENT: PHASE, CONF_LOAD_SWITCH: BOILER,
                                      CONF_LOAD_POWER: "sensor.boiler_power"})
    _fake_switch(hass, calls)
    assert hass.states.get("switch.next_homey_load_guard").state == "off"     # standaard uit
    assert hass.states.get("switch.next_homey_phase_guard") is not None
    coordinator.controls.settings.set("ls_enabled", True)

    # Piek: pas uit als de stroom 10 s boven 20 A blijft
    await _amps(hass, clock, 22, 0)
    assert calls == []
    await _amps(hass, clock, 22.5, 11)
    assert calls == [False] and hass.states.get(BOILER).state == "off"
    assert hass.states.get("binary_sensor.next_homey_load_guard_active").state == "on"

    # Weer aan na 2 min onder 11 A
    await _amps(hass, clock, 9, 30)
    await _amps(hass, clock, 9, 60)
    assert calls == [False]
    await _amps(hass, clock, 9, 61)
    assert calls == [False, True] and hass.states.get(BOILER).state == "on"
    assert coordinator.controls.settings.get("ls_active") is False


async def test_max_off_then_wait_for_dip(hass, fake_modbus, clock):  # noqa: F811
    realistic(fake_modbus)
    calls: list[bool] = []
    coordinator = await _setup(hass, {CONF_PHASE_CURRENT: PHASE, CONF_LOAD_SWITCH: BOILER})
    _fake_switch(hass, calls)
    coordinator.controls.settings.set("ls_enabled", True)
    await _amps(hass, clock, 23, 0)
    await _amps(hass, clock, 23, 15)
    assert calls == [False]
    # Piek houdt aan: na 30 min hoe dan ook weer aan …
    await _amps(hass, clock, 23, 30 * 60)
    assert calls == [False, True]
    # … en niet meteen opnieuw uit zolang de stroom niet eerst is gezakt
    await _amps(hass, clock, 24, 60)
    assert calls == [False, True]
    await _amps(hass, clock, 15, 60)       # even onder de grens: weer 'gewapend'
    await _amps(hass, clock, 24, 1)
    await _amps(hass, clock, 24, 11)
    assert calls == [False, True, False]


async def test_manual_on_releases(hass, fake_modbus, clock):  # noqa: F811
    realistic(fake_modbus)
    calls: list[bool] = []
    coordinator = await _setup(hass, {CONF_PHASE_CURRENT: PHASE, CONF_LOAD_SWITCH: BOILER})
    _fake_switch(hass, calls)
    coordinator.controls.settings.set("ls_enabled", True)
    await _amps(hass, clock, 23, 0)
    await _amps(hass, clock, 23, 12)
    assert coordinator.controls.settings.get("ls_active") is True
    hass.states.async_set(BOILER, "on")    # iemand zet hem zelf aan (bijv. om te douchen)
    await hass.async_block_till_done()
    assert coordinator.controls.settings.get("ls_active") is False
    # Zelf uitgezet blijft uit: de bewaking zet alleen aan wat hij zelf uitzette
    hass.states.async_set(BOILER, "off")
    await _amps(hass, clock, 5, 600)
    assert hass.states.get(BOILER).state == "off"


async def test_options_reject_own_switch(hass, fake_modbus):
    realistic(fake_modbus)
    await _setup(hass, {CONF_PHASE_CURRENT: PHASE})
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PHASE_CURRENT: PHASE, CONF_LOAD_SWITCH: "switch.next_homey_phase_guard"})
    assert result["errors"] == {CONF_LOAD_SWITCH: "load_own_entity"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_LOAD_SWITCH: BOILER})
    assert result["errors"] == {CONF_LOAD_SWITCH: "load_needs_phase"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PHASE_CURRENT: PHASE, CONF_LOAD_SWITCH: BOILER})
    assert result["type"] == "create_entry"
