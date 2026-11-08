# Next Heatpump R290 — Homey-port

Uitgebreide variant van [Next_heatpump](https://github.com/B0bWa/Next_heatpump) voor Home Assistant,
voor de Heative/SolarEast Next R290 (hardware-gelijk aan de Adlar Castra Aurora II), uitgelezen via
Modbus TCP met een RS485-gateway zoals de Elfin EW11A.

> **Gebaseerd op het werk van HHI.** De registerkaart en de functies die hier stap voor stap worden
> toegevoegd, komen uit de Homey-app
> [Adlar Warmtepomp Modbus](https://github.com/hhi/org.hhi.adlar-heatpump-modbus) van HHI.
> Dit is een eigen Python-implementatie voor Home Assistant, **geen officiële versie** van die app
> en niet door HHI ondersteund. Problemen met deze integratie horen hier thuis, niet bij HHI.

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

**Rekenwijze.** Warmte = debiet × cp × (T7 − T6), met cp = 4,186 (water) of 3,85 als P254 op
antivries staat. Periode-COP's zijn *energiegewogen* (totale netto warmte ÷ totale stroom in die
periode), inclusief stand-by en ontdooien: het eerlijke systeemrendement. Als de compressor stilstaat
telt de warmte als 0, omdat de temperaturen in hele graden komen en ΔT anders tussen 0 en 1 °C
springt. De tellers en historie worden bewaard over herstarts heen.

**Externe kWh-meter.** Kies in de opties een vermogens- en/of energie-entiteit (bijv. een
PC311-Z-TY via Zigbee2MQTT). W/kW en Wh/kWh worden automatisch omgerekend. Valt de meter even weg,
dan rekent de integratie tijdelijk met de interne meting zonder dubbel te tellen.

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

## Opties

| Optie | Standaard |
|---|---|
| Scaninterval | 30 s |
| P/L-parameters opnieuw lezen | elke 60 min (en direct na een schrijfactie) |
| Expertmodus | uit |
| Externe kWh-meter (vermogen / energie) | geen — interne meting van de pomp |

## Roadmap

1. ✅ Registerbasis (deze versie)
2. ✅ COP & energie — rollende COP, SCOP, energieboekhouding met een externe kWh-meter als bron
3. Stooklijn — DIY-stooklijn L27–L29, windcorrectie, binnentemperatuur
4. Slimme regeling — gebouwmodel, PI-regelaar, voorverwarmen, weersverwachting (energieprijs standaard uit)
5. Rapportage & diagnose

## Ontwikkelen

* `tools/generate_hhi_registers.py` maakt `hhi_registers.py` uit een JSON-dump van de HHI-registerkaart
  (`tools/dump_hhi_registers.ts`, uit te voeren met `npx tsx`).
* Tests (zonder warmtepomp, met een nep-Modbus-unit):
  `pip install pytest-homeassistant-custom-component pymodbus && pytest`
