"""Homey-port fase 6: weersverwachting, lerende COP, radiatorvertraging,
ontdooien leren en gebouwinzichten.

Eigen Python-implementatie, geïnspireerd op de Homey-app van HHI
(org.hhi.adlar-heatpump): dezelfde ideeën, eigen code.

* Weersverwachting — Open-Meteo (gratis, geen sleutel), 48 uur vooruit:
  temperatuur, luchtvochtigheid, wind en bewolking. Gebruikt voor
  'vooruitkijken' in de stooklijn, de windcorrectie (als er geen
  weer-entiteit is), het weeradvies en de ontdooiverwachting.
* Lerende COP — energiegewogen COP per buitentemperatuur (2 °C) en
  aanvoertemperatuur (1 °C). Geeft per buitentemperatuur de laagste aanvoer
  waarbij het binnen nog comfortabel bleef, en hoeveel procent elke graad
  lagere aanvoer scheelt.
* Radiatorvertraging — de tijd tussen warmte bij de pomp en warmte in de
  kamer. Per kandidaat (0–180 min) een eigen filter; elke dag wordt het
  gebouwmodel per kandidaat met kleinste kwadraten gepast. De kortste
  vertraging die (binnen 5 %) even goed past, wint.
* Ontdooien leren — ontdooiingen per draaiuur en duur, per
  buitentemperatuur (2 °C) en luchtvochtigheid (droog/vochtig/nat).
  Zonder genoeg eigen metingen een vaste vuistregel.
* Gebouwinzichten — adviezen uit het gebouwmodel (isolatie, opwarmtijd,
  warmtebuffer/nachtverlaging, zon) en uit de lerende COP.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_INTERVAL_S = 3600
FORECAST_RETRY_S = 600
FORECAST_HOURS = 48

# Lerende COP
COP_OUT_BUCKET = 2.0          # °C
COP_MIN_ELEC_KWH = 0.3        # minimaal per cel voor een betrouwbare COP
COP_DECAY_PER_DAY = 0.99      # oude metingen tellen steeds minder (halfwaarde ±70 dagen)
COP_STEADY_S = 600            # compressor minstens 10 min aan
COP_COMFORT_MARGIN = 0.3      # °C onder het doel telt nog als comfortabel
COP_COMFORT_SHARE = 0.9       # zo vaak moet het comfortabel zijn geweest
COP_MAX_LOWER = 2             # optimaliseren verlaagt hooguit zoveel °C

# Radiatorvertraging
DELAY_CANDIDATES_MIN = (0, 15, 30, 45, 60, 90, 120, 180)
DELAY_DEFAULT_MIN = 30
DELAY_MIN_ROWS = 72           # ±3 dagen bruikbare uren
DELAY_MAX_ROWS = 336          # 14 dagen
DELAY_FIT_EVERY = 24          # elke 24 nieuwe uren opnieuw passen
DELAY_TOLERANCE = 0.05        # 5 % slechter dan de beste telt als 'even goed'

# Ontdooien
DEFROST_OUT_BUCKET = 2.0
DEFROST_MIN_RUN_H = 3.0       # draaiuren per bak voordat de eigen meting telt
HUMIDITY_CLASSES = ((70, "droog"), (85, "vochtig"), (101, "nat"))

# Gebouwinzichten
DEGREE_HOURS_NL = 2800 * 24   # graaddagen (basis 18 °C) × 24
UA_HIGH_W_PER_K = 300
TAU_SHORT_H = 15
TAU_LONG_H = 50


def _bucket(value: float, size: float) -> float:
    return round(round(value / size) * size, 1)


def _humidity_class(rh: float | None) -> str:
    if rh is None:
        return "vochtig"
    for limit, name in HUMIDITY_CLASSES:
        if rh < limit:
            return name
    return "nat"


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gauss-eliminatie met pivotering (klein stelsel, zonder numpy)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                m[r] = [m[r][k] - f * m[col][k] for k in range(n + 1)]
    return [m[i][n] / m[i][i] for i in range(n)]


def least_squares(rows: list[tuple[list[float], float]]) -> tuple[list[float], float] | None:
    """Kleinste kwadraten: (coëfficiënten, som van de kwadraten van de fout)."""
    if not rows:
        return None
    k = len(rows[0][0])
    ata = [[sum(x[i] * x[j] for x, _ in rows) for j in range(k)] for i in range(k)]
    for i in range(k):
        ata[i][i] += 1e-9
    atb = [sum(x[i] * y for x, y in rows) for i in range(k)]
    coef = _solve(ata, atb)
    if coef is None:
        return None
    sse = sum((y - sum(c * v for c, v in zip(coef, x))) ** 2 for x, y in rows)
    return coef, sse


def static_defrost_penalty(outdoor: float | None, rh: float | None) -> float:
    """Vuistregel: deel van de warmte dat verloren gaat aan ontdooien.

    Het meest rond 0 tot +5 °C bij vochtig weer; onder −10 °C is de lucht
    droog en boven +7 °C vriest de verdamper niet dicht.
    """
    if outdoor is None or outdoor > 7 or outdoor < -15:
        return 0.0
    peak = max(0.0, 1 - abs(outdoor - 2) / 9)
    wet = 0.4 if rh is None else max(0.0, min(1.0, (rh - 60) / 35))
    return round(0.15 * peak * wet, 3)


# ─────────────────────────────────────────────────────────────────────────
class Learning:
    def __init__(self, hass, controls, entry_id: str) -> None:
        self.hass = hass
        self.controls = controls
        self._store = Store(hass, 1, f"next_heatpump_homey.learning.{entry_id}")
        # weersverwachting
        self.forecast: list[dict] = []
        self.forecast_time: float | None = None
        self.forecast_error: str | None = None
        self._forecast_next = 0.0
        self._forecast_busy = False
        # lerende COP: "buiten|aanvoer" → [warmte kWh, stroom kWh, minuten, comfortabele minuten, minuten met kamer]
        self.cop_cells: dict[str, list[float]] = {}
        self._cop_decay_day: str | None = None
        self._run_since: float | None = None
        self._last_ts: float | None = None
        # radiatorvertraging
        self.delay_min = DELAY_DEFAULT_MIN
        self.delay_rows: list[dict] = []
        self.delay_fit: dict = {}
        self._rows_since_fit = 0
        # ontdooien: "buiten|klasse" → [ontdooiingen, ontdooiminuten, draaiminuten]
        self.defrost: dict[str, list[float]] = {}
        self._defrost_start: float | None = None
        self._defrost_cell: str | None = None
        # uitkomsten voor sensoren
        self.forecast_info: dict = {}
        self.advice: dict = {"status": "nog geen verwachting"}
        self.cop_info: dict = {}
        self.defrost_info: dict = {}
        self.insights: list[dict] = []

    # ── opslag ──
    async def async_load(self) -> None:
        raw = await self._store.async_load() or {}
        self.cop_cells = {k: [float(v) for v in vals] for k, vals in (raw.get("cop_cells") or {}).items()}
        self._cop_decay_day = raw.get("cop_decay_day")
        self.delay_min = int(raw.get("delay_min", DELAY_DEFAULT_MIN))
        if self.delay_min not in DELAY_CANDIDATES_MIN:
            self.delay_min = DELAY_DEFAULT_MIN
        self.delay_rows = list(raw.get("delay_rows") or [])[-DELAY_MAX_ROWS:]
        self.delay_fit = dict(raw.get("delay_fit") or {})
        self.defrost = {k: [float(v) for v in vals] for k, vals in (raw.get("defrost") or {}).items()}

    def _data(self) -> dict:
        return {"cop_cells": self.cop_cells, "cop_decay_day": self._cop_decay_day,
                "delay_min": self.delay_min, "delay_rows": self.delay_rows,
                "delay_fit": self.delay_fit, "defrost": self.defrost}

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 120)

    async def async_save(self) -> None:
        await self._store.async_save(self._data())

    def reset(self) -> None:
        self.cop_cells, self.defrost, self.delay_rows, self.delay_fit = {}, {}, [], {}
        self.delay_min = DELAY_DEFAULT_MIN
        self._save()

    # ── weersverwachting ──
    def _location(self) -> tuple[float, float] | None:
        lat = getattr(self.hass.config, "latitude", None)
        lon = getattr(self.hass.config, "longitude", None)
        if lat is None or lon is None or (lat == 0 and lon == 0):
            return None
        return float(lat), float(lon)

    def maybe_fetch_forecast(self, ts: float) -> None:
        if self._forecast_busy or ts < self._forecast_next or self._location() is None:
            return
        self._forecast_busy = True
        self.hass.async_create_task(self._fetch_forecast(ts))

    async def _fetch_forecast(self, ts: float) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession  # noqa: PLC0415

        lat, lon = self._location()
        params = {
            "latitude": f"{lat:.3f}", "longitude": f"{lon:.3f}",
            "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,cloud_cover",
            "forecast_days": "3", "timezone": "UTC", "wind_speed_unit": "kmh",
        }
        try:
            session = async_get_clientsession(self.hass)
            import aiohttp  # noqa: PLC0415

            async with session.get(FORECAST_URL, params=params,
                                   timeout=aiohttp.ClientTimeout(total=20)) as resp:
                resp.raise_for_status()
                self.set_forecast(await resp.json(), ts)
            self._forecast_next = ts + FORECAST_INTERVAL_S
        except Exception as err:  # noqa: BLE001 - geen verwachting is geen ramp
            self.forecast_error = str(err) or type(err).__name__
            self._forecast_next = ts + FORECAST_RETRY_S
            _LOGGER.debug("Weersverwachting ophalen mislukt: %s", self.forecast_error)
        finally:
            self._forecast_busy = False

    def set_forecast(self, payload: dict, ts: float | None = None) -> None:
        """Open-Meteo-antwoord → lijst van uren vanaf nu."""
        hourly = payload.get("hourly") or {}
        now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
        rows = []
        for i, t in enumerate(hourly.get("time") or []):
            try:
                when = datetime.fromisoformat(t).replace(tzinfo=dt_util.utcnow().tzinfo)
            except (TypeError, ValueError):
                continue
            if when < now:
                continue
            def val(key):
                seq = hourly.get(key) or []
                return seq[i] if i < len(seq) else None
            rows.append({"time": when.isoformat(), "temperature": val("temperature_2m"),
                         "humidity": val("relative_humidity_2m"), "wind": val("wind_speed_10m"),
                         "clouds": val("cloud_cover")})
        self.forecast = rows[:FORECAST_HOURS]
        self.forecast_time = ts or dt_util.utcnow().timestamp()
        self.forecast_error = None

    def forecast_hours(self, hours: int) -> list[dict]:
        return [r for r in self.forecast[:hours] if isinstance(r.get("temperature"), (int, float))]

    def forecast_now(self) -> dict | None:
        rows = self.forecast_hours(1)
        return rows[0] if rows else None

    def forecast_outdoor(self, hours: int) -> float | None:
        rows = self.forecast_hours(hours)
        if not rows:
            return None
        return sum(r["temperature"] for r in rows) / len(rows)

    # ── hoofdroutine (elke pollcyclus, vóór de stooklijn) ──
    def process(self, data: dict, now: datetime, indoor: float | None, target: float | None) -> None:
        ts = now.timestamp()
        self.maybe_fetch_forecast(ts)
        dt = None if self._last_ts is None else ts - self._last_ts
        self._last_ts = ts
        running = (data.get("Compressor Running Frequency") or 0) > 0
        defrosting = bool(data.get("Running Status: System Frosting"))
        if running and not defrosting:
            if self._run_since is None:
                self._run_since = ts
        elif not running:
            self._run_since = None
        if dt is not None and 0 < dt <= 600:
            self._learn_cop(data, now, dt, indoor, target, running, defrosting)
            self._learn_defrost(data, ts, dt, running, defrosting)
        self._update_info(data, indoor, target)

    # ── lerende COP ──
    def _learn_cop(self, data, now, dt, indoor, target, running, defrosting) -> None:
        from .adaptive import Adaptive  # noqa: PLC0415
        from .energy import EnergyTracker  # noqa: PLC0415

        day = now.strftime("%Y-%m-%d")
        if self._cop_decay_day != day:
            if self._cop_decay_day is not None:
                for cell in self.cop_cells.values():
                    for i in range(len(cell)):
                        cell[i] *= COP_DECAY_PER_DAY
            self._cop_decay_day = day
        steady = self._run_since is not None and now.timestamp() - self._run_since >= COP_STEADY_S
        if not (running and steady and not defrosting):
            return
        if data.get("Mode") not in ("Heating", "Hot Water + Heating") or Adaptive.boiler_active(data)[0]:
            return
        heat = EnergyTracker.thermal_kw(data)
        elec = data.get("Electrical Power Used")
        outdoor, supply = data.get("Ambient Temp. T1"), data.get("Water Outlet Temp. T7")
        if None in (heat, elec, outdoor, supply) or elec <= 0.1 or heat <= 0:
            return
        key = f"{_bucket(float(outdoor), COP_OUT_BUCKET)}|{int(round(float(supply)))}"
        cell = self.cop_cells.setdefault(key, [0.0, 0.0, 0.0, 0.0, 0.0])
        cell[0] += heat * dt / 3600
        cell[1] += elec * dt / 3600
        cell[2] += dt / 60
        if indoor is not None and target is not None:
            cell[4] += dt / 60
            if indoor >= target - COP_COMFORT_MARGIN:
                cell[3] += dt / 60
        self._save()

    def cop_table(self) -> dict[float, dict[int, dict]]:
        table: dict[float, dict[int, dict]] = {}
        for key, (heat, elec, minutes, comfy, with_room) in self.cop_cells.items():
            if elec < COP_MIN_ELEC_KWH:
                continue
            out_s, sup_s = key.split("|")
            table.setdefault(float(out_s), {})[int(sup_s)] = {
                "cop": round(heat / elec, 2), "hours": round(minutes / 60, 1),
                "comfort": round(comfy / with_room, 2) if with_room >= 30 else None,
            }
        return table

    def cop_at(self, outdoor: float | None) -> float | None:
        """Verwachte COP bij een buitentemperatuur (energiegewogen over alle aanvoeren)."""
        if outdoor is None:
            return None
        per_bucket: dict[float, list[float]] = {}
        for key, cell in self.cop_cells.items():
            b = float(key.split("|")[0])
            acc = per_bucket.setdefault(b, [0.0, 0.0])
            acc[0] += cell[0]
            acc[1] += cell[1]
        known = sorted((b, h / e) for b, (h, e) in per_bucket.items() if e >= COP_MIN_ELEC_KWH)
        if not known:
            return round(max(1.5, min(6.0, 3.0 + 0.08 * outdoor)), 2)   # vuistregel
        q = _bucket(outdoor, COP_OUT_BUCKET)
        for b, c in known:
            if b == q:
                return round(c, 2)
        if len(known) == 1:
            return round(known[0][1], 2)
        lower = [k for k in known if k[0] < outdoor]
        upper = [k for k in known if k[0] > outdoor]
        if lower and upper:
            (b1, c1), (b2, c2) = lower[-1], upper[0]
        elif lower:
            (b1, c1), (b2, c2) = lower[-2], lower[-1]
        else:
            (b1, c1), (b2, c2) = upper[0], upper[1]
        c = c1 + (c2 - c1) * (outdoor - b1) / (b2 - b1)
        return round(max(1.0, min(8.0, c)), 2)

    def cop_gain_per_degree(self) -> float | None:
        """Gemiddeld % betere COP per graad lagere aanvoer (binnen dezelfde buitentemperatuur)."""
        pairs = []
        for row in self.cop_table().values():
            sups = sorted(row)
            for a, b in zip(sups, sups[1:]):
                if b - a <= 5 and row[b]["cop"] > 0:
                    pairs.append((row[a]["cop"] / row[b]["cop"] - 1) / (b - a))
        if len(pairs) < 2:
            return None
        pairs.sort()
        return round(100 * pairs[len(pairs) // 2], 1)          # mediaan, in %

    def best_supply(self, outdoor: float | None) -> int | None:
        """Laagste aanvoer bij deze buitentemperatuur waarbij het binnen comfortabel bleef."""
        if outdoor is None:
            return None
        row = self.cop_table().get(_bucket(float(outdoor), COP_OUT_BUCKET)) or {}
        ok = [s for s, v in row.items() if v["comfort"] is not None and v["comfort"] >= COP_COMFORT_SHARE
              and v["hours"] >= 1]
        return min(ok) if ok else None

    def cop_cap(self, outdoor: float | None, recommendation: int) -> tuple[int, str | None]:
        """Optimaliseren: niet hoger dan de geleerde zuinigste comfortabele aanvoer (max 2 °C lager)."""
        best = self.best_supply(outdoor)
        if best is None or best >= recommendation:
            return recommendation, None
        new = max(best, recommendation - COP_MAX_LOWER)
        return new, f"COP-optimalisatie: {recommendation} → {new} °C"

    # ── radiatorvertraging ──
    @property
    def delay_s(self) -> float:
        return self.delay_min * 60

    def add_delay_row(self, filtered: dict[int, float], d_out_in: float, solar: float, y: float) -> None:
        """Eén bruikbaar uur uit het gebouwmodel: gefilterde warmte per kandidaat en de rest."""
        self.delay_rows.append({"p": {str(k): round(v, 4) for k, v in filtered.items()},
                                "dT": round(d_out_in, 3), "sun": round(solar, 3), "y": round(y, 4)})
        self.delay_rows = self.delay_rows[-DELAY_MAX_ROWS:]
        self._rows_since_fit += 1
        if self._rows_since_fit >= DELAY_FIT_EVERY or (len(self.delay_rows) == DELAY_MIN_ROWS):
            self._rows_since_fit = 0
            self.fit_delay()
        self._save()

    def fit_delay(self) -> None:
        if len(self.delay_rows) < DELAY_MIN_ROWS:
            self.delay_fit = {"status": f"leert ({len(self.delay_rows)}/{DELAY_MIN_ROWS} uur)"}
            return
        results = {}
        for cand in DELAY_CANDIDATES_MIN:
            rows = [([r["p"].get(str(cand), 0.0), r["dT"], r["sun"], 1.0], r["y"]) for r in self.delay_rows]
            fit = least_squares(rows)
            if fit is None:
                continue
            coef, sse = fit
            if coef[0] <= 0 or coef[1] <= 0:      # warmte moet opwarmen, kou moet afkoelen
                continue
            results[cand] = sse
        if not results:
            self.delay_fit = {"status": "geen bruikbare passing (te weinig variatie)"}
            return
        best = min(results.values())
        good = sorted(c for c, sse in results.items() if sse <= best * (1 + DELAY_TOLERANCE))
        old = self.delay_min
        if self.delay_min not in good:
            self.delay_min = good[0]
        self.delay_fit = {
            "status": "geleerd", "rows": len(self.delay_rows),
            "equally_good_min": good, "fit_quality": {str(k): round(v / best, 3) for k, v in sorted(results.items())},
        }
        if old != self.delay_min:
            _LOGGER.info("Radiatorvertraging bijgesteld: %s → %s min", old, self.delay_min)

    # ── ontdooien ──
    def _humidity_now(self) -> float | None:
        row = self.forecast_now()
        if row and isinstance(row.get("humidity"), (int, float)):
            return float(row["humidity"])
        entity = getattr(self.controls, "weather_entity", None)
        state = self.hass.states.get(entity) if entity else None
        try:
            return float(state.attributes.get("humidity")) if state else None
        except (TypeError, ValueError):
            return None

    def _defrost_key(self, outdoor: float, rh: float | None) -> str:
        return f"{_bucket(outdoor, DEFROST_OUT_BUCKET)}|{_humidity_class(rh)}"

    def _learn_defrost(self, data, ts, dt, running, defrosting) -> None:
        outdoor = data.get("Ambient Temp. T1")
        if outdoor is None:
            return
        key = self._defrost_key(float(outdoor), self._humidity_now())
        cell = self.defrost.setdefault(key, [0.0, 0.0, 0.0])
        if running or defrosting:
            cell[2] += dt / 60
        if defrosting and self._defrost_start is None:
            self._defrost_start, self._defrost_cell = ts, key
        elif not defrosting and self._defrost_start is not None:
            minutes = (ts - self._defrost_start) / 60
            if 0.5 <= minutes <= 30:
                start_cell = self.defrost.setdefault(self._defrost_cell or key, [0.0, 0.0, 0.0])
                start_cell[0] += 1
                start_cell[1] += minutes
                self._save()
            self._defrost_start = None

    def defrost_penalty(self, outdoor: float | None, rh: float | None) -> tuple[float, str]:
        """(deel van de warmte verloren aan ontdooien, bron)."""
        if outdoor is None:
            return 0.0, "onbekend"
        cell = self.defrost.get(self._defrost_key(float(outdoor), rh))
        if cell and cell[2] / 60 >= DEFROST_MIN_RUN_H:
            # Tijdens ontdooien levert de pomp niets en haalt hij warmte terug:
            # reken het verlies als 2× de ontdooitijd.
            share = min(0.4, 2 * cell[1] / cell[2]) if cell[2] else 0.0
            return round(share, 3), "geleerd"
        return static_defrost_penalty(outdoor, rh), "vuistregel"

    def defrosts_per_hour(self, outdoor: float, rh: float | None) -> float | None:
        cell = self.defrost.get(self._defrost_key(outdoor, rh))
        if cell and cell[2] / 60 >= DEFROST_MIN_RUN_H:
            return cell[0] / (cell[2] / 60)
        return None

    # ── uitkomsten ──
    def _update_info(self, data: dict, indoor, target) -> None:
        outdoor = data.get("Ambient Temp. T1")
        rows = self.forecast_hours(24)
        temps = [r["temperature"] for r in rows]
        self.forecast_info = {
            "min_24h": min(temps) if temps else None, "max_24h": max(temps) if temps else None,
            "avg_6h": round(self.forecast_outdoor(6), 1) if self.forecast_outdoor(6) is not None else None,
            "updated": dt_util.as_local(dt_util.utc_from_timestamp(self.forecast_time)).isoformat(timespec="minutes")
            if self.forecast_time else None,
            "error": self.forecast_error, "hours": self.forecast[:24],
        }
        rh_now = self._humidity_now()
        pen_now, pen_src = self.defrost_penalty(outdoor, rh_now)
        expected = 0.0
        known = False
        run_share = self._run_share(outdoor)
        for r in rows:
            per_h = self.defrosts_per_hour(float(r["temperature"]), r.get("humidity"))
            if per_h is not None:
                known = True
            else:
                # vuistregel: bij de hoogste kans ±1 ontdooiing per 50 min draaien
                per_h = 1.2 * static_defrost_penalty(r["temperature"], r.get("humidity")) / 0.15
            expected += per_h * run_share
        self.defrost_info = {
            "expected_24h": round(expected, 1) if rows else None,
            "penalty_now_pct": round(100 * pen_now, 1), "source": "geleerd" if known else pen_src,
            "humidity_now": rh_now, "learned_buckets": sum(1 for c in self.defrost.values() if c[2] / 60 >= DEFROST_MIN_RUN_H),
        }
        best = self.best_supply(outdoor)
        self.cop_info = {
            "best_supply": best, "outdoor": outdoor,
            "cop_expected_now": self.cop_at(outdoor),
            "gain_per_degree_pct": self.cop_gain_per_degree(),
            "buckets": {f"{k:g}": {str(s): v for s, v in sorted(row.items())} for k, row in sorted(self.cop_table().items())},
            "current_supply": data.get("Water Outlet Temp. T7"),
        }
        self.advice = self._weather_advice(outdoor, rh_now)
        self.insights = self.build_insights(data, indoor, target)

    def _run_share(self, outdoor) -> float:
        """Grove schatting van het deel van de tijd dat de compressor draait."""
        adaptive = getattr(self.controls, "adaptive", None)
        p = adaptive.model.params if adaptive is not None and adaptive.model.ready else None
        if p is None or outdoor is None:
            return 0.5
        demand = max(0.0, p["UA"] * (20 - float(outdoor)) - p["pint"])
        return max(0.1, min(1.0, demand / max(1.0, adaptive.max_heat_kw())))

    def _weather_advice(self, outdoor, rh_now) -> dict:
        rows = self.forecast_hours(12)
        if not rows or outdoor is None:
            return {"status": "geen weersverwachting", "delay_hours": 0}
        def eff(t, rh):
            cop = self.cop_at(t)
            return cop * (1 - self.defrost_penalty(t, rh)[0]) if cop else None
        now_eff = eff(float(outdoor), rh_now)
        best_h, best_eff = 0, now_eff
        for h, r in enumerate(rows[:7]):
            e = eff(float(r["temperature"]), r.get("humidity"))
            if e is not None and best_eff is not None and e > best_eff * 1.05:
                best_h, best_eff = h, e
        adaptive = getattr(self.controls, "adaptive", None)
        tau = adaptive.model.params["tau"] if adaptive is not None and adaptive.model.ready else None
        trend = rows[min(5, len(rows) - 1)]["temperature"] - rows[0]["temperature"]
        out = {"cop_now": round(now_eff, 2) if now_eff else None,
               "trend": "stijgend" if trend > 1 else "dalend" if trend < -1 else "stabiel",
               "trend_6h": round(trend, 1), "delay_hours": 0}
        if best_h and now_eff and (tau is None or tau >= 3 * best_h):
            pct = round(100 * (best_eff / now_eff - 1))
            out.update(delay_hours=best_h, saving_pct=pct, status=(
                f"Over {best_h} uur is verwarmen ±{pct} % zuiniger (buiten "
                f"{rows[best_h]['temperature']:.0f} °C). Het huis kan dat goed overbruggen."
                if tau else f"Over {best_h} uur is verwarmen ±{pct} % zuiniger (buiten {rows[best_h]['temperature']:.0f} °C)."))
        elif trend < -2:
            out["status"] = f"Het wordt kouder ({trend:+.0f} °C in 6 uur): nu verwarmen is gunstig."
        else:
            out["status"] = "Nu verwarmen is prima; de komende uren worden niet duidelijk zuiniger."
        return out

    # ── gebouwinzichten ──
    def build_insights(self, data: dict, indoor, target) -> list[dict]:
        adaptive = getattr(self.controls, "adaptive", None)
        out: list[dict] = []
        p = adaptive.model.params if adaptive is not None and adaptive.model.ready else None
        if p is None:
            info = adaptive.model_info if adaptive is not None else {}
            return [{"category": "gebouwmodel", "priority": 0,
                     "title": "Gebouwmodel leert nog",
                     "text": f"Nog {max(0, info.get('samples_needed', 48) - info.get('samples', 0))} bruikbare uren nodig "
                             "(binnentemperatuur nodig, geen CV-ketel, geen ontdooien)."}]
        ua_w = p["UA"] * 1000
        heat_year = p["UA"] * DEGREE_HOURS_NL
        scop = self._season_cop()
        elec_year = heat_year / scop
        if ua_w > UA_HIGH_W_PER_K:
            save = 0.2 * elec_year
            out.append({"category": "isolatie", "priority": 3, "title": "Relatief hoog warmteverlies",
                        "text": f"Je huis verliest ±{ua_w:.0f} W per graad verschil met buiten "
                                f"(±{heat_year:,.0f} kWh warmte per jaar).".replace(",", "."),
                        "advice": "Kijk naar isolatie van dak, vloer of ramen. 20 % minder verlies scheelt "
                                  f"±{save:,.0f} kWh stroom per jaar.".replace(",", ".")})
        else:
            out.append({"category": "isolatie", "priority": 1, "title": "Warmteverlies",
                        "text": f"Je huis verliest ±{ua_w:.0f} W per graad verschil met buiten "
                                f"(±{heat_year:,.0f} kWh warmte, ±{elec_year:,.0f} kWh stroom per jaar).".replace(",", ".")})
        tau = p["tau"]
        outdoor = data.get("Ambient Temp. T1")
        goal = target if target is not None else 20.5
        hours = adaptive.preheat_hours(goal - 2, goal, outdoor) if outdoor is not None else None
        if tau < TAU_SHORT_H:
            out.append({"category": "warmtebuffer", "priority": 2, "title": "Huis koelt snel af",
                        "text": f"Tijdconstante {tau:.0f} uur: het huis houdt warmte kort vast.",
                        "advice": "Houd de nachtverlaging klein (1–1,5 °C); diep verlagen kost 's ochtends veel opwarmen."})
        elif tau > TAU_LONG_H:
            out.append({"category": "warmtebuffer", "priority": 1, "title": "Goede warmtebuffer",
                        "text": f"Tijdconstante {tau:.0f} uur: het huis houdt warmte lang vast.",
                        "advice": "Verwarmen kan goed naar zuinige uren schuiven (warmere middag, goedkope stroom); "
                                  "nachtverlaging levert weinig op."})
        else:
            out.append({"category": "warmtebuffer", "priority": 1, "title": "Gemiddelde warmtebuffer",
                        "text": f"Tijdconstante {tau:.0f} uur.",
                        "advice": "Een nachtverlaging van ±2 °C is een redelijke balans."})
        if hours is not None:
            out.append({"category": "opwarmen", "priority": 1, "title": "Opwarmtijd",
                        "text": f"2 °C opwarmen duurt nu ±{hours:.1f} uur (buiten {outdoor:.0f} °C).",
                        "advice": f"Start het comfortprogramma ±{math.ceil(hours * 2) / 2:g} uur eerder dan je het warm wilt hebben."})
        solar_kw = p.get("g") or 0
        if solar_kw > 0.3:
            out.append({"category": "zon", "priority": 1, "title": "Zonnewinst merkbaar",
                        "text": "Zon door de ramen verwarmt je huis merkbaar mee.",
                        "advice": "Op zonnige middagen kan de aanvoer lager; de slimme regeling houdt daar al rekening mee."})
        gain = self.cop_gain_per_degree()
        best = self.best_supply(outdoor)
        supply = data.get("Water Outlet Temp. T7")
        if gain is not None:
            text = f"Elke graad lagere aanvoer scheelt hier ±{gain:.1f} % stroom."
            advice = "Stel de stooklijn zo laag als het comfort toelaat."
            prio = 1
            if best is not None and supply is not None and supply - best >= 2:
                advice = (f"Bij deze buitentemperatuur was het binnen ook comfortabel met {best} °C aanvoer "
                          f"(nu {supply:.0f} °C): ±{gain * (supply - best):.0f} % zuiniger.")
                prio = 2
            out.append({"category": "aanvoer", "priority": prio, "title": "Aanvoertemperatuur",
                        "text": text, "advice": advice})
        pen = self.defrost_info.get("penalty_now_pct")
        if pen and pen >= 5:
            out.append({"category": "ontdooien", "priority": 2, "title": "Veel ontdooien",
                        "text": f"Bij dit weer gaat ±{pen:.0f} % van de warmte verloren aan ontdooien.",
                        "advice": "Houd de buitenunit vrij van blad en sneeuw; bij mist en ±2 °C is dit normaal."})
        out.sort(key=lambda i: -i["priority"])
        return out

    def _season_cop(self) -> float:
        coord = getattr(self.controls, "coordinator", None)
        data = (coord.data if coord is not None else None) or {}
        for key in ("SCOP", "SPF", "COP 7d"):
            v = data.get(key)
            if isinstance(v, (int, float)) and 1.5 <= v <= 7:
                return float(v)
        return 3.5
