"""Fase 2: energieboekhouding, rollende COP, ontdooien, SCOP en externe meter."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey import energy as energy_mod
from custom_components.next_heatpump_homey.const import (
    DOMAIN, CONF_EXT_POWER, CONF_EXT_ENERGY,
)
from custom_components.next_heatpump_homey.energy import EnergyTracker, CP_WATER

STEP = timedelta(seconds=30)


class Clock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    # Midden in het stookseizoen, Nederlandse tijd
    start = datetime(2026, 12, 1, 0, 0, 30, tzinfo=dt_util.get_time_zone("Europe/Amsterdam"))
    c = Clock(start)
    monkeypatch.setattr(energy_mod.dt_util, "now", c)
    return c


def heating(flow=20, t_in=30, t_out=35, power=2.0, ambient=7, defrost=False, freq=50):
    return {
        "Water Flow": flow, "Water Inlet Temp. T6": t_in, "Water Outlet Temp. T7": t_out,
        "Unit Input Power": power, "Ambient Temp. T1": ambient,
        "Running Status: System Frosting": defrost, "Compressor Running Frequency": freq,
    }


def run(tracker, clock, data, duration: timedelta, ext_power=None, ext_energy=None):
    out = None
    end = clock.now + duration
    while clock.now < end:
        clock.now += STEP
        out = tracker.process(data, ext_power, ext_energy)
    return out


async def test_steady_heating(hass, clock):
    t = EnergyTracker(hass, "t1")
    expected_kw = 20 / 60 * CP_WATER * 5            # ≈ 6,98 kW
    out = run(t, clock, heating(), timedelta(hours=2))

    assert out["COP"] == pytest.approx(expected_kw / 2.0, abs=0.01)
    assert out["Heat Produced"] == pytest.approx(expected_kw * 2, rel=0.01)
    assert out["Electrical Energy"] == pytest.approx(4.0, rel=0.01)
    assert out["COP 1h"] == pytest.approx(expected_kw / 2.0, abs=0.05)
    assert out["COP Today"] == pytest.approx(expected_kw / 2.0, abs=0.05)
    assert out["COP 24h"] is None                    # nog geen 24 uur historie
    assert out["SPF Season"] == pytest.approx(expected_kw / 2.0, abs=0.05)
    # Bij 7 °C buiten valt alles in de 7 °C-klasse → SCOP = die COP
    assert out["SCOP"] == pytest.approx(expected_kw / 2.0, abs=0.05)
    assert out["SCOP Bins"]["7°C"]["cop"] is not None
    assert out["SCOP Bins"]["-7°C"]["cop"] is None


async def test_idle_noise_is_ignored(hass, clock):
    """Compressor uit + ΔT 1 °C (afronding) mag geen warmte opleveren."""
    t = EnergyTracker(hass, "t2")
    out = run(t, clock, heating(t_out=31, power=0.02, freq=0), timedelta(hours=1))
    assert out["Heat Produced"] == 0
    assert out["COP"] is None
    assert out["Electrical Energy"] == pytest.approx(0.02, rel=0.05)


async def test_defrost(hass, clock):
    t = EnergyTracker(hass, "t3")
    run(t, clock, heating(), timedelta(minutes=30))
    out = run(t, clock, heating(t_in=35, t_out=31, defrost=True), timedelta(minutes=5))
    assert out["COP"] is None
    assert out["Defrost Count"] == 1
    assert out["Defrosts Today"] == 1
    assert out["Defrost Heat"] > 0
    assert out["Defrost Time"] == pytest.approx(5, abs=0.6)
    out = run(t, clock, heating(), timedelta(minutes=10))
    assert out["Defrost Count"] == 1                 # één cyclus, één telling
    # Netto: ontdooiwarmte gaat af van de geproduceerde warmte
    assert t.net_heat_kwh == pytest.approx(out["Heat Produced"] - out["Defrost Heat"], abs=0.01)


async def test_external_meter(hass, clock):
    """Externe meter: vermogen voor de momentane COP, energie-toename voor de tellers."""
    t = EnergyTracker(hass, "t4")
    meter = 100.0
    out = None
    end = clock.now + timedelta(hours=1)
    while clock.now < end:
        clock.now += STEP
        meter += 2.5 * STEP.total_seconds() / 3600   # werkelijk 2,5 kW
        out = t.process(heating(power=2.0), 2.5, meter)
    assert out["Electrical Power Source"] == "external"
    assert out["Electrical Energy"] == pytest.approx(2.5, rel=0.02)
    assert out["COP"] == pytest.approx(20 / 60 * CP_WATER * 5 / 2.5, abs=0.01)

    # Meter valt weg en komt terug: geen dubbele telling
    before = out["Electrical Energy"]
    run(t, clock, heating(power=2.0), timedelta(minutes=10))     # interne meting
    clock.now += STEP
    meter += 10                                                  # sprong tijdens storing
    out = t.process(heating(power=2.0), 2.5, meter)
    assert out["Electrical Energy"] == pytest.approx(before + 2.0 * 10 / 60, rel=0.05)


async def test_persistence(hass, clock):
    t = EnergyTracker(hass, "t5")
    run(t, clock, heating(), timedelta(hours=1))
    await t.async_save()
    t2 = EnergyTracker(hass, "t5")
    await t2.async_load()
    assert t2.net_heat_kwh == pytest.approx(t.net_heat_kwh)
    assert len(t2._s.samples) == len(t._s.samples)


async def test_integration_uses_external_power(hass, fake_modbus):
    hass.states.async_set("sensor.wp_power", "2500", {"unit_of_measurement": "W", "device_class": "power"})
    fake_modbus.regs[0x0040] = 50       # compressor draait
    fake_modbus.regs[0x004F] = 30       # T6
    fake_modbus.regs[0x0050] = 35       # T7
    fake_modbus.regs[0x01FE] = 0        # P254: water (geen antivries)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30},
        options={CONF_EXT_POWER: "sensor.wp_power", CONF_EXT_ENERGY: None},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    data = hass.data[DOMAIN][entry.entry_id].data
    assert data["Electrical Power Used"] == 2.5
    assert data["Electrical Power Source"] == "external"
    state = hass.states.get("sensor.next_homey_cop")
    assert float(state.state) == pytest.approx(20 / 60 * CP_WATER * 5 / 2.5, abs=0.01)
    assert hass.states.get("sensor.next_homey_scop_en_14825") is not None


async def test_antifreeze_uses_lower_cp(hass, clock):
    t = EnergyTracker(hass, "t6")
    data = heating()
    data["param_01FE"] = 1          # P254 = antivries
    out = run(t, clock, data, timedelta(minutes=5))
    assert out["COP"] == pytest.approx(20 / 60 * energy_mod.CP_ANTIFREEZE * 5 / 2.0, abs=0.01)


async def test_options_flow_sets_external_meter(hass, fake_modbus):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set("sensor.wp_power", "1800", {"unit_of_measurement": "W", "device_class": "power"})

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"scan_interval": 30, "param_interval": 60, "expert_mode": False,
         CONF_EXT_POWER: "sensor.wp_power"},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.ext_power_entity == "sensor.wp_power"
    assert coordinator.data["Electrical Power Used"] == 1.8


async def test_external_meter_reports_rarely(hass, clock):
    """Zigbee-meter die zijn energiestand maar eens per 2 uur doorgeeft (in één sprong)."""
    t = EnergyTracker(hass, "t8")
    true_kwh = 100.0
    reported = 100.0
    last_report = clock.now
    totals = []
    end = clock.now + timedelta(hours=6, seconds=30)
    while clock.now < end:
        clock.now += STEP
        true_kwh += 1.5 * STEP.total_seconds() / 3600     # werkelijk 1,5 kW
        if clock.now - last_report >= timedelta(hours=2):
            reported, last_report = true_kwh, clock.now
        out = t.process(heating(power=1.4), 1.5, reported)
        totals.append(out["Electrical Energy"])
    # Totaal klopt met de meter, en loopt nooit terug
    assert out["Electrical Energy"] == pytest.approx(true_kwh - 100.0, abs=0.05)
    assert all(b >= a for a, b in zip(totals, totals[1:]))
    # Tussendoor geen onzinnige COP (stroom telt voorlopig uit het vermogen)
    assert out["COP 1h"] == pytest.approx(20 / 60 * CP_WATER * 5 / 1.5, rel=0.1)


async def test_external_meter_lower_than_power(hass, clock):
    """Meter geeft minder aan dan het vermogen: geen daling van het totaal, wel bijstelling."""
    t = EnergyTracker(hass, "t9")
    reported = 50.0
    totals = []
    for i in range(1, 241):                     # 2 uur, vermogen zegt 2 kW
        clock.now += STEP
        if i % 120 == 0:
            reported += 3.0                     # meter: 3 kWh per uur… maar per uur 1,5 kWh echt
            reported -= 1.5
        out = t.process(heating(power=2.0), 2.0, reported)
        totals.append(out["Electrical Energy"])
    assert all(b >= a for a, b in zip(totals, totals[1:]))
    assert t._carry_kwh >= 0
