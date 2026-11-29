# Installeren met Tuya lokaal (zonder Modbus-gateway)

Voor een Heative Next R290 (of Adlar Aurora II) die alleen via wifi/Tuya verbonden is. Je hebt geen extra
hardware nodig. Via Tuya werkt het meeste, maar niet alles; zie de tabel in de [README](../README.md#verbinding-modbus-of-tuya).

> **Testfase.** De Tuya-verbinding is gebouwd op de Tuya-gegevens van de Adlar Aurora en nog niet op een
> echte Heative-pomp getest. Laat het weten als waarden niet kloppen (zie *Controleren* onderaan).

## 1. Wat je nodig hebt

| Gegeven | Waar vind je het |
|---|---|
| **IP-adres** van de warmtepomp | In je router (apparatenlijst). Geef de pomp bij voorkeur een vast IP-adres. |
| **Device ID** | Tuya IoT-platform of tinytuya-wizard (stap 2) |
| **Local key** | Tuya IoT-platform of tinytuya-wizard (stap 2) |
| **Protocolversie** | Meestal **3.3** of **3.4**; de wizard toont hem |

De pomp moet in de **Smart Life**- of **Tuya Smart**-app staan.

## 2. Device ID en local key ophalen

**Heb je LocalTuya of een andere lokale Tuya-integratie al werkend?** Dan staan device ID en local key daar al
in (bij de instellingen van dat apparaat). Gebruik die en sla deze stap over.

Anders, via het Tuya IoT-platform:

1. Maak een gratis account op [iot.tuya.com](https://iot.tuya.com).
2. *Cloud → Development → Create Cloud Project*. Kies als **Data Center: Central Europe** (zelfde regio als je app).
3. In het project: *Devices → Link App Account → Add App Account* en scan de QR-code met de Smart Life-app
   (*Ik → scan-icoon rechtsboven*). Je apparaten verschijnen nu in de lijst; noteer het **Device ID** van de pomp.
4. *Cloud → API Explorer → Device Management → Query device details*, vul het device ID in en klik *Submit*.
   In het antwoord staat **local_key**.

Alternatief voor wie met Python overweg kan: `pip install tinytuya` en `python -m tinytuya wizard` haalt met
dezelfde cloud-gegevens alle device ID's, local keys en protocolversies in één keer op.

> De local key verandert als je de pomp opnieuw koppelt in de app. Werkt de verbinding ineens niet meer na
> opnieuw koppelen, haal dan de nieuwe key op.

## 3. Integratie installeren

1. *Instellingen → Marktplaats* (of HACS) → ⋮ → **Aangepaste repositories** → URL
   `https://github.com/B0bWa/next_heatpump_homey`, type **Integratie** → toevoegen.
2. Zoek **Next Heatpump (Homey-port)** → **Downloaden** → Home Assistant **herstarten**.
3. *Instellingen → Apparaten & diensten → Integratie toevoegen → Next Heatpump (Homey-port)*.
4. Kies **Tuya lokaal (wifi)** en vul IP-adres, device ID, local key en protocolversie in.

Lukt verbinden niet: probeer de andere protocolversie (3.3 ↔ 3.4), controleer of het IP-adres klopt, en sluit
andere lokale Tuya-koppelingen naar dezelfde pomp (bijv. LocalTuya) af — de pomp accepteert vaak maar één
lokale verbinding tegelijk. De Smart Life-app (via de cloud) kan wel blijven werken.

## 4. Daarna

* **Externe kWh-meter** (aanbevolen, nauwkeuriger COP): *Configureren* → kies de vermogens- en energie-entiteit.
* **Binnentemperatuur** (nodig voor de slimme regeling): *Configureren* → kies je thermostaat of temperatuursensor.
* **Dashboard**: `dashboard/next_homey_dashboard.yaml`. Kaarten met Modbus-functies (parameters, foutbits,
  relais, silent-grenzen) tonen bij Tuya "Entiteit niet gevonden"; die kun je weghalen.
* Begin met de stooklijn en de slimme regeling op **Meekijken**; zie de README.

## 5. Controleren (graag terugmelden)

Vergelijk na een uur draaien een paar waarden met het display van de pomp of de Smart Life-app:

| In Home Assistant | Moet ongeveer gelijk zijn aan |
|---|---|
| `sensor.next_homey_water_outlet_temp_t7` / `..._inlet_temp_t6` | aanvoer- / retourtemperatuur (hele graden) |
| `sensor.next_homey_ambient_temp_t1` | buitentemperatuur |
| `sensor.next_homey_unit_input_power` | opgenomen vermogen (kW) |
| `sensor.next_homey_unit_power_consumption` | totaal verbruik (kWh) |
| `select.next_homey_mode` / `..._running_mode` | modus / werkstand |

Wijkt een waarde een factor 10 of 1000 af, of klopt een modus niet: meld het via de
[issue tracker](https://github.com/B0bWa/next_heatpump_homey/issues) met beide waarden erbij.
