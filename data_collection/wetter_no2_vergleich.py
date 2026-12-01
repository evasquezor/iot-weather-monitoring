import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import influxdb_client
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("INFLUXDB_TOCKEN")
ORG = "urban-air-lab"
URL = "https://influx.urbanairlab.hn"

MESSTATION_INFLUXDB_URL = os.getenv(
    "MESSTATION_INFLUXDB_URL",
    "https://eu-central-1-1.aws.cloud2.influxdata.com",
)
MESSTATION_INFLUXDB_TOKEN = os.getenv("MESSTATION_INFLUXDB_TOKEN", "")
MESSTATION_INFLUXDB_ORG = os.getenv("MESSTATION_INFLUXDB_ORG", "Dev Team")

ZEITRAUM_TAGE = 2
ZEITRAUM = f"-{ZEITRAUM_TAGE}d"
UAL3_TEMP_FELD = "sht_temp"
LUBW_ZEITSTEMPEL_AM_STUNDENENDE = True
LOKALE_ZEITZONE = "Europe/Berlin"

WETTER_LAT = 49.1427
WETTER_LON = 9.2109
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


QUERY_LUBW_NO2 = f'''
from(bucket: "lubw-hour")
  |> range(start: {ZEITRAUM})
  |> filter(fn: (r) => r._measurement == "lubw_hour_data")
  |> filter(fn: (r) => r._field == "NO2")
  |> keep(columns: ["_time", "_value"])
'''

QUERY_UAL3_TEMPLATE = f'''
from(bucket: "ual-minute-calibration")
  |> range(start: {ZEITRAUM})
  |> filter(fn: (r) => r._measurement == "calibration_data")
  |> filter(fn: (r) => r.topic == "sensors/calibration/ual-3")
  |> filter(fn: (r) => r._field == "{{field}}")
  |> keep(columns: ["_time", "_value"])
'''

QUERY_UAL3_TEMP = QUERY_UAL3_TEMPLATE.format(field=UAL3_TEMP_FELD)
QUERY_UAL3_NO2_A = QUERY_UAL3_TEMPLATE.format(field="RAW_ADC_NO2_A")
QUERY_UAL3_NO2_W = QUERY_UAL3_TEMPLATE.format(field="RAW_ADC_NO2_W")

QUERY_MESSTATION_TEMP = f'''
from(bucket: "iot_insights_stations")
  |> range(start: {ZEITRAUM})
  |> filter(fn: (r) => r._measurement == "sensor_data")
  |> filter(fn: (r) => r._field == "temperature_c")
  |> keep(columns: ["_time", "_value"])
'''


def abfrage_als_serie(query_api, query: str, org: str = ORG) -> pd.Series:
    """Führt eine Flux-Abfrage aus und gibt eine Zeitreihe (Index = UTC-Zeit) zurück."""
    df = query_api.query_data_frame(query, org=org)

    # Der Client liefert manchmal eine Liste von DataFrames -> zusammenführen
    if isinstance(df, list):
        frames = [f for f in df if not f.empty]
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    if df.empty:
        return pd.Series(dtype=float)

    zeit = pd.to_datetime(df["_time"], utc=True)
    werte = pd.to_numeric(df["_value"], errors="coerce").to_numpy()
    return pd.Series(werte, index=zeit).sort_index().dropna()


def lubw_no2_stundenwerte(
    query_api, query: str = QUERY_LUBW_NO2
) -> pd.Series:
    serie = abfrage_als_serie(query_api, query)
    if serie.empty:
        return serie
    # Sicherheitshalber auf volle Stunde runden und Doppelte mitteln
    serie.index = serie.index.floor("h")
    return serie.groupby(level=0).mean()


def ual3_stundenwerte(query_api, query: str) -> pd.Series:
    serie = abfrage_als_serie(query_api, query)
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

    return gruppen.mean().dropna()


def messtation_stundenwerte(
    query_api, query: str = QUERY_MESSTATION_TEMP
) -> pd.Series:
    serie = abfrage_als_serie(
        query_api,
        query,
        org=MESSTATION_INFLUXDB_ORG,
    )
    if serie.empty:
        return serie

    serie.index = serie.index.floor("min")
    serie = serie.groupby(level=0).mean()
    return serie.resample("1h", closed="right", label="right").mean().dropna()


def open_meteo_stundenwerte(
    start: pd.Timestamp,
    ende: pd.Timestamp,
    past_days: int = ZEITRAUM_TAGE,
) -> pd.Series:
    """Lädt modellbasierte stündliche Temperaturwerte für Heilbronn."""
    params = urlencode(
        {
            "latitude": WETTER_LAT,
            "longitude": WETTER_LON,
            "hourly": "temperature_2m",
            "temperature_unit": "celsius",
            "past_days": past_days,
            "forecast_days": 1,
            "timezone": LOKALE_ZEITZONE,
            "timeformat": "unixtime",
        }
    )
    try:
        with urlopen(f"{OPEN_METEO_URL}?{params}", timeout=30) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise RuntimeError(
            f"Open-Meteo meldet HTTP {error.code}: {error.reason}."
        ) from error
    except URLError as error:
        raise RuntimeError(
            f"Open-Meteo ist nicht erreichbar: {error.reason}"
        ) from error

    if not isinstance(payload, dict) or not isinstance(
        payload.get("hourly"), dict
    ):
        raise RuntimeError("Open-Meteo lieferte keine gültigen Stundenwerte.")

    hourly = payload["hourly"]
    times = hourly.get("time", [])
    temperatures = hourly.get("temperature_2m", [])
    if not isinstance(times, list) or not isinstance(temperatures, list):
        raise RuntimeError("Open-Meteo lieferte ungültige Zeit- oder Temperaturwerte.")
    if len(times) != len(temperatures):
        raise RuntimeError(
            "Open-Meteo lieferte unterschiedlich viele Zeit- und Temperaturwerte."
        )
    if not times:
        return pd.Series(dtype=float)

    data = pd.DataFrame({"time": times, "temperature": temperatures})
    data["time"] = pd.to_datetime(data["time"], unit="s", utc=True).dt.floor("h")
    data["temperature"] = pd.to_numeric(data["temperature"], errors="coerce")
    data = data[
        (data["time"] >= start)
        & (data["time"] <= ende)
        & data["temperature"].notna()
    ]
    return data.groupby("time")["temperature"].mean().sort_index()


