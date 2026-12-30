"""Homey-port fase 5: gezondheidscheck en prestatierapport.

Eigen implementatie, geïnspireerd op de Capability Health Service en de
Performance Report Service van de Homey-app van HHI.

Gezondheidscheck (elke pollcyclus)
---------------------------------
Een waarschuwing verschijnt pas als een toestand een tijdje aanhoudt, zodat
korte uitschieters (opstarten, ontdooien) geen loos alarm geven:

* vastgelopen meetwaarde: verandert niet terwijl de compressor uren draait
* sensor niet aangesloten/defect (−40 °C of lager)
* aanvoer lager dan retour bij draaiende compressor (buiten ontdooien)
* geen debiet bij draaiende compressor
* externe kWh-meter of binnentemperatuur niet beschikbaar
* interne vermogensmeting wijkt sterk af van de externe meter

Is er een externe kWh-meter ingesteld, dan rekent alles met die meter en zijn
de eigen elektrische waarden van de pomp (DISPLAY_KEYS: vermogen, stroom,
spanning, fasestroom, AC-ingang) alleen nog ter info. Lopen die vast, dan geeft
dat geen waarschuwing; een vastgelopen vermogen wordt ook niet met de externe
meter vergeleken.
* veel mislukte uitlezingen (verbinding)

Prestatierapport (wekelijks en via de actie generate_report)
------------------------------------------------------------
Markdown met warmte, stroom, COP, ontdooien, compressorstarts/-draaiuren,
werking van het koelcircuit (ΔT, oververhitting, condensatie, lift), het
gebouwmodel, storingen en verbinding — met korte adviezen. Wordt bewaard in
/config/next_homey_reports en als melding getoond.
"""
from __future__ import annotations

import logging
import os
from collections import deque
from datetime import datetime, timedelta

from homeassistant.components import persistent_notification
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

REPORT_DIR = "next_homey_reports"
MAX_STEP_S = 300

# (sleutel, naam, max. uren zonder verandering terwijl de compressor draait)
# Ruime grenzen: temperaturen komen in hele graden en kunnen bij stabiel bedrijf
# lang gelijk blijven. Het debiet ontbreekt bewust: met een vaste pompstand is
# een constant debiet normaal.
STUCK_KEYS = [
    ("Water Inlet Temp. T6", "Retourtemperatuur (T6)", 8),
    ("Water Outlet Temp. T7", "Aanvoertemperatuur (T7)", 8),
    ("Unit Input Power", "Vermogen (pomp zelf)", 3),
    ("Exhaust Temp. T5", "Persgastemperatuur (T5)", 6),
    # Deze werkt de pomp alleen bij als het TFT-display is aangesloten (zie DISPLAY_KEYS)
    ("Unit Input Current", "Stroom (pomp zelf)", 3),
    ("Unit Input Voltage", "Spanning (pomp zelf)", 12),
    ("Compressor Phase Current", "Fasestroom compressor", 3),
    ("AC Input Current", "AC-ingangsstroom", 3),
    ("AC Input Voltage", "AC-ingangsspanning", 12),
]
# Waarden die zonder aangesloten TFT-display blijven staan (firmware 4.25 en nieuwer)
DISPLAY_KEYS = {"Unit Input Power", "Unit Input Current", "Unit Input Voltage",
                "Compressor Phase Current", "AC Input Current", "AC Input Voltage"}
AMBIENT_STUCK_H = 24          # buitentemperatuur: ongeacht compressor
SENTINEL_KEYS = [
    ("Ambient Temp. T1", "Buitentemperatuur (T1)"),
    ("Water Inlet Temp. T6", "Retourtemperatuur (T6)"),
    ("Water Outlet Temp. T7", "Aanvoertemperatuur (T7)"),
]
# (code, minuten dat de toestand moet aanhouden)
DELAYS = {
    "negative_dt": 30,
    "no_flow": 5,
    "ext_meter": 15,
    "indoor": 30,
    "power_mismatch": 60,
}
CONNECTION_WINDOW_S = 86400
CONNECTION_WARN_PCT = 10


