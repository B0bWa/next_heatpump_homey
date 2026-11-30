"""Fase 4: gebouwmodel, PI-regelaar, voorverwarmen, afremmen, ketel en prijzen."""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.next_heatpump_homey import adaptive as ad
from custom_components.next_heatpump_homey.adaptive import Adaptive, BuildingModel, parse_prices
from custom_components.next_heatpump_homey.const import DOMAIN, CONF_ROOM, CONF_PRICE

TZ = dt_util.get_time_zone("Europe/Amsterdam")
DATA = {"host": "192.0.2.10", "port": 502, "slave": 1, "scan_interval": 30}


def test_rls_learns_known_house():
    """Synthetisch huis: C = 8 kWh/K, UA = 0,2 kW/K, 0,3 kW intern, 0,5 zonfactor."""
    rng = random.Random(1)
    C, UA, PINT, G = 8.0, 0.2, 0.3, 0.5
    m = BuildingModel()
    t_in = 20.0
    for _ in range(400):
        p = rng.uniform(0, 5)
        t_out = rng.uniform(-5, 12)
        sun = max(0.0, rng.uniform(-1, 2))
        y = (p - UA * (t_in - t_out) + G * sun + PINT) / C + rng.gauss(0, 0.02)
        m.update([p, t_out - t_in, sun, 1.0], y)
        t_in = min(23, max(17, t_in + y))
    prm = m.params
    assert m.ready
    assert prm["C"] == pytest.approx(C, rel=0.15)
    assert prm["UA"] == pytest.approx(UA, rel=0.15)
    assert prm["tau"] == pytest.approx(C / UA, rel=0.2)


def test_parse_prices_nordpool_and_dict():
    base = datetime(2026, 11, 9, 0, 0, tzinfo=TZ)
    attrs = {
        "raw_today": [{"start": (base + timedelta(hours=h)).isoformat(),
                       "end": (base + timedelta(hours=h + 1)).isoformat(), "value": 0.1 + h / 100}
                      for h in range(24)],
        "unit": "kWh",
    }
    prices = parse_prices(attrs)
    assert len(prices) == 24 and prices[0][1] == pytest.approx(0.1)
    prices = parse_prices({"prices": {(base + timedelta(hours=h)).isoformat(): h for h in range(3)}})
    assert [p for _, p in prices] == [0, 1, 2]


class FakeControls:
    def __init__(self, hass):
        from custom_components.next_heatpump_homey.controls import DEFAULTS
        self.settings = type("S", (), {})()
        self.settings.values = dict(DEFAULTS)
        self.settings.get = lambda k: self.settings.values.get(k)
        self.settings.set = lambda k, v: self.settings.values.__setitem__(k, v)
        self.indoor = 20.0
        self.room_entity = None
        self.weather_entity = None

    def _room_temperature(self):
        return self.indoor


def pump(ambient=5.0, t_in=30, t_out=35, flow=20, freq=50, mode="Heating", p22=-7, **extra):
    d = {"Ambient Temp. T1": ambient, "Water Inlet Temp. T6": t_in, "Water Outlet Temp. T7": t_out,
         "Water Flow": flow, "Compressor Running Frequency": freq, "Mode": mode,
         "Electric Heater Allow Start Temp.": p22, "Temp. Set Heating": 40,
         "Running Status: System Frosting": False}
    d.update(extra)
    return d


CURVE = {"curve_value": 40.0, "setpoint": 40}


async def test_learning_and_boiler_pause(hass):
    a = Adaptive(hass, FakeControls(hass), "t1")
    now = datetime(2026, 12, 1, 0, 0, tzinfo=TZ)
    # 3 uur normaal (laatste poll op precies 3:00) → 3 meetpunten
    for i in range(3 * 120 + 1):
        a.controls.indoor = 20.0 + i * 0.001
        a.process(pump(), now + timedelta(seconds=30 * i), CURVE)
    assert a.model.samples == 3
    # Buiten kouder dan P22 (relais niet leesbaar) → ketel mogelijk actief → geen leren
    start = now + timedelta(hours=3, seconds=30)
    for i in range(2 * 120):
        a.process(pump(ambient=-8), start + timedelta(seconds=30 * i), CURVE)
    assert a.model.samples == 3          # ketelvensters tellen niet mee
    assert a.model_info["last_skip"] == "CV-ketel mogelijk actief"
    # Relaisuitgang leesbaar en uit → wel leren, ook al is het koud
    data = pump(ambient=-8, **{"Output: AHS signal output": False, "Output: AC eheating": False})
    assert Adaptive.boiler_active(data) == (False, "relaisuitgang pomp")
    data["Output: AHS signal output"] = True
    assert Adaptive.boiler_active(data)[0] is True


