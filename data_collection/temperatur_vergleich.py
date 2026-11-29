"""
Temperaturvergleich: LUBW-Station (Stundenwerte) vs. UAL-3-Sensor (Minutenwerte)

Ablauf:
  1. LUBW-Stundenwerte (TEMP) aus Bucket "lubw-hour" holen
  2. UAL-3-Minutenwerte (RAW_OPC_Temperature) aus Bucket "ual-minute-calibration" holen
  3. UAL-3-Minutenwerte zu Stundenmitteln zusammenfassen
  4. Beide Reihen über die Stunde verbinden und in der Konsole ausgeben
"""

import os

import influxdb_client
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Einstellungen
# ---------------------------------------------------------------------------
TOKEN = os.getenv("INFLUXDB_TOCKEN")
ORG = "urban-air-lab"
URL = "https://influx.urbanairlab.hn"

# Wie weit zurück beide Quellen abgefragt werden
ZEITRAUM = "-30d"

# Temperaturfeld von UAL-3:
#   "sht_temp"            = SHT-Sensor, Lufttemperatur (empfohlen)
#   "RAW_OPC_Temperature" = Temperatur im beheizten Feinstaubsensor (zu hoch!)
UAL3_TEMP_FELD = "sht_temp"

# Eine Stunde UAL-3 zählt nur, wenn genug Minutenwerte da sind (max. 60)
MIN_MINUTEN_PRO_STUNDE = 45

# LUBW-Stundenwerte tragen üblicherweise den Zeitstempel am ENDE der Stunde:
# "10:00" = Mittelwert von 09:00 bis 10:00. Mit True wird UAL-3 genauso
# zusammengefasst. Falls die Kurven um eine Stunde versetzt aussehen -> False.
LUBW_ZEITSTEMPEL_AM_STUNDENENDE = True

# Zeitzone für die Anzeige von Datum/Uhrzeit (gespeichert wird intern in UTC)
LOKALE_ZEITZONE = "Europe/Berlin"

# ---------------------------------------------------------------------------
# Abfragen
# ---------------------------------------------------------------------------
QUERY_LUBW = f'''
from(bucket: "lubw-hour")
  |> range(start: {ZEITRAUM})
  |> filter(fn: (r) => r._measurement == "lubw_hour_data")
  |> filter(fn: (r) => r._field == "TEMP")
  |> keep(columns: ["_time", "_value"])
'''

QUERY_UAL3 = f'''
from(bucket: "ual-minute-calibration")
  |> range(start: {ZEITRAUM})
  |> filter(fn: (r) => r._measurement == "calibration_data")
  |> filter(fn: (r) => r.topic == "sensors/calibration/ual-3")
  |> filter(fn: (r) => r._field == "{UAL3_TEMP_FELD}")
  |> keep(columns: ["_time", "_value"])
'''


def abfrage_als_serie(query_api, query: str) -> pd.Series:
    """Führt eine Flux-Abfrage aus und gibt eine Zeitreihe (Index = UTC-Zeit) zurück."""
    df = query_api.query_data_frame(query, org=ORG)

    # Der Client liefert manchmal eine Liste von DataFrames -> zusammenführen
    if isinstance(df, list):
        frames = [f for f in df if not f.empty]
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    if df.empty:
        return pd.Series(dtype=float)

    zeit = pd.to_datetime(df["_time"], utc=True)
    werte = pd.to_numeric(df["_value"], errors="coerce").to_numpy()
    return pd.Series(werte, index=zeit).sort_index().dropna()


def lubw_stundenwerte(query_api) -> pd.Series:
    serie = abfrage_als_serie(query_api, QUERY_LUBW)
    if serie.empty:
        return serie
    # Sicherheitshalber auf volle Stunde runden und Doppelte mitteln
    serie.index = serie.index.floor("h")
    return serie.groupby(level=0).mean()


