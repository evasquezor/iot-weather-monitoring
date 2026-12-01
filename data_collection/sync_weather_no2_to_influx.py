import math
import os

import influxdb_client
import pandas as pd
from influxdb_client import Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

import wetter_no2_vergleich as vergleich


SYNC_DAYS = 10
TARGET_BUCKET = "iot-weather-monitoring"
TARGET_MEASUREMENT = "hourly_comparison"
FIELD_MAPPING = {
    "ual3_temp": "ual3_temperature_c",
    "messtation_temp": "messtation_temperature_c",
    "open_meteo_temp": "open_meteo_temperature_c",
    "ual3_no2_a": "ual3_no2_a_adc",
    "ual3_no2_w": "ual3_no2_w_adc",
    "lubw_no2": "lubw_no2",
}


def query_for_lookback(query: str, days: int = SYNC_DAYS) -> str:
    current_range = f"range(start: {vergleich.ZEITRAUM})"
    if current_range not in query:
        raise ValueError("Die Flux-Abfrage enthält nicht den erwarteten Zeitraum.")
    return query.replace(current_range, f"range(start: -{days}d)", 1)


def collect_comparison_data() -> pd.DataFrame:
    source_token = os.getenv("INFLUXDB_TOKEN") or vergleich.TOKEN
    if not source_token:
        raise RuntimeError(
            "INFLUXDB_TOKEN fehlt (GitHub Actions Secret) oder "
            "INFLUXDB_TOCKEN fehlt in der lokalen .env-Datei."
        )
    if not vergleich.MESSTATION_INFLUXDB_TOKEN:
        raise RuntimeError(
            "MESSTATION_INFLUXDB_TOKEN fehlt (GitHub Actions Secret oder .env)."
        )

    ende = pd.Timestamp.now(tz="UTC").floor("h")
    start = ende - pd.Timedelta(days=SYNC_DAYS)

    with influxdb_client.InfluxDBClient(
        url=vergleich.URL, token=source_token, org=vergleich.ORG
    ) as client:
        query_api = client.query_api()
        lubw_no2 = vergleich.lubw_no2_stundenwerte(
            query_api,
            query_for_lookback(vergleich.QUERY_LUBW_NO2),
        )
        ual3_temp = vergleich.ual3_stundenwerte(
            query_api,
            query_for_lookback(vergleich.QUERY_UAL3_TEMP),
        )
        ual3_no2_a = vergleich.ual3_stundenwerte(
            query_api,
            query_for_lookback(vergleich.QUERY_UAL3_NO2_A),
        )
        ual3_no2_w = vergleich.ual3_stundenwerte(
            query_api,
            query_for_lookback(vergleich.QUERY_UAL3_NO2_W),
        )

    with influxdb_client.InfluxDBClient(
        url=vergleich.MESSTATION_INFLUXDB_URL,
        token=vergleich.MESSTATION_INFLUXDB_TOKEN,
        org=vergleich.MESSTATION_INFLUXDB_ORG,
    ) as client:
        messtation_temp = vergleich.messtation_stundenwerte(
            client.query_api(),
            query_for_lookback(vergleich.QUERY_MESSTATION_TEMP),
        )

    open_meteo = vergleich.open_meteo_stundenwerte(
        start, ende, past_days=SYNC_DAYS
    )
    stunden = pd.date_range(start=start, end=ende, freq="h")
    return pd.DataFrame(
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


def fields_for_row(row: pd.Series) -> dict[str, float]:
    fields = {}
    for column, field_name in FIELD_MAPPING.items():
        value = pd.to_numeric(row.get(column), errors="coerce")
        if pd.isna(value):
            continue
        numeric_value = float(value)
        if math.isfinite(numeric_value):
            fields[field_name] = numeric_value
    return fields


def points_from_frame(frame: pd.DataFrame) -> list[Point]:
    points = []
    for timestamp, row in frame.iterrows():
        fields = fields_for_row(row)
        if not fields:
            continue

        point = Point(TARGET_MEASUREMENT).tag("location", "heilbronn")
        point.time(timestamp.to_pydatetime(), WritePrecision.S)
        for field_name, value in fields.items():
            point.field(field_name, value)
        points.append(point)
    return points


def write_target_settings() -> tuple[str, str]:
    target_url = (
        os.getenv("INFLUXDB_WRITE_URL") or vergleich.MESSTATION_INFLUXDB_URL
    )
    target_org = (
        os.getenv("INFLUXDB_WRITE_ORG") or vergleich.MESSTATION_INFLUXDB_ORG
    )
    return target_url, target_org


def main() -> None:
    write_token = os.getenv("INFLUXDB_WRITE_TOKEN")
    if not write_token:
        raise RuntimeError(
            "INFLUXDB_WRITE_TOKEN fehlt (GitHub Actions Secret oder .env)."
        )

    frame = collect_comparison_data()
    points = points_from_frame(frame)
    if not points:
        raise RuntimeError(
            f"Keine numerischen Messwerte für die letzten {SYNC_DAYS} Tage gefunden."
        )

    target_url, target_org = write_target_settings()
    with influxdb_client.InfluxDBClient(
        url=target_url, token=write_token, org=target_org
    ) as client:
        write_api = client.write_api(write_options=SYNCHRONOUS)
        try:
            write_api.write(
                bucket=TARGET_BUCKET,
                org=target_org,
                record=points,
            )
        finally:
            write_api.close()

    print(
        f"{len(points)} Stundenpunkte in Bucket '{TARGET_BUCKET}' geschrieben "
        f"(Messung: {TARGET_MEASUREMENT}; fehlende Werte ausgelassen)."
    )


if __name__ == "__main__":
    main()