async def test_pi_advice_vs_active(hass):
    c = FakeControls(hass)
    a = Adaptive(hass, c, "t2")
    now = datetime(2026, 12, 1, 12, 0, tzinfo=TZ)        # comforttijd
    c.indoor = 19.5                                       # 1 °C te koud (comfort 20,5)
    c.settings.set("adaptive_mode", "Meekijken")
    info = a.process(pump(), now, CURVE)
    assert info["recommendation"] == 43                  # 40 + 3 × 1
    assert a.integral == 0                               # meekijken: geen I-deel
    c.settings.set("adaptive_mode", "Actief")
    for k in range(1, 13):                               # 1 uur actief
        data = pump(**{"Temp. Set Heating": a.last_rec})
        info = a.process(data, now + timedelta(minutes=5 * k), CURVE)
    assert a.integral == pytest.approx(12 * 3 / 36 * 1.0, abs=0.01)   # Ki = Kp/(Ti·12)
    assert info["recommendation"] == 44


async def test_coast(hass):
    c = FakeControls(hass)
    a = Adaptive(hass, c, "t3")
    c.settings.set("adaptive_mode", "Actief")
    now = datetime(2026, 12, 1, 12, 0, tzinfo=TZ)
    c.indoor = 20.5
    a.process(pump(), now, CURVE)
    first = a.last_rec
    c.indoor = 22.0                                       # zon: 1,5 °C te warm
    info = a.process(pump(**{"Temp. Set Heating": first}), now + timedelta(minutes=5), CURVE)
    assert "afremmen" in info["status"]
    assert info["recommendation"] <= first - 1.5


async def test_preheat(hass):
    c = FakeControls(hass)
    a = Adaptive(hass, c, "t4")
    a.model.theta = [1 / 5, 0.25 / 5, 0.0, 0.0]           # C=5, UA=0,25 → τ = 20 h
    a.model.samples = ad.MIN_SAMPLES
    c.settings.set("adaptive_mode", "Meekijken")
    c.settings.set("setback_temp", 18.0)
    c.indoor = 18.0
    hours = a.preheat_hours(18.0, 20.5, 10.0)
    teq = 10 + 5.0 / 0.25
    assert hours == pytest.approx(20 * math.log((teq - 18) / (teq - 20.5)), rel=0.01)
    # Ruim vóór 07:00 → setback; binnen de voorverwarmtijd → comfort
    early = datetime(2026, 12, 1, 7, 0, tzinfo=TZ) - timedelta(hours=hours + 1)
    info = a.process(pump(ambient=10.0), early, CURVE)
    assert info["target_indoor"] == 18.0 and not info["preheat"]
    a._last_cycle = 0
    late = datetime(2026, 12, 1, 7, 0, tzinfo=TZ) - timedelta(hours=hours - 0.2)
    info = a.process(pump(ambient=10.0), late, CURVE)
    assert info["target_indoor"] == 20.5 and info["preheat"]


async def test_price_offset(hass):
    c = FakeControls(hass)
    a = Adaptive(hass, c, "t5")
    a.price_entity = "sensor.prijs"
    c.settings.set("price_enabled", True)
    base = datetime(2026, 12, 1, 0, 0, tzinfo=TZ)
    raw = [{"start": (base + timedelta(hours=h)).isoformat(), "value": 0.30 + 0.01 * h} for h in range(48)]
    raw[13]["value"] = 0.01                                # 13:00 is het goedkoopst
    raw[20]["value"] = 0.99                                # 20:00 is het duurst
    hass.states.async_set("sensor.prijs", "0.3", {"raw_today": raw[:24], "raw_tomorrow": raw[24:]})
    c.indoor = 20.5
    info = a.process(pump(), base + timedelta(hours=13, minutes=10), CURVE)
    assert info["price_offset"] == 0.5 and info["target_indoor"] == 21.0
    a._last_cycle = 0
    info = a.process(pump(), base + timedelta(hours=20, minutes=10), CURVE)
    assert info["price_offset"] == -0.5


