"""Homey-port fase 3: stooklijn, nachtstand en registerscan.

Eigen implementatie voor Home Assistant, geïnspireerd op de Homey-app van
HHI (stooklijn met windcorrectie en binnentemperatuur) en op de nachtmodus
die nieuwere Heative-firmware op het display heeft.

Alles werkt via gewone instellingen die ook via het display bestaan:
* stooklijn → 'Temp. Set Heating' (0x0301), met de stooklijn van de pomp
  zelf ('Heating Setting Curve', 0x0314) zolang op 'Off';
* nachtstand → 'Running Mode' (0x0307) op Eco/Silent en
  'Silent Mode - Compressor Max Frequency' (P88, 0x0158).
Bij uitzetten wordt teruggezet wat er stond.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import deque
from datetime import datetime, time as dtime

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CURVE_OPTIONS, PARAMETERS, SENSOR_REGISTERS, param_key

_LOGGER = logging.getLogger(__name__)

REG_SET_HEATING = 0x0301
REG_RUNNING_MODE = 0x0307
REG_HEATING_CURVE = 0x0314
REG_SILENT_COMP_FREQ = 0x0158
REG_SILENT_FAN_FREQ = 0x0159
RUNNING_MODE_ECO = 2
REG_ON_OFF = 0x0305

SETPOINT_RANGE = (20, 60)          # bereik van 0x0301
CURVE_MIN_WRITE_INTERVAL = 600     # s tussen twee setpoint-wijzigingen
OUTDOOR_AVG_SECONDS = 1800         # standaard: buitentemperatuur middelen over 30 min
OUTDOOR_AVG_MAX_H = 6.0


def outdoor_window_seconds(settings) -> float:
    """Over hoeveel seconden de stooklijn de buitentemperatuur middelt (instelling 'traagheid')."""
    try:
        hours = float(settings.get("curve_outdoor_avg_h") or 0)
    except (TypeError, ValueError):
        hours = 0
    if hours <= 0:
        return OUTDOOR_AVG_SECONDS
    return min(hours, OUTDOOR_AVG_MAX_H) * 3600
ROOM_CORRECTION_LIMIT = 5.0        # max ± °C door binnencorrectie
WIND_CORRECTION_LIMIT = 5.0        # max °C door windcorrectie
HEATING_MODES = {"Heating", "Hot Water + Heating"}

# Steunpunten van de stooklijn: (buitentemperatuur, instelling). −10 en 15 °C zijn
# altijd in gebruik; de punten daartussen alleen als ze op een waarde > 0 staan.
CURVE_POINTS = (
    (-10.0, "curve_supply_at_minus10"),
    (-5.0, "curve_supply_at_minus5"),
    (0.0, "curve_supply_at_0"),
    (5.0, "curve_supply_at_5"),
    (10.0, "curve_supply_at_10"),
    (15.0, "curve_supply_at_15"),
)
CURVE_FIXED_KEYS = {"curve_supply_at_minus10", "curve_supply_at_15"}


def curve_points(settings) -> list[tuple[float, float]]:
    """De steunpunten die in gebruik zijn, van koud naar warm."""
    points = []
    for temp, key in CURVE_POINTS:
        value = float(settings.get(key) or 0)
        if key in CURVE_FIXED_KEYS or value > 0:
            points.append((temp, value))
    return points


def curve_value(points: list[tuple[float, float]], outdoor: float) -> tuple[float, float]:
    """Aanvoer op de stooklijn bij deze buitentemperatuur, plus de helling ter plekke.

    Tussen twee steunpunten een rechte lijn; buiten het eerste of laatste punt
    wordt het buitenste stuk doorgetrokken (zoals de oude rechte lijn deed).
    """
    if outdoor <= points[1][0]:
        (t0, s0), (t1, s1) = points[0], points[1]
    elif outdoor >= points[-2][0]:
        (t0, s0), (t1, s1) = points[-2], points[-1]
    else:
        i = next(k for k in range(1, len(points)) if outdoor <= points[k][0])
        (t0, s0), (t1, s1) = points[i - 1], points[i]
    slope = (s1 - s0) / (t1 - t0)
    return s0 + slope * (outdoor - t0), slope

DEFAULTS = {
    # stooklijn
    "curve_enabled": False,
    "curve_supply_at_minus10": 45,
    "curve_supply_at_15": 30,
    # Extra steunpunten tussen −10 en 15 °C; 0 = niet gebruikt (rechte lijn tussen de buren)
    "curve_supply_at_minus5": 0,
    "curve_supply_at_0": 0,
    "curve_supply_at_5": 0,
    "curve_supply_at_10": 0,
    "curve_min": 25,
    "curve_outdoor_avg_h": 0.5,   # traagheid: buitentemperatuur middelen over zoveel uur (0,5 = zoals vroeger)
    "curve_max": 55,
    "wind_factor": 0.0,      # °C lagere 'gevoelde' buitentemp per 10 km/h wind
    "room_factor": 0.0,      # °C hogere aanvoer per °C dat het binnen te koud is
    "room_target": 20.5,
    # nachtstand
    "night_enabled": False,
    "night_start": "22:00:00",
    "night_end": "06:00:00",
    "night_max_freq": 35,
    "night_max_fan": 0,      # 0 = ventilatorgrens (P89) niet aanpassen
    # adaptieve regeling (fase 4) — room_target is de comforttemperatuur
    "report_enabled": True,     # fase 5: wekelijks rapport (maandag 08:05)
    "adaptive_mode": "Uit",
    "follow_thermostat": True,  # doel = setpoint van de kamerthermostaat (climate)
    "setback_temp": 19.0,
    "comfort_start": "07:00:00",
    "comfort_end": "22:00:00",
    "pi_kp": 3.0,            # K aanvoer per K binnen (HHI-preset radiatoren)
    "pi_ti": 3.0,            # integratietijd [h]
    "coast_threshold": 0.8,  # °C te warm → afremmen (0 = uit)
    "price_enabled": False,
    "price_boost": 0.5,      # °C hoger in de goedkoopste uren
    "price_reduce": 0.5,     # °C lager in de duurste uren
    "price_fraction": 25,    # % goedkoopste/duurste uren
    # fase 6: weersverwachting en lerende COP
    "forecast_lead_h": 0,    # uren vooruitkijken in de stooklijn (0 = uit)
    "cop_optimize": False,   # adaptieve regeling: aanvoer niet hoger dan de geleerde zuinigste
    # fasebewaking
    "pg_enabled": False,       # automatisch op fasestroom
    "pg_manual": False,        # handmatig zuinig
    "pg_allow_off": False,     # mag de pomp helemaal uit (niveau 2)
    "pg_limit": 22.0,          # A — boven deze fasestroom ingrijpen
    "pg_release": 18.0,        # A — onder deze stroom (5 min) weer vrijgeven
    "pg_freq": 30,             # Hz — compressorgrens tijdens zuinig draaien
    "pg_level": 0,             # 0 = vrij, 1 = zuinig, 2 = uit
    "pg_saved": None,          # {"running_mode", "p88", "onoff"}
    # Lastafschakeling: een ander apparaat op dezelfde fase (bijv. close-in boiler)
    # gaat eerst uit, vóór de fasebewaking van de pomp ingrijpt.
    "ls_enabled": False,
    "ls_limit": 20.0,          # A — uit boven
    "ls_delay": 10,            # s — zo lang boven de grens
    "ls_release": 11.0,        # A — weer aan onder
    "ls_wait": 2,              # min — zo lang onder de vrijgavegrens
    "ls_max_off": 30,          # min — daarna hoe dan ook weer aan
    "ls_active": False,        # intern: wij hebben het apparaat uitgezet
    "ls_off_since": None,      # intern: tijdstempel
    # interne toestand (niet als entiteit)
    "night_active": False,
    "night_saved": None,           # {"running_mode": int, "p88": int}
    "curve_saved_pump_curve": None,
    "curve_last_write": 0.0,
}


class Settings:
    """Instellingen van stooklijn en nachtstand, bewaard over herstarts."""

    def __init__(self, hass, entry_id: str) -> None:
        self._store = Store(hass, 1, f"next_heatpump_homey.controls.{entry_id}")
        self.values = dict(DEFAULTS)

    async def async_load(self) -> None:
        raw = await self._store.async_load() or {}
        for key, value in raw.items():
            if key in DEFAULTS:
                self.values[key] = value

    def get(self, key):
        return self.values.get(key, DEFAULTS.get(key))

    def set(self, key, value) -> None:
        self.values[key] = value
        self._store.async_delay_save(lambda: self.values, 5)

    async def async_save(self) -> None:
        """Direct wegschrijven (bij uitladen), zodat een net gewijzigde instelling niet verloren gaat."""
        await self._store.async_save(self.values)


def _parse_time(value: str) -> dtime:
    h, m, *rest = (int(x) for x in str(value).split(":"))
    return dtime(h, m, rest[0] if rest else 0)


def in_window(now: datetime, start: dtime, end: dtime) -> bool:
    """Valt 'now' in het tijdvak (ook over middernacht heen)?"""
    t = now.time()
    if start == end:
        return True  # 24-uursbedrijf
    if start < end:
        return start <= t < end
    return t >= start or t < end


class Controls:
    """Stooklijn en nachtstand; aangeroepen na elke geslaagde pollcyclus."""

    def __init__(self, hass, coordinator, settings: Settings) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.settings = settings
        self.weather_entity: str | None = None
        self.room_entity: str | None = None
        self._outdoor: deque = deque()
        self.curve_info: dict = {}
        self.adaptive = None  # fase 4, gezet in __init__.py
        self.learning = None  # fase 6, gezet in __init__.py
        # lastafschakeling (alleen als er een schakelaar is gekozen)
        self.load_entity: str | None = None
        self.load_power_entity: str | None = None
        self.load_info: dict = {}
        self._ls_over_since: float | None = None
        self._ls_under_since: float | None = None
        self._ls_armed = True
        self._ls_switching = False
        self._ls_lock = asyncio.Lock()
        self.phase_entity: str | None = None
        self.guard_info: dict = {"level": 0}
        self._pg_over_since: float | None = None
        self._pg_under_since: float | None = None

    # ── hulpfuncties ──
    def _entity_float(self, entity_id: str | None, attribute: str | None = None) -> float | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        raw = state.attributes.get(attribute) if attribute else state.state
        if raw in (None, STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def _room_temperature(self) -> float | None:
        if not self.room_entity:
            return None
        if self.room_entity.startswith("climate."):
            return self._entity_float(self.room_entity, "current_temperature")
        return self._entity_float(self.room_entity)

    def _wind_kmh(self) -> float | None:
        if not self.weather_entity:
            # Geen weer-entiteit: de wind uit de weersverwachting (fase 6)
            row = self.learning.forecast_now() if self.learning is not None else None
            wind = row.get("wind") if row else None
            return float(wind) if isinstance(wind, (int, float)) else None
        state = self.hass.states.get(self.weather_entity)
        if state is None:
            return None
        speed = self._entity_float(self.weather_entity, "wind_speed")
        if speed is None:
            return None
        unit = state.attributes.get("wind_speed_unit", "km/h")
        return speed * {"m/s": 3.6, "mph": 1.609, "kn": 1.852}.get(unit, 1.0)

    async def _write(self, address: int, value: int) -> bool:
        if not self.coordinator.can_write(address):
            return False  # bijv. via Tuya niet beschikbaar (P88/P89): stil overslaan
        ok = await self.hass.async_add_executor_job(self.coordinator.write_register, address, value)
        if not ok:
            _LOGGER.warning("Schrijven naar 0x%04X (%s) mislukt", address, value)
        return ok

    # ── hoofdroutine ──
    async def async_run(self, data: dict) -> None:
        now = dt_util.now()
        if self.learning is not None:
            try:
                target = (self.adaptive.info.get("target_indoor") if self.adaptive is not None else None)
                self.learning.process(data, now, self._room_temperature(),
                                      target if target is not None else float(self.settings.get("room_target")))
            except Exception:  # leren mag de regeling nooit breken
                _LOGGER.exception("Fout in weersverwachting/leren")
        await self.async_evaluate_load(now)
        await self._run_guard(data, now)
        if not self.settings.get("pg_level"):
            await self._run_night(data, now)
        info = self.calculate_curve(data, now)
        self.curve_info = info
        if self.adaptive is not None:
            result = self.adaptive.process(data, now, info)
            if self.settings.get("adaptive_mode") == "Actief":
                # De adaptieve regeling neemt het setpoint over van de stooklijn
                from .adaptive import CYCLE_S  # noqa: PLC0415
                info["status"] = "overgenomen door adaptieve regeling"
                if data.get("Mode") in HEATING_MODES:
                    result["write"] = await self._apply_setpoint(
                        data, now, result.get("recommendation"), CYCLE_S - 30, "Adaptief")
                return
        await self._run_curve(data, now, info)

    # ── stooklijn ──
    def calculate_curve(self, data: dict, now: datetime) -> dict:
        s = self.settings
        ambient = data.get("Ambient Temp. T1")
        ts = now.timestamp()
        if ambient is not None:
            self._outdoor.append((ts, float(ambient)))
        window = outdoor_window_seconds(s)
        while self._outdoor and self._outdoor[0][0] < ts - window:
            self._outdoor.popleft()
        if not self._outdoor:
            return {"setpoint": None, "reason": "geen buitentemperatuur"}
        outdoor = sum(v for _, v in self._outdoor) / len(self._outdoor)

        wind = self._wind_kmh()
        wind_corr = 0.0
        if wind is not None and s.get("wind_factor"):
            wind_corr = min(WIND_CORRECTION_LIMIT, wind / 10 * float(s.get("wind_factor")))
        # Vooruitkijken: deels rekenen met de verwachte buitentemperatuur
        lead = int(s.get("forecast_lead_h") or 0)
        forecast = self.learning.forecast_outdoor(lead) if (lead and self.learning is not None) else None
        forecast_corr = 0.0
        if forecast is not None:
            forecast_corr = max(-5.0, min(5.0, (forecast - outdoor) * 0.5))
        effective = outdoor + forecast_corr - wind_corr

        points = curve_points(s)
        base, slope = curve_value(points, effective)

        room = self._room_temperature()
        room_corr = 0.0
        if room is not None and s.get("room_factor"):
            room_corr = (float(s.get("room_target")) - room) * float(s.get("room_factor"))
            room_corr = max(-ROOM_CORRECTION_LIMIT, min(ROOM_CORRECTION_LIMIT, room_corr))

        lo = max(SETPOINT_RANGE[0], float(s.get("curve_min")))
        hi = min(SETPOINT_RANGE[1], float(s.get("curve_max")))
        setpoint = int(round(max(lo, min(hi, base + room_corr))))
        return {
            "setpoint": setpoint,
            "outdoor_avg": round(outdoor, 1),
            "outdoor_avg_hours": round(outdoor_window_seconds(s) / 3600, 1),
            "wind_kmh": round(wind, 1) if wind is not None else None,
            "wind_correction": round(wind_corr, 1),
            "outdoor_effective": round(effective, 1),
            "forecast_outdoor": round(forecast, 1) if forecast is not None else None,
            "forecast_correction": round(forecast_corr, 1),
            "curve_value": round(base, 1),
            "room_temperature": room,
            "room_correction": round(room_corr, 1),
            "slope": round(slope, 2),
            "curve_points": [[t, v] for t, v in points],
        }

    async def _run_curve(self, data: dict, now: datetime, info: dict) -> None:
        if not self.settings.get("curve_enabled"):
            await self._restore_pump_curve(data)
            info["status"] = "uit"
            return
        if data.get("Mode") not in HEATING_MODES:
            info["status"] = f"wacht (modus {data.get('Mode')})"
            return
        if info.get("setpoint") is None:
            info["status"] = info.get("reason", "geen doelwaarde")
            return
        info["status"] = await self._apply_setpoint(
            data, now, info["setpoint"], CURVE_MIN_WRITE_INTERVAL, "Stooklijn")

    async def _apply_setpoint(self, data: dict, now: datetime, target, min_interval: float, label: str) -> str:
        """Zet 'Temp. Set Heating' op target (begrensd in tempo).

        De stooklijn van de pomp zelf moet daarvoor uit, anders negeert hij
        het setpoint; de oude keuze wordt bewaard en later teruggezet.
        """
        s = self.settings
        pump_curve = data.get("Heating Setting Curve")
        if pump_curve not in (None, "Off"):
            if s.get("curve_saved_pump_curve") is None:
                s.set("curve_saved_pump_curve", pump_curve)
            if await self._write(REG_HEATING_CURVE, 0):
                data["Heating Setting Curve"] = "Off"
                _LOGGER.info("Stooklijn van de pomp (%s) uitgezet; HA regelt het setpoint", pump_curve)
        if target is None:
            return "geen doelwaarde"
        current = data.get("Temp. Set Heating")
        if current == target:
            return "actief"
        since = now.timestamp() - float(s.get("curve_last_write") or 0)
        if since < min_interval and current is not None:
            return "actief (wacht met aanpassen)"
        if await self._write(REG_SET_HEATING, int(target)):
            s.set("curve_last_write", now.timestamp())
            data["Temp. Set Heating"] = int(target)
            _LOGGER.info("%s: aanvoersetpoint %s → %s °C", label, current, target)
        return "actief"

    async def _restore_pump_curve(self, data: dict) -> None:
        saved = self.settings.get("curve_saved_pump_curve")
        if saved is None:
            return
        raw = CURVE_OPTIONS.get(saved)
        if raw is not None and await self._write(REG_HEATING_CURVE, raw):
            _LOGGER.info("Stooklijn van de pomp teruggezet op %s", saved)
            data["Heating Setting Curve"] = saved
        self.settings.set("curve_saved_pump_curve", None)

    # ── nachtstand ──
    def night_window_active(self, now: datetime) -> bool:
        s = self.settings
        return bool(s.get("night_enabled")) and in_window(
            now, _parse_time(s.get("night_start")), _parse_time(s.get("night_end"))
        )

    # ── fasebewaking ──
    def _phase_current(self) -> float | None:
        value = self._entity_float(self.phase_entity)
        if value is None:
            return None
        state = self.hass.states.get(self.phase_entity)
        if state is not None and state.attributes.get("unit_of_measurement") == "mA":
            value /= 1000
        return value

    # ── lastafschakeling ─────────────────────────────────────────────────
    def _load_is_on(self) -> bool | None:
        st = self.hass.states.get(self.load_entity) if self.load_entity else None
        if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return st.state == "on"

    def load_switched_externally(self, new_state: str | None) -> None:
        """Iemand zet het apparaat zelf aan terwijl wij het uit hadden: dan laten we het met rust."""
        if new_state == "on" and self.settings.get("ls_active") and not self._ls_switching:
            self.settings.set("ls_active", False)
            self.settings.set("ls_off_since", None)
            self._ls_armed = False      # niet meteen weer uit; pas na een dip onder de grens
            _LOGGER.info("Lastafschakeling: %s met de hand aangezet, bewaking laat hem met rust", self.load_entity)

    async def _switch_load(self, on: bool) -> bool:
        self._ls_switching = True
        try:
            await self.hass.services.async_call(
                "switch", "turn_on" if on else "turn_off", {"entity_id": self.load_entity}, blocking=True)
            return True
        except Exception as err:  # noqa: BLE001 - apparaat even onbereikbaar
            _LOGGER.warning("Lastafschakeling: %s %s mislukt: %s", self.load_entity, "aan" if on else "uit", err)
            return False
        finally:
            self._ls_switching = False

    async def async_evaluate_load(self, now: datetime | None = None) -> None:
        """Bij elke nieuwe fasestroom (en elke pollcyclus): apparaat uit of weer aan.

        Uit: stroom langer dan 'vertraging' boven de grens. Aan: stroom
        'wachttijd' lang onder de vrijgavegrens, of de maximale uit-tijd is om.
        Na die maximale tijd pas opnieuw uit als de stroom eerst onder de grens
        is geweest, anders gaat het apparaat steeds aan en uit.
        """
        if not self.load_entity:
            return
        async with self._ls_lock:
            s = self.settings
            ts = (now or dt_util.now()).timestamp()
            current = self._phase_current()
            active = bool(s.get("ls_active"))
            limit, release = float(s.get("ls_limit")), float(s.get("ls_release"))
            reason = None
            if current is not None:
                if current > limit:
                    self._ls_under_since = None
                    self._ls_over_since = self._ls_over_since or ts
                else:
                    self._ls_over_since = None
                    self._ls_armed = True
                    if current < release:
                        self._ls_under_since = self._ls_under_since or ts
                    else:
                        self._ls_under_since = None

            if active:
                off_since = s.get("ls_off_since") or ts
                if not s.get("ls_enabled"):
                    reason = "bewaking uitgezet"
                elif ts - off_since >= int(s.get("ls_max_off")) * 60:
                    reason = "maximale uit-tijd bereikt"
                    self._ls_armed = False
                elif self._ls_under_since is not None and ts - self._ls_under_since >= int(s.get("ls_wait")) * 60:
                    reason = "stroom laag"
                if reason and await self._switch_load(True):
                    s.set("ls_active", False)
                    s.set("ls_off_since", None)
                    _LOGGER.warning("Lastafschakeling: %s weer aan (%s, fase %s A)", self.load_entity, reason, current)
            elif (s.get("ls_enabled") and self._ls_armed and self._ls_over_since is not None
                    and ts - self._ls_over_since >= int(s.get("ls_delay")) and self._load_is_on()):
                if await self._switch_load(False):
                    s.set("ls_active", True)
                    s.set("ls_off_since", ts)
                    reason = "piek"
                    _LOGGER.warning("Lastafschakeling: %s uit (fase %s A, grens %s A)", self.load_entity, current, limit)

            power = None
            pst = self.hass.states.get(self.load_power_entity) if self.load_power_entity else None
            try:
                power = float(pst.state) if pst else None
            except (TypeError, ValueError):
                power = None
            off_since = s.get("ls_off_since")
            self.load_info = {
                "entity": self.load_entity, "current": current, "limit": limit, "release": release,
                "load_on": self._load_is_on(), "load_power_w": power,
                "off_minutes": round((ts - off_since) / 60, 1) if off_since else None,
                "armed": self._ls_armed, "last_action": reason or self.load_info.get("last_action"),
            }

    async def _run_guard(self, data: dict, now: datetime) -> None:
        """Pomp tijdelijk zuiniger (of uit) als de fasestroom te hoog wordt.

        Niveau 1: Eco-stand met een lage compressorgrens (P88).
        Niveau 2: pomp uit — alleen als dat is toegestaan en niveau 1 na
        2 minuten niet genoeg was. Vrijgeven als de stroom 5 minuten onder
        de vrijgavegrens blijft. Handmatig zuinig = altijd minstens niveau 1.
        """
        s = self.settings
        ts = now.timestamp()
        level = int(s.get("pg_level") or 0)
        current = self._phase_current()
        limit, release = float(s.get("pg_limit")), float(s.get("pg_release"))

        auto = 0
        if s.get("pg_enabled") and current is not None:
            if current > limit:
                self._pg_under_since = None
                self._pg_over_since = self._pg_over_since or ts
                auto = max(level, 1)
                if (level >= 1 and s.get("pg_allow_off") and ts - self._pg_over_since >= 120):
                    auto = 2
            elif current < release:
                self._pg_over_since = None
                self._pg_under_since = self._pg_under_since or ts
                auto = 0 if ts - self._pg_under_since >= 300 else level
            else:
                self._pg_over_since = None
                self._pg_under_since = None
                auto = level
        manual = 1 if s.get("pg_manual") else 0
        target = max(auto, manual)
        if not s.get("pg_enabled") and not manual:
            target = 0

        running = data.get("Running Mode")
        p88 = data.get("Silent Mode - Compressor Max Frequency")
        freq = int(s.get("pg_freq"))
        if target >= 1:
            if level == 0:
                s.set("pg_saved", {
                    "running_mode": {"Standard Mode": 0, "Boost": 1, "Eco": 2}.get(running, 0),
                    "p88": p88,
                    "onoff": data.get("ON/OFF"),
                })
                if manual and not auto:
                    _LOGGER.warning("Fasebewaking: warmtepomp zuiniger (handmatig aangezet)")
                else:
                    _LOGGER.warning("Fasebewaking: warmtepomp zuiniger (fasestroom %s A, grens %s A)",
                                    current, limit)
            if p88 is not None and p88 != freq and await self._write(REG_SILENT_COMP_FREQ, freq):
                data["Silent Mode - Compressor Max Frequency"] = freq
            if running != "Eco" and await self._write(REG_RUNNING_MODE, RUNNING_MODE_ECO):
                data["Running Mode"] = "Eco"
            if target == 2 and data.get("ON/OFF") and await self._write(REG_ON_OFF, 0):
                data["ON/OFF"] = False
                _LOGGER.warning("Fasebewaking: warmtepomp uitgezet (fasestroom %s A)", current)
            if target == 1 and level == 2:
                saved = s.get("pg_saved") or {}
                if saved.get("onoff") and await self._write(REG_ON_OFF, 1):
                    data["ON/OFF"] = True
            s.set("pg_level", target)
        elif level:
            saved = s.get("pg_saved") or {}
            if level == 2 and saved.get("onoff"):
                await self._write(REG_ON_OFF, 1)
            if saved.get("p88") is not None:
                await self._write(REG_SILENT_COMP_FREQ, int(saved["p88"]))
            if "running_mode" in saved:
                await self._write(REG_RUNNING_MODE, int(saved["running_mode"]))
            s.set("pg_level", 0)
            s.set("pg_saved", None)
            if current is None or not s.get("pg_enabled"):
                _LOGGER.warning("Fasebewaking: warmtepomp weer vrij (handmatig of bewaking uitgezet)")
            else:
                _LOGGER.warning("Fasebewaking: warmtepomp weer vrij (fasestroom %s A)", current)
        self.guard_info = {
            "level": int(s.get("pg_level") or 0),
            "phase_current": current,
            "limit": limit,
            "release": release,
            "manual": bool(manual),
            "saved": s.get("pg_saved"),
        }

    async def _run_night(self, data: dict, now: datetime) -> None:
        s = self.settings
        should = self.night_window_active(now)
        freq = int(s.get("night_max_freq"))
        fan = int(s.get("night_max_fan") or 0)
        running = data.get("Running Mode")
        # Via Tuya zijn P88/P89 niet schrijfbaar: dan alleen de Eco-stand
        can_write = getattr(self.coordinator, "can_write", lambda _a: True)
        if not can_write(REG_SILENT_COMP_FREQ):
            freq = None
        if not can_write(REG_SILENT_FAN_FREQ):
            fan = 0
        p88 = data.get("Silent Mode - Compressor Max Frequency")
        p89 = data.get("Silent Mode - Fan Max Frequency")
        if should:
            if not s.get("night_active"):
                s.set("night_saved", {
                    "running_mode": {"Standard Mode": 0, "Boost": 1, "Eco": 2}.get(running, 0),
                    "p88": p88 if p88 is not None else 50,
                    "p89": p89 if p89 is not None else 40,
                })
                s.set("night_active", True)
                _LOGGER.info("Nachtstand aan (max %s Hz)", freq if freq is not None else "-")
            # (opnieuw) toepassen — ook na herverbinden of als iemand het
            # op het display heeft veranderd
            if freq is not None and p88 != freq and await self._write(REG_SILENT_COMP_FREQ, freq):
                data["Silent Mode - Compressor Max Frequency"] = freq
            if fan and p89 != fan and await self._write(REG_SILENT_FAN_FREQ, fan):
                data["Silent Mode - Fan Max Frequency"] = fan
            if running != "Eco" and await self._write(REG_RUNNING_MODE, RUNNING_MODE_ECO):
                data["Running Mode"] = "Eco"
        elif s.get("night_active"):
            saved = s.get("night_saved") or {}
            ok = True
            if "p88" in saved and can_write(REG_SILENT_COMP_FREQ):
                ok &= await self._write(REG_SILENT_COMP_FREQ, int(saved["p88"]))
            if ("p89" in saved and can_write(REG_SILENT_FAN_FREQ)
                    and saved["p89"] != data.get("Silent Mode - Fan Max Frequency")):
                ok &= await self._write(REG_SILENT_FAN_FREQ, int(saved["p89"]))
            if "running_mode" in saved:
                ok &= await self._write(REG_RUNNING_MODE, int(saved["running_mode"]))
            if ok:
                s.set("night_active", False)
                s.set("night_saved", None)
                _LOGGER.info("Nachtstand uit; teruggezet: %s", saved)


# ─────────────────────────────────────────────────────────────────────────
# Registerscan
# ─────────────────────────────────────────────────────────────────────────
SCAN_RANGES = [(0x0100, 0x02FF), (0x0300, 0x03FF), (0x0800, 0x08FF)]
SCAN_BLOCK = 16


def scan_registers(coordinator) -> dict[str, int | None]:
    """Lees alle instellingsregisters; draait in een executor-thread.

    Per blok van 16; weigert de unit een blok, dan worden de registers in
    dat blok los gelezen (sommige adressen bestaan niet).
    """
    result: dict[str, int | None] = {}
    for start, end in SCAN_RANGES:
        for block in range(start, end + 1, SCAN_BLOCK):
            count = min(SCAN_BLOCK, end + 1 - block)
            values = coordinator._read_raw(block, count)
            if values is not None:
                for i, v in enumerate(values):
                    result[f"0x{block + i:04X}"] = v
                continue
            for addr in range(block, block + count):
                one = coordinator._read_raw(addr, 1)
                result[f"0x{addr:04X}"] = one[0] if one else None
    return result


def known_register_name(address: int) -> str | None:
    p = PARAMETERS.get(address)
    if p:
        return f"{p['code']} {p['name']}"
    for spec in SENSOR_REGISTERS:
        if spec[0] == address:
            return spec[1]
    return {
        0x0300: "Temp. Set Cooling", 0x0301: "Temp. Set Heating", 0x0302: "Temp. Set Hot Water",
        0x0303: "Temp. Set Floor Heating", 0x0304: "Mode", 0x0305: "ON/OFF",
        0x0307: "Running Mode", 0x0313: "Cooling Setting Curve", 0x0314: "Heating Setting Curve",
        0x0315: "Hot Water Setting Curve", 0x0316: "Underfloor Heating Setting Curve",
        0x0330: "Unit Control", 0x0331: "Load Forcing",
    }.get(address)


def save_scan(directory: str, name: str, registers: dict) -> str:
    os.makedirs(directory, exist_ok=True)
    stamp = dt_util.now().strftime("%Y%m%d-%H%M%S")
    safe = "".join(c for c in name if c.isalnum() or c in "-_") or "scan"
    path = os.path.join(directory, f"{stamp}_{safe}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"name": name, "time": dt_util.now().isoformat(), "registers": registers}, fh, indent=1)
    return path


def compare_scans(path_a: str, path_b: str) -> list[dict]:
    with open(path_a, encoding="utf-8") as fh:
        a = json.load(fh)["registers"]
    with open(path_b, encoding="utf-8") as fh:
        b = json.load(fh)["registers"]
    diffs = []
    for key in sorted(set(a) | set(b), key=lambda k: int(k, 16)):
        if a.get(key) != b.get(key):
            addr = int(key, 16)
            diffs.append({"register": key, "before": a.get(key), "after": b.get(key),
                          "known_as": known_register_name(addr)})
    return diffs


def latest_scans(directory: str, count: int = 2) -> list[str]:
    if not os.path.isdir(directory):
        return []
    files = sorted(f for f in os.listdir(directory) if f.endswith(".json"))
    return [os.path.join(directory, f) for f in files[-count:]]