def ual3_stundenwerte(query_api) -> pd.Series:
    serie = abfrage_als_serie(query_api, QUERY_UAL3)
    if serie.empty:
        return serie

    # 09:01:00.29 -> 09:01:00 (die Millisekunden würden sonst die
    # Stundengrenze verschieben)
    serie.index = serie.index.floor("min")
    serie = serie.groupby(level=0).mean()

    if LUBW_ZEITSTEMPEL_AM_STUNDENENDE:
        # (09:00, 10:00] -> Label 10:00, also 09:01 ... 10:00
        gruppen = serie.resample("1h", closed="right", label="right")
    else:
        # [09:00, 10:00) -> Label 09:00, also 09:00 ... 09:59
        gruppen = serie.resample("1h", closed="left", label="left")

    stunden = pd.DataFrame({"mittel": gruppen.mean(), "anzahl": gruppen.count()})
    stunden = stunden[stunden["anzahl"] >= MIN_MINUTEN_PRO_STUNDE]
    return stunden["mittel"]


def zeitraum_text(serie: pd.Series) -> str:
    if serie.empty:
        return "keine Daten"
    start = serie.index.min().tz_convert(LOKALE_ZEITZONE)
    ende = serie.index.max().tz_convert(LOKALE_ZEITZONE)
    return f"{len(serie)} Stunden, {start:%d.%m.%Y %H:%M} bis {ende:%d.%m.%Y %H:%M}"


def main():
    if not TOKEN:
        raise RuntimeError("INFLUXDB_TOCKEN fehlt in der .env-Datei.")

    with influxdb_client.InfluxDBClient(url=URL, token=TOKEN, org=ORG) as client:
        query_api = client.query_api()
        lubw = lubw_stundenwerte(query_api)
        ual3 = ual3_stundenwerte(query_api)

    print(f"LUBW  (stündlich):            {zeitraum_text(lubw)}")
    print(f"UAL-3 (Minuten -> Stunden):   {zeitraum_text(ual3)}")

    # Nur Stunden behalten, für die BEIDE Stationen einen Wert haben
    vergleich = pd.concat(
        {"ual3_temp": ual3, "lubw_temp": lubw}, axis=1, join="inner"
    )
    vergleich.index.name = "zeit_utc"

    if vergleich.empty:
        print(
            "\nWARNUNG: Keine gemeinsamen Stunden gefunden. "
            "Die Zeiträume oben überschneiden sich nicht - "
            "ZEITRAUM vergrößern oder später erneut versuchen."
        )
        return

    vergleich["differenz"] = vergleich["ual3_temp"] - vergleich["lubw_temp"]

    # Anzeige-Spalten in lokaler Zeit
    lokal = vergleich.index.tz_convert(LOKALE_ZEITZONE)
    tabelle = pd.DataFrame(
        {
            "datum": lokal.strftime("%d.%m.%Y"),
            "uhrzeit": lokal.strftime("%H:%M"),
            "UAL-3 [°C]": vergleich["ual3_temp"].round(2).to_numpy(),
            "LUBW [°C]": vergleich["lubw_temp"].round(2).to_numpy(),
            "Differenz [°C]": vergleich["differenz"].round(2).to_numpy(),
        }
    )

    print(f"\n{len(tabelle)} gemeinsame Stunden:\n")
    with pd.option_context("display.max_rows", None, "display.width", 120):
        print(tabelle.to_string(index=False))

    print("\nZusammenfassung (UAL-3 minus LUBW):")
    print(f"  mittlere Differenz:          {vergleich['differenz'].mean():+.2f} °C")
    print(f"  mittlere absolute Differenz: {vergleich['differenz'].abs().mean():.2f} °C")
    print(f"  größte Abweichung:           {vergleich['differenz'].abs().max():.2f} °C")

    # 'vergleich' (Index = UTC-Zeit) ist die Tabelle, die du später
    # in deine InfluxDB schreiben kannst.
    return vergleich


if __name__ == "__main__":
    main()