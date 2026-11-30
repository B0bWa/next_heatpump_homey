"""Fasebewaking: automatisch op fasestroom en handmatig zuinig."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey import controls as controls_mod
from custom_components.next_heatpump_homey.const import DOMAIN, CONF_PHASE_CURRENT

TZ = dt_util.get_time_zone("Europe/Amsterdam")


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 12, 0, tzinfo=TZ)

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(controls_mod.dt_util, "now", c)
    return c


def realistic(unit):
    for reg, val in {0x004A: 5, 0x0158: 60, 0x0159: 50, 0x0163: 5, 0x0164: 30, 0x0204: 90, 0x0300: 12,
                     0x0301: 40, 0x0302: 50, 0x0303: 35, 0x0304: 1, 0x0305: 1, 0x0307: 0, 0x0314: 0}.items():
        unit.regs[reg] = val


async def _setup(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "192.0.2.10", "port": 502, "slave": 1,
                                                 "scan_interval": 30},
                            options={CONF_PHASE_CURRENT: "sensor.stroom_l1"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.data[DOMAIN][entry.entry_id]


async def _step(hass, coordinator, clock, amps, minutes=1):
    hass.states.async_set("sensor.stroom_l1", str(amps), {"unit_of_measurement": "A", "device_class": "current"})
    for _ in range(minutes):
        clock.now += timedelta(minutes=1)
        coordinator._force_slow = True
        await coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_automatic_guard(hass, fake_modbus, clock):
    realistic(fake_modbus)
    hass.states.async_set("sensor.stroom_l1", "12", {"unit_of_measurement": "A"})
    coordinator = await _setup(hass)
    s = coordinator.controls.settings
    s.set("pg_enabled", True)
    await _step(hass, coordinator, clock, 12)
    assert s.get("pg_level") == 0

    await _step(hass, coordinator, clock, 24)              # boven 22 A → zuinig
    assert s.get("pg_level") == 1
    assert fake_modbus.regs[0x0307] == 2 and fake_modbus.regs[0x0158] == 30
    assert fake_modbus.regs[0x0305] == 1                   # uitzetten niet toegestaan
    assert hass.states.get("binary_sensor.next_homey_phase_guard_active").state == "on"

    await _step(hass, coordinator, clock, 20, minutes=10)  # tussen 18 en 22 → blijft zuinig
    assert s.get("pg_level") == 1
    await _step(hass, coordinator, clock, 15, minutes=4)   # < 18 A maar nog geen 5 min
    assert s.get("pg_level") == 1
    await _step(hass, coordinator, clock, 15, minutes=3)   # 5 min onder → vrij, alles terug
    assert s.get("pg_level") == 0
    assert fake_modbus.regs[0x0307] == 0 and fake_modbus.regs[0x0158] == 60


async def test_switch_off_level(hass, fake_modbus, clock):
    realistic(fake_modbus)
    hass.states.async_set("sensor.stroom_l1", "12", {"unit_of_measurement": "A"})
    coordinator = await _setup(hass)
    s = coordinator.controls.settings
    s.set("pg_enabled", True)
    s.set("pg_allow_off", True)
    await _step(hass, coordinator, clock, 25)
    assert s.get("pg_level") == 1
    await _step(hass, coordinator, clock, 25, minutes=3)   # na 2 min nog te hoog → uit
    assert s.get("pg_level") == 2 and fake_modbus.regs[0x0305] == 0
    await _step(hass, coordinator, clock, 10, minutes=6)
    assert s.get("pg_level") == 0 and fake_modbus.regs[0x0305] == 1


async def test_manual_economy(hass, fake_modbus, clock):
    realistic(fake_modbus)
    coordinator = await _setup(hass)                       # geen stroomsensor nodig
    await hass.services.async_call("switch", "turn_on",
                                   {"entity_id": "switch.next_homey_phase_guard_manual_economy"}, blocking=True)
    await _step(hass, coordinator, clock, 5)
    assert coordinator.controls.settings.get("pg_level") == 1
    assert fake_modbus.regs[0x0307] == 2
    await hass.services.async_call("switch", "turn_off",
                                   {"entity_id": "switch.next_homey_phase_guard_manual_economy"}, blocking=True)
    await _step(hass, coordinator, clock, 5)
    assert coordinator.controls.settings.get("pg_level") == 0
    assert fake_modbus.regs[0x0307] == 0 and fake_modbus.regs[0x0158] == 60
