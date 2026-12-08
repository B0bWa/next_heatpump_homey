"""Homey-port fase 4: adaptieve regeling op binnentemperatuur.

Eigen Python-implementatie, geïnspireerd op de adaptieve regeling van de
Homey-app van HHI (org.hhi.adlar-heatpump-modbus): positionele PI-regelaar
bovenop de stooklijn, een zelflerend gebouwmodel (RLS), voorverwarmen,
afremmen bij te warm ('coast') en optioneel sturen op energieprijzen.

Modi
----
* Uit        — alleen het gebouwmodel leert op de achtergrond.
* Meekijken  — berekent en toont het advies, schrijft niets naar de pomp.
               (Het I-deel loopt dan niet op: het advies wordt immers niet
               opgevolgd, dus de binnentemperatuur reageert er niet op.)
* Actief     — schrijft het advies naar 'Temp. Set Heating' (0x0301).

Gebouwmodel
-----------
    dT_binnen/dt = (1/C)·[P_warmte − UA·(T_binnen − T_buiten) + g·Zon + P_intern]

C = warmtecapaciteit [kWh/K], UA = warmteverlies [kW/K], g = zonnewinst-
factor, P_intern = interne warmte [kW]. Per uur wordt één meetpunt gemaakt
(helling van de binnentemperatuur, gemiddelden van de rest) en met RLS
(vergeetfactor 0,999) bijgewerkt. Warmte van de pomp gaat eerst door een
eerste-orde filter (start: 30 min voor radiatoren; fase 6 leert de echte
vertraging), omdat die later in de kamer aankomt. Leren pauzeert als de CV-ketel kan bijspringen (relaisuitgang
van de pomp, of — als die niet leesbaar is — buiten kouder dan P22), bij
ontdooien, in tapwater-/koelmodus en bij gaten in de data.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .energy import EnergyTracker

_LOGGER = logging.getLogger(__name__)

MODES = ["Uit", "Meekijken", "Actief"]
MODE_OFF, MODE_ADVICE, MODE_ACTIVE = MODES

CYCLE_S = 300                 # regelcyclus (5 min), zoals HHI
WINDOW_S = 3600               # één leer-meetpunt per uur
MAX_GAP_S = 300               # groter gat = venster ongeldig
EMITTER_TAU_S = 1800          # vertraging radiatoren (HHI: 30 min)
RLS_LAMBDA = 0.999
RLS_MAX_TRACE = 10.0
MIN_SAMPLES = 48              # ±2 dagen bruikbare uren
MAX_INDOOR_RATE = 2.0         # K/h — meer is geen gebouwgedrag

I_MAX = 6.0
U_MAX = 8.0
INTEGRATION_THRESHOLD = 0.1   # °C
FLOW_LAG_THRESHOLD = 1.0      # °C: setpoint wijkt af van advies → niet integreren
EFFICIENCY_BAND = 0.2         # °C: binnen deze marge naar beneden afronden
COAST_STEP = 1.5              # °C per cyclus omlaag bij afremmen
COAST_MAX_CYCLES = 24         # 2 uur, daarna weer gewoon regelen
PREHEAT_MAX_H = 8.0
# Na een wijziging van de gewenste temperatuur (bijv. thermostaat lager/hoger
# gezet): geen I-deel opbouwen tijdens de inhaalslag, tot het binnen weer
# binnen deze marge zit of de maximale duur voorbij is.
TARGET_STEP = 0.4             # °C
RECOVERY_BAND = 0.2           # °C
RECOVERY_MAX_S = 8 * 3600
PREHEAT_FALLBACK_H_PER_K = 1.0
COP_OPT_MAX_ERROR = 0.2       # °C: alleen optimaliseren als het binnen (bijna) warm genoeg is
DEFAULT_MAX_HEAT_KW = 5.0

HEATING_MODES = {"Heating", "Hot Water + Heating"}
LEARNING_MODES = HEATING_MODES | {None}
BOILER_BITS = ("Output: AC eheating", "Output: AHS signal output", "Output: Heating heat source pump")

TIME_KEYS = ("start", "start_time", "starts_at", "from", "time", "datetime", "date",
             "readingDate", "hour", "timestamp")
PRICE_KEYS = ("value", "price", "total", "all_in", "allin", "price_incl", "price_eur",
              "prijs", "energy_price", "price_ct")


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


# ─────────────────────────────────────────────────────────────────────────
# Gebouwmodel
# ─────────────────────────────────────────────────────────────────────────
class BuildingModel:
    """RLS-schatter voor θ = [1/C, UA/C, g/C, P_int/C]."""

    def __init__(self) -> None:
        # Startwaarden: C = 10 kWh/K, UA = 0,25 kW/K, geen zon, 0,3 kW intern
        self.theta = [0.1, 0.025, 0.0, 0.03]
        self.P = [[0.01 if i == j else 0.0 for j in range(4)] for i in range(4)]
        self.samples = 0

    def to_dict(self) -> dict:
        return {"theta": self.theta, "P": self.P, "samples": self.samples}

    def from_dict(self, raw: dict) -> None:
        theta, p = raw.get("theta"), raw.get("P")
        if isinstance(theta, list) and len(theta) == 4 and isinstance(p, list) and len(p) == 4:
            self.theta = [float(v) for v in theta]
            self.P = [[float(v) for v in row] for row in p]
            self.samples = int(raw.get("samples", 0))

    def update(self, x: list[float], y: float) -> float:
        px = [sum(self.P[i][j] * x[j] for j in range(4)) for i in range(4)]
        denom = RLS_LAMBDA + sum(x[i] * px[i] for i in range(4))
        k = [v / denom for v in px]
        err = y - sum(x[i] * self.theta[i] for i in range(4))
        self.theta = [self.theta[i] + k[i] * err for i in range(4)]
        xp = [sum(x[i] * self.P[i][j] for i in range(4)) for j in range(4)]
        self.P = [[(self.P[i][j] - k[i] * xp[j]) / RLS_LAMBDA for j in range(4)] for i in range(4)]
        # Tegen 'opblazen' van P als de data weinig variatie heeft
        trace = sum(self.P[i][i] for i in range(4))
        if trace > RLS_MAX_TRACE:
            f = RLS_MAX_TRACE / trace
            self.P = [[v * f for v in row] for row in self.P]
        self.samples += 1
        return err

    @property
    def params(self) -> dict | None:
        a, b, c, d = self.theta
        if a <= 0 or b <= 0:
            return None
        cap = 1 / a
        ua = b / a
        return {"C": cap, "UA": ua, "tau": cap / ua, "g": c / a, "pint": d / a}

    @property
    def plausible(self) -> bool:
        p = self.params
        return bool(p) and 1 <= p["C"] <= 200 and 0.02 <= p["UA"] <= 2 and 2 <= p["tau"] <= 300

    @property
    def ready(self) -> bool:
        return self.samples >= MIN_SAMPLES and self.plausible


def _slope_per_hour(points: list[tuple[float, float]]) -> float | None:
    """Kleinste-kwadratenhelling van (tijd [s], waarde) in eenheid per uur."""
    n = len(points)
    if n < 3:
        return None
    mt = sum(t for t, _ in points) / n
    mv = sum(v for _, v in points) / n
    den = sum((t - mt) ** 2 for t, _ in points)
    if den == 0:
        return None
    return sum((t - mt) * (v - mv) for t, v in points) / den * 3600


# ─────────────────────────────────────────────────────────────────────────
# Prijzen
# ─────────────────────────────────────────────────────────────────────────
def _as_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        dt = dt_util.parse_datetime(value)
    else:
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_util.get_default_time_zone())
    return dt_util.as_local(dt)


def _as_price(value) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) else None


def parse_prices(attributes: dict) -> list[tuple[datetime, float]]:
    """Haal (begintijd, prijs) uit de attributen van een willekeurige prijssensor.

    Herkent lijsten met dicts (bijv. Nord Pool 'raw_today'/'raw_tomorrow':
    {"start": …, "value": …}) en dicts van tijd → prijs.
    """
    found: dict[datetime, float] = {}
    for value in attributes.values():
        if isinstance(value, list):
            for item in value:
                if not isinstance(item, dict):
                    continue
                t = next((_as_dt(item[k]) for k in TIME_KEYS if k in item), None)
                p = next((_as_price(item[k]) for k in PRICE_KEYS if k in item), None)
                if t is not None and p is not None:
                    found[t] = p
        elif isinstance(value, dict):
            for key, raw in value.items():
                t, p = _as_dt(key), _as_price(raw)
                if t is not None and p is not None:
                    found[t] = p
    return sorted(found.items())


# ─────────────────────────────────────────────────────────────────────────
# Adaptieve regeling
# ─────────────────────────────────────────────────────────────────────────
class Adaptive:
    def __init__(self, hass, controls, entry_id: str) -> None:
        self.hass = hass
        self.controls = controls
        self._store = Store(hass, 1, f"next_heatpump_homey.adaptive.{entry_id}")
        self.model = BuildingModel()
        self.integral = 0.0
        self.last_rec: int | None = None
        self.coast_cycles = 0
        self._last_target: float | None = None
        self._recovery_until: float | None = None
        self.heat_hist: list[float] = []        # uurgemiddelden warmte [kW], max 14 dagen
        self.price_entity: str | None = None
        self.solar_entity: str | None = None
        self._window: dict | None = None
        self._p_filt: float | None = None
        self._p_cand: dict[int, float] = {}   # fase 6: filter per kandidaat-vertraging (min)
        self._last_ts: float | None = None
        self._last_cycle = 0.0
        self.info: dict = {"status": "nog geen data"}
        self.model_info: dict = {}

    # ── opslag ──
    async def async_load(self) -> None:
        raw = await self._store.async_load() or {}
        self.model.from_dict(raw.get("model", {}))
        self.integral = float(raw.get("integral", 0.0))
        self.last_rec = raw.get("last_rec")
        self.heat_hist = [float(v) for v in raw.get("heat_hist", [])][-336:]
        self._update_model_info()

    def _data(self) -> dict:
        return {"model": self.model.to_dict(), "integral": self.integral,
                "last_rec": self.last_rec, "heat_hist": self.heat_hist}

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 60)

    async def async_save(self) -> None:
        await self._store.async_save(self._data())

    def reset_model(self) -> None:
        self.model = BuildingModel()
        self.heat_hist = []
        self._window = None
        self._update_model_info()
        self._save()

    # ── invoer ──
    def _solar_kw(self) -> float:
        """Zonmaat voor het gebouwmodel (eenheid doet er niet toe: het model leert de factor).

        1. Opwekvermogen van zonnepanelen (als ingesteld) — goed bruikbaar als
           de panelen in de buurt liggen, ook al zitten ze niet op dit huis.
        2. Anders een schatting uit de zonnestand (sun.sun) en de bewolking van
           de weer-entiteit (Kasten-Czeplak), schaal 0–1.
        """
        if not self.solar_entity:
            return self._solar_estimate()
        state = self.hass.states.get(self.solar_entity)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
            return 0.0
        try:
            value = float(state.state)
        except ValueError:
            return 0.0
        unit = state.attributes.get("unit_of_measurement")
        return max(0.0, value / 1000 if unit == "W" else value)

    def _solar_estimate(self) -> float:
        sun = self.hass.states.get("sun.sun")
        if sun is None:
            return 0.0
        try:
            elevation = float(sun.attributes.get("elevation", 0))
        except (TypeError, ValueError):
            return 0.0
        if elevation <= 0:
            return 0.0
        clear = math.sin(math.radians(elevation))
        weather = self.hass.states.get(self.controls.weather_entity) if self.controls.weather_entity else None
        cloud = None
        if weather is not None:
            try:
                cloud = float(weather.attributes.get("cloud_coverage"))
            except (TypeError, ValueError):
                cloud = None
        if cloud is None:
            return clear * 0.5          # geen bewolkingsdata: half-bewolkt aannemen
        return clear * (1 - 0.75 * (cloud / 100) ** 3.4)

    def thermostat(self) -> tuple[float | None, bool | None]:
        """(setpoint, vraagt warmte) van de kamerthermostaat, als dat een climate-entiteit is."""
        entity = self.controls.room_entity
        if not entity or not entity.startswith("climate."):
            return None, None
        state = self.hass.states.get(entity)
        if state is None:
            return None, None
        try:
            setpoint = float(state.attributes.get("temperature"))
        except (TypeError, ValueError):
            setpoint = None
        action = state.attributes.get("hvac_action")
        demand = None if action is None else action in ("heating", "preheating")
        if state.state == "off":
            demand = False
        return setpoint, demand

    @staticmethod
    def boiler_active(data: dict) -> tuple[bool, str]:
        """Kan de CV-ketel nu warmte leveren?

        Voorkeur: de relaisuitgang van de pomp die de ketel/bijverwarming
        aanstuurt. Is die niet leesbaar, dan: buiten kouder dan P22
        (vrijgavetemperatuur bijverwarming) = 'mogelijk actief'.
        """
        bits = [data.get(name) for name in BOILER_BITS]
        known = [b for b in bits if b is not None]
        if known:
            return any(known), "relaisuitgang pomp"
        ambient = data.get("Ambient Temp. T1")
        p22 = data.get("Electric Heater Allow Start Temp.")
        if ambient is not None and p22 is not None:
            return ambient < p22, "buitentemperatuur onder P22"
        return False, "onbekend"

    # ── hoofdroutine (elke pollcyclus) ──
    def process(self, data: dict, now: datetime, curve_info: dict) -> dict:
        ts = now.timestamp()
        indoor = self.controls._room_temperature()
        outdoor = data.get("Ambient Temp. T1")
        boiler, boiler_source = self.boiler_active(data)
        data["Boiler Possibly Active"] = boiler
        data["Boiler Detection"] = boiler_source

        heat = EnergyTracker.thermal_kw(data)
        if heat is not None:
            if (data.get("Compressor Running Frequency") or 0) <= 0:
                heat = 0.0
            heat = max(heat, 0.0) if not data.get("Running Status: System Frosting") else heat
        self._learn(ts, data, indoor, outdoor, heat, boiler)

        if (ts - self._last_cycle >= CYCLE_S or not self.info.get("recommendation")
                or self.info.get("mode") != self.controls.settings.get("adaptive_mode")):
            self._last_cycle = ts
            self.info = self._control(now, data, indoor, curve_info)
        return self.info

    # ── leren ──
    def _learn(self, ts, data, indoor, outdoor, heat, boiler) -> None:
        gap = self._last_ts is not None and ts - self._last_ts > MAX_GAP_S
        learning = getattr(self.controls, "learning", None)
        tau_s = learning.delay_s if learning is not None else EMITTER_TAU_S
        if heat is not None:
            dt = ts - (self._last_ts or ts)
            if self._p_filt is None or gap:
                self._p_filt = heat
            else:
                self._p_filt += (heat - self._p_filt) * (min(1.0, dt / tau_s) if tau_s > 0 else 1.0)
            if learning is not None:
                from .learning import DELAY_CANDIDATES_MIN  # noqa: PLC0415
                for cand in DELAY_CANDIDATES_MIN:
                    prev = self._p_cand.get(cand)
                    if prev is None or gap or cand == 0:
                        self._p_cand[cand] = heat
                    else:
                        self._p_cand[cand] = prev + (heat - prev) * min(1.0, dt / (cand * 60))
        self._last_ts = ts

        valid = (
            indoor is not None and outdoor is not None and self._p_filt is not None
            and not boiler
            and not data.get("Running Status: System Frosting")
            and data.get("Mode") in LEARNING_MODES
        )
        w = self._window
        if w is not None and ts - w["start"] >= WINDOW_S and not gap:
            self._finish_window(w)
            w = None
        if w is None or gap:
            w = self._window = {"start": ts, "pts": [], "valid": True, "reason": None}
        if not valid:
            w["valid"] = False
            w["reason"] = ("CV-ketel mogelijk actief" if boiler else
                           "ontdooien" if data.get("Running Status: System Frosting") else
                           "geen binnentemperatuur" if indoor is None else
                           f"modus {data.get('Mode')}" if data.get("Mode") not in LEARNING_MODES else
                           "ontbrekende data")
            return
        w["pts"].append((ts, float(indoor), float(outdoor), self._p_filt, self._solar_kw(), heat or 0.0,
                         dict(self._p_cand)))

    def _finish_window(self, w: dict) -> None:
        pts = w["pts"]
        if not w["valid"]:
            self.model_info["last_skip"] = w["reason"]
            return
        if len(pts) < 10 or pts[-1][0] - pts[0][0] < 0.8 * WINDOW_S:
            self.model_info["last_skip"] = "te weinig metingen in het uur"
            return
        y = _slope_per_hour([(p[0], p[1]) for p in pts])
        if y is None or abs(y) > MAX_INDOOR_RATE:
            self.model_info["last_skip"] = "onrealistische binnentemperatuur-verandering"
            return
        n = len(pts)
        x = [
            sum(p[3] for p in pts) / n,                 # gefilterde warmte [kW]
            sum(p[2] - p[1] for p in pts) / n,          # T_buiten − T_binnen [K]
            sum(p[4] for p in pts) / n,                 # zon [kW]
            1.0,
        ]
        self.model.update(x, y)
        learning = getattr(self.controls, "learning", None)
        cands = [p[6] for p in pts if len(p) > 6 and p[6]]
        if learning is not None and len(cands) == n:
            filtered = {c: sum(d.get(c, 0.0) for d in cands) / n for c in cands[0]}
            learning.add_delay_row(filtered, x[1], x[2], y)
        self.heat_hist = (self.heat_hist + [sum(p[5] for p in pts) / n])[-336:]
        self.model_info["last_skip"] = None
        self._update_model_info()
        self._save()

    def _update_model_info(self) -> None:
        p = self.model.params
        self.model_info.update({
            "samples": self.model.samples,
            "samples_needed": MIN_SAMPLES,
            "ready": self.model.ready,
            "plausible": self.model.plausible,
            "time_constant_h": round(p["tau"], 1) if p else None,
            "heat_capacity_kwh_per_k": round(p["C"], 1) if p else None,
            "heat_loss_w_per_k": round(p["UA"] * 1000) if p else None,
            "solar_gain_factor": round(p["g"], 2) if p else None,
            "internal_gain_kw": round(p["pint"], 2) if p else None,
            "max_heat_kw": round(self.max_heat_kw(), 1),
        })

    def max_heat_kw(self) -> float:
        hist = sorted(self.heat_hist)
        if len(hist) < 24:
            return DEFAULT_MAX_HEAT_KW
        return max(1.0, hist[int(0.9 * (len(hist) - 1))])

    # ── voorverwarmen ──
    def preheat_hours(self, indoor: float | None, target: float, outdoor: float | None) -> float | None:
        if indoor is None:
            return None
        if indoor >= target:
            return 0.0
        p = self.model.params if self.model.ready else None
        if p and outdoor is not None:
            t_eq = outdoor + (self.max_heat_kw() + p["pint"]) / p["UA"]
            if t_eq <= target:
                return PREHEAT_MAX_H
            hours = p["tau"] * math.log((t_eq - indoor) / (t_eq - target))
        else:
            hours = (target - indoor) * PREHEAT_FALLBACK_H_PER_K
        return _clamp(hours, 0.0, PREHEAT_MAX_H)

    def _target(self, now: datetime, indoor, outdoor) -> tuple[float, bool, float | None]:
        from .controls import _parse_time, in_window  # noqa: PLC0415 (circulaire import)

        s = self.controls.settings
        if s.get("follow_thermostat"):
            setpoint, _demand = self.thermostat()
            if setpoint is not None:
                # De thermostaat (bijv. EMOS) heeft zijn eigen programma en
                # schakelt de pomp zelf: geen eigen schema of voorverwarmen.
                return setpoint, False, None
        comfort = float(s.get("room_target"))
        setback = float(s.get("setback_temp"))
        start, end = _parse_time(s.get("comfort_start")), _parse_time(s.get("comfort_end"))
        if setback >= comfort or in_window(now, start, end):
            return comfort, False, None
        nxt = now.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        hours_left = (nxt - now).total_seconds() / 3600
        duration = self.preheat_hours(indoor, comfort, outdoor)
        if duration is not None and indoor is not None and indoor < comfort and hours_left <= duration:
            return comfort, True, duration
        return setback, False, duration

    # ── prijs ──
    def _price_offset(self, now: datetime) -> tuple[float, dict]:
        s = self.controls.settings
        if not s.get("price_enabled") or not self.price_entity:
            return 0.0, {}
        state = self.hass.states.get(self.price_entity)
        if state is None:
            return 0.0, {"price_status": "prijssensor niet gevonden"}
        prices = parse_prices(dict(state.attributes))
        current = None
        for start, price in prices:
            if start <= now:
                current = price
        if current is None:
            current = _as_price(state.state)
        horizon = [p for t, p in prices if now - timedelta(hours=1) <= t <= now + timedelta(hours=24)]
        if current is None or len(horizon) < 6:
            return 0.0, {"price_status": "geen prijslijst herkend in de attributen"}
        rank = sum(1 for p in horizon if p < current) / len(horizon)
        frac = float(s.get("price_fraction")) / 100
        if rank < frac:
            offset = float(s.get("price_boost"))
        elif rank >= 1 - frac:
            offset = -float(s.get("price_reduce"))
        else:
            offset = 0.0
        return offset, {"price_status": "ok", "price_now": current,
                        "price_rank_pct": round(rank * 100), "price_points": len(horizon)}

    def _pump_stopped_by_thermostat(self, data: dict) -> bool:
        """Staat de pomp stil omdat de kamerthermostaat geen warmte vraagt?

        Dan heeft bijregelen geen zin (de aanvoer doet er even niet toe) en
        zou het I-deel alleen maar weglopen.
        """
        _setpoint, demand = self.thermostat()
        if demand is not None:
            return not demand
        return bool(
            (data.get("Compressor Running Frequency") or 0) <= 0
            and (data.get("Running Status: Unit Waiting for Operation")
                 or data.get("Running Status: Shutdown after Reaching Temp."))
        )

    # ── regelaar ──
    def _control(self, now: datetime, data: dict, indoor, curve_info: dict) -> dict:
        s = self.controls.settings
        mode = s.get("adaptive_mode")
        outdoor = data.get("Ambient Temp. T1")
        target, preheat, preheat_h = self._target(now, indoor, outdoor)
        price_offset, price_info = self._price_offset(now)
        target_final = target + price_offset
        info = {"mode": mode, "target_indoor": round(target_final, 2), "indoor": indoor,
                "preheat": preheat, "preheat_hours": round(preheat_h, 2) if preheat_h is not None else None,
                "price_offset": price_offset, **price_info}

        basis = curve_info.get("curve_value")
        if indoor is None:
            return {**info, "status": "geen binnentemperatuur (kies een sensor in de opties)",
                    "recommendation": None}
        if basis is None:
            return {**info, "status": curve_info.get("reason", "geen stooklijnwaarde"),
                    "recommendation": None}

        from .controls import SETPOINT_RANGE  # noqa: PLC0415

        lo = max(SETPOINT_RANGE[0], float(s.get("curve_min")))
        hi = min(SETPOINT_RANGE[1], float(s.get("curve_max")))
        error = target_final - float(indoor)
        kp = float(s.get("pi_kp"))
        ki = kp / max(1.0, float(s.get("pi_ti")) * 3600 / CYCLE_S)
        current = data.get("Temp. Set Heating")

        # Inhaalslag na een gewijzigde gewenste temperatuur
        ts = now.timestamp()
        if self._last_target is not None and abs(target_final - self._last_target) >= TARGET_STEP:
            self._recovery_until = ts + RECOVERY_MAX_S
        self._last_target = target_final
        if self._recovery_until is not None and (abs(error) <= RECOVERY_BAND or ts >= self._recovery_until):
            self._recovery_until = None
        recovering = self._recovery_until is not None

        threshold = float(s.get("coast_threshold") or 0)
        coast = threshold > 0 and error < -threshold
        self.coast_cycles = self.coast_cycles + 1 if coast else 0
        if self.coast_cycles > COAST_MAX_CYCLES:
            coast = False

        pause = None
        if mode != MODE_ACTIVE:
            pause = "meekijken" if mode == MODE_ADVICE else "uit"
        elif data.get("ON/OFF") is False:
            pause = "pomp staat uit"
        elif s.get("pg_level"):
            pause = "fasebewaking actief"
        elif recovering:
            pause = "inhaalslag na gewijzigde temperatuur"
        elif coast:
            pause = "afremmen"
        elif data.get("Running Status: System Frosting"):
            pause = "ontdooien"
        elif data.get("Mode") not in HEATING_MODES:
            pause = f"modus {data.get('Mode')}"
        elif self._pump_stopped_by_thermostat(data):
            pause = "thermostaat heeft de pomp uitgezet"
        elif abs(error) <= INTEGRATION_THRESHOLD:
            pause = "binnen marge"
        elif (current is not None and self.last_rec is not None
              and abs(current - self.last_rec) > FLOW_LAG_THRESHOLD):
            pause = "setpoint wijkt af van advies"
        elif self.last_rec is not None and ((self.last_rec >= hi and error > 0) or (self.last_rec <= lo and error < 0)):
            pause = "op grens"
        if pause is None:
            self.integral = _clamp(self.integral + ki * error, -I_MAX, I_MAX)

        if mode == MODE_OFF:
            # 'Uit' wist het opgebouwde I-deel: zo begin je na het weer
            # aanzetten opnieuw (bijv. na een periode met de pomp uit).
            self.integral = 0.0
        p_term = kp * error
        u = _clamp(p_term + self.integral, -U_MAX, U_MAX)
        raw = float(basis) + u
        if coast:
            ref = self.last_rec if self.last_rec is not None else current
            if ref is not None:
                raw = min(raw, ref - COAST_STEP)
        raw = _clamp(raw, lo, hi)
        rec = math.floor(raw) if abs(error) <= EFFICIENCY_BAND else math.floor(raw + 0.5)
        rec = int(_clamp(rec, lo, hi))
        cop_note = None
        learning = getattr(self.controls, "learning", None)
        if (learning is not None and s.get("cop_optimize") and not preheat
                and error <= COP_OPT_MAX_ERROR and not data.get("Running Status: System Frosting")):
            # Fase 6: lagere aanvoer als die hier eerder ook comfortabel was
            capped, cop_note = learning.cop_cap(outdoor, rec)
            rec = int(_clamp(capped, lo, hi))
        self.last_rec = rec
        self._save()

        if mode == MODE_OFF:
            status = "uit (gebouwmodel leert wel)"
        elif mode == MODE_ADVICE:
            status = "meekijken — schrijft niets"
        elif data.get("Mode") not in HEATING_MODES:
            status = f"wacht (modus {data.get('Mode')})"
        else:
            status = "actief"
        if coast:
            status += ", afremmen (te warm)"
        if preheat:
            status += ", voorverwarmen"
        return {**info, "status": status, "recommendation": rec, "basis": round(float(basis), 1),
                "error": round(error, 2), "p_term": round(p_term, 2), "i_term": round(self.integral, 2),
                "integral_paused": pause, "cop_optimization": cop_note}