def _fmt(value, digits=1, unit=""):
    if value is None:
        return "–"
    return f"{value:.{digits}f}{unit}".replace(".", ",")


class Diagnostics:
    def __init__(self, hass, coordinator, entry_id: str) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self._store = Store(hass, 1, f"next_heatpump_homey.diagnostics.{entry_id}")
        # Tellers (bewaard)
        self.c = {
            "compressor_seconds": 0.0, "compressor_starts": 0,
            "ok_polls": 0, "failed_polls": 0,
            "op_seconds": 0.0, "dt_sum": 0.0, "sh_sum": 0.0, "sh_seconds": 0.0,
            "approach_sum": 0.0, "approach_seconds": 0.0, "lift_sum": 0.0,
            "supply_sum": 0.0, "outdoor_sum": 0.0, "outdoor_seconds": 0.0,
        }
        self.faults_seen: dict[str, str] = {}       # naam → eerste keer (ISO)
        self.report_snapshot: dict = {}             # tellers bij het vorige rapport
        self.last_report: dict = {}                 # {"time", "markdown", "file", "summary"}
        # Vluchtig
        self._last_ts: float | None = None
        self._was_running = False
        self._last_value: dict[str, tuple] = {}     # key → (waarde, ts, compressor_seconds)
        self._since: dict[str, float] = {}
        self._polls: deque = deque()                # (ts, ok)
        self.issues: list[dict] = []

    # ── opslag ──
    async def async_load(self) -> None:
        raw = await self._store.async_load() or {}
        self.c.update({k: v for k, v in raw.get("counters", {}).items() if k in self.c})
        self.faults_seen = raw.get("faults_seen", {})
        self.report_snapshot = raw.get("report_snapshot", {})
        self.last_report = raw.get("last_report", {})

    def _data(self) -> dict:
        return {"counters": self.c, "faults_seen": self.faults_seen,
                "report_snapshot": self.report_snapshot, "last_report": self.last_report}

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 300)

    async def async_save(self) -> None:
        await self._store.async_save(self._data())

    # ── per pollcyclus ──
    def record_failure(self) -> None:
        self.c["failed_polls"] += 1
        self._polls.append((dt_util.now().timestamp(), False))
        self._last_ts = None     # gat: niet over de storing heen integreren
        self._trim_polls()
        self._save()

    def _trim_polls(self) -> None:
        cutoff = dt_util.now().timestamp() - CONNECTION_WINDOW_S
        while self._polls and self._polls[0][0] < cutoff:
            self._polls.popleft()

    def process(self, data: dict) -> dict:
        now = dt_util.now()
        ts = now.timestamp()
        self.c["ok_polls"] += 1
        self._polls.append((ts, True))
        self._trim_polls()

        running = (data.get("Compressor Running Frequency") or 0) > 0
        defrost = bool(data.get("Running Status: System Frosting"))
        dt = ts - self._last_ts if self._last_ts is not None else 0
        if not 0 < dt <= MAX_STEP_S:
            dt = 0
        self._last_ts = ts

        # ── tellers ──
        if running and not self._was_running:
            self.c["compressor_starts"] += 1
        self._was_running = running
        if running and dt:
            self.c["compressor_seconds"] += dt
        t1 = data.get("Ambient Temp. T1")
        if t1 is not None and t1 > -40 and dt:
            self.c["outdoor_sum"] += t1 * dt
            self.c["outdoor_seconds"] += dt
        t6, t7 = data.get("Water Inlet Temp. T6"), data.get("Water Outlet Temp. T7")
        if running and not defrost and dt and t6 is not None and t7 is not None:
            self.c["op_seconds"] += dt
            self.c["dt_sum"] += (t7 - t6) * dt
            self.c["supply_sum"] += t7 * dt
            if t1 is not None:
                self.c["lift_sum"] += (t7 - t1) * dt
            t5, hp = data.get("Exhaust Temp. T5"), data.get("High Pressure Saturation Temp.")
            if t5 is not None and hp is not None:
                self.c["sh_sum"] += (t5 - hp) * dt
                self.c["sh_seconds"] += dt
            if hp is not None:
                self.c["approach_sum"] += (hp - t7) * dt
                self.c["approach_seconds"] += dt
        for name in data.get("Active Faults") or []:
            self.faults_seen.setdefault(name, now.isoformat(timespec="minutes"))

        # ── gezondheid ──
        self.issues = self._check(data, ts, running, defrost)
        self._save()
        return {
            "Health Issues": self.issues,
            "Compressor Starts": self.c["compressor_starts"],
            "Compressor Run Hours": round(self.c["compressor_seconds"] / 3600, 1),
            "Connection Quality": self.connection_pct(),
        }

    def connection_pct(self) -> float | None:
        if not self._polls:
            return None
        return round(100 * sum(1 for _, ok in self._polls if ok) / len(self._polls), 1)

    def _held(self, code: str, condition: bool, ts: float) -> bool:
        """True als de toestand al lang genoeg aanhoudt."""
        if not condition:
            self._since.pop(code, None)
            return False
        start = self._since.setdefault(code, ts)
        return ts - start >= DELAYS.get(code, 0) * 60

    def _check(self, data: dict, ts: float, running: bool, defrost: bool) -> list[dict]:
        issues: list[dict] = []

        def add(code, level, message):
            since = self._since.get(code, ts)
            issues.append({"code": code, "level": level, "message": message,
                           "since": dt_util.as_local(dt_util.utc_from_timestamp(since)).isoformat(timespec="minutes")})

        # Vastgelopen meetwaarden
        comp = self.c["compressor_seconds"]
        ext_power = bool(self.coordinator.ext_power_entity)
        internal_stuck = False
        for key, name, hours in STUCK_KEYS:
            value = data.get(key)
            if value is None:
                continue
            prev = self._last_value.get(key)
            if prev is None or prev[0] != value:
                self._last_value[key] = (value, ts, comp)
                self._since.pop(f"stuck:{key}", None)
                continue
            if comp - prev[2] >= hours * 3600:
                if key == "Unit Input Power":
                    internal_stuck = True
                if ext_power and key in DISPLAY_KEYS:
                    # Er wordt met de externe meter gerekend: de elektrische
                    # waarden van de pomp zelf doen er niet toe, dus geen waarschuwing.
                    self._since.pop(f"stuck:{key}", None)
                    continue
                self._since.setdefault(f"stuck:{key}", prev[1])
                msg = f"{name} staat al {round((ts - prev[1]) / 3600)} uur op {value}, terwijl de compressor draaide"
                if key in DISPLAY_KEYS:
                    # Gezien bij firmware 4.25 en nieuwer: de pomp werkt deze elektrische
                    # waarden alleen bij als het TFT-display is aangesloten.
                    msg += (". Staat het TFT-display uit? De pomp werkt deze waarde alleen bij als het display "
                            "is aangesloten; tot dan is hij niet betrouwbaar")
                    if key == "Unit Input Power":
                        msg += " (voor de COP: een externe kWh-meter instellen)"
                add(f"stuck:{key}", "warning", msg)
        amb = data.get("Ambient Temp. T1")
        if amb is not None:
            prev = self._last_value.get("Ambient Temp. T1")
            if prev is None or prev[0] != amb:
                self._last_value["Ambient Temp. T1"] = (amb, ts, comp)
            elif ts - prev[1] >= AMBIENT_STUCK_H * 3600:
                self._since.setdefault("stuck:ambient", prev[1])
                add("stuck:ambient", "warning", f"Buitentemperatuur staat al meer dan {AMBIENT_STUCK_H} uur op {amb}")

        # Niet aangesloten / defect
        for key, name in SENTINEL_KEYS:
            value = data.get(key)
            if value is not None and value <= -40:
                self._since.setdefault(f"sentinel:{key}", ts)
                add(f"sentinel:{key}", "warning", f"{name} meldt {value} °C — sensor niet aangesloten of defect")

        # Hydraulica
        t6, t7, flow = data.get("Water Inlet Temp. T6"), data.get("Water Outlet Temp. T7"), data.get("Water Flow")
        cooling = "Cooling" in str(data.get("Mode") or "")   # bij koelen is T7 < T6 juist normaal
        if self._held("negative_dt", running and not defrost and not cooling and t6 is not None
                      and t7 is not None and t7 < t6 - 1, ts):
            add("negative_dt", "warning",
                f"Aanvoer ({t7} °C) lager dan retour ({t6} °C) terwijl de pomp verwarmt — controleer sensoren of doorstroming")
        if self._held("no_flow", running and flow is not None and flow <= 0, ts):
            add("no_flow", "warning", "Geen debiet gemeten terwijl de compressor draait")

        # Externe bronnen
        coordinator = self.coordinator
        if self._held("ext_meter", bool(coordinator.ext_power_entity)
                      and data.get("Electrical Power Source") != "external", ts):
            add("ext_meter", "warning", f"Externe kWh-meter ({coordinator.ext_power_entity}) niet beschikbaar; "
                "er wordt met de interne meting gerekend")
        controls = coordinator.controls
        if controls is not None and controls.room_entity:
            self_indoor = controls._room_temperature()
            if self._held("indoor", self_indoor is None, ts):
                add("indoor", "warning", f"Binnentemperatuur ({controls.room_entity}) niet beschikbaar")

        # Energieteller van de externe meter loopt niet mee
        prov = getattr(coordinator.energy, "provisional_kwh", 0.0)
        if coordinator.ext_energy_entity and prov > 2.0:
            self._since.setdefault("ext_energy_stale", ts)
            add("ext_energy_stale", "info",
                f"Energieteller van de externe meter ({coordinator.ext_energy_entity}) is niet veranderd terwijl "
                f"er ± {_fmt(prov)} kWh is verbruikt; er wordt tijdelijk met het vermogen gerekend")
        else:
            self._since.pop("ext_energy_stale", None)

        # Interne vs externe meting
        internal, used = data.get("Unit Input Power"), data.get("Electrical Power Used")
        mismatch = (data.get("Electrical Power Source") == "external" and not internal_stuck
                    and internal is not None
                    and used is not None and used > 0.5 and abs(internal - used) / used > 0.5)
        if self._held("power_mismatch", mismatch, ts):
            add("power_mismatch", "info",
                f"Interne vermogensmeting ({_fmt(internal, 2)} kW) wijkt sterk af van de externe meter "
                f"({_fmt(used, 2)} kW)")

        # Verbinding
        pct = self.connection_pct()
        if pct is not None and len(self._polls) >= 20 and pct < 100 - CONNECTION_WARN_PCT:
            self._since.setdefault("connection", ts)
            add("connection", "warning", f"Slechts {_fmt(pct)} % van de uitlezingen lukte de afgelopen 24 uur")
        else:
            self._since.pop("connection", None)
        return issues

    # ── rapport ──
    def _snapshot(self) -> dict:
        energy = self.coordinator.energy
        return {
            "ts": dt_util.now().timestamp(),
            "heat": energy.net_heat_kwh, "elec": energy._s.elec_kwh,
            "defrost_count": energy._s.defrost_count, "defrost_seconds": energy._s.defrost_seconds,
            **{k: self.c[k] for k in self.c},
        }

    def build_report(self, days: float | None = None) -> dict:
        now = dt_util.now()
        cur = self._snapshot()
        prev = self.report_snapshot if (self.report_snapshot and days is None) else None
        if prev is None:
            span = days or 7
            start_ts = now.timestamp() - span * 86400
            sample = self.coordinator.energy._sample_at(start_ts)
            prev = {k: 0 for k in cur}
            prev["ts"] = sample[0] if sample else start_ts
            prev["heat"] = sample[1] if sample else cur["heat"]
            prev["elec"] = sample[2] if sample else cur["elec"]
            prev_counters_known = False
        else:
            prev_counters_known = True

        def d(key):
            return cur[key] - prev.get(key, 0)

        start = dt_util.as_local(dt_util.utc_from_timestamp(prev["ts"]))
        heat, elec = d("heat"), d("elec")
        cop = heat / elec if elec > 0.1 else None
        hours_span = max(1e-6, (cur["ts"] - prev["ts"]) / 3600)
        lines = [f"## Warmtepomp — rapport {start:%d-%m %H:%M} t/m {now:%d-%m %H:%M}", ""]
        lines += ["### Energie", "",
                  "| | |", "|---|---|",
                  f"| Geleverde warmte (netto) | {_fmt(heat)} kWh |",
                  f"| Stroomverbruik | {_fmt(elec)} kWh |",
                  f"| COP over de periode | {_fmt(cop, 2)} |",
                  f"| SPF seizoen | {_fmt(self.coordinator.data.get('SPF Season'), 2)} |",
                  f"| SCOP (EN 14825) | {_fmt(self.coordinator.data.get('SCOP'), 2)} |", ""]

        rec: list[str] = []
        if prev_counters_known:
            run_h = d("compressor_seconds") / 3600
            starts = d("compressor_starts")
            defrosts = d("defrost_count")
            defrost_min = d("defrost_seconds") / 60
            outdoor = d("outdoor_sum") / d("outdoor_seconds") if d("outdoor_seconds") > 0 else None
            per_start = run_h * 60 / starts if starts else None
            lines += ["### Bedrijf", "", "| | |", "|---|---|",
                      f"| Gemiddelde buitentemperatuur | {_fmt(outdoor, 1, ' °C')} |",
                      f"| Compressor gedraaid | {_fmt(run_h)} uur ({_fmt(100 * run_h / hours_span, 0)} % van de tijd) |",
                      f"| Compressorstarts | {starts} (gemiddeld {_fmt(per_start, 0)} min per run) |",
                      f"| Ontdooicycli | {defrosts} ({_fmt(defrost_min, 0)} min) |", ""]
            if per_start is not None and per_start < 20 and starts >= 10:
                rec.append("Korte runs (< 20 min gemiddeld): de pomp pendelt. Een lagere aanvoertemperatuur of een "
                           "grotere schakeldifferentie op de thermostaat geeft langere, zuinigere runs.")
            days_span = hours_span / 24
            if days_span >= 1 and defrosts / days_span > 24:
                rec.append("Veel ontdooicycli (> 24 per dag). Controleer of de verdamper vrij is en of een "
                           "nachtstand met een te lage ventilatorgrens actief is.")
            op = d("op_seconds")
            if op > 1800:
                dtm = d("dt_sum") / op
                sup = d("supply_sum") / op
                lift = d("lift_sum") / op
                sh = d("sh_sum") / d("sh_seconds") if d("sh_seconds") > 0 else None
                appr = d("approach_sum") / d("approach_seconds") if d("approach_seconds") > 0 else None
                ok = lambda v, lo, hi: "–" if v is None else ("✅" if lo <= v <= hi else "⚠️")  # noqa: E731
                lines += ["### Werking (gemiddeld terwijl de compressor verwarmde)", "",
                          "| | waarde | richtwaarde | |", "|---|---|---|---|",
                          f"| ΔT aanvoer − retour | {_fmt(dtm, 1, ' °C')} | 3–8 °C | {ok(dtm, 3, 8)} |",
                          f"| Aanvoertemperatuur | {_fmt(sup, 1, ' °C')} | 35–45 °C | {ok(sup, 35, 45)} |",
                          f"| Lift (aanvoer − buiten) | {_fmt(lift, 1, ' °C')} | < 40 °C | {ok(lift, -99, 40)} |",
                          f"| Persgas-oververhitting (T5 − hoge druk) | {_fmt(sh, 1, ' °C')} | 10–40 °C | {ok(sh, 10, 40)} |",
                          f"| Condensatie-approach (hoge druk − T7) | {_fmt(appr, 1, ' °C')} | 0–5 °C | {ok(appr, 0, 5)} |",
                          ""]
                if dtm < 3:
                    rec.append("Kleine ΔT (< 3 °C): veel debiet voor weinig warmte; de waterpomp kan mogelijk lager.")
                elif dtm > 8:
                    rec.append("Grote ΔT (> 8 °C): weinig debiet; controleer filters, luchtbellen en de waterpomp.")
                if sup > 45:
                    rec.append("Hoge gemiddelde aanvoertemperatuur (> 45 °C) kost veel COP; kijk of de stooklijn lager kan.")
                if appr is not None and appr > 5:
                    rec.append("Grote condensatie-approach (> 5 °C): mogelijk vervuilde platenwisselaar of te weinig debiet.")
        else:
            lines += ["_Bedrijfsgegevens (starts, draaiuren, werking) zijn er vanaf het volgende rapport: "
                      "de tellers lopen sinds fase 5._", ""]

        adaptive = getattr(self.coordinator.controls, "adaptive", None)
        if adaptive is not None:
            mi = adaptive.model_info
            lines += ["### Gebouwmodel", ""]
            if mi.get("ready"):
                lines += [f"Tijdconstante {_fmt(mi.get('time_constant_h'), 0)} uur, warmteverlies "
                          f"{mi.get('heat_loss_w_per_k')} W/K, warmtecapaciteit "
                          f"{_fmt(mi.get('heat_capacity_kwh_per_k'))} kWh/K ({mi.get('samples')} uur geleerd).", ""]
            else:
                lines += [f"Nog aan het leren: {mi.get('samples', 0)} van {mi.get('samples_needed', 48)} bruikbare uren"
                          + (f" (laatst overgeslagen: {mi['last_skip']})" if mi.get("last_skip") else "") + ".", ""]

        learning = getattr(self.coordinator.controls, "learning", None)
        if learning is not None:
            ins = [i for i in learning.insights if i.get("category") != "gebouwmodel"]
            extra = []
            if learning.delay_fit.get("status") == "geleerd":
                extra.append(f"- Radiatorvertraging: {learning.delay_min} minuten (geleerd).")
            gain = learning.cop_info.get("gain_per_degree_pct")
            if gain is not None:
                extra.append(f"- Elke graad lagere aanvoer: ±{_fmt(gain)} % zuiniger.")
            if ins or extra:
                lines += ["### Inzichten", ""]
                lines += [f"- **{i['title']}**: {i['text']}" + (f" {i['advice']}" if i.get("advice") else "")
                          for i in ins]
                lines += extra + [""]

        period_faults = [n for n, first in self.faults_seen.items()
                         if dt_util.parse_datetime(first) and dt_util.parse_datetime(first) >= start]
        lines += ["### Storingen en gezondheid", ""]
        lines += [f"- Nieuwe storing: {n}" for n in period_faults] or ["- Geen nieuwe storingen."]
        lines += [f"- {i['message']}" for i in self.issues] or ["- Gezondheidscheck: geen waarschuwingen."]
        if prev_counters_known:
            ok_p, fail_p = d("ok_polls"), d("failed_polls")
            if ok_p + fail_p:
                lines.append(f"- Verbinding: {_fmt(100 * ok_p / (ok_p + fail_p))} % van de uitlezingen gelukt.")
        lines.append("")
        if rec:
            lines += ["### Adviezen", ""] + [f"- {r}" for r in rec] + [""]
        markdown = "\n".join(lines)
        return {"time": now.isoformat(timespec="minutes"), "start": start.isoformat(timespec="minutes"),
                "markdown": markdown, "cop": round(cop, 2) if cop else None,
                "heat_kwh": round(heat, 1), "elec_kwh": round(elec, 1), "snapshot": cur,
                "advice_count": len(rec)}

    async def async_generate(self, days: float | None = None, notify: bool = True) -> dict:
        report = self.build_report(days)
        directory = self.hass.config.path(REPORT_DIR)
        path = os.path.join(directory, f"rapport_{dt_util.now():%Y-%m-%d_%H%M}.md")

        def _write():
            os.makedirs(directory, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(report["markdown"])
        await self.hass.async_add_executor_job(_write)
        self.report_snapshot = report.pop("snapshot")
        self.last_report = {**report, "file": path}
        await self.async_save()
        if notify:
            persistent_notification.async_create(
                self.hass, report["markdown"], title="Warmtepomp — weekrapport",
                notification_id="next_homey_report",
            )
        return self.last_report
