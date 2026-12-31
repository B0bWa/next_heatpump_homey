# Wijzigingen

## 0.12.5 — 31-12-2026

- Processchema: ventilator nu met eenheid, in Hz zoals de pomp het meldt, met het berekende toerental
  (Hz × 15, zie P66) eronder.

## 0.12.4 — 30-12-2026

- Gezondheidscheck: met een externe kWh-meter geen waarschuwing meer als *Stroom/Spanning (pomp zelf)*,
  *Fasestroom compressor* of *AC-ingangsstroom/-spanning* vastloopt. Dat gold al voor *Vermogen (pomp zelf)*,
  maar niet voor de waarden die er in 0.12.2 bij kwamen.

## 0.12.3 — 23-12-2026

- Waarschuwing "Detected blocking call to read_text … manifest.json" opgelost: het versienummer voor de
  schemakaart komt nu uit de al ingelezen integratiegegevens in plaats van uit het bestand.

## 0.12.2 — 23-12-2026

- Gezondheidscheck: waarschuwt nu ook als *Stroom/Spanning (pomp zelf)*, *Fasestroom compressor* en
  *AC-ingangsstroom/-spanning* vastlopen terwijl de compressor draait, met de tip over het TFT-display.
  Ook deze waarden werkt de pomp zonder display niet bij.

## 0.12.1 — 23-12-2026

- Processchema: T2 heet nu "verdamper" in plaats van "batterij".

## 0.12.0 — 22-12-2026

- **Processchema**: nieuwe dashboardkaart `custom:next-homey-schema-card`, meegeleverd en automatisch geladen.
  Koudemiddelkring, verwarmingscircuit en woning, kerncijfers, energiebalans, stooklijn met werkpunt en
  bedrijfsstatus; volgt het HA-thema (licht/donker).
- Nieuwe sensor *Process Schema* (`sensor.next_homey_process_schema`) met alle waarden voor de kaart in het
  attribuut `values` (niet in de database).
- Dashboard: tabblad **Schema**.

## 0.11.0 — 21-12-2026

- **Traagheid van de stooklijn** (*Heating Curve Outdoor Averaging*, 0,5–6 uur): de buitentemperatuur wordt
  over die tijd gemiddeld. Standaard 0,5 uur, precies zoals voorheen.
- Attribuut `outdoor_avg_hours` op *Heating Curve Setpoint*; dashboard: de instelling onder de stooklijn.

## 0.10.1 — 21-12-2026

- Gezondheidscheck: bij een vastgelopen *Vermogen (pomp zelf)* nu de tip dat de pomp deze waarde alleen bijwerkt
  als het TFT-display is aangesloten.
- README: uitleg over de vermogensregisters van de pomp en het TFT-display.

## 0.10.0 — 19-12-2026

- **Stooklijn met steunpunten**: naast −10 en 15 °C nu optionele punten bij −5, 0, 5 en 10 °C
  (*Heating Curve Supply at …*, 0 = niet gebruikt). Tussen de punten een rechte lijn, buiten −10/15 °C
  doorgetrokken. Zonder tussenpunten werkt de stooklijn precies als voorheen.
- Attribuut `curve_points` op *Heating Curve Setpoint*; *slope* is nu de helling van het stuk waar de
  buitentemperatuur op valt.
- Dashboard: de vier nieuwe punten op Bediening onder *Stooklijn (Home Assistant)*.

## 0.9.4 — 17-12-2026

- Fasebewaking: duidelijkere logregel bij handmatig aan/uit (geen "fasestroom None A" meer).

## 0.9.3 — 16-12-2026

- **Opnieuw configureren**: IP-adres, poort en slave-ID (of bij Tuya IP, local key en protocol) wijzigen via
  *Apparaten & diensten → Next Heatpump (Homey-port) → drie puntjes → Opnieuw configureren*. Instellingen,
  geleerde gegevens, statistiek en entiteiten blijven behouden. Handig bij overstappen naar een andere gateway.
