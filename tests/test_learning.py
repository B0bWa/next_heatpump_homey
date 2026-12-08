"""Fase 6: weersverwachting, lerende COP, radiatorvertraging, ontdooien, inzichten."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey.adaptive import Adaptive
from custom_components.next_heatpump_homey.const import DOMAIN, CONF_ROOM
from custom_components.next_heatpump_homey.learning import (
    DELAY_CANDIDATES_MIN, Learning, least_squares, static_defrost_penalty,
)

from .test_adaptive import FakeControls, pump

TZ = dt_util.get_time_zone("Europe/Amsterdam")
DATA = {"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30}


def _learning(hass, controls=None) -> Learning:
    lrn = Learning(hass, controls or FakeControls(hass), "t")
    lrn._forecast_next = float("inf")          # geen netwerk in tests
    return lrn


def _forecast(temps, rh=80, start=None):
    start = start or datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    times = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(len(temps))]
    return {"hourly": {"time": times, "temperature_2m": temps, "relative_humidity_2m": [rh] * len(temps),
                       "wind_speed_10m": [20] * len(temps), "cloud_cover": [50] * len(temps)}}


def test_least_squares_exact():
    rows = [([x, 1.0], 2 * x + 1) for x in range(10)]
    coef, sse = least_squares(rows)
    assert coef == pytest.approx([2, 1], abs=1e-6) and sse == pytest.approx(0, abs=1e-6)


async def test_forecast_parse_and_curve_lead(hass):
    from custom_components.next_heatpump_homey.controls import Controls, Settings

    controls = Controls(hass, None, Settings(hass, "fc"))
    lrn = _learning(hass, controls)
    controls.learning = lrn
    lrn.set_forecast(_forecast([5, 3, 1, -1, -3, -5] + [0] * 30))
    assert lrn.forecast_outdoor(6) == pytest.approx(0.0)
    assert lrn.forecast_now()["wind"] == 20
    now = dt_util.now()
    base = controls.calculate_curve({"Ambient Temp. T1": 5.0}, now)
    assert base["forecast_outdoor"] is None
    controls.settings.set("forecast_lead_h", 6)
    lead = controls.calculate_curve({"Ambient Temp. T1": 5.0}, now)
    assert lead["forecast_correction"] == pytest.approx(-2.5)          # half van (0 − 5)
    assert lead["setpoint"] > base["setpoint"]                          # kouder op komst → hoger
    # zonder weer-entiteit komt de wind uit de verwachting
    assert controls._wind_kmh() == 20


async def test_cop_learning_best_supply(hass):
    c = FakeControls(hass)
    lrn = _learning(hass, c)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=TZ)
    t = 0
    # Bij 4 °C buiten: 40 °C en 36 °C comfortabel, 33 °C te koud. Lagere aanvoer = betere COP.
    for supply, indoor, cop in ((40, 20.6, 3.3), (36, 20.5, 3.7), (33, 19.6, 4.0)):
        c.indoor = indoor
        for _ in range(240):                    # 2 uur per aanvoer, poll elke 30 s
            heat = 4.0
            d = pump(ambient=4.0, t_in=supply - 5, t_out=supply, flow=heat * 60 / (4.18 * 5), freq=50,
                     **{"Electrical Power Used": heat / cop})
            lrn.process(d, now + timedelta(seconds=t), indoor, 20.5)
            t += 30
        lrn._run_since = (now + timedelta(seconds=t)).timestamp() - 3600   # blijft 'gestaag'
    table = lrn.cop_table()[4.0]
    assert table[36]["cop"] == pytest.approx(3.7, abs=0.05)
    assert lrn.best_supply(4.0) == 36
    assert lrn.cop_gain_per_degree() is not None and lrn.cop_gain_per_degree() > 0
    assert lrn.cop_cap(4.0, 40) == (38, "COP-optimalisatie: 40 → 38 °C")   # max 2 °C omlaag
    assert lrn.cop_cap(4.0, 35)[0] == 35                                  # nooit omhoog
    assert lrn.cop_at(4.0) == pytest.approx(3.65, abs=0.1)


async def test_cop_optimize_in_adaptive(hass):
    c = FakeControls(hass)
    a = Adaptive(hass, c, "co")
    c.adaptive = a
    lrn = _learning(hass, c)
    c.learning = lrn
    lrn.cop_cells = {"4.0|36": [8.0, 2.0, 120.0, 120.0, 120.0]}
    c.settings.set("adaptive_mode", "Actief")
    c.settings.set("cop_optimize", True)
    c.indoor = 20.5
    info = a.process(pump(ambient=4.0), datetime(2026, 12, 1, 12, 0, tzinfo=TZ), {"curve_value": 40.0})
    assert info["recommendation"] == 38 and "COP-optimalisatie" in info["cop_optimization"]
    c.indoor = 19.5                                       # te koud → niet optimaliseren
    a._last_cycle = 0
    info = a.process(pump(ambient=4.0), datetime(2026, 12, 1, 12, 10, tzinfo=TZ), {"curve_value": 40.0})
    assert info["cop_optimization"] is None


async def test_emitter_delay_learned(hass):
    """Synthetisch huis met 60 min radiatorvertraging."""
    rng = random.Random(3)
    lrn = _learning(hass)
    true_delay = 60
    filt = {c: 0.0 for c in DELAY_CANDIDATES_MIN}
    t_in = 20.0
    for hour in range(120):
        p = rng.choice([0.0, 1.0, 2.5, 4.0, 5.0])
        t_out = rng.uniform(-3, 10)
        acc = {c: 0.0 for c in DELAY_CANDIDATES_MIN}
        for _ in range(12):                     # elke 5 min
            for c in DELAY_CANDIDATES_MIN:
                filt[c] = p if c == 0 else filt[c] + (p - filt[c]) * min(1.0, 5 / c)
                acc[c] += filt[c] / 12
        y = (acc[true_delay] - 0.2 * (t_in - t_out) + 0.3) / 8 + rng.gauss(0, 0.005)
        lrn.add_delay_row(acc, t_out - t_in, 0.0, y)
        t_in = min(23, max(17, t_in + y))
    assert lrn.delay_fit["status"] == "geleerd"
    assert lrn.delay_min in (45, 60)
    assert lrn.delay_s == lrn.delay_min * 60


async def test_defrost_learning(hass):
    lrn = _learning(hass)
    lrn.set_forecast(_forecast([2] * 30, rh=92))
    now = datetime(2026, 12, 1, 6, 0, tzinfo=TZ)
    for i in range(8 * 120):                    # 8 uur, poll elke 30 s
        minute = (i // 2) % 50
        d = pump(ambient=2.0, **{"Running Status: System Frosting": minute < 5})
        lrn.process(d, now + timedelta(seconds=30 * i), 20.5, 20.5)
    per_h = lrn.defrosts_per_hour(2.0, 92)
    assert per_h == pytest.approx(60 / 50, rel=0.2)
    pen, src = lrn.defrost_penalty(2.0, 92)
    assert src == "geleerd" and 0.1 < pen < 0.3
    assert lrn.defrost_info["expected_24h"] > 0
    assert static_defrost_penalty(15, 90) == 0 and static_defrost_penalty(2, 95) > 0.1


def _ready_adaptive(hass, c, ua=0.35, cap=7.0):
    a = Adaptive(hass, c, "ins")
    a.model.theta = [1 / cap, ua / cap, 0.05, 0.3 / cap]
    a.model.samples = 100
    a._update_model_info()
    c.adaptive = a
    return a


async def test_insights(hass):
    c = FakeControls(hass)
    _ready_adaptive(hass, c)                     # 350 W/K, τ = 20 h
    lrn = _learning(hass, c)
    c.learning = lrn
    lrn.process(pump(ambient=5.0), datetime(2026, 12, 1, 12, 0, tzinfo=TZ), 20.5, 20.5)
    cats = {i["category"]: i for i in lrn.insights}
    assert "isolatie" in cats and "Relatief hoog" in cats["isolatie"]["title"]
    assert "warmtebuffer" in cats and "opwarmen" in cats
    assert lrn.insights[0]["priority"] >= lrn.insights[-1]["priority"]


async def test_weather_advice_waits_for_warmer_hours(hass):
    c = FakeControls(hass)
    _ready_adaptive(hass, c, ua=0.15, cap=9.0)   # τ = 60 h: kan wachten
    lrn = _learning(hass, c)
    lrn.set_forecast(_forecast([0, 2, 5, 8, 10, 11, 11] + [10] * 20, rh=60))
    lrn.process(pump(ambient=0.0), datetime(2026, 12, 1, 9, 0, tzinfo=TZ), 20.5, 20.5)
    assert lrn.advice["delay_hours"] >= 3 and lrn.advice["saving_pct"] > 5
    assert lrn.advice["trend"] == "stijgend"


async def test_integration_entities(hass, fake_modbus):
    hass.states.async_set("sensor.woonkamer", "20.5", {"device_class": "temperature"})
    hass.config.latitude = 0.0
    hass.config.longitude = 0.0                  # geen locatie → geen verwachting ophalen
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, options={CONF_ROOM: "sensor.woonkamer"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.controls.learning is not None
    for eid in ("sensor.next_homey_building_insights", "sensor.next_homey_emitter_delay",
                "sensor.next_homey_weather_advice", "sensor.next_homey_cop_best_supply_temperature",
                "sensor.next_homey_defrost_forecast_24h", "sensor.next_homey_weather_forecast_minimum_24h",
                "number.next_homey_heating_curve_forecast_lead", "switch.next_homey_adaptive_cop_optimization"):
        assert hass.states.get(eid) is not None, eid
    assert hass.states.get("sensor.next_homey_emitter_delay").state == "30"
    ins = hass.states.get("sensor.next_homey_building_insights")
    assert ins.attributes["insights"][0]["category"] == "gebouwmodel"     # leert nog
    await hass.services.async_call(DOMAIN, "reset_learning", {}, blocking=True)
    report = coordinator.diagnostics.build_report(7)
    assert "### Gebouwmodel" in report["markdown"]
