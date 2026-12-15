# Hauswart

Hauswart läuft auf einem Raspberry Pi in der Garage und übernimmt zwei Aufgaben:

1. **GOA-Licht** – ein NeoPixel-Streifen zeigt an, ob und welche Mülltonne an die Straße muss.
   Der Abfuhrkalender wird als ICS-Datei in der Weboberfläche hochgeladen. Rechtzeitig bevor
   der Kalender endet, erinnert die Übersicht daran, die neue Datei hochzuladen. (Falls ein
   Entsorger einmal einen Abo-Link anbietet, kann dieser optional hinterlegt werden.)
2. **Wärmepumpen-Überwachung** – eine IDM-Wärmepumpe (Navigator-Regelung) wird per Modbus-TCP
   abgefragt. Störungen erscheinen in der Weboberfläche und auf Wunsch am LED-Streifen.

Die Weboberfläche (Standard: `http://<pi>:8080`) hat drei Seiten:

| Seite | Inhalt |
|---|---|
| Übersicht | Live-Vorschau des Streifens, fällige Tonnen mit „Ist draußen – Licht aus“, nächste Abholungen, Status und Störungsverlauf der Wärmepumpe |
| Kalender | ICS hochladen, Abo-Adresse hinterlegen, nicht zugeordnete Termine |
| Einstellungen | Müllarten mit Farbe und Suchbegriffen, Leuchtzeitraum, Helligkeit, Alarmdarstellung, Farbtest |

## Funktionsweise

**Müllarten:** Jeder Kalendertermin wird über Suchbegriffe einer Müllart zugeordnet
(z. B. „Bio“ → Biotonne). Ein Termin mit mehreren Treffern zählt für alle. Termine ohne
Treffer werden ignoriert und auf der Kalenderseite aufgelistet. Wiederholungsregeln (RRULE)
werden aufgelöst.

**Leuchtzeitraum:** Standard ist „Vortag ab 15:00 bis Abholtag 10:00“, einstellbar.
Stehen mehrere Tonnen an, wird der Streifen in gleich große Abschnitte geteilt
(Reihenfolge wie in den Einstellungen) oder wechselt alle 2 Sekunden die Farbe.
Mit „Ist draußen – Licht aus“ wird die Anzeige für diesen Abholtag quittiert.

**Wärmepumpen-Alarm:**

| Zustand | Weboberfläche | LED-Streifen (Standard) |
|---|---|---|
| Summenstörung aktiv | „Störung Nr. …“ in Rot, Eintrag im Verlauf | Ganzer Streifen dauerhaft rot, rund um die Uhr. Ist gleichzeitig eine Tonne fällig, wechselt der Streifen jede Sekunde: Rot → Müllfarbe (→ weitere Müllfarben) → Rot … |
| Meldung ohne Summenstörung | „Meldung Nr. …“ | nichts (einschaltbar) |
| WP nicht erreichbar (4 Fehlversuche) | „Keine Verbindung“ | letzte LED magenta |

Alternativ kann eine Störung nur an der letzten LED angezeigt werden.

> **Nur lesender Zugriff:** Hauswart schreibt niemals auf die Wärmepumpe und quittiert
> keine Störungen. Abgesichert ist das auf drei Ebenen: Der Code verwendet ausschließlich
> Lesefunktionen; der Modbus-Client (`ReadOnlyModbusTcpClient`) lässt auf Protokollebene
> nur die Funktionscodes 03/04 (Register lesen) durch und weist jede andere Anfrage vor
> dem Senden ab; Tests (`tests/test_heatpump_readonly.py`) prüfen beides.

## Hardware

* Raspberry Pi (im Einsatz: **Pi 3 Model B**; ebenso 2, 4, Zero 2 W oder 5) mit
  **Raspberry Pi OS Bookworm oder neuer** (32- oder 64-bit, Lite reicht). Ältere Versionen
  (Bullseye/Buster) haben ein zu altes Python; das Installationsskript bricht dann mit Hinweis ab.
* WS2812B-/NeoPixel-Streifen, eigenes 5-V-Netzteil (pro LED bis 60 mA bei Vollweiß)
* Datenleitung an einen PWM-fähigen GPIO, Masse von Pi und Netzteil verbinden,
  Pegelwandler 3,3 V → 5 V in der Datenleitung.

**Aufbau in der Garage** (Stand 15.12.2026):

| Bauteil | Anschluss |
|---|---|
| Raspberry Pi 3 Model B | Lochraster-Aufsatz auf der GPIO-Leiste |
| Netzteil Mean Well, 5 V / 2,4 A | +5 V und GND an die Schraubklemme (Streifen) und an Pin 2/4 (5 V) und Pin 6 (GND) |
| 4-Kanal-Pegelwandler (BSS138) | LV an 3,3 V, HV an 5 V, GND gemeinsam |
| Datenleitung | GPIO12 (Pin 32: äußere Stiftreihe, 5. Pin von unten bei USB-Buchsen unten) → Pegelwandler → mittlere Schraubklemme → DIN des Streifens |

