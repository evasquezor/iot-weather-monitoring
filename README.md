# iot-weather-monitoring
IoT Weather Monitoring – A project for collecting, processing, and analyzing weather and IoT sensor data using MQTT, Python, and real-time data visualization with Grafana

## Automatischer Wetter- und NO2-Abgleich

Der GitHub-Actions-Workflow `.github/workflows/sync-weather-no2.yml` startet stündlich
zur Minute 17 (UTC) und kann zusätzlich manuell über `workflow_dispatch` gestartet
werden. Jeder Lauf fragt die letzten 10 Tage erneut ab und schreibt die stündlichen
Werte in den Bucket `iot-weather-monitoring` der Dev-Team-InfluxDB, aus der auch
die Messstationswerte gelesen werden. Wiederholte Schreibvorgänge für denselben
Zeitpunkt aktualisieren denselben InfluxDB-Punkt.
Die Feldnamen gruppieren die Werte mit den Präfixen `temp_` und `no2_`, zum
Beispiel `temp_messtation`, `temp_open_meteo`, `temp_ual3` und `no2_lubw`.

Vor dem ersten Lauf:

1. Den Bucket `iot-weather-monitoring` in der Dev-Team-InfluxDB (Organisation
   `Dev Team`) anlegen.
2. Unter **Settings > Secrets and variables > Actions** diese Repository-Secrets
   hinterlegen:
   - `INFLUXDB_TOKEN`: Leserecht auf die primäre InfluxDB (derselbe Wert wie lokal
     in `INFLUXDB_TOCKEN`).
   - `MESSTATION_INFLUXDB_TOKEN`: Leserecht auf die InfluxDB der eigenen Messstation.
   - `INFLUXDB_WRITE_TOKEN`: Schreibrecht auf `iot-weather-monitoring` in der
     Dev-Team-InfluxDB.
3. Den Workflow im Tab **Actions** manuell starten, um die Konfiguration zu prüfen.

Fehlende Messwerte werden nicht als `-`, `0` oder Text in InfluxDB gespeichert; es
werden nur vorhandene numerische Felder geschrieben. Das `-` bleibt der Anzeige in
der Vergleichstabelle vorbehalten. Die Tokens gehören ausschließlich in Actions
Secrets bzw. die lokale `.env`-Datei, niemals ins Repository.
