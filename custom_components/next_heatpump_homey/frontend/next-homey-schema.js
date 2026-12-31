/*
 * Processchema voor de Next/SolarEast R290-warmtepomp.
 * Gedeeld door de HA-integratie (kaart "custom:next-homey-schema-card") en de webapp.
 * Krijgt de platte dict uit schema.py (attribuut "values" van sensor.next_homey_process_schema).
 */
(() => {
  const VERSION = "1.0.2";

  const CSS = `
  .nh { --nh-fg: var(--primary-text-color, var(--text, #17212b));
        --nh-muted: var(--secondary-text-color, var(--muted, #5d6b78));
        --nh-card: var(--card-background-color, var(--ha-card-background, var(--card, #fff)));
        --nh-line: var(--divider-color, var(--line, #e2e7eb));
        --nh-hot: #e03131; --nh-liq: #f08c00; --nh-evi: #7048e8; --nh-two: #0c8599; --nh-suc: #1c7ed6;
        --nh-sup: #e8590c; --nh-ret: #1971c2; --nh-ok: #2b8a3e; --nh-warn: #e8590c; --nh-bad: #c92a2a;
        color: var(--nh-fg); font: 14px/1.4 var(--paper-font-body1_-_font-family, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif);
        display: grid; gap: 12px; }
  .nh * { box-sizing: border-box; }
  .nh > *, .nh-row2 > *, .nh-box { min-width: 0; }
  .nh-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; justify-content: space-between; }
  .nh-title { font-size: 18px; font-weight: 700; margin: 0; }
  .nh-sub { color: var(--nh-muted); font-size: 12px; }
  .nh-pills { display: flex; flex-wrap: wrap; gap: 6px; }
  .nh-pill { border: 1px solid var(--nh-line); border-radius: 999px; padding: 2px 10px; font-size: 12px; white-space: nowrap; }
  .nh-pill b { font-weight: 600; }
  .nh-pill.on { border-color: var(--nh-ok); color: var(--nh-ok); }
  .nh-pill.warn { border-color: var(--nh-warn); color: var(--nh-warn); }
  .nh-pill.bad { border-color: var(--nh-bad); color: var(--nh-bad); }
  .nh-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(132px, 1fr)); gap: 8px; }
  .nh-kpi { border: 1px solid var(--nh-line); border-left: 4px solid var(--c, var(--nh-line)); border-radius: 10px; padding: 8px 10px; background: var(--nh-card); }
  .nh-kpi h4 { margin: 0 0 2px; font-size: 11px; letter-spacing: .04em; text-transform: uppercase; color: var(--nh-muted); font-weight: 600; }
  .nh-kpi .big { font-size: 22px; font-weight: 700; line-height: 1.2; }
  .nh-kpi .big small { font-size: 13px; font-weight: 600; color: var(--nh-muted); }
  .nh-kpi .sm { font-size: 12px; color: var(--nh-muted); }
  .nh-bar { height: 4px; background: var(--nh-line); border-radius: 2px; margin-top: 6px; overflow: hidden; }
  .nh-bar i { display: block; height: 100%; background: var(--c, var(--nh-ok)); }
  .nh-box { border: 1px solid var(--nh-line); border-radius: 12px; padding: 10px; background: var(--nh-card); }
  .nh-box h3 { margin: 0 0 6px; font-size: 12px; letter-spacing: .05em; text-transform: uppercase; color: var(--nh-muted); }
  .nh-row2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
  .nh svg { display: block; width: 100%; height: auto; }
  .nh svg.nh-bal { max-width: 620px; margin: 0 auto; }
  .nh-scroll { overflow-x: auto; -webkit-overflow-scrolling: touch; }
  .nh-scroll svg { min-width: 760px; }
  .nh svg text { fill: var(--nh-fg); font-family: inherit; }
  .nh svg .mut { fill: var(--nh-muted); }
  .nh svg .zone { stroke: var(--nh-line); stroke-width: 1.5; }
  .nh svg .comp { fill: var(--nh-card); stroke: var(--nh-fg); stroke-width: 2; }
  .nh svg .pipe { fill: none; stroke-width: 5; stroke-linecap: round; stroke-linejoin: round; }
  .nh svg .flow { stroke-dasharray: 12 9; animation: nhdash 1.1s linear infinite; }
  .nh svg .badge rect { fill: var(--nh-card); stroke-width: 1.5; }
  .nh svg .spin { transform-box: fill-box; transform-origin: center; animation: nhspin 1.4s linear infinite; }
  .nh svg .dim { opacity: .35; }
  @keyframes nhdash { to { stroke-dashoffset: -21; } }
  @keyframes nhspin { to { transform: rotate(360deg); } }
  @media (prefers-reduced-motion: reduce) { .nh svg .flow, .nh svg .spin { animation: none; } }
  .nh-list { display: grid; grid-template-columns: 1fr auto; gap: 3px 12px; font-size: 13px; }
  .nh-list span:nth-child(odd) { color: var(--nh-muted); }
  .nh-list .ok { color: var(--nh-ok); } .nh-list .warn { color: var(--nh-warn); } .nh-list .bad { color: var(--nh-bad); }
  .nh-legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 11px; color: var(--nh-muted); }
  .nh-legend i { display: inline-block; width: 18px; height: 4px; border-radius: 2px; vertical-align: middle; margin-right: 5px; }
  .nh-empty { color: var(--nh-muted); padding: 16px; }
  `;

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isNum = (x) => typeof x === "number" && isFinite(x);
  function f(x, d = 0, unit = "") {
    if (!isNum(x)) return "—";
    return x.toLocaleString("nl-NL", { minimumFractionDigits: d, maximumFractionDigits: d }) + (unit ? unit : "");
  }
  // De pomp meldt de ventilator in Hz; toerental volgens parameter P66 (HHI): rpm = Hz × 15.
  const FAN_RPM_PER_HZ = 15;
  const pct = (x, max) => (isNum(x) && max > 0 ? Math.max(0, Math.min(100, (x / max) * 100)) : 0);

  const MODE_NL = { "Heating": "Verwarmen", "Cooling": "Koelen", "Hot Water": "Tapwater", "Floor Heating": "Vloerverwarming",
    "Hot Water + Heating": "Tapwater + verwarmen", "Hot Water + Cooling": "Tapwater + koelen",
    "Hot Water + Floor Heating": "Tapwater + vloer" };
  const RUN_NL = { "Standard Mode": "Standaard", "Silent Mode": "Stil", "Eco Mode": "Eco", "Turbo Mode": "Turbo",
    "Boost": "Boost", "Eco": "Eco", "ECO": "Eco", "Normal": "Normaal" };

  function state(v) {
    if (v.fault || v.faults > 0) return ["Storing", "bad"];
    if (v.defrost) return ["Ontdooien", "warn"];
    if (v.oil_return) return ["Olieretour", "warn"];
    if (v.run && isNum(v.comp_hz) && v.comp_hz > 0) return ["In bedrijf", "on"];
    if (v.reached) return ["Temperatuur bereikt", ""];
    if (v.waiting) return ["Wacht op bedrijf", ""];
    return ["Compressor uit", ""];
  }

  // ── bovenbalk ──
  function head(v) {
    const [st, cls] = state(v);
    const curve = v.curve_enabled ? `aan · ${f(v.curve_setpoint, 0, "°")}` : "uit";
    const pills = [
      `<span class="nh-pill ${cls}"><b>${esc(st)}</b></span>`,
      `<span class="nh-pill">Modus: <b>${esc(MODE_NL[v.mode] || v.mode || "—")}</b></span>`,
      `<span class="nh-pill">Werkstand: <b>${esc(RUN_NL[v.running_mode] || v.running_mode || "—")}</b></span>`,
      `<span class="nh-pill${v.curve_enabled ? " on" : ""}">Stooklijn: <b>${esc(curve)}</b></span>`,
    ];
    if (v.adaptive_mode && v.adaptive_mode !== "Uit") pills.push(`<span class="nh-pill on">Adaptief: <b>${esc(v.adaptive_mode)}</b></span>`);
    if (v.night_active) pills.push(`<span class="nh-pill on"><b>Nachtstand</b></span>`);
    if (v.guard_level) pills.push(`<span class="nh-pill warn"><b>Fasebewaking ${v.guard_level === 2 ? "uit" : "zuinig"}</b></span>`);
    return `<div class="nh-head"><div><p class="nh-title">Warmtepomp — processchema</p>
      <div class="nh-sub">R290 · firmware ${esc(v.firmware ?? "—")} · protocol ${esc(v.protocol ?? "—")}</div></div>
      <div class="nh-pills">${pills.join("")}</div></div>`;
  }

  // ── kerncijfers ──
  function kpis(v) {
    const card = (c, title, big, sm, bar) =>
      `<div class="nh-kpi" style="--c:${c}"><h4>${title}</h4><div class="big">${big}</div><div class="sm">${sm}</div>${
        bar != null ? `<div class="nh-bar"><i style="width:${bar}%"></i></div>` : ""}</div>`;
    const roomBig = isNum(v.room) ? `${f(v.room, 1)}<small> °C</small>` : "—";
    return `<div class="nh-kpis">
      ${card("var(--nh-ok)", "COP", f(v.cop, 2), `24 uur ${f(v.cop_24h, 2)} · SCOP ${f(v.scop, 2)}`)}
      ${card("var(--nh-hot)", "Compressor", `${f(v.comp_hz)}<small> Hz</small>`, `doel ${f(v.comp_target, 0, " Hz")} · ${f(v.phase_a, 1, " A")}`, pct(v.comp_hz, 90))}
      ${card("var(--nh-two)", "Debiet", `${f(v.flow, 0)}<small> L/min</small>`, `ΔT ${f(v.dt, 1, " K")} · pomp ${f(v.pump_pwm, 0, "%")}`, pct(v.pump_pwm, 100))}
      ${card("var(--nh-sup)", "Aanvoer / retour", `${f(v.t7, 0, "°")} <small>/</small> ${f(v.t6, 0, "°")}`, `setpoint ${f(v.set_heating, 0, " °C")}${v.curve_enabled ? ` · stooklijn ${f(v.curve_setpoint, 0, "°")}` : ""}`)}
      ${card("var(--nh-suc)", "Buiten", `${f(v.t1, 0)}<small> °C</small>`, `ventilator ${f(v.fan, 0, " Hz")} · verdamper ${f(v.t2, 0, " °C")}`)}
      ${card("var(--nh-evi)", "Woonkamer", roomBig, isNum(v.room_target) ? `doel ${f(v.room_target, 1, " °C")} · ${esc(v.adaptive_mode || "adaptief uit")}` : "geen kamervoeler")}
    </div>`;
  }

  // ── energiebalans (omgevingswarmte + stroom = warmte) ──
  function balance(v) {
    const p = v.power_kw, h = v.thermal_kw, a = v.ambient_kw;
    const ok = isNum(p) && isNum(h) && h > 0 && p > 0;
    const tot = ok ? Math.max(h, p) : 1;
    const wA = ok && isNum(a) ? Math.max(3, (a / tot) * 70) : 3;
    const wP = ok ? Math.max(3, (p / tot) * 70) : 3;
    const wH = wA + wP;
    const src = v.power_source === "external" ? "externe meter" : "pomp zelf";
    return `<div class="nh-box"><h3>Energiebalans — omgevingswarmte + stroom = warmte</h3>
    <svg class="nh-bal" viewBox="0 0 520 150" role="img" aria-label="Energiebalans">
      <rect x="0" y="8" width="150" height="58" rx="8" fill="none" stroke="var(--nh-suc)" stroke-width="1.5"/>
      <text x="10" y="28" font-size="12" class="mut">Buitenlucht</text>
      <text x="10" y="54" font-size="22" font-weight="700">${f(a, 2)} kW</text>
      <rect x="0" y="84" width="150" height="58" rx="8" fill="none" stroke="var(--nh-liq)" stroke-width="1.5"/>
      <text x="10" y="104" font-size="12" class="mut">Stroom (${esc(src)})</text>
      <text x="10" y="130" font-size="22" font-weight="700">${f(p, 2)} kW</text>
      <path d="M150 37 C 210 37, 210 ${75 - wH / 2 + wA / 2} 260 ${75 - wH / 2 + wA / 2}" stroke="var(--nh-suc)" stroke-opacity=".55" stroke-width="${wA}" fill="none"/>
      <path d="M150 113 C 210 113, 210 ${75 + wH / 2 - wP / 2} 260 ${75 + wH / 2 - wP / 2}" stroke="var(--nh-liq)" stroke-opacity=".55" stroke-width="${wP}" fill="none"/>
      <rect x="260" y="${75 - wH / 2 - 4}" width="60" height="${wH + 8}" rx="8" fill="var(--nh-card)" stroke="var(--nh-ok)" stroke-width="1.5"/>
      <text x="290" y="70" font-size="11" text-anchor="middle" class="mut">COP</text>
      <text x="290" y="88" font-size="16" font-weight="700" text-anchor="middle">${f(v.cop, 2)}</text>
      <path d="M320 75 H 360" stroke="var(--nh-sup)" stroke-opacity=".6" stroke-width="${wH}" fill="none"/>
      <rect x="360" y="40" width="158" height="70" rx="8" fill="none" stroke="var(--nh-sup)" stroke-width="1.5"/>
      <text x="370" y="60" font-size="12" class="mut">Warmte naar het water</text>
      <text x="370" y="88" font-size="22" font-weight="700">${f(h, 2)} kW</text>
      <text x="370" y="104" font-size="11" class="mut">${f(v.flow, 0)} L/min × ${f(v.dt, 1)} K</text>
    </svg>${ok ? "" : `<div class="nh-sub">Geen balans: compressor uit of geen debiet.</div>`}</div>`;
  }

  // ── processchema ──
  function badge(x, y, label, value, color, w = 96) {
    return `<g class="badge"><rect x="${x}" y="${y}" width="${w}" height="34" rx="6" stroke="${color}"/>
      <text x="${x + w / 2}" y="${y + 13}" font-size="10" text-anchor="middle" fill="${color}" style="fill:${color}">${esc(label)}</text>
      <text x="${x + w / 2}" y="${y + 28}" font-size="13" font-weight="700" text-anchor="middle">${value}</text></g>`;
  }

  function schematic(v) {
    const comp = isNum(v.comp_hz) && v.comp_hz > 0;
    const water = isNum(v.flow) && v.flow > 0;
    const rf = comp ? " flow" : "";
    const wf = water ? " flow" : "";
    const evi = v.has_evi;
    const aux = v.aux_heater === true;
    const fanOn = isNum(v.fan) && v.fan > 0;
    const dhw = v.has_dhw;
    return `<div class="nh-box"><h3>Koudemiddelkring (links) en verwarmingscircuit (rechts)</h3>
    <div class="nh-scroll"><svg viewBox="0 0 1000 470" role="img" aria-label="Processchema warmtepomp">
      <rect class="zone" x="6" y="6" width="482" height="458" rx="14" fill="rgba(28,126,214,.06)"/>
      <text x="20" y="28" font-size="12" font-weight="700" fill="var(--nh-suc)" style="fill:var(--nh-suc)">KOUDEMIDDEL R290</text>
      <rect class="zone" x="592" y="6" width="402" height="458" rx="14" fill="rgba(232,89,12,.06)"/>
      <text x="606" y="28" font-size="12" font-weight="700" fill="var(--nh-sup)" style="fill:var(--nh-sup)">VERWARMINGSWATER &amp; WONING</text>

      <!-- leidingen koudemiddel -->
      <path class="pipe${rf}" stroke="var(--nh-suc)" d="M100 160 V 92 H 252"/>
      <path class="pipe${rf}" stroke="var(--nh-hot)" d="M348 92 H 540 V 150"/>
      <path class="pipe${rf}" stroke="var(--nh-liq)" d="M520 330 V 372 H 392"/>
      <path class="pipe${rf}" stroke="var(--nh-liq)" d="M300 395 V 412"/>
      <path class="pipe${rf}" stroke="var(--nh-two)" d="M270 430 H 100 V 336"/>
      ${evi ? `<path class="pipe${rf}" stroke="var(--nh-evi)" stroke-width="3" stroke-dasharray="5 5" d="M300 345 V 140"/>` : ""}

      <!-- verdamper + ventilator -->
      <g>
        <rect class="comp" x="18" y="160" width="172" height="176" rx="12"/>
        <text x="105" y="180" font-size="12" font-weight="700" text-anchor="middle">Verdamper</text>
        <g transform="translate(70 222)"><g class="${fanOn && comp ? "spin" : ""}">
          <circle r="24" fill="none" stroke="var(--nh-suc)" stroke-width="2"/>
          <path d="M0 0 C 6 -10, 4 -20, 0 -22 C -4 -20, -6 -10, 0 0 Z" fill="var(--nh-suc)"/>
          <path d="M0 0 C 6 -10, 4 -20, 0 -22 C -4 -20, -6 -10, 0 0 Z" fill="var(--nh-suc)" transform="rotate(120)"/>
          <path d="M0 0 C 6 -10, 4 -20, 0 -22 C -4 -20, -6 -10, 0 0 Z" fill="var(--nh-suc)" transform="rotate(240)"/>
          <circle r="4" fill="var(--nh-fg)"/></g></g>
        ${[112, 124, 136, 148, 160].map((x) => `<line x1="${x}" y1="200" x2="${x}" y2="246" stroke="var(--nh-two)" stroke-width="2"/>`).join("")}
        <text x="105" y="263" font-size="12" text-anchor="middle">Ventilator <tspan font-weight="700">${f(v.fan, 0, " Hz")}</tspan></text>
        <text x="105" y="279" font-size="12" text-anchor="middle" class="mut">${f(isNum(v.fan) ? v.fan * FAN_RPM_PER_HZ : null, 0, " rpm")}</text>
        <text x="105" y="295" font-size="12" text-anchor="middle" class="mut">buiten T1 ${f(v.t1, 0, "°")}</text>
        <text x="105" y="311" font-size="12" text-anchor="middle" class="mut">verdamper T2 ${f(v.t2, 0, "°")}</text>
        <text x="105" y="328" font-size="12" text-anchor="middle" font-weight="700" fill="${v.defrost ? "var(--nh-warn)" : "var(--nh-muted)"}" style="fill:${v.defrost ? "var(--nh-warn)" : "var(--nh-muted)"}">${v.defrost ? "Ontdooien" : `ontdooid vandaag ${f(v.defrosts_today)}×`}</text>
      </g>

      <!-- compressor -->
      <g>
        <rect class="comp" x="252" y="48" width="96" height="92" rx="12"/>
        <text x="300" y="66" font-size="11" text-anchor="middle" class="mut">Compressor</text>
        <text x="300" y="94" font-size="24" font-weight="700" text-anchor="middle">${f(v.comp_hz)}<tspan font-size="12"> Hz</tspan></text>
        <text x="300" y="112" font-size="11" text-anchor="middle" class="mut">doel ${f(v.comp_target)} · ${f(v.phase_a, 1, " A")}</text>
        <text x="300" y="128" font-size="11" text-anchor="middle" class="mut">IPM ${f(v.ipm, 0, "°")}</text>
      </g>
      ${badge(122, 50, "Zuiggas T4", f(v.t4, 0, " °C"), "var(--nh-suc)", 104)}
      ${badge(370, 50, "Persgas T5", f(v.t5, 0, " °C"), "var(--nh-hot)", 100)}
      ${badge(370, 104, "Druk HD / LD", `${f(v.hp_sat, 0, "°")} / ${f(v.lp_sat, 0, "°")}`, "var(--nh-muted)", 100)}

      <!-- economizer (EVI) -->
      <g class="${evi ? "" : "dim"}">
        <rect class="comp" x="208" y="300" width="184" height="95" rx="12" stroke="var(--nh-evi)"/>
        <text x="300" y="320" font-size="12" font-weight="700" text-anchor="middle" fill="var(--nh-evi)" style="fill:var(--nh-evi)">Economizer (EVI)</text>
        <text x="300" y="340" font-size="12" text-anchor="middle">in T8 ${f(v.t8, 0, "°")} · uit T9 ${f(v.t9, 0, "°")}</text>
        <text x="300" y="358" font-size="12" text-anchor="middle">EVI-klep <tspan font-weight="700">${f(v.evi)}</tspan> stappen</text>
        <text x="300" y="380" font-size="11" text-anchor="middle" class="mut">${evi ? "dampinjectie naar compressor" : "niet actief"}</text>
      </g>

      <!-- expansieventiel -->
      <g>
        <rect class="comp" x="270" y="412" width="60" height="36" rx="8"/>
        <path d="M282 420 L300 430 L282 440 Z M318 420 L300 430 L318 440 Z" fill="var(--nh-two)"/>
        <text x="340" y="428" font-size="11" class="mut">Expansieventiel</text>
        <text x="340" y="444" font-size="13" font-weight="700">${f(v.eev)} stappen</text>
      </g>

      <!-- platenwisselaar (condensor) -->
      <g>
        <rect class="comp" x="500" y="150" width="92" height="180" rx="12" stroke-width="2.5"/>
        ${[516, 532, 548, 564, 578].map((x, i) => `<line x1="${x}" y1="176" x2="${x}" y2="288" stroke="${i % 2 ? "var(--nh-ret)" : "var(--nh-hot)"}" stroke-width="3" stroke-opacity=".7"/>`).join("")}
        <text x="546" y="168" font-size="11" font-weight="700" text-anchor="middle">Condensor</text>
        <text x="546" y="304" font-size="11" text-anchor="middle" class="mut">plaat ${f(v.plate, 0, "°")}</text>
        <text x="546" y="320" font-size="11" text-anchor="middle" class="mut">T3 ${f(v.t3, 0, "°")}</text>
      </g>

      <!-- waterzijde -->
      <path class="pipe${wf}" stroke="var(--nh-sup)" d="M592 190 H 812"/>
      <path class="pipe${wf}" stroke="var(--nh-ret)" d="M812 300 H 592"/>
      ${badge(604, 140, "Aanvoer T7", f(v.t7, 1, " °C"), "var(--nh-sup)")}
      ${badge(604, 312, "Retour T6", f(v.t6, 1, " °C"), "var(--nh-ret)")}
      <g>
        <circle cx="690" cy="190" r="18" class="comp" stroke="var(--nh-ok)"/>
        <path d="M684 180 L700 190 L684 200 Z" fill="var(--nh-ok)"/>
        <text x="690" y="228" font-size="11" text-anchor="middle" class="mut">Pomp ${f(v.pump_pwm, 0, "%")}</text>
      </g>
      ${badge(706, 312, "Debiet · ΔT", `${f(v.flow, 0)} L/min · ${f(v.dt, 1)} K`, "var(--nh-two)", 102)}
      <g class="${aux ? "" : "dim"}">
        <rect class="comp" x="730" y="166" width="70" height="48" rx="8" stroke="${aux ? "var(--nh-hot)" : "var(--nh-muted)"}"/>
        <text x="765" y="185" font-size="11" font-weight="700" text-anchor="middle">Bijverw.</text>
        <text x="765" y="203" font-size="11" text-anchor="middle" class="mut">${aux ? "aan" : `start ${f(v.aux_start, 0, "°")}`}</text>
      </g>
      ${dhw ? `<g><rect class="comp" x="700" y="50" width="100" height="60" rx="10" stroke="var(--nh-liq)"/>
        <text x="750" y="70" font-size="11" text-anchor="middle" class="mut">Tapwater</text>
        <text x="750" y="94" font-size="18" font-weight="700" text-anchor="middle">${f(v.dhw, 0, "°")}</text>
        <path d="M690 172 V 110" stroke="var(--nh-liq)" stroke-width="3" stroke-dasharray="5 5"/></g>` : ""}

      <!-- woning -->
      <g>
        <path d="M812 120 L 898 60 L 984 120 V 450 H 812 Z" class="comp" stroke="var(--nh-evi)"/>
        <text x="898" y="110" font-size="12" font-weight="700" text-anchor="middle">Woning</text>
        <text x="898" y="146" font-size="28" font-weight="700" text-anchor="middle">${f(v.room, 1, "°")}</text>
        <text x="898" y="164" font-size="11" text-anchor="middle" class="mut">${isNum(v.room_target) ? `doel ${f(v.room_target, 1, " °C")}` : "geen kamervoeler"}</text>
        <g transform="translate(838 182)">${[0, 14, 28, 42, 56, 70, 84, 98].map((x) => `<rect x="${x}" y="0" width="10" height="80" rx="3" fill="none" stroke="var(--nh-sup)" stroke-width="2"/>`).join("")}</g>
        <text x="898" y="284" font-size="11" text-anchor="middle" class="mut">radiatoren</text>
        <text x="824" y="324" font-size="11" class="mut">Adaptief</text><text x="972" y="324" font-size="11" text-anchor="end">${esc(v.adaptive_mode || "—")}</text>
        <text x="824" y="344" font-size="11" class="mut">Tijdconst.</text><text x="972" y="344" font-size="11" text-anchor="end">${f(v.tau_h, 0, " uur")}</text>
        <text x="824" y="364" font-size="11" class="mut">Verlies</text><text x="972" y="364" font-size="11" text-anchor="end">${f(v.ua_w_k, 0, " W/K")}</text>
        <text x="824" y="384" font-size="11" class="mut">Capaciteit</text><text x="972" y="384" font-size="11" text-anchor="end">${f(v.capacity_kwh_k, 1, " kWh/K")}</text>
        <text x="824" y="404" font-size="11" class="mut">Model</text><text x="972" y="404" font-size="11" text-anchor="end">${v.model_ready ? "klaar" : (isNum(v.model_samples) ? `leert ${v.model_samples}/${v.model_needed}` : "—")}</text>
        <text x="824" y="428" font-size="11" class="mut">Buiten 24 u</text><text x="972" y="428" font-size="11" text-anchor="end">${isNum(v.forecast_min) ? `${f(v.forecast_min, 0)} tot ${f(v.forecast_max, 0, " °C")}` : "—"}</text>
      </g>
    </svg></div>
    <div class="nh-legend">
      <span><i style="background:var(--nh-hot)"></i>persgas</span><span><i style="background:var(--nh-liq)"></i>vloeistof</span>
      <span><i style="background:var(--nh-evi)"></i>EVI-injectie</span><span><i style="background:var(--nh-two)"></i>2-fase</span>
      <span><i style="background:var(--nh-suc)"></i>zuiggas</span><span><i style="background:var(--nh-sup)"></i>aanvoer</span>
      <span><i style="background:var(--nh-ret)"></i>retour</span>
    </div></div>`;
  }

  // ── stooklijn met werkpunt ──
  function curve(v) {
    const pts = Array.isArray(v.curve_points) && v.curve_points.length >= 2 ? v.curve_points : null;
    const W = 420, H = 200, L = 34, R = 10, T = 10, B = 26;
    const tx = (t) => L + ((t + 20) / 40) * (W - L - R);
    const lo = isNum(v.curve_min) ? v.curve_min : 25, hi = isNum(v.curve_max) ? v.curve_max : 55;
    const ty = (s) => T + (1 - (s - 20) / 40) * (H - T - B);
    const val = (t) => {
      let i = 1;
      if (t > pts[pts.length - 2][0]) i = pts.length - 1; else while (i < pts.length - 1 && t > pts[i][0]) i++;
      const [t0, s0] = pts[i - 1], [t1, s1] = pts[i];
      return Math.max(lo, Math.min(hi, s0 + (s1 - s0) / (t1 - t0) * (t - t0)));
    };
    let svg = "";
    for (const s of [20, 30, 40, 50, 60]) svg += `<line x1="${L}" x2="${W - R}" y1="${ty(s)}" y2="${ty(s)}" stroke="var(--nh-line)"/><text x="${L - 4}" y="${ty(s) + 4}" font-size="10" text-anchor="end" class="mut">${s}°</text>`;
    for (const t of [-20, -10, 0, 10, 20]) svg += `<text x="${tx(t)}" y="${H - 8}" font-size="10" text-anchor="middle" class="mut">${t}°</text>`;
    if (pts) {
      let d = "";
      for (let t = -20; t <= 20; t += 1) d += `${d ? "L" : "M"}${tx(t).toFixed(1)} ${ty(val(t)).toFixed(1)} `;
      svg += `<path d="${d}" fill="none" stroke="var(--nh-sup)" stroke-width="3"/>`;
      for (const [t, s] of pts) svg += `<circle cx="${tx(t)}" cy="${ty(s)}" r="4" fill="var(--nh-card)" stroke="var(--nh-sup)" stroke-width="2"/>`;
    }
    const x = isNum(v.outdoor_effective) ? v.outdoor_effective : v.t1;
    if (isNum(x) && isNum(v.t7)) {
      svg += `<circle cx="${tx(Math.max(-20, Math.min(20, x)))}" cy="${ty(v.t7)}" r="6" fill="var(--nh-ret)"/>`;
    }
    if (pts && isNum(x)) {
      svg += `<circle cx="${tx(Math.max(-20, Math.min(20, x)))}" cy="${ty(val(x))}" r="6" fill="none" stroke="var(--nh-fg)" stroke-width="2"/>`;
    }
    return `<div class="nh-box"><h3>Stooklijn en werkpunt</h3>
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Stooklijn">${svg}</svg>
      <div class="nh-list">
        <span>Buiten (gemiddeld)</span><span>${f(x, 1, " °C")}</span>
        <span>Stooklijn wil</span><span>${pts ? f(v.curve_setpoint, 0, " °C") : "—"}</span>
        <span>Aanvoer nu <span style="color:var(--nh-ret)">●</span></span><span>${f(v.t7, 1, " °C")}</span>
        <span>Status</span><span>${esc(v.curve_enabled ? (v.curve_status || "aan") : "stooklijn uit")}</span>
      </div></div>`;
  }

  function status(v) {
    const yes = (b, warn) => (b ? `<span class="${warn ? "warn" : "ok"}">ja</span>` : "<span>nee</span>");
    return `<div class="nh-box"><h3>Bedrijfsstatus en beveiliging</h3><div class="nh-list">
      <span>In bedrijf</span>${yes(v.run)}
      <span>Wacht op bedrijf</span>${yes(v.waiting)}
      <span>Temperatuur bereikt</span>${yes(v.reached)}
      <span>Ontdooien</span>${yes(v.defrost, true)}
      <span>Olieretour</span>${yes(v.oil_return, true)}
      <span>Vorstbeveiliging</span>${yes(v.antifreeze1 || v.antifreeze2, true)}
      <span>Bijverwarming</span>${yes(v.aux_heater, true)}
      <span>Actieve storingen</span><span class="${v.faults ? "bad" : "ok"}">${f(v.faults)}</span>
      <span>Ontdooiingen vandaag</span><span>${f(v.defrosts_today)}</span>
      <span>COP vandaag / seizoen</span><span>${f(v.cop_today, 2)} / ${f(v.spf, 2)}</span>
    </div></div>`;
  }

  function html(v) {
    if (!v || typeof v !== "object") return `<div class="nh"><div class="nh-empty">Nog geen gegevens van de warmtepomp.</div></div>`;
    return `<div class="nh">${head(v)}${kpis(v)}${balance(v)}${schematic(v)}<div class="nh-row2">${curve(v)}${status(v)}</div></div>`;
  }

  function render(root, v) {
    const key = JSON.stringify(v || null);
    if (root.__nhKey === key) return;
    root.__nhKey = key;
    root.innerHTML = `<style>${CSS}</style>${html(v)}`;
  }

  window.NextHomeySchema = { render, html, CSS, VERSION };

  // ── Home Assistant-kaart ──
  if (typeof HTMLElement !== "undefined" && window.customElements && !customElements.get("next-homey-schema-card")) {
    class NextHomeySchemaCard extends HTMLElement {
      setConfig(config) {
        this._config = { entity: "sensor.next_homey_process_schema", ...(config || {}) };
        if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      }
      set hass(hass) {
        if (!this._config) this.setConfig({});
        const st = hass.states[this._config.entity];
        if (!this._card) {
          this._card = document.createElement("ha-card");
          this._body = document.createElement("div");
          this._body.style.padding = "12px";
          this._card.appendChild(this._body);
          this.shadowRoot.appendChild(this._card);
        }
        if (!st) {
          this._body.innerHTML = `<div style="padding:8px">Entiteit <b>${esc(this._config.entity)}</b> niet gevonden. Staat de integratie Next Heatpump Homey-port op versie 0.12 of nieuwer?</div>`;
          this._body.__nhKey = null;
          return;
        }
        render(this._body, st.attributes.values);
      }
      getCardSize() { return 16; }
      getGridOptions() { return { columns: "full", rows: "auto" }; }
      static getStubConfig() { return { entity: "sensor.next_homey_process_schema" }; }
    }
    customElements.define("next-homey-schema-card", NextHomeySchemaCard);
    window.customCards = window.customCards || [];
    window.customCards.push({ type: "next-homey-schema-card", name: "Next warmtepomp — processchema",
      description: "Koudemiddelkring, verwarmingscircuit, energiebalans en stooklijn van de Next R290-warmtepomp." });
  }
})();
