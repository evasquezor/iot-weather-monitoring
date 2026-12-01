import influxdb_client
from dotenv import load_dotenv
import os
import pandas as pd

load_dotenv()

token = os.getenv("INFLUXDB_TOCKEN")
org = "urban-air-lab"
url = "https://influx.urbanairlab.hn"

query = '''
from(bucket: "ual-minute-calibration")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "calibration_data")
  |> filter(fn: (r) => r.topic == "sensors/calibration/ual-3")
  |> filter(fn: (r) => r._field == "RAW_OPC_Temperature")
  |> pivot(
      rowKey: ["_time"],
      columnKey: ["_field"],
      valueColumn: "_value"
  )
'''

query_no2 = '''
from(bucket: "ual-minute-calibration")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "calibration_data")
  |> filter(fn: (r) => r.topic == "sensors/calibration/ual-3")
  |> filter(fn: (r) => r._field == "RAW_ADC_NO2_A" or r._field == "RAW_ADC_NO2_W")
  |> pivot(
      rowKey: ["_time"],
      columnKey: ["_field"],
      valueColumn: "_value"
  )
'''

query_all_template = '''
from(bucket: "ual-minute-calibration")
  |> range(start: {time_range})
  |> filter(fn: (r) => r._measurement == "calibration_data")
  |> filter(fn: (r) => r.topic == "sensors/calibration/ual-3")
'''


def query_to_dataframe(query_api, flux_query):
    data_frame = query_api.query_data_frame(flux_query, org=org)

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
    data_frame = query_to_dataframe(query_api, query)

    if not data_frame.empty:
        data_frame = data_frame.rename(
            columns={"_time": "time", "RAW_OPC_Temperature": "temperature"}
        )

        if "temperature" in data_frame.columns:
            data_frame["temperature"] = pd.to_numeric(
                data_frame["temperature"], errors="coerce"
            )

        if "time" in data_frame.columns:
            data_frame["time"] = pd.to_datetime(
                data_frame["time"], errors="coerce", utc=True
            )
            data_frame = data_frame[["time", "temperature"]]
            data_frame = data_frame.sort_values("time").reset_index(drop=True)

    print(data_frame)

    no2_data_frame = query_to_dataframe(query_api, query_no2)
    if no2_data_frame.empty:
        print("\nKeine NO2-Rohwerte in den letzten 24 Stunden.")
    else:
        no2_data_frame = no2_data_frame.rename(
            columns={
                "_time": "time",
                "RAW_ADC_NO2_A": "NO2_A_Rohwert",
                "RAW_ADC_NO2_W": "NO2_W_Rohwert",
            }
        )
        no2_data_frame["time"] = pd.to_datetime(
            no2_data_frame["time"], errors="coerce", utc=True
        )
        for column in ("NO2_A_Rohwert", "NO2_W_Rohwert"):
            no2_data_frame[column] = pd.to_numeric(
                no2_data_frame[column], errors="coerce"
            )
        no2_data_frame = no2_data_frame[
            ["time", "NO2_A_Rohwert", "NO2_W_Rohwert"]
        ].sort_values("time").reset_index(drop=True)
        print("\nNO2-Rohwerte der letzten 24 Stunden (ADC, keine Konzentration):")
        print(no2_data_frame)

    query_all = query_all_template.format(time_range="-24h")
    all_data_frame = query_to_dataframe(query_api, query_all)
    if all_data_frame.empty:
        print("\nKeine UAL-3-Einträge in den letzten 24 Stunden.")
    else:
        group_columns = ["_measurement", "topic", "_field"]
        all_data_frame["_time"] = pd.to_datetime(
            all_data_frame["_time"], errors="coerce", utc=True
        )
        summary = (
            all_data_frame.groupby(group_columns, as_index=False)
            .agg(
                eintraege=("_value", "size"),
                letzter_messpunkt=("_time", "max"),
            )
        )
        latest_values = (
            all_data_frame.sort_values("_time")
            .drop_duplicates(group_columns, keep="last")
            [group_columns + ["_value"]]
            .rename(columns={"_value": "letzter_wert"})
        )
        summary = summary.merge(latest_values, on=group_columns, how="left")
        print("\nAlle UAL-3-Felder der letzten 24 Stunden:")
        print(summary.sort_values("_field").to_string(index=False))
