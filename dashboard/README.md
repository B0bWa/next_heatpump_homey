# Voorbeelddashboard

Het dashboard in [`next_homey_dashboard.yaml`](next_homey_dashboard.yaml), hier in gebruik met een Heative Next
R290 via Modbus (EW11A), een externe kWh-meter en een EMOS-kamerthermostaat. Alleen standaardkaarten van Home
Assistant; geen extra kaarten nodig.

**Installeren:** *Instellingen → Dashboards → Dashboard toevoegen → Nieuw dashboard vanaf nul* → openen →
*⋮ → Bewerken → ⋮ → Ruwe configuratie-editor* → alles vervangen door de inhoud van `next_homey_dashboard.yaml`.
Pas daarna de entiteiten aan die bij jouw installatie anders heten (thermostaat, kWh-meter).

## Overzicht

Status, kerncijfers, temperaturen en de grafieken van de laatste 24 uur. Bovenaan verschijnt een melding als de
pomp niet verbonden is of als er een storing is.

![Overzicht](screenshots/1-overzicht.png)

## Bediening

Thermostaat, basisinstellingen, de stooklijn in Home Assistant, de nachtstand en de Silent/Eco-grenzen.

![Bediening](screenshots/2-bediening.png)

## Energie & COP

Rollende COP, COP vandaag, seizoens-SPF en SCOP, warmte en stroom per dag, de tellers, het weekrapport en de SCOP
per buitentemperatuurklasse.

![Energie & COP](screenshots/3-energie-cop.png)

## Slimme regeling

Adaptieve regeling (hier actief en het setpoint van de EMOS-thermostaat volgend), het geleerde gebouwmodel,
het comfortschema, de instellingen van de regelaar en sturen op energieprijs.

![Slimme regeling](screenshots/4-slimme-regeling.png)

## Diagnose

Gezondheidscheck, compressorstarts per dag, elektrische waarden, storingen, bedrijfsstatus, koelcircuit en
grenzen/versie.

![Diagnose](screenshots/5-diagnose.png)

> Het tabblad *Grafisch* in de schermafbeeldingen is een eigen toevoeging met de geanimeerde
> [warmtepomp-kaart](https://github.com/B0bWa/warmtepomp-cards) en zit niet in `next_homey_dashboard.yaml`.
