# Next Heatpump R290 — Homey-port

Uitgebreide variant van [Next_heatpump](https://github.com/B0bWa/Next_heatpump) voor Home Assistant,
voor de Heative/SolarEast Next R290 (hardware-gelijk aan de Adlar Castra Aurora II), uitgelezen via
Modbus TCP met een RS485-gateway zoals de Elfin EW11A.

> **Gebaseerd op het werk van HHI.** De registerkaart en de functies die hier stap voor stap worden
> toegevoegd, komen uit de Homey-app
> [Adlar Warmtepomp Modbus](https://github.com/hhi/org.hhi.adlar-heatpump-modbus) van HHI.
> Dit is een eigen Python-implementatie voor Home Assistant, **geen officiële versie** van die app
> en niet door HHI ondersteund. Problemen met deze integratie horen hier thuis, niet bij HHI.

## Verbinding: Modbus of Tuya

Bij het toevoegen kies je hoe de pomp verbonden is:

* **Modbus TCP** (aanbevolen) — via een RS485-gateway zoals de Elfin EW11A. Alle functies.
* **Tuya lokaal** — via de wifi-module van de pomp, zonder extra hardware. Nodig: IP-adres, *device ID*,
  *local key* (uit het [Tuya IoT-ontwikkelaarsplatform](https://iot.tuya.com)) en de protocolversie (meestal 3.3
  of 3.4). De DP-nummers komen uit HHI's Tuya-app voor de Adlar Aurora.

| Functie | Modbus | Tuya |
|---|---|---|
| Temperaturen, debiet, vermogen, energieteller, aan/uit, modus, setpoints verwarming en tapwater | ✅ | ✅ |
| Werkstand (Standaard/Boost/Eco), stooklijnkeuze pomp | ✅ | ✅ |
| COP & energie, stooklijn in HA, slimme regeling, weekrapport | ✅ | ✅ |
| Nachtstand | ✅ Eco + compressor-/ventilatorgrens | ⚠️ alleen Eco (geen P88/P89) |
| Storingen | ✅ alle foutbits | ⚠️ één storingscode |
| Setpoint koelen / vloerverwarming, geforceerde besturing | ✅ | ❌ |
| P- en L-parameters, registerscan, relais/ingangen | ✅ | ❌ |
| CV-ketel-detectie (gebouwmodel) | ✅ relais of P22 | ❌ (leren pauzeert dan niet) |

Stap-voor-stap installatie met Tuya: [docs/installatie-tuya.md](docs/installatie-tuya.md).

Entiteiten die via Tuya niet bestaan, worden bij een Tuya-verbinding niet aangemaakt. Tuya kan kort wegvallen
als de pomp met de cloud bezig is; de integratie probeert het dan de volgende cyclus opnieuw.

## ⚠️ Niet tegelijk gebruiken met Next_heatpump

Beide integraties lezen dezelfde RS485-bus uit. Laat er maar **één tegelijk** actief:
*Instellingen → Apparaten & diensten → integratie → ⋮ → Uitschakelen*. Een uitgeschakelde integratie
leest niets meer uit; je kunt later met één klik terugwisselen.

Entiteiten van deze integratie beginnen met `next_homey_` (bijv. `sensor.next_homey_water_outlet_temp_t7`),
zodat ze nooit botsen met die van Next_heatpump.

## Wat zit er nu in (fase 1 — registerbasis)

Alles van Next_heatpump, plus:

| Onderdeel | Nieuw |
|---|---|
| Status/fouten | Alle bits van 0x0000–0x0009 (status 2, fout 3, systeemfout 2, driverfouten) in één batch per cyclus. Sensor **Active Faults**: aantal actieve storingen + namen als attribuut. De losse nieuwe foutbits staan standaard uit. |
| Relais & ingangen | 0x0019–0x001F (compressor-, pomp-, klepuitgangen, schakelaarstanden) — diagnostisch, standaard uit. |
| Sensoren | AC Input Voltage (0x0044), actieve setpoint-grenzen (0x00FA–0x00FF), zone 1/2, buffervat, fase B/C, smart-grid-status (0x0072–0x007D, standaard uit). |
| Unit Control 0x0330 | Alleen-lezen (o.a. geforceerd ontdooien, sterilisatie). Schrijven bewust niet ontsloten. |
| P-parameters | Alle 263 installateursparameters (P00–P262) als instelbare entiteit (keuzelijst waar de betekenis bekend is). Standaard **uit** — schakel per entiteit in. |
| L-parameters | Alle 26 L-parameters (o.a. sterilisatie, retourcirculatie, **DIY-stooklijn L27–L29**, energieboekhouding L30–L36). |

Blokken die jouw unit/firmware niet kent, worden na één poging onthouden en overgeslagen.

## Processchema

Sinds 0.12 levert de integratie een eigen dashboardkaart mee: `custom:next-homey-schema-card`. Die toont de
koudemiddelkring (verdamper, compressor, economizer/EVI, condensor, expansieventiel), het verwarmingscircuit met
pomp, bijverwarming en woning, de kerncijfers, de energiebalans (omgevingswarmte + stroom = warmte), de stooklijn
met het werkpunt en de bedrijfsstatus. Leidingen bewegen als de compressor of de waterpomp draait.

De kaart wordt automatisch geladen; na een update van de integratie eenmaal de browser verversen. Gebruik:

```yaml
type: custom:next-homey-schema-card
entity: sensor.next_homey_process_schema   # standaard, mag weg
```

In `dashboard/next_homey_dashboard.yaml` staat hij op het tabblad **Schema** (paneelweergave). De waarden komen
uit `sensor.next_homey_process_schema` (attribuut `values`, niet in de database). De webapp gebruikt hetzelfde
schema op zijn tabblad Schema.

## Fase 2 — COP en energie

| Entiteit | Wat |
|---|---|
| `COP` | Momentane COP. Alleen bij draaiende compressor, niet tijdens ontdooien, en alleen tussen 0,5 en 8. Attribuut `method` toont de bron. |
| `Electrical Power Used` | Het vermogen waarmee gerekend wordt: externe kWh-meter als die is ingesteld, anders *Unit Input Power* van de pomp. |
| `Heat Produced` | Geleverde warmte in kWh (totaalteller, bruikbaar in het Energie-dashboard of een *utility meter*). |
| `Defrost Heat` | Warmte die tijdens ontdooien aan het water is onttrokken. |
| `Electrical Energy` | Stroomverbruik in kWh (van de externe meter of uit het vermogen berekend). |
| `COP 1h / 24h / 7d / 30d` | Rollende COP: netto warmte ÷ stroom in die periode. Blijft leeg tot er genoeg historie is. |
| `COP Today` | Sinds middernacht. |
| `SPF Season` | Gemeten seizoensrendement sinds 1 oktober (stookseizoen 1 okt – 15 mei). |
| `SCOP (EN 14825)` | COP per buitentemperatuurklasse, gewogen volgens EN 14825 (gemiddeld klimaat). Vergelijkbaar met het energielabel. Attribuut `scop_bins` toont de klassen. |
| `Defrost Count / Defrosts Today / Defrost Time` | Aantal ontdooicycli en totale ontdooitijd. |

> **Let op: TFT-display nodig voor het vermogen van de pomp.** De pomp werkt *Unit Input Power*, *Unit Input
> Current* en *Unit Input Voltage* (0x005A–0x005C) alleen bij zolang het TFT-display is aangesloten. Zonder
> display (bijvoorbeeld met de gateway op de displaypoort) blijven ze op hun laatste waarde staan, op welke
> poort je ook leest. Gezien bij firmware 4.25 (protocol V1.30) en bij een nieuwere versie. Lees dan via de
> andere RS485-poort met het display aan, of stel een externe kWh-meter in. Zonder externe meter waarschuwt de
> gezondheidscheck als een van deze waarden vastloopt (ook *Compressor Phase Current* en *AC Input Voltage/Current*, die zonder
> display evenmin worden bijgewerkt). *AC Input Voltage/Current* (0x0044/0x0045) lopen wel altijd mee, maar zijn te grof
> (hele ampères, spanning na de gelijkrichter) om er een betrouwbaar vermogen van te maken.

**Rekenwijze.** Warmte = debiet × cp × (T7 − T6), met cp = 4,186 (water) of 3,85 als P254 op
antivries staat. Periode-COP's zijn *energiegewogen* (totale netto warmte ÷ totale stroom in die
periode), inclusief stand-by en ontdooien: het eerlijke systeemrendement. Als de compressor stilstaat
telt de warmte als 0, omdat de temperaturen in hele graden komen en ΔT anders tussen 0 en 1 °C
springt. De tellers en historie worden bewaard over herstarts heen.

**Externe kWh-meter.** Kies in de opties een vermogens- en/of energie-entiteit (bijv. een
PC311-Z-TY via Zigbee2MQTT). W/kW en Wh/kWh worden automatisch omgerekend. Valt de meter even weg,
dan rekent de integratie tijdelijk met de interne meting zonder dubbel te tellen.
Geeft de meter zijn energiestand maar af en toe door (bij Zigbee gebruikelijk), dan telt de integratie
tussendoor uit het vermogen en stelt bij zodra de meterstand verandert. Opnieuw beginnen met tellen: actie
`next_heatpump_homey.reset_energy`.

## Fase 3 — stooklijn, nachtstand, verbinding en registerscan

### Verbinding
`binary_sensor.next_homey_pump_connected` staat **uit** als HA de pomp niet bereikt, bijv. omdat de
schakelaar op het TFT-display staat (EW11A zonder spanning). De integratie stopt dan direct met
de pollcyclus; energie en COP pauzeren en lopen daarna gewoon door. Stooklijn en nachtstand zetten
na het terugschakelen opnieuw wat volgens het schema hoort.

### Stooklijn (in Home Assistant)
Zet `switch.next_homey_heating_curve_control` aan. De integratie berekent dan het aanvoersetpoint en
schrijft het naar *Temp. Set Heating*. De stooklijn van de pomp zelf (*Heating Setting Curve*) wordt
daarvoor op *Off* gezet en bij uitschakelen teruggezet.

| Instelling | Standaard |
|---|---|
| Aanvoer bij −10 °C / bij 15 °C (rechte lijn daartussen, ook daarbuiten doorgetrokken) | 45 / 30 °C |
| Extra steunpunten bij −5, 0, 5 en 10 °C (0 = niet gebruikt) | 0 |
| Traagheid: buitentemperatuur middelen over (0,5–6 uur) | 0,5 uur |
| Minimum / maximum | 25 / 55 °C |
| Windcorrectie: °C 'kouder' per 10 km/h wind (weer-entiteit in de opties) | 0 = uit |
| Binnencorrectie: °C extra aanvoer per °C te koud binnen (thermostaat of sensor in de opties) | 0 = uit |
| Gewenste binnentemperatuur | 20,5 °C |

**Traagheid.** Standaard middelt de stooklijn de buitentemperatuur over een half uur. Bij radiatoren en een
huis dat langzaam afkoelt geeft 1,5–3 uur een rustiger aanvoer: een koude windvlaag of een zonnig uur laat het
setpoint dan niet meteen meebewegen. Na een herstart begint het gemiddelde opnieuw. Het attribuut
`outdoor_avg_hours` toont de ingestelde tijd.

**Steunpunten.** Standaard is de stooklijn een rechte lijn tussen −10 en 15 °C. Zet je een tussenpunt op
een waarde, dan loopt de lijn via dat punt: tussen twee punten recht, buiten −10 en 15 °C wordt het
buitenste stuk doorgetrokken. Radiatoren hebben bij matige kou vaak relatief iets meer nodig dan een rechte
lijn geeft; met een iets hoger punt bij 0 °C (bijv. 41 in plaats van 39) maak je daar een lichte knik.
Het attribuut `curve_points` van `sensor.next_homey_heating_curve_setpoint` toont de punten die in gebruik zijn.
Entiteiten: `number.next_homey_heating_curve_supply_at_minus_5degc`, `…_at_0degc`, `…_at_plus_5degc`
en `…_at_plus_10degc` (let op: het punt bij −10 °C heet om historische redenen `…_at_10degc`).

De buitentemperatuur (T1 van de pomp) wordt over 30 minuten gemiddeld, correcties zijn begrensd op ±5 °C,
het setpoint is een heel getal en wordt hooguit eens per 10 minuten aangepast. Alleen actief in de modi
*Heating* en *Hot Water + Heating*. `sensor.next_homey_heating_curve_setpoint` toont altijd wat de
stooklijn berekent (ook als hij uit staat) — handig om eerst mee te kijken.

> Zolang de stooklijn aan staat, wordt een met de hand gewijzigd *Temp. Set Heating* weer overschreven.
> De eigen DIY-stooklijn van de pomp (L27–L29) wordt niet aangestuurd: de schaal van L28 is nog niet
> bevestigd en oudere firmware (zoals 4.25) kent hem mogelijk niet.

### Nachtstand
Nagebootste versie van de nachtmodus uit nieuwere Heative-firmware: tussen *Night Mode Start* en
*Night Mode End* zet de integratie *Running Mode* op Eco (Silent) met *Silent Mode – Compressor Max
Frequency* (P88) op de ingestelde waarde. Optioneel ook een lagere ventilatorgrens (*Night Mode Max Fan
Frequency*, P89; 0 = niet aanpassen) — stiller, maar te laag kost COP en geeft vaker ontdooien. Daarna wordt
teruggezet wat er stond. Gelijke begin- en
eindtijd = 24-uursbedrijf. Wordt het tijdens de nacht op het display veranderd, dan zet de integratie
het bij de volgende cyclus weer goed.

### Registerscan
Om uit te zoeken welk register een display-instelling gebruikt (bijv. de echte nachtmodus na een
firmware-update):

1. *Ontwikkelhulpmiddelen → Acties* → `next_heatpump_homey.register_scan` (naam bijv. `voor`).
2. Wijzig de instelling op het display (schakelaar naar TFT, wijzigen, terug naar EW11A).
3. Nog een scan (`na`), daarna `next_heatpump_homey.compare_scans`.

De verschillen verschijnen als melding; de scans staan in `/config/next_homey_scans`. Een scan duurt
een paar minuten. Let op: meetwaarden veranderen vanzelf — kijk naar registers die logisch bij je
wijziging passen.

## Fase 4 — slimme regeling

Regelt de aanvoertemperatuur op de **binnentemperatuur**. Nodig: een binnentemperatuur in de opties
(thermostaat of sensor). Stand via `select.next_homey_adaptive_control`:

| Stand | Wat |
|---|---|
| Uit | Niets, alleen het gebouwmodel leert op de achtergrond. |
| Meekijken | Berekent het advies (`sensor.next_homey_adaptive_setpoint`) en schrijft niets. Het I-deel loopt dan niet op. |
| Actief | Schrijft het advies elke 5 minuten naar *Temp. Set Heating* (stooklijn van de pomp gaat op *Off*). Neemt het over van de stooklijn uit fase 3. |

**Regelaar.** Positionele PI bovenop de stooklijn van fase 3 (dezelfde lijn, mét windcorrectie, zonder de
binnencorrectie): advies = stooklijn + Kp·fout + I. Standaard Kp = 3 en integratietijd 3 uur (HHI-preset
voor radiatoren). Het I-deel bouwt alleen op als het verschil > 0,1 °C is, en pauzeert bij ontdooien,
afremmen, buiten de verwarmingsmodus, op de grenzen en als het setpoint met de hand is gewijzigd.
Binnen 0,2 °C van het doel wordt naar beneden afgerond (zuinige kant).

**Kamerthermostaat die de pomp schakelt (bijv. EMOS).** Is de binnentemperatuur een `climate`-entiteit en
staat *Follow Thermostat Setpoint* aan (standaard), dan is het **setpoint van de thermostaat** het doel. Het
eigen schema en voorverwarmen worden dan niet gebruikt — dat doet het programma van de thermostaat. Zolang de
thermostaat de pomp heeft uitgezet (`hvac_action` = idle, of de pomp staat stil en wacht), pauzeert het I-deel.
De regeling stuurt dan alleen de aanvoertemperatuur: zo laag als nodig, zodat de pomp lange, zuinige runs maakt
en de thermostaat zo min mogelijk aan/uit hoeft.

**Schema en voorverwarmen** (alleen zonder thermostaat-volgen). Comforttemperatuur tussen *Comfort Start* en *Comfort End*, daarbuiten de
verlaagde temperatuur (gelijk aan comfort = geen verlaging). Voor de comfortstart rekent het gebouwmodel uit
hoe lang opwarmen duurt en begint op tijd (max. 8 uur; zonder model 1 uur per °C).

**Afremmen.** Is het binnen meer dan *Adaptive Coast Threshold* te warm (bijv. zon), dan gaat het advies
1,5 °C per cyclus omlaag, maximaal 2 uur.

**Gebouwmodel.** Leert per uur uit binnen-/buitentemperatuur, geleverde warmte (vertraagd voor de
radiatoren) en zon. Zonbron: het opwekvermogen van zonnepanelen (in de opties; ze hoeven niet op dit huis
te liggen, als ze maar in de buurt zijn), of anders een schatting uit de zonnestand (`sun.sun`) en de bewolking
van de weer-entiteit: warmtecapaciteit, warmteverlies (W/K) en
de tijdconstante. Na ± 48 bruikbare uren klaar. Het leren **pauzeert** als de CV-ketel kan bijspringen:
via de relaisuitgang van de pomp als die leesbaar is, anders zolang de buitentemperatuur onder P22
(*Electric Heater Allow Start Temp.*) ligt. `binary_sensor.next_homey_boiler_possibly_active` toont dit.
Opnieuw beginnen: actie `next_heatpump_homey.reset_building_model`.

**Energieprijs (optioneel, standaard uit).** Kies in de opties een prijssensor die de prijzen als lijst in
zijn attributen heeft (bijv. Nord Pool `raw_today`/`raw_tomorrow`, of Enever) en zet
`switch.next_homey_price_optimization` aan. In de goedkoopste uren (standaard 25 %) wordt de gewenste
binnentemperatuur 0,5 °C verhoogd, in de duurste 0,5 °C verlaagd. Het attribuut `price_status` laat zien of
de prijslijst herkend wordt. Stappen voor Enever (all-in prijzen per Nederlandse leverancier) en andere
bronnen: [docs/energieprijzen.md](docs/energieprijzen.md).

> Begin met **Meekijken** en vergelijk een paar dagen het advies met wat de pomp nu doet.

## Fase 5 — rapportage en diagnose

**Gezondheidscheck** (`sensor.next_homey_health_status`, `binary_sensor.next_homey_health_problem`). Waarschuwt pas
als iets een tijd aanhoudt:

| Controle | Wanneer |
|---|---|
| Vastgelopen meetwaarde | T6/T7 8 uur, persgas 6 uur, vermogen 3 uur compressortijd onveranderd; buitentemperatuur 24 uur |
| Sensor niet aangesloten | −40 °C of lager op T1, T6 of T7 |
| Aanvoer lager dan retour | > 1 °C, 30 min, compressor verwarmt (niet bij ontdooien of koelen) |
| Geen debiet | 5 min bij draaiende compressor |
| Externe kWh-meter / binnentemperatuur weg | 15 resp. 30 min |
| Interne meting wijkt af van externe | > 50 % verschil bij > 0,5 kW, 1 uur (melding, geen waarschuwing) |
| Verbinding | < 90 % gelukte uitlezingen in 24 uur |

Daarnaast: `sensor.next_homey_compressor_starts`, `..._compressor_run_hours` (handig om pendelen te zien) en
`..._connection_quality`.

**Weekrapport.** Elke maandag om 08:05 (schakelaar *Weekly Report*) een rapport over de afgelopen week:
warmte, stroom, COP, SPF/SCOP, buitentemperatuur, draaiuren, starts en minuten per run, ontdooien, werking
(ΔT, aanvoer, lift, persgas-oververhitting, condensatie-approach met richtwaarden), gebouwmodel, nieuwe
storingen, verbinding en adviezen. Het rapport verschijnt als melding, staat in `sensor.next_homey_last_report`
(attribuut `markdown`) en als bestand in `/config/next_homey_reports`. Nu een rapport maken: actie
`next_heatpump_homey.generate_report` (optioneel `days`). Het eerste rapport bevat alleen energie en COP; de
bedrijfstellers lopen vanaf deze versie.

## Fasebewaking

Voorkomt dat de hoofdzekering doorslaat als de warmtepomp samen met andere grote verbruikers op dezelfde fase
draait. Kies in de opties de **stroom van de fase van de warmtepomp** (bijv. van de P1-meter). Zonder die
keuze worden de entiteiten hieronder niet aangemaakt en blijft de kaart op het dashboard verborgen.

| Entiteit | Standaard | Wat |
|---|---|---|
| *Phase Guard* | uit | Automatisch ingrijpen op de fasestroom |
| *Phase Guard Manual Economy* | uit | Zelf de pomp zuinig zetten, los van de stroom |
| *Phase Guard Limit* / *Release* | 22 A / 18 A | Ingrijpen boven, vrijgeven 5 min onder |
| *Phase Guard Compressor Limit* | 30 Hz | Compressorgrens (P88) tijdens zuinig draaien |
| *Phase Guard Allow Switch Off* | uit | Mag de pomp helemaal uit als zuinig na 2 min niet genoeg is |

Zuinig = Eco-stand met de lage compressorgrens; na afloop wordt teruggezet wat er stond (ook als de nachtstand
actief was). `binary_sensor.next_homey_phase_guard_active` toont het niveau en de gemeten stroom. Via Tuya kan
alleen de Eco-stand (en eventueel uitzetten), geen compressorgrens.

## Boilerbewaking (lastafschakeling, optioneel)

Zet een **ander apparaat** op dezelfde fase (bijv. een close-in boiler) tijdelijk uit bij een piek, en daarna
vanzelf weer aan. Kies in de opties naast de fasestroom een **schakelaar** (bijv. `switch.close_in_boiler`) en
optioneel de **vermogenssensor** van dat apparaat. Laat je de schakelaar leeg, dan worden er geen entiteiten
aangemaakt en blijft de dashboardkaart verborgen.

| Entiteit | Standaard | Wat |
|---|---|---|
| *Load Guard* | uit | Bewaking aan/uit; uitzetten zet een afgeschakeld apparaat direct weer aan |
| *Load Guard Off Above* / *Delay* | 20 A / 10 s | Uit als de stroom zo lang boven de grens blijft |
| *Load Guard On Below* / *Wait* | 11 A / 2 min | Weer aan als de stroom zo lang onder deze grens blijft |
| *Load Guard Max Off* | 30 min | Hoe dan ook weer aan na deze tijd |
| *Load Guard Active* | — | Aan = afgeschakeld; attributen met stroom, vermogen, minuten uit en laatste actie |

De bewaking zet alleen weer aan wat hij zelf heeft uitgezet. Zet je het apparaat zelf aan, dan laat hij het met
rust tot de stroom eerst onder de grens is geweest; na *Max Off* geldt hetzelfde, zodat het apparaat niet
steeds aan en uit gaat. De bewaking reageert direct op elke nieuwe meting van de fasestroom.

Gebruik je nog het losse YAML-pakket `boiler_piekbewaking.yaml`? Haal dat dan weg (of zet die automatisering
uit), anders sturen twee regelingen dezelfde schakelaar.

### Expertmodus

P- en L-parameters zijn standaard **alleen-lezen**. Schrijven kan pas na het aanzetten van
*Expertmodus* in de opties (*Instellingen → Apparaten & diensten → Next Heatpump (Homey-port) → Configureren*).
Daarbij geldt altijd:

* alleen waarden binnen het min/max-bereik uit de registerkaart;
* elke schrijfactie wordt direct teruggelezen en gelogd;
* P45 (Modbus-adres), P114/P115 (hardware-opbouw) en P119 (koelmiddel) zijn nooit schrijfbaar.

Wijzig alleen wat je begrijpt — dit zijn dezelfde instellingen als achter het installateurswachtwoord.

### Schaling

Temperaturen worden op deze R290-unit als hele graden gerapporteerd (×1), zoals in juni 2026 tegen de
Tuya-app gevalideerd. De Homey-app rekent bij R290 met ×0,1; dat klopt voor deze unit niet en is hier
dus niet overgenomen. Ook kalibratiefactoren die HHI voor één specifieke unit bepaalde (zoals 0,99 op de
AC-spanning) worden niet toegepast.

## Installeren (privé repository)

HACS kan geen privé repositories installeren. Daarom:

1. Zet de repository kort op **openbaar**, voeg hem in HACS toe als *custom repository* (type *Integratie*),
   installeer, en zet hem daarna weer op **privé**. Herstart Home Assistant.
2. *Instellingen → Apparaten & diensten → Integratie toevoegen → Next Heatpump (Homey-port)*;
   vul het IP-adres van de EW11A in.
3. Schakel Next_heatpump uit (zie boven).

Updates: dezelfde truc, of kopieer de map `custom_components/next_heatpump_homey` handmatig
(Samba / File editor) en herstart.

## Dashboard

[![Voorbeelddashboard](dashboard/screenshots/1-overzicht.png)](dashboard/README.md)

Meer schermafbeeldingen per tabblad: [dashboard/README.md](dashboard/README.md).

`dashboard/next_homey_dashboard.yaml` is een kant-en-klaar dashboard met vijf tabbladen: **Overzicht**
(alleen uitlezen), **Bediening** (alles instelbaar: basis, stooklijn, nachtstand, Silent-grenzen),
**Slimme regeling**, **Energie & COP** en **Diagnose**. Alleen standaardkaarten, geen extra HACS-kaarten nodig.
Plakken via *Dashboard → ⋮ → Bewerken → ⋮ → Ruwe configuratie-editor*.

## Opties

| Optie | Standaard |
|---|---|
| Scaninterval | 30 s |
| P/L-parameters opnieuw lezen | elke 60 min (en direct na een schrijfactie) |
| Expertmodus | uit |
| Externe kWh-meter (vermogen / energie) | geen — interne meting van de pomp |
| Weer-entiteit (windcorrectie) | geen |
| Binnentemperatuur (sensor of thermostaat) | geen — nodig voor fase 4 |
| Opwekvermogen zonnepanelen | geen |
| Prijssensor | geen |

## Fase 6 — weersverwachting en lerende functies

Overgenomen uit de nieuwere Homey-app van HHI (eigen Python-code, dezelfde ideeën). Alles leert vanzelf mee
en verandert niets aan de pomp, behalve de twee instellingen die standaard **uit** staan.

| Entiteit | Wat |
|---|---|
| *Weather Forecast Minimum 24h* | Weersverwachting van Open-Meteo (gratis, geen sleutel; locatie van HA). Koudste uur komende 24 uur; alle uren in de attributen |
| *Weather Advice* | Nu verwarmen of over een paar uur (zuiniger door warmer weer, met ontdooien meegerekend), rekening houdend met hoe lang het huis warmte vasthoudt |
| *Heating Curve Forecast Lead* | **Vooruitkijken** in de stooklijn: 0 = uit; bijv. 3 = de stooklijn rekent voor de helft met de verwachte temperatuur van de komende 3 uur. Zonder weer-entiteit komt de wind voor de windcorrectie ook uit de verwachting |
| *COP Best Supply Temperature* | **Lerende COP**: per buitentemperatuur de laagste aanvoer waarbij het binnen comfortabel bleef, en hoeveel procent elke graad lagere aanvoer scheelt |
| *Adaptive COP Optimization* | Slimme regeling (Actief) verlaagt de aanvoer tot die geleerde waarde (hooguit 2 °C), alleen als het binnen warm genoeg is |
| *Emitter Delay* | **Radiatorvertraging** — begint op 30 min en wordt na ±3 dagen geleerd uit het gebouwmodel |
| *Defrost Forecast 24h* | **Ontdooien leren** — verwachte ontdooiingen komende 24 uur en het warmteverlies nu, per buitentemperatuur en luchtvochtigheid geleerd |
| *Building Insights* | **Gebouwinzichten** — adviezen over isolatie, opwarmtijd, nachtverlaging, zon en aanvoer (zodra het gebouwmodel klaar is) |

De inzichten staan ook in het weekrapport. Service `next_heatpump_homey.reset_learning` wist het geleerde.

## Roadmap

1. ✅ Registerbasis (deze versie)
2. ✅ COP & energie — rollende COP, SCOP, energieboekhouding met een externe kWh-meter als bron
3. ✅ Stooklijn (in HA, met wind- en binnencorrectie), nachtstand, verbindingsstatus, registerscan
4. ✅ Slimme regeling — gebouwmodel, PI-regelaar, voorverwarmen, afremmen, energieprijs (standaard uit)
5. ✅ Rapportage & diagnose — gezondheidscheck, compressorstarts, weekrapport
6. ✅ Weersverwachting, lerende COP, radiatorvertraging, ontdooien leren, gebouwinzichten

## Ontwikkelen

* `tools/generate_hhi_registers.py` maakt `hhi_registers.py` uit een JSON-dump van de HHI-registerkaart
  (`tools/dump_hhi_registers.ts`, uit te voeren met `npx tsx`).
* Tests (zonder warmtepomp, met een nep-Modbus-unit):
  `pip install pytest-homeassistant-custom-component pymodbus && pytest`
