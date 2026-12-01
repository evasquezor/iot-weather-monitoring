import influxdb_client
from dotenv import load_dotenv
import os
import pandas as pd

load_dotenv()

token = os.getenv("INFLUXDB_TOCKEN")
org = "urban-air-lab"
url = "https://influx.urbanairlab.hn"

FALLBACK_DAYS = 30
FALLBACK_RANGE = f"-{FALLBACK_DAYS}d"

query_template = '''from(bucket: "lubw-hour")
  |> range(start: {time_range})
  |> filter(fn: (r) => r._measurement == "lubw_hour_data")
  |> filter(fn: (r) => r._field == "TEMP")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> keep(columns: ["_time", "TEMP"])'''

# Bei ausfällen die wetterdaten aus der Openweather API vergleichen mit zu Hause 
# Keien studen wegschmeisen falss es weniger als 60 einträgen gibt 
# Zeitreihendatenbanken


query_all_template = '''from(bucket: "lubw-hour")
  |> range(start: {time_range})'''

def query_to_dataframe(query_api, query):
    data_frame = query_api.query_data_frame(query, org=org)

    if isinstance(data_frame, list):
        non_empty_frames = [frame for frame in data_frame if not frame.empty]
        data_frame = (
            pd.concat(non_empty_frames, ignore_index=True)
            if non_empty_frames
            else pd.DataFrame()
        )

    return data_frame


with influxdb_client.InfluxDBClient(url=url, token=token, org=org) as client:
    query_api = client.query_api()
    for time_range in ("-24h", FALLBACK_RANGE):
        query = query_template.format(time_range=time_range)
        data_frame = query_to_dataframe(query_api, query)

        if not data_frame.empty:
            if time_range == FALLBACK_RANGE:
                latest_time = pd.to_datetime(data_frame["_time"], utc=True).max()
                age_days = (
                    pd.Timestamp.now(tz="UTC") - latest_time
                ).total_seconds() / 86400
                print(
                    "WARNUNG: Keine TEMP-Daten der letzten 24 Stunden. "
                    f"Zeige {len(data_frame)} Werte aus den letzten "
                    f"{FALLBACK_DAYS} Tagen. "
                    f"Neuester Messpunkt: {latest_time.isoformat()} "
                    f"({age_days:.1f} Tage alt)."
                )
            break

    query_all = query_all_template.format(time_range=FALLBACK_RANGE)
    all_data_frame = query_to_dataframe(query_api, query_all)
    if not all_data_frame.empty:
        all_data_frame["_time"] = pd.to_datetime(
            all_data_frame["_time"], utc=True
        )
        summary = (
            all_data_frame.groupby(["_measurement", "_field"], as_index=False)
            .agg(
                anzahl=("_value", "size"),
                letzter_messpunkt=("_time", "max"),
            )
            .sort_values(["_measurement", "_field"])
        )
        print(
            f"\nUngefilterte Übersicht aus 'lubw-hour' "
            f"(letzte {FALLBACK_DAYS} Tage):"
        )
        print(summary.to_string(index=False))
    else:
        print(
            f"\nKeine Daten im Bucket 'lubw-hour' "
            f"innerhalb der letzten {FALLBACK_DAYS} Tage."
        )

    if data_frame.empty:
        raise RuntimeError(
            "Keine TEMP-Daten im Bucket 'lubw-hour' der letzten "
            f"{FALLBACK_DAYS} Tage."
        )

    data_frame = data_frame[["_time", "TEMP"]].rename(
        columns={"_time": "time", "TEMP": "temperature"}
    )
    data_frame["temperature"] = pd.to_numeric(
        data_frame["temperature"], errors="coerce"
    )
    data_frame = data_frame.sort_values("time").reset_index(drop=True)

    print(data_frame)