- Fix: een instelling die minder dan 5 seconden vóór een herstart van de integratie werd gewijzigd (bijv. door
  de opties op te slaan) ging verloren. Instellingen worden nu bij het uitladen direct weggeschreven.

## 0.9.2 — 14-12-2026

- Klimaat: in Eco-stand (Running Mode 2) toont `preset_mode` nu `eco` in plaats van `none`. Automations die het
  preset controleren schrijven daardoor niet meer bij elke run opnieuw naar register 0x0307.

## 0.9.1 — 09-12-2026

- Opties: bij *Apparaat afschakelen bij piek* kan geen schakelaar van deze integratie zelf meer gekozen worden
  (zoals *Phase Guard*), en de fasestroom moet dan ook ingevuld zijn. Duidelijkere omschrijving van het veld.

## 0.9.0 — 09-12-2026

- **Boilerbewaking (lastafschakeling)** ingebouwd, optioneel: kies in de opties een schakelaar (en eventueel de
  vermogenssensor) van een apparaat op dezelfde fase. Nieuwe entiteiten *Load Guard*, *Load Guard Off Above*,
  *Delay*, *On Below*, *Wait*, *Max Off* en *Load Guard Active*. Vervangt het losse YAML-pakket
  `boiler_piekbewaking.yaml`: haal dat weg.
- Fasebewaking-entiteiten worden alleen nog aangemaakt als er een fasestroomsensor is gekozen.
- Dashboard: kaarten *Fasebewaking* en *Boilerbewaking* alleen zichtbaar als ze in gebruik zijn, plus een
  melding op Overzicht zolang de boiler is afgeschakeld.

## 0.8.0 — 08-12-2026

Fase 6, overgenomen uit de nieuwere Homey-app van HHI (eigen code):

- **Weersverwachting** van Open-Meteo (gratis, geen sleutel), 48 uur vooruit. Nieuwe sensoren *Weather Forecast Minimum 24h* en *Weather Advice*.
- **Vooruitkijken** in de stooklijn (*Heating Curve Forecast Lead*, standaard uit). Zonder weer-entiteit komt de wind uit de verwachting.
- **Lerende COP** per buitentemperatuur en aanvoer; *COP Best Supply Temperature* en optioneel *Adaptive COP Optimization* (standaard uit).
- **Radiatorvertraging leren** in plaats van vast 30 minuten (*Emitter Delay*).
- **Ontdooien leren** per buitentemperatuur en luchtvochtigheid (*Defrost Forecast 24h*).
- **Gebouwinzichten** met adviezen (*Building Insights*), ook in het weekrapport.
- Service `reset_learning`. Dashboard: kaarten *Inzichten* en *Weer en leren* op Slimme regeling.

## 0.7.1 — 06-12-2026

- Tuya: spanning werd 100× te laag getoond (2,34 V in plaats van 234 V). Gecontroleerd op een echte Next R290.
- Tuya: nachtstand zet alleen de Eco-stand (compressor- en ventilatorgrens zijn via Tuya niet schrijfbaar) en gaat 's ochtends weer netjes uit.
- Tuya: tapwatertemperatuur −50 °C (geen voeler aangesloten) wordt nu als 'onbekend' getoond.

## 0.7.0 — 30-11-2026

- Fasebewaking: zet de warmtepomp automatisch zuiniger (Eco + compressorgrens) als de stroom op zijn fase boven een instelbare grens komt, en zet alles terug als de stroom weer laag is. Optioneel mag de pomp helemaal uit.
- Schakelaar "Handmatig zuinig" om de pomp zelf zuinig te zetten.
- Opties: stroomsensor van de fase kiezen. Dashboard: kaart "Fasebewaking" op Bediening.
- Slimme regeling bouwt niets op zolang de fasebewaking actief is.

## 0.6.1 — 30-11-2026