async def test_integration_active_writes(hass, fake_modbus):
    for reg, val in {0x004A: 0, 0x0158: 50, 0x0159: 40, 0x0163: 5, 0x0164: 30, 0x0204: 90, 0x0300: 12,
                     0x0301: 45, 0x0302: 50, 0x0303: 35, 0x0304: 1, 0x0307: 0, 0x0314: 1}.items():
        fake_modbus.regs[reg] = val
    hass.states.async_set("sensor.woonkamer", "19.5", {"device_class": "temperature"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, options={CONF_ROOM: "sensor.woonkamer"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id]

    state = hass.states.get("sensor.next_homey_adaptive_setpoint")
    assert state is not None and "uit" in state.attributes["status"]
    s = coordinator.controls.settings
    s.set("comfort_start", "00:00:00")
    s.set("comfort_end", "00:00:00")           # hele dag comfort → tijdonafhankelijke test
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.next_homey_adaptive_control", "option": "Actief"},
                                   blocking=True)
    coordinator.controls.adaptive._last_cycle = 0
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    rec = hass.states.get("sensor.next_homey_adaptive_setpoint")
    # Stooklijn bij 0 °C = 39; binnen 1 °C te koud → +3 = 42
    assert rec.state == "42"
    assert (0x0301, int(rec.state)) in fake_modbus.writes
    assert (0x0314, 0) in fake_modbus.writes
    assert hass.states.get("binary_sensor.next_homey_boiler_possibly_active") is not None
    assert hass.states.get("sensor.next_homey_building_time_constant").state == "unknown"


async def test_follows_emos_and_pauses_when_it_switches_pump_off(hass):
    c = FakeControls(hass)
    c.room_entity = "climate.emos"
    c.weather_entity = None
    hass.states.async_set("climate.emos", "heat",
                          {"current_temperature": 19.8, "temperature": 20.0, "hvac_action": "heating"})
    c._room_temperature = lambda: 19.8
    a = Adaptive(hass, c, "t6")
    c.settings.set("adaptive_mode", "Actief")
    now = datetime(2026, 12, 1, 3, 0, tzinfo=TZ)          # 's nachts: eigen schema zou setback geven
    info = a.process(pump(), now, CURVE)
    assert info["target_indoor"] == 20.0                   # setpoint van de EMOS
    assert info["integral_paused"] is None
    # EMOS bereikt temperatuur en zet de pomp uit → I-deel pauzeert
    hass.states.async_set("climate.emos", "heat",
                          {"current_temperature": 19.8, "temperature": 20.0, "hvac_action": "idle"})
    a._last_cycle = 0
    info = a.process(pump(freq=0, **{"Temp. Set Heating": a.last_rec}), now + timedelta(minutes=5), CURVE)
    assert info["integral_paused"] == "thermostaat heeft de pomp uitgezet"


async def test_solar_estimate_without_panels(hass):
    c = FakeControls(hass)
    c.room_entity = None
    c.weather_entity = "weather.thuis"
    a = Adaptive(hass, c, "t7")
    hass.states.async_set("sun.sun", "above_horizon", {"elevation": 30})
    hass.states.async_set("weather.thuis", "sunny", {"cloud_coverage": 0})
    assert a._solar_kw() == pytest.approx(0.5, abs=0.01)    # sin(30°)
    hass.states.async_set("weather.thuis", "cloudy", {"cloud_coverage": 100})
    assert a._solar_kw() == pytest.approx(0.125, abs=0.01)
    hass.states.async_set("sun.sun", "below_horizon", {"elevation": -5})
    assert a._solar_kw() == 0.0


def test_parse_prices_enever():
    """Enever: prices_today/prices_tomorrow met items {time, price}; tijd kan een datetime zijn."""
    base = datetime(2026, 11, 27, 0, 0, tzinfo=TZ)
    attrs = {
        "today_average": 0.25,
        "prices_today": [{"time": base + timedelta(minutes=15 * q), "price": 0.2 + q / 1000} for q in range(96)],
        "prices_tomorrow": None,
    }
    prices = parse_prices(attrs)
    assert len(prices) == 96
    assert prices[4] == (base + timedelta(hours=1), pytest.approx(0.204))


async def test_no_windup_when_pump_switched_off(hass):
    c = FakeControls(hass)
    a = Adaptive(hass, c, "t10")
    c.settings.set("adaptive_mode", "Actief")
    now = datetime(2026, 12, 1, 12, 0, tzinfo=TZ)
    c.indoor = 18.9                                   # te koud, maar pomp met de hand uit
    for k in range(24):
        info = a.process(pump(**{"ON/OFF": False, "Temp. Set Heating": a.last_rec}),
                         now + timedelta(minutes=5 * k), CURVE)
    assert info["integral_paused"] == "pomp staat uit"
    assert a.integral == 0
    a.integral = 5.0
    c.settings.set("adaptive_mode", "Uit")
    a.process(pump(), now + timedelta(hours=3), CURVE)
    assert a.integral == 0                            # 'Uit' wist het I-deel


async def test_no_windup_after_thermostat_setpoint_change(hass):
    c = FakeControls(hass)
    c.room_entity = "climate.emos"
    hass.states.async_set("climate.emos", "heat", {"temperature": 18.0, "hvac_action": "idle"})
    a = Adaptive(hass, c, "t11")
    c.settings.set("adaptive_mode", "Actief")
    now = datetime(2026, 12, 1, 12, 0, tzinfo=TZ)
    c.indoor = 18.0
    a.process(pump(), now, CURVE)
    # Thermostaat weer omhoog: 1,5 °C achterstand, pomp draait
    hass.states.async_set("climate.emos", "heat", {"temperature": 19.5, "hvac_action": "heating"})
    for k in range(1, 37):                            # 3 uur inhalen
        c.indoor = 18.0 + k * 0.035
        a._last_cycle = 0
        info = a.process(pump(**{"Temp. Set Heating": a.last_rec}), now + timedelta(minutes=5 * k), CURVE)
    assert a.integral == 0
    assert info["integral_paused"] == "inhaalslag na gewijzigde temperatuur"
    # Binnen de marge → weer gewoon regelen
    c.indoor = 19.4
    a._last_cycle = 0
    info = a.process(pump(**{"Temp. Set Heating": a.last_rec}), now + timedelta(hours=3, minutes=5), CURVE)
    assert info["integral_paused"] is None