def zeitraum_text(serie: pd.Series) -> str:
    if serie.empty:
        return "keine Daten"
    start = serie.index.min().tz_convert(LOKALE_ZEITZONE)
    ende = serie.index.max().tz_convert(LOKALE_ZEITZONE)
    return f"{len(serie)} Stunden, {start:%d.%m.%Y %H:%M} bis {ende:%d.%m.%Y %H:%M}"


def main():
    if not TOKEN:
        raise RuntimeError("INFLUXDB_TOCKEN fehlt in der .env-Datei.")
    if not MESSTATION_INFLUXDB_TOKEN:
        raise RuntimeError("MESSTATION_INFLUXDB_TOKEN fehlt in der .env-Datei.")

    with influxdb_client.InfluxDBClient(url=URL, token=TOKEN, org=ORG) as client:
        query_api = client.query_api()
        lubw_no2 = lubw_no2_stundenwerte(query_api)
        ual3_temp = ual3_stundenwerte(query_api, QUERY_UAL3_TEMP)
        ual3_no2_a = ual3_stundenwerte(query_api, QUERY_UAL3_NO2_A)
        ual3_no2_w = ual3_stundenwerte(query_api, QUERY_UAL3_NO2_W)

    with influxdb_client.InfluxDBClient(
        url=MESSTATION_INFLUXDB_URL,
        token=MESSTATION_INFLUXDB_TOKEN,
        org=MESSTATION_INFLUXDB_ORG,
    ) as client:
        messtation_temp = messtation_stundenwerte(client.query_api())

    ende = pd.Timestamp.now(tz="UTC").floor("h")
    start = ende - pd.Timedelta(days=ZEITRAUM_TAGE)
    open_meteo = open_meteo_stundenwerte(start, ende)

    print(f"UAL-3 Temperatur:             {zeitraum_text(ual3_temp)}")
    print(f"Eigene Messstation Temperatur:   {zeitraum_text(messtation_temp)}")
    print(f"Open-Meteo Temperatur:        {zeitraum_text(open_meteo)}")
    print(f"UAL-3 NO2 A (Rohwert):        {zeitraum_text(ual3_no2_a)}")
    print(f"UAL-3 NO2 W (Rohwert):        {zeitraum_text(ual3_no2_w)}")
    print(f"LUBW NO2:                     {zeitraum_text(lubw_no2)}")

    stunden = pd.date_range(start=start, end=ende, freq="h")
    vergleich = pd.DataFrame(
        {
            "ual3_temp": ual3_temp.reindex(stunden),
            "messtation_temp": messtation_temp.reindex(stunden),
            "open_meteo_temp": open_meteo.reindex(stunden),
            "ual3_no2_a": ual3_no2_a.reindex(stunden),
            "ual3_no2_w": ual3_no2_w.reindex(stunden),
            "lubw_no2": lubw_no2.reindex(stunden),
        },
        index=stunden,
    )
    vergleich.index.name = "zeit_utc"

    # Anzeige-Spalten in lokaler Zeit
    lokal = vergleich.index.tz_convert(LOKALE_ZEITZONE)

    def format_values(values: pd.Series) -> list[str]:
        return [
            "-" if pd.isna(value) else f"{value:.2f}"
            for value in values
        ]

    tabelle = pd.DataFrame(
        {
            "datum": lokal.strftime("%d.%m.%Y"),
            "uhrzeit": lokal.strftime("%H:%M"),
            "UAL-3 Temp [°C]": format_values(vergleich["ual3_temp"]),
            "Eigene Messstation Temp[°C]": format_values(
                vergleich["messtation_temp"]
            ),
            "Open-Meteo Temp [°C]": format_values(
                vergleich["open_meteo_temp"]
            ),
            "UAL-3 NO2_A [ADC]": format_values(vergleich["ual3_no2_a"]),
            "UAL-3 NO2_W [ADC]": format_values(vergleich["ual3_no2_w"]),
            "LUBW NO2": format_values(vergleich["lubw_no2"]),
        }
    )

    print(f"\nStunden im Zeitraum (fehlende Werte als -):\n")
    with pd.option_context("display.max_rows", None, "display.width", 120):
        print(tabelle.to_string(index=False))

    # 'vergleich' (Index = UTC-Zeit) enthält die stündliche Vergleichstabelle.
    return vergleich


if __name__ == "__main__":
    main()