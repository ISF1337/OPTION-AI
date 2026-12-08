# OPTION AI

Windows-Anwendung für Marktsignale und die interne Simulation von Turbo-Knock-outs. Die Auswertung umfasst S&P 500, Nasdaq-100, Spotgold, Anthropic, Nvidia und AMD. VIX dient zur Beobachtung.

## Start

1. Python 3.13 für Windows mit Python Launcher und Tkinter installieren.
2. IB Gateway im Paper-Modus mit lokaler Nur-Lese-API auf Port 4002 öffnen.
3. Die vollständige ZIP entpacken und im entpackten Ordner `START.bat` ausführen. `dashboard.py`, `requirements.txt` und `config.example.json` müssen neben der Startdatei liegen. Beim ersten Start werden die virtuelle Umgebung, eine lokale Konfiguration mit Beispielwerten und die Einstiegspause angelegt.
4. Im Dashboard die eigene IBKR-Paper-Kennung eintragen und auf **Start** klicken. Die persönlichen Einstellungen landen in der ignorierten Datei `config.json`.

Die technisch erforderlichen Python-Pakete werden aus `requirements.txt` installiert. `OPENAI_API_KEY` kann als lokale Umgebungsvariable für die KI-Freigabe gesetzt werden. `TWELVE_DATA_API_KEY` ist optional für die Gold-Ersatzquelle. Der Agent liest beide Variablen aus seiner Prozessumgebung. Die Börsen- und Produktdaten hängen von den jeweiligen Anbietern und Kontoberechtigungen ab.

Die Turbo-Simulation verwendet Vontobel-Produktdaten. Die Einstiegskriterien prüfen unter anderem aktuelle Kurse, Richtung, Kosten und einen Hebel bis 70×. Bei Gold kann der Agent einen Vontobel-Turbo ohne bestätigte Trade-Republic-Kennzeichnung intern simulieren. IB Gateway dient der lesenden Marktdatenabfrage.

## Optionales Mobil-Dashboard

Einen eigenen lokalen Zugangstoken erzeugen und den Server starten:

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from secrets import token_urlsafe; p = Path('.mobile_token'); p.open('x', encoding='ascii').write(token_urlsafe(32))"
.\.venv\Scripts\python.exe mobile.py
```

Der Server hört lokal auf `http://127.0.0.1:8766`. Der Token wird in der Oberfläche für den API-Zugriff benötigt und bleibt lokal.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest test_strategy
```
