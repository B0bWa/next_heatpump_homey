# Sturen op dynamische energieprijzen

De slimme regeling (fase 4) kan de gewenste binnentemperatuur iets verhogen in de goedkoopste uren
en iets verlagen in de duurste. Het huis dient dan als warmtebuffer. Dit heeft **alleen zin met een
dynamisch energiecontract**: met een vast contract betaal je de uurprijzen niet en kost het alleen wat
comfort en COP.

De integratie haalt zelf geen prijzen op. Je kiest een prijssensor die al in Home Assistant staat en die
de prijzen voor vandaag en morgen als lijst in zijn attributen heeft.

## Enever (aanbevolen voor Nederlandse leveranciers)

[Enever](https://enever.nl/) levert all-in prijzen (inclusief opslag en belasting) per leverancier, o.a.
ANWB, Budget Energie, Coolblue, Eneco, Essent, Frank, Tibber, Vandebron, Vattenfall en Zonneplan.

1. **Token aanvragen** op [enever.nl](https://enever.nl/) (gratis, per e-mail).
2. **Integratie installeren via HACS**: *HACS → ⋮ → Aangepaste repositories →*
   `https://github.com/MvRens/ha-enever`, type *Integratie*. Downloaden en Home Assistant herstarten.
3. **Toevoegen**: *Instellingen → Apparaten & diensten → Integratie toevoegen → Enever*. Vul de token in
   en vink je leverancier aan.
4. **Kiezen in deze integratie**: *Next Heatpump (Homey-port) → Configureren → Prijssensor* → de
   Enever-**elektriciteits**sensor van je leverancier (niet de gassensor of de API-teller).
5. **Aanzetten**: `switch.next_homey_price_optimization`.

Enever zet de prijzen in de attributen `prices_today` en `prices_tomorrow` (items met `time` en `price`).
De prijzen voor morgen komen rond 15:00–16:00 beschikbaar.

## Andere bronnen

Elke sensor met een prijslijst in de attributen werkt, als de items een tijd (`start`, `time`, `from`, …)
en een prijs (`value`, `price`, `total`, …) hebben, of als het attribuut een tabel *tijd → prijs* is.
Bijvoorbeeld de [Nord Pool-integratie uit HACS](https://github.com/custom-components/nordpool)
(`raw_today` / `raw_tomorrow`). Let op: Nord Pool geeft kale beursprijzen zonder opslag en belasting;
voor de rangorde (goedkoop/duur) maakt dat niet uit.

## Controleren

Op het dashboard, tabblad **Slimme regeling**, kaart *Energieprijs*:

* **Prijsdata** moet `ok` zijn. Staat er "geen prijslijst herkend in de attributen", dan heeft de gekozen
  sensor geen bruikbare lijst (bijv. de gassensor gekozen) of een onbekend formaat.
* **Positie nu** geeft aan waar het huidige uur staat: 0 % = goedkoopste, 100 % = duurste van de komende
  24 uur.

## Instellingen

| Entiteit | Standaard | Betekenis |
|---|---|---|
| Price Cheap Hours Boost | 0,5 °C | zoveel warmer in de goedkoopste uren |
| Price Expensive Hours Reduction | 0,5 °C | zoveel kouder in de duurste uren |
| Price Cheap/Expensive Share | 25 % | welk deel van de uren als goedkoop resp. duur telt |

Combineer het eerst met de stand **Meekijken** om te zien wat het zou doen. Hoeveel het oplevert hangt af
van het prijsverschil tussen de uren, hoeveel warmte je huis kan bufferen en hoeveel COP het hoger stoken
kost.