Das Programm wählt den passenden PWM-Kanal automatisch. Ansteuerbar sind nur
GPIO 10, 12, 13, 18, 19 und 21. Wird ein anderer Pin
verwendet, nur `led.gpio` in der `config.yaml` ändern.
* Die IDM-Regelung muss im Netzwerk erreichbar sein und Modbus-TCP muss aktiviert sein
  (Gebäudeleittechnik/Modbus TCP in der Navigator-Fachmann-Ebene bzw. durch den IDM-Service; Port 502).

## Installation

```bash
git clone https://github.com/d8w0lf/hauswart.git
cd hauswart
sudo ./scripts/install.sh
sudo nano /etc/hauswart/config.yaml   # LED-Anzahl, GPIO, IP der Wärmepumpe
sudo systemctl restart hauswart
```

Danach ist die Weboberfläche unter `http://<IP-des-Pi>:8080` erreichbar, im eigenen
Netz also z. B. **http://192.168.1.102:8080**. Damit die Adresse gleich bleibt, sollte der
Pi im Router eine feste IP (DHCP-Reservierung) bekommen.

Das Skript erkennt das Pi-Modell (Pi 5 braucht einen anderen NeoPixel-Treiber), legt eine
virtuelle Umgebung in `/opt/hauswart` an und richtet den systemd-Dienst `hauswart` ein.
Auf Pi 1–4 schaltet es außerdem den analogen Audioausgang ab (`dtparam=audio=off`), weil
der LED-Treiber an GPIO12/13/18/19 dieselbe PWM-Einheit nutzt; danach ist **einmal ein Neustart** nötig.
Auf dem Pi 3 kommt nur das schlanke `rpi_ws281x` zum Einsatz, die Installation dauert dort
einige Minuten.

| Pfad | Inhalt |
|---|---|
| `/etc/hauswart/config.yaml` | Systemkonfiguration (Hardware, Wärmepumpe, Port, Login) |
| `/var/lib/hauswart/settings.json` | Einstellungen aus der Weboberfläche |
| `/var/lib/hauswart/calendar.ics` | aktueller Abfuhrkalender |
| `/var/lib/hauswart/state.json` | quittierte Abholtage, Störungsverlauf |

Nützliche Befehle:

```bash
journalctl -u hauswart -f        # Log verfolgen
sudo systemctl restart hauswart  # nach Änderung der config.yaml
```

Update: `git pull && sudo ./scripts/install.sh` (Konfiguration und Daten bleiben erhalten).

## Konfiguration

Siehe [`config.example.yaml`](config.example.yaml). Die wichtigsten Punkte:

* `led.driver`: `neopixel` (Pi 1–4/Zero, über rpi_ws281x), `pi5` oder `simulator` (ohne Hardware)
* `led.count`, `led.gpio`, `led.pixel_order`
* `heatpump.host`: IP-Adresse der Navigator-Regelung
* `heatpump.profile`: `navigator_2` (Navigator 2.0/Pro/10) oder `navigator_1x` (Navigator 1.0/1.7)
* `web.username`/`web.password`: optionaler Login für die Weboberfläche

### Modbus-Register

| Profil | Register | Typ | Bedeutung |
|---|---|---|---|
| `navigator_2` (Holding, FC03) | 1000 | FLOAT | Außentemperatur |
| | 1004 | WORD | Meldungs-/Störungsnummer |
| | 1005 | UCHAR | Betriebsart System |
| | 1090 | UCHAR | Betriebsart Wärmepumpe |
| | 1099 | UCHAR | Summenstörung Wärmepumpe |
| `navigator_1x` (Input, FC04) | 1000 | FLOAT | Außentemperatur |
| | 1500 | UCHAR | Aktuelle Störungsnummer |
| | 1501 | UCHAR | Betriebsart Wärmepumpe |

FLOAT-Werte belegen zwei Register, das niederwertige Wort kommt zuerst.
Quellen: IDM-Dokumentation „Modbus TCP Navigator 1.0 und 1.7“ (812049) sowie die
Registertabelle der Open-Source-Bibliothek
[idm-heatpump-api](https://github.com/Xerolux/idm-heatpump-api) für Navigator 2.0/10.

## Entwicklung

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
python -m hauswart                      # ohne Konfig: Simulator, WP aus, Daten in ./data
python -m hauswart -c config.yaml       # eigene Konfig (z. B. led.driver: simulator)
```

Projektaufbau:

```
hauswart/
  config.py      Systemkonfiguration (YAML)
  settings.py    Einstellungen aus der Weboberfläche (JSON) mit Validierung
  waste.py       ICS einlesen, Termine zuordnen, Leuchtzeitraum berechnen
  heatpump.py    Modbus-TCP-Abfrage der IDM, Störungsverlauf
  led.py         Anzeigebild berechnen, NeoPixel-/Simulator-Treiber
  controller.py  verbindet alles, Hintergrund-Threads
  web/           Flask-App mit Templates
systemd/         Dienstdatei
scripts/         Installationsskript
tests/           pytest
```
