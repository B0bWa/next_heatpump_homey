"""Homey-port fase 2: energieboekhouding, rollende COP en SCOP.

Eigen Python-implementatie, geïnspireerd op de COP-/SCOP-functies van de
Homey-app van HHI (org.hhi.adlar-heatpump-modbus). Verschil in aanpak:
de Homey-app middelt losse COP-metingen; hier wordt de COP over een periode
berekend als *geleverde warmte ÷ verbruikte stroom* in die periode
(energiegewogen). Dat geeft het echte rendement, ook als de pomp veel
aan/uit gaat of ontdooit.

Begrippen
---------
* Thermisch vermogen  Q = debiet [L/min] / 60 × cp × (T7 − T6)   [kW]
  cp = 4,186 kJ/(kg·K) voor water, 3,85 voor water met antivries (P254).
* Elektrisch vermogen: externe kWh-meter (indien ingesteld), anders het
  register Unit Input Power van de pomp.
* Netto warmte = geproduceerde warmte − warmte die tijdens ontdooien aan
  het water is onttrokken (negatieve ΔT). Alle COP-waarden gebruiken netto
  warmte en het totale stroomverbruik (ook stand-by en pomp): dat is het
  eerlijke systeemrendement (SPF).
* SCOP (EN 14825-benadering): de COP per buitentemperatuur-klasse wordt
  gewogen met het aantal uren en de deellast van het "gemiddelde" klimaat
  (Straatsburg), zoals in EN 14825. Daardoor is de waarde vergelijkbaar met
  het SCOP-getal op een energielabel, ook als het seizoen nog niet om is.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY = 300  # s — debounced opslaan

CP_WATER = 4.186
CP_ANTIFREEZE = 3.85

# Integratie: een gat langer dan dit (bijv. HA herstart, pomp onbereikbaar)
# wordt niet "overbrugd" — anders zou één oude meting minutenlang meetellen.
MAX_STEP_S = 300

# Grootste plausibele opgenomen vermogen (kW) bij het controleren van een
# sprong in de energieteller van de externe meter.
MAX_PLAUSIBLE_KW = 15.0

# Momentane COP: alleen bij draaiende compressor en voldoende vermogen.
MIN_POWER_KW_FOR_COP = 0.2
COP_VALID_RANGE = (0.5, 8.0)

# Rollende vensters: elke SAMPLE_EVERY_S een momentopname van de tellers.
SAMPLE_EVERY_S = 300
SAMPLE_KEEP_S = 31 * 86400
WINDOWS = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
# Minimaal stroomverbruik in een venster voor een zinvolle COP
MIN_WINDOW_KWH = {"1h": 0.05, "24h": 0.2, "7d": 1.0, "30d": 3.0}

# Stookseizoen (zoals in de Homey-app): 1 oktober t/m 15 mei
SEASON_START = (10, 1)
SEASON_END = (5, 15)

# EN 14825 'Average' (Straatsburg): (binmidden °C, uren, deellast)
SCOP_BINS = [(-10, 1, 0.88), (-7, 25, 0.78), (2, 167, 0.55), (7, 250, 0.42), (12, 250, 0.29)]
# Minimaal stroomverbruik in een klasse voordat hij meetelt
MIN_BIN_KWH = 1.0


def _season_start(now: datetime) -> datetime:
    """Begin van het lopende (of laatste) stookseizoen."""
    year = now.year if (now.month, now.day) >= SEASON_START else now.year - 1
    return now.replace(year=year, month=SEASON_START[0], day=SEASON_START[1],
                       hour=0, minute=0, second=0, microsecond=0)


def _in_season(now: datetime) -> bool:
    md = (now.month, now.day)
    return md >= SEASON_START or md <= SEASON_END


def _nearest_bin(ambient: float) -> int:
    return min(range(len(SCOP_BINS)), key=lambda i: abs(SCOP_BINS[i][0] - ambient))


def _ratio(heat: float, elec: float, min_elec: float) -> float | None:
    if elec < min_elec or heat <= 0:
        return None
    return round(heat / elec, 2)


@dataclass
class _State:
    heat_kwh: float = 0.0          # geproduceerde warmte (bruto, ≥ 0)
    defrost_heat_kwh: float = 0.0  # tijdens ontdooien onttrokken warmte (≥ 0)
    elec_kwh: float = 0.0          # stroomverbruik (geïntegreerd of externe meter)
    defrost_count: int = 0
    defrost_seconds: float = 0.0
    day: str = ""
    day_start: dict = field(default_factory=dict)      # tellers om 00:00
    season_start_ts: float = 0.0
    season_start: dict = field(default_factory=dict)   # tellers bij seizoensstart
    bins: list = field(default_factory=lambda: [[0.0, 0.0] for _ in SCOP_BINS])  # [netto warmte, stroom]
    samples: list = field(default_factory=list)        # [ts, netto warmte, stroom]


class EnergyTracker:
    """Houdt warmte/stroom bij en berekent daaruit COP-waarden."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._store: Store = Store(hass, STORAGE_VERSION, f"next_heatpump_homey.energy.{entry_id}")
        self._s = _State()
        self._last_ts: float | None = None
        self._last_heat_kw: float | None = None
        self._last_elec_kw: float | None = None
        self._last_ext_kwh: float | None = None
        self._last_ext_change_ts: float | None = None
        # Voorlopig (uit het vermogen) geteld sinds de laatste verandering van
        # de externe meterstand, en een tegoed als de meter minder aangaf.
        self.provisional_kwh = 0.0
        self._carry_kwh = 0.0
        self._was_defrosting = False

    # ── opslag ──
    async def async_load(self) -> None:
        raw = await self._store.async_load()
        if not raw:
            return
        try:
            s = _State(**{k: v for k, v in raw.items() if k in _State.__dataclass_fields__})
            if len(s.bins) != len(SCOP_BINS):
                s.bins = [[0.0, 0.0] for _ in SCOP_BINS]
            self._s = s
        except (TypeError, ValueError) as err:
            _LOGGER.warning("Opgeslagen energiedata onleesbaar, opnieuw beginnen: %s", err)

    def _schedule_save(self) -> None:
        self._store.async_delay_save(lambda: self._s.__dict__, SAVE_DELAY)

    async def async_save(self) -> None:
        await self._store.async_save(self._s.__dict__)

    def reset(self) -> None:
        """Alle tellers en historie wissen (service reset_energy)."""
        self._s = _State()
        self._last_ts = None
        self._last_ext_kwh = None
        self._last_ext_change_ts = None
        self.provisional_kwh = 0.0
        self._carry_kwh = 0.0
        self._schedule_save()

    # ── hulpwaarden ──
    @property
    def net_heat_kwh(self) -> float:
        return self._s.heat_kwh - self._s.defrost_heat_kwh

    def _counters(self) -> dict:
        return {"heat": self.net_heat_kwh, "elec": self._s.elec_kwh}

    @staticmethod
    def thermal_kw(data: dict) -> float | None:
        flow = data.get("Water Flow")
        t_in = data.get("Water Inlet Temp. T6")
        t_out = data.get("Water Outlet Temp. T7")
        if flow is None or t_in is None or t_out is None:
            return None
        cp = CP_ANTIFREEZE if data.get("param_01FE") == 1 else CP_WATER
        return float(flow) / 60 * cp * (float(t_out) - float(t_in))

    # ── hoofdroutine, aangeroepen na elke geslaagde pollcyclus ──
    def process(self, data: dict, ext_power_kw: float | None, ext_energy_kwh: float | None) -> dict:
        now = dt_util.now()
        ts = now.timestamp()
        s = self._s

        internal_kw = data.get("Unit Input Power")
        elec_kw = ext_power_kw if ext_power_kw is not None else internal_kw
        defrosting = bool(data.get("Running Status: System Frosting"))
        compressor_on = (data.get("Compressor Running Frequency") or 0) > 0
        heat_kw = self.thermal_kw(data)
        if heat_kw is not None:
            if defrosting:
                heat_kw = min(heat_kw, 0.0)   # ontdooien: alleen onttrekking telt
            elif compressor_on:
                heat_kw = max(heat_kw, 0.0)   # negatieve ruis bij draaiende compressor
            else:
                # Compressor uit: de temperaturen zijn in hele graden, dus
                # ΔT springt tussen 0 en ±1 °C. Dat zou bij 20 L/min al ±1,4 kW
                # "warmte" geven die er niet is → op 0 zetten.
                heat_kw = 0.0

        # Ontdooi-teller (opgaande flank)
        if defrosting and not self._was_defrosting:
            s.defrost_count += 1
        self._was_defrosting = defrosting

        # ── integratie (trapeziumregel) ──
        dt = ts - self._last_ts if self._last_ts is not None else None
        if dt is not None and 0 < dt <= MAX_STEP_S:
            if heat_kw is not None and self._last_heat_kw is not None:
                kwh = (heat_kw + self._last_heat_kw) / 2 * dt / 3600
                if kwh >= 0:
                    s.heat_kwh += kwh
                else:
                    s.defrost_heat_kwh += -kwh
            if defrosting:
                s.defrost_seconds += dt
            # Stroom: altijd eerst uit het vermogen (externe meter of intern)…
            if elec_kw is not None and self._last_elec_kw is not None:
                est = max(0.0, (elec_kw + self._last_elec_kw) / 2 * dt / 3600)
                self.provisional_kwh += est
                if self._carry_kwh > 0:
                    used = min(self._carry_kwh, est)
                    self._carry_kwh -= used
                    est -= used
                s.elec_kwh += est
        else:
            # Gat in de data (herstart, pomp onbereikbaar/TFT-stand): de
            # meterstand over het gat niet meetellen, warmte telt daar ook niet.
            self._last_ext_kwh = None
        # … en bijstellen op de energieteller van de externe meter zodra die
        # verandert. Zo telt een meter die zijn stand maar af en toe doorgeeft
        # (bijv. Zigbee) toch volledig mee, zonder dat de COP tussendoor
        # onzinnig hoog wordt. Totaal blijft altijd stijgend.
        if ext_energy_kwh is not None:
            if self._last_ext_kwh is None:
                self._last_ext_kwh = ext_energy_kwh
                self._last_ext_change_ts = ts
                self.provisional_kwh = 0.0
            elif ext_energy_kwh != self._last_ext_kwh:
                delta = ext_energy_kwh - self._last_ext_kwh
                hours = (ts - (self._last_ext_change_ts or ts)) / 3600
                if 0 < delta <= MAX_PLAUSIBLE_KW * hours + 0.05:
                    diff = delta - self.provisional_kwh
                    if diff >= 0:
                        s.elec_kwh += diff
                    else:
                        self._carry_kwh += -diff
                else:
                    _LOGGER.debug("Externe meterstand %s → %s genegeerd (reset of sprong)",
                                  self._last_ext_kwh, ext_energy_kwh)
                self._last_ext_kwh = ext_energy_kwh
                self._last_ext_change_ts = ts
                self.provisional_kwh = 0.0
        else:
            # Meter (even) niet beschikbaar: er wordt met het vermogen gerekend.
            self._last_ext_kwh = None
            self.provisional_kwh = 0.0
        self._last_ts = ts
        self._last_heat_kw = heat_kw
        self._last_elec_kw = elec_kw

        # ── dag- en seizoensgrenzen ──
        today = now.date().isoformat()
        if s.day != today:
            s.day = today
            s.day_start = self._counters()
            s.day_start["defrost_count"] = s.defrost_count
        season_ts = _season_start(now).timestamp()
        if s.season_start_ts != season_ts:
            s.season_start_ts = season_ts
            s.season_start = self._counters()
            s.bins = [[0.0, 0.0] for _ in SCOP_BINS]

        # ── SCOP-klassen: alleen in het seizoen, met een buitentemperatuur ──
        ambient = data.get("Ambient Temp. T1")
        if (dt is not None and 0 < dt <= MAX_STEP_S and ambient is not None
                and _in_season(now) and heat_kw is not None and elec_kw is not None):
            b = s.bins[_nearest_bin(float(ambient))]
            b[0] += heat_kw * dt / 3600
            b[1] += elec_kw * dt / 3600

        # ── momentopnames voor de rollende vensters ──
        if not s.samples or ts - s.samples[-1][0] >= SAMPLE_EVERY_S:
            s.samples.append([ts, self.net_heat_kwh, s.elec_kwh])
            cutoff = ts - SAMPLE_KEEP_S
            while s.samples and s.samples[0][0] < cutoff:
                s.samples.pop(0)
            self._schedule_save()

        # ── resultaten ──
        out: dict = {
            "Electrical Power Used": round(elec_kw, 3) if elec_kw is not None else None,
            "Electrical Power Source": "external" if ext_power_kw is not None else "internal",
            "Heat Produced": round(s.heat_kwh, 3),
            "Defrost Heat": round(s.defrost_heat_kwh, 3),
            "Electrical Energy": round(s.elec_kwh, 3),
            "Defrost Count": s.defrost_count,
            "Defrosts Today": s.defrost_count - s.day_start.get("defrost_count", s.defrost_count),
            "Defrost Time": round(s.defrost_seconds / 60, 1),
        }

        # Momentane COP
        cop = None
        if (compressor_on and not defrosting and heat_kw is not None and elec_kw is not None
                and elec_kw >= MIN_POWER_KW_FOR_COP):
            value = heat_kw / elec_kw
            if COP_VALID_RANGE[0] <= value <= COP_VALID_RANGE[1]:
                cop = round(value, 2)
        out["COP"] = cop
        out["COP Method"] = (
            "Warmte ÷ externe kWh-meter" if ext_power_kw is not None
            else "Warmte ÷ interne vermogensmeting"
        )

        # Rollende COP's
        heat_now, elec_now = self.net_heat_kwh, s.elec_kwh
        for name, seconds in WINDOWS.items():
            ref = self._sample_at(ts - seconds)
            if ref is None or ts - ref[0] < seconds * 0.9:
                out[f"COP {name}"] = None  # te weinig historie
                continue
            out[f"COP {name}"] = _ratio(heat_now - ref[1], elec_now - ref[2], MIN_WINDOW_KWH[name])

        ds = s.day_start
        out["COP Today"] = _ratio(heat_now - ds.get("heat", heat_now), elec_now - ds.get("elec", elec_now), 0.1)
        ss = s.season_start
        season_heat = heat_now - ss.get("heat", heat_now)
        season_elec = elec_now - ss.get("elec", elec_now)
        out["SPF Season"] = _ratio(season_heat, season_elec, 1.0)
        out["Season Heat"] = round(season_heat, 1)
        out["Season Electrical Energy"] = round(season_elec, 1)
        out["SCOP"], out["SCOP Bins"] = self._scop()
        return out

    def _sample_at(self, target_ts: float):
        """Laatste momentopname op of vóór target_ts (of de oudste)."""
        samples = self._s.samples
        if not samples:
            return None
        best = None
        for sample in samples:
            if sample[0] <= target_ts:
                best = sample
            else:
                break
        return best

    def _scop(self):
        """EN 14825-gewogen SCOP uit de klassen met genoeg data."""
        details = {}
        num = den = 0.0
        for (temp, hours, load), (heat, elec) in zip(SCOP_BINS, self._s.bins):
            cop = heat / elec if elec >= MIN_BIN_KWH and heat > 0 else None
            details[f"{temp}°C"] = {
                "cop": round(cop, 2) if cop else None,
                "heat_kwh": round(heat, 1),
                "elec_kwh": round(elec, 1),
            }
            if cop:
                num += hours * load
                den += hours * load / cop
        scop = round(num / den, 2) if den > 0 else None
        return scop, details