- Slimme regeling: geen opgebouwde bijsturing meer tijdens een inhaalslag nadat de gewenste temperatuur (bijv. van de thermostaat) is gewijzigd; pas weer zodra het binnen op temperatuur is (maximaal 8 uur).
- Slimme regeling: geen opgebouwde bijsturing zolang de warmtepomp uit staat.
- De stand "Uit" wist de opgebouwde bijsturing, zodat je opnieuw kunt beginnen.

## 0.6.1 — 30-11-2026

- Slimme regeling: de bijsturing loopt niet meer op zolang de warmtepomp met de hand is uitgezet.
- De stand "Uit" van de slimme regeling wist de opgebouwde bijsturing, zodat je daarna opnieuw begint.

## 0.6.0 — 29-11-2026

- Nieuwe verbindingssoort **Tuya lokaal** naast Modbus: kies bij het toevoegen hoe de pomp verbonden is.
- Via Tuya werken uitlezen, aan/uit, modus, setpoints verwarming en tapwater, werkstand, stooklijnkeuze, COP en energie, stooklijn in HA, nachtstand (alleen Eco), slimme regeling en weekrapport.
- Entiteiten die via Tuya niet bestaan (parameters, foutbits, silent-grenzen e.d.) worden dan niet aangemaakt; de registerscan meldt dat hij alleen via Modbus werkt.
- Bestaande Modbus-installaties veranderen niet.

## 0.5.2 — 28-11-2026

- Entiteiten die zonder "next_homey_" in hun ID zijn aangemaakt (bijv. `sensor.health_status`) krijgen bij het opstarten automatisch het voorvoegsel, zodat het dashboard ze vindt.
- Apparaatgegevens worden op de nieuwe manier doorgegeven, zodat alle entiteiten aan het apparaat "Next Homey" gekoppeld worden.

## 0.5.1 — 28-11-2026

- Stroomverbruik met een externe kWh-meter die zijn energiestand maar af en toe doorgeeft (bijv. Zigbee) wordt nu volledig geteld. Eerder konden grote sprongen in de meterstand wegvallen, met dagen zonder stroomverbruik en een te hoge COP als gevolg.
- Stroom telt eerst uit het vermogen en wordt bijgesteld zodra de meterstand verandert; het totaal loopt nooit terug.
- Nieuwe melding in de gezondheidscheck als de energieteller van de externe meter niet meeloopt.
- Actie `reset_energy` om warmte-, stroom- en ontdooitellers, rollende COP, SPF en SCOP opnieuw te beginnen.

## 0.5.0 — 28-11-2026 (fase 5: rapportage en diagnose)

- Gezondheidscheck met sensor "Health Status" en "Health Problem": vastgelopen of ontbrekende sensoren, aanvoer lager dan retour, geen debiet, externe meter of binnentemperatuur weg, afwijkende interne meting, slechte verbinding.
- Nieuwe sensoren: compressorstarts, draaiuren compressor, verbindingskwaliteit.
- Weekrapport elke maandag om 08:05 (schakelaar "Weekly Report"), als melding, sensor "Last Report" en bestand.
- Actie `generate_report` om direct een rapport te maken.
- Dashboard: gezondheid, waarschuwingen, starts per dag en het laatste rapport.

## 0.4.2 — 27-11-2026

- Uitleg voor sturen op energieprijzen met Enever en andere bronnen: `docs/energieprijzen.md`.

## 0.4.1 — 9-11-2026

- Adaptieve regeling volgt het setpoint van een kamerthermostaat (climate-entiteit) met de nieuwe schakelaar "Follow Thermostat Setpoint" (standaard aan).
- I-deel pauzeert zolang de thermostaat de pomp heeft uitgezet.
- Zonder zonnepanelen-sensor schat het gebouwmodel de zon uit de zonnestand en de bewolking van de weer-entiteit.

## 0.4.0 — 9-11-2026 (fase 4: slimme regeling)

