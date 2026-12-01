import unittest
from unittest.mock import patch

import pandas as pd
import wetter_no2_vergleich as vergleich

from sync_weather_no2_to_influx import (
    fields_for_row,
    points_from_frame,
    query_for_lookback,
    write_target_settings,
)


class SyncWeatherNo2Tests(unittest.TestCase):
    def test_write_target_defaults_to_messtation_instance(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(
                write_target_settings(),
                (
                    vergleich.MESSTATION_INFLUXDB_URL,
                    vergleich.MESSTATION_INFLUXDB_ORG,
                ),
            )

    def test_source_query_uses_ten_day_lookback(self):
        query = f"from(bucket: \"source\") |> range(start: {vergleich.ZEITRAUM})"

        self.assertEqual(
            query_for_lookback(query),
            "from(bucket: \"source\") |> range(start: -10d)",
        )

    def test_missing_and_dash_values_are_not_written(self):
        row = pd.Series(
            {
                "ual3_temp": 19.5,
                "messtation_temp": float("nan"),
                "open_meteo_temp": "-",
                "ual3_no2_a": float("inf"),
                "ual3_no2_w": 123.0,
                "lubw_no2": None,
            }
        )

        self.assertEqual(
            fields_for_row(row),
            {
                "ual3_temperature_c": 19.5,
                "ual3_no2_w_adc": 123.0,
            },
        )

    def test_empty_hours_are_skipped(self):
        timestamps = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")
        frame = pd.DataFrame(
            {
                "ual3_temp": [20.0, float("nan")],
                "messtation_temp": [float("nan"), float("nan")],
                "open_meteo_temp": [float("nan"), float("nan")],
                "ual3_no2_a": [float("nan"), float("nan")],
                "ual3_no2_w": [float("nan"), float("nan")],
                "lubw_no2": [float("nan"), float("nan")],
            },
            index=timestamps,
        )

        points = points_from_frame(frame)

        self.assertEqual(len(points), 1)
        self.assertIn("ual3_temperature_c=20 ", points[0].to_line_protocol())


if __name__ == "__main__":
    unittest.main()
