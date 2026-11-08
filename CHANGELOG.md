# Wijzigingen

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