- Adaptieve regeling op binnentemperatuur met de standen Uit, Meekijken en Actief.
- Zelflerend gebouwmodel: tijdconstante en warmteverlies als sensor.
- Leren pauzeert als de CV-ketel kan bijspringen (relaisuitgang of buitentemperatuur onder P22); nieuwe sensor "Boiler Possibly Active".
- Comfortschema met verlaagde temperatuur en automatisch voorverwarmen.
- Afremmen als het binnen te warm wordt.
- Optioneel sturen op energieprijs met een willekeurige prijssensor (standaard uit).
- Opties: opwekvermogen zonnepanelen en prijssensor.
- Actie `reset_building_model`.
- "Heating Curve Room Target" heet nu "Comfort Temperature" (zelfde entiteit).
- Dashboard: nieuw tabblad "Slimme regeling".

## 0.3.2 — 8-11-2026

- Kant-en-klaar dashboard in `dashboard/next_homey_dashboard.yaml`.
- Attribuut `state` van "Heating Curve Setpoint" heet nu `status`.

## 0.3.1 — 8-11-2026

- Nachtstand: optionele maximale ventilatorfrequentie (P89); 0 = niet aanpassen.

## 0.3.0 — 8-11-2026 (fase 3: stooklijn en nachtstand)

- Nieuwe sensor "Pump Connected": uit als HA de pomp niet bereikt (bijv. schakelaar op TFT).
- Is de pomp niet bereikbaar, dan stopt de uitlezing direct met één duidelijke logregel.
- Stooklijn in Home Assistant: twee punten (−10 °C en 15 °C), minimum/maximum, windcorrectie en binnencorrectie.
- Nachtstand: tijdvak met Eco-modus en een maximale compressorfrequentie; daarna wordt teruggezet wat er stond.
- Acties `register_scan` en `compare_scans` om te zien welk register een display-instelling gebruikt.
- Opties: weer-entiteit en binnentemperatuur kiezen.
- Niet-aangesloten temperatuursensoren (−50 °C) tonen geen waarde meer.

## 0.2.0 — 8-11-2026 (fase 2: COP en energie)

- Momentane COP rekent nu met de externe kWh-meter als die is ingesteld, en slaat ontdooien en stilstand over.
- Nieuwe tellers: geleverde warmte, ontdooiwarmte en stroomverbruik (kWh).
- Rollende COP over 1 uur, 24 uur, 7 dagen en 30 dagen, plus COP van vandaag.
- Seizoensrendement (SPF) sinds 1 oktober en SCOP volgens EN 14825.
- Aantal ontdooicycli (totaal en vandaag) en totale ontdooitijd.
- Opties: externe vermogens- en energie-entiteit kiezen.
- Warmte wordt met de lagere warmtecapaciteit berekend als P254 op antivries staat.

## 0.1.1 — 8-11-2026

- Waarschuwing "provides the deprecated _attr_temperature_unit" opgelost (nieuwe temperatuur-API van Home Assistant 2026.11; werkt ook nog op oudere versies).
- Klimaat-entiteit toont nu de huidige temperatuur (retourwater T6) en het setpoint; die waren altijd leeg.

## 0.1.0 — 8-11-2026 (fase 1: registerbasis)

Eerste versie, gebaseerd op Next_heatpump 1.1.0 (zie `changelog_next_heatpump.md` voor de geschiedenis daarvan).

- Eigen integratienaam `next_heatpump_homey`; entiteiten beginnen met `next_homey_`.
- Statusregisters 0x0000–0x0009 in één leesactie; alle status- en foutbits beschikbaar.
- Nieuwe sensor "Active Faults" met het aantal actieve storingen en hun namen.
- Relais-uitgangen en ingangen (0x0019–0x001F), standaard uit.
- Nieuwe sensoren: AC Input Voltage, actieve setpoint-grenzen, zones, buffervat, fase B/C, smart-grid-status.
- Unit Control (0x0330) alleen-lezen.
- Alle 263 P-parameters en 26 L-parameters als entiteiten, standaard uit en alleen-lezen.
- Expertmodus in de opties maakt P/L-parameters schrijfbaar, binnen het toegestane bereik.
- Opties: scaninterval en parameter-interval worden nu echt toegepast (wijzigen herlaadt de integratie).
