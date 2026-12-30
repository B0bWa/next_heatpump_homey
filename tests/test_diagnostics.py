"""Fase 5: gezondheidscheck, tellers en prestatierapport."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey import diagnostics_report as dr
from custom_components.next_heatpump_homey.const import DOMAIN
from custom_components.next_heatpump_homey.diagnostics_report import Diagnostics
from custom_components.next_heatpump_homey.energy import EnergyTracker
from custom_components.next_heatpump_homey import energy as energy_mod

TZ = dt_util.get_time_zone("Europe/Amsterdam")
STEP = timedelta(seconds=30)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 7, 0, 0, tzinfo=TZ)

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(dr.dt_util, "now", c)
    monkeypatch.setattr(energy_mod.dt_util, "now", c)
    return c


def heating(freq=50, t6=30, t7=35, flow=20, power=2.0, **extra):
    d = {"Compressor Running Frequency": freq, "Water Inlet Temp. T6": t6, "Water Outlet Temp. T7": t7,
         "Water Flow": flow, "Unit Input Power": power, "Ambient Temp. T1": 5,
         "Exhaust Temp. T5": 60 + (freq % 7), "High Pressure Saturation Temp.": 37,
         "Running Status: System Frosting": False, "Electrical Power Source": "internal"}
    d.update(extra)
    return d


def make(hass):
    coord = SimpleNamespace(ext_power_entity=None, ext_energy_entity=None, controls=None, energy=EnergyTracker(hass, "d"),
                            data={"SPF Season": 3.5, "SCOP": 4.1})
    return Diagnostics(hass, coord, "d")


def run(diag, clock, data_fn, duration, step=STEP):
    end = clock.now + duration
    out = None
    while clock.now < end:
        clock.now += step
        data = data_fn()
        diag.coordinator.energy.process(data, None, None)
        out = diag.process(data)
    return out


async def test_starts_runhours_and_short_cycles(hass, clock):
    diag = make(hass)
    diag.report_snapshot = diag._snapshot()           # begin van de periode
    # 12 × (10 min aan, 20 min uit) = 6 uur, pendelen
    for _ in range(12):
        run(diag, clock, lambda: heating(), timedelta(minutes=10))
        run(diag, clock, lambda: heating(freq=0, t7=30, power=0.02), timedelta(minutes=20))
    assert diag.c["compressor_starts"] == 12
    assert diag.c["compressor_seconds"] / 3600 == pytest.approx(2.0, abs=0.05)
    report = diag.build_report()
    md = report["markdown"]
    assert "Compressorstarts | 12" in md
    assert "pendelt" in md
    assert "ΔT aanvoer − retour | 5,0 °C" in md
    assert report["cop"] is not None


async def test_stuck_sensor(hass, clock):
    diag = make(hass)
    out = run(diag, clock, lambda: heating(), timedelta(hours=7, minutes=55))
    assert not [i for i in out["Health Issues"] if i["code"].startswith("stuck:Water Outlet")]
    out = run(diag, clock, lambda: heating(), timedelta(minutes=10))
    codes = [i["code"] for i in out["Health Issues"]]
    assert "stuck:Water Outlet Temp. T7" in codes
    assert "stuck:Water Inlet Temp. T6" in codes
    # Waarde verandert → waarschuwing weg
    out = run(diag, clock, lambda: heating(t7=36), timedelta(minutes=1))
    assert "stuck:Water Outlet Temp. T7" not in [i["code"] for i in out["Health Issues"]]


async def test_negative_dt_and_no_flow_need_to_persist(hass, clock):
    diag = make(hass)
    out = run(diag, clock, lambda: heating(t6=35, t7=30, flow=0), timedelta(minutes=4))
    assert out["Health Issues"] == []
    out = run(diag, clock, lambda: heating(t6=35, t7=30, flow=0), timedelta(minutes=2))
    assert [i["code"] for i in out["Health Issues"]] == ["no_flow"]
    out = run(diag, clock, lambda: heating(t6=35, t7=30, flow=0), timedelta(minutes=25))
    assert {"no_flow", "negative_dt"} <= {i["code"] for i in out["Health Issues"]}
    # Tijdens ontdooien is negatieve ΔT normaal
    diag2 = make(hass)
    out = run(diag2, clock, lambda: heating(t6=35, t7=30, **{"Running Status: System Frosting": True}),
              timedelta(minutes=40))
    assert "negative_dt" not in [i["code"] for i in out["Health Issues"]]


async def test_sentinel_and_connection(hass, clock):
    diag = make(hass)
    out = run(diag, clock, lambda: heating(**{"Ambient Temp. T1": -50}), timedelta(minutes=1))
    assert "sentinel:Ambient Temp. T1" in [i["code"] for i in out["Health Issues"]]
    for _ in range(10):
        diag.record_failure()
    out = run(diag, clock, lambda: heating(), timedelta(minutes=6))
    assert "connection" in [i["code"] for i in out["Health Issues"]]


async def test_integration_report_service(hass, fake_modbus, tmp_path, monkeypatch):
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "192.0.2.10", "port": 502, "slave": 1,
                                                 "scan_interval": 30})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.next_homey_health_status") is not None
    assert hass.states.get("sensor.next_homey_compressor_starts") is not None
    assert hass.states.get("binary_sensor.next_homey_health_problem") is not None

    result = await hass.services.async_call(DOMAIN, "generate_report", {"days": 7},
                                            blocking=True, return_response=True)
    assert os.path.isfile(result["file"])
    assert "## Warmtepomp — rapport" in result["markdown"]
    await hass.async_block_till_done()
    state = hass.states.get("sensor.next_homey_last_report")
    assert state.state not in ("unknown", "unavailable")
    assert "## Warmtepomp" in state.attributes["markdown"]


async def test_stuck_display_values(hass, clock):
    """Zonder TFT-display blijven fasestroom en AC-ingang staan: waarschuwen met de tip."""
    diag = make(hass)
    frozen = {"Compressor Phase Current": 6.8, "AC Input Current": 4.0, "AC Input Voltage": 303}
    out = run(diag, clock, lambda: heating(freq=40 + int(clock.now.minute / 10), **frozen), timedelta(hours=3, minutes=5))
    issues = {i["code"]: i["message"] for i in out["Health Issues"]}
    assert "stuck:Compressor Phase Current" in issues and "TFT-display" in issues["stuck:Compressor Phase Current"]
    assert "stuck:AC Input Current" in issues
    assert "stuck:AC Input Voltage" not in issues                      # spanning pas na 12 uur
    out = run(diag, clock, lambda: heating(freq=40 + int(clock.now.minute / 10), **frozen), timedelta(hours=9))
    assert "stuck:AC Input Voltage" in [i["code"] for i in out["Health Issues"]]
    # waarde beweegt weer (display aan) → weg
    out = run(diag, clock, lambda: heating(**dict(frozen, **{"Compressor Phase Current": 3.5})), timedelta(minutes=1))
    assert "stuck:Compressor Phase Current" not in [i["code"] for i in out["Health Issues"]]


async def test_stuck_display_values_muted_with_external_meter(hass, clock):
    """Met een externe kWh-meter doen de elektrische waarden van de pomp er niet toe."""
    diag = make(hass)
    frozen = {"Unit Input Power": 0.15, "Unit Input Current": 0.64, "Unit Input Voltage": 234,
              "Compressor Phase Current": 6.8, "AC Input Current": 4.0, "AC Input Voltage": 303}
    keys = {f"stuck:{k}" for k in frozen}
    # Eerst zonder externe meter: alles wordt gemeld
    out = run(diag, clock, lambda: heating(freq=40 + int(clock.now.minute / 10), **frozen), timedelta(hours=13))
    assert keys <= {i["code"] for i in out["Health Issues"]}
    # Externe meter ingesteld: deze meldingen vervallen, andere vastlopers blijven gemeld
    diag.coordinator.ext_power_entity = "sensor.ext"
    out = run(diag, clock, lambda: heating(freq=40 + int(clock.now.minute / 10), **frozen), timedelta(minutes=5))
    codes = {i["code"] for i in out["Health Issues"]}
    assert not keys & codes
    assert "stuck:Water Outlet Temp. T7" in codes
