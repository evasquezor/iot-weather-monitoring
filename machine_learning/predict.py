import joblib, os, pandas as pd
from sympy import Point
from train import (
    get_weather_features,
    get_esp32_features,
    fetch_weather_data,
    fetch_esp32_data,
)
from sklearn.metrics import mean_squared_error, mean_absolute_error, r2_score
from influxdb_client import Point, InfluxDBClient
from influxdb_client.client.write_api import SYNCHRONOUS
from dotenv import load_dotenv

load_dotenv()

bucket = "iot-weather-monitoring"
org = "Dev Team"

# Setup InfluxDB client for writing data (synchronous so one at a time, not async)
with InfluxDBClient(
    url="https://eu-central-1-1.aws.cloud2.influxdata.com",
    token=os.getenv("INFLUXDB_TOKEN"),
    org="Dev Team",
) as client:
    write_api = client.write_api(write_options=SYNCHRONOUS)


# Metrics are saved periodically, so a trend or for analysis etc. idk
def print_save_model_metrics(Y_test, y_pred, type_used, ml_algorithm):
    print(f"{type_used} - Mean Squared Error: {mean_squared_error(Y_test, y_pred)}")
    print(f"{type_used} - Mean Absolute Error: {mean_absolute_error(Y_test, y_pred)}")
    print(f"{type_used} - R-squared: {r2_score(Y_test, y_pred)}")

    # Time point with tag as descr, fields as metrics
    point = (
        Point(f"{type_used}_model_metrics")
        .tag("algorithm", ml_algorithm)
        .field("mean_squared_error", mean_squared_error(Y_test, y_pred))
        .field("mean_absolute_error", mean_absolute_error(Y_test, y_pred))
        .field("r_squared", r2_score(Y_test, y_pred))
    )

    # Write the point to InfluxDB
    write_api.write(bucket=bucket, record=point)


# Save the corrected data to InfluxDB
def save_corrected_data_to_influxdb(weather_data=None, esp32_data=None):
    if weather_data is not None:
        # df measurement name is name of measurent/table, df tag for metadata for identification
        write_api.write(
            bucket=bucket,
            record=weather_data,
            data_frame_measurement_name="weather_predictions",
            data_frame_tag_columns=[
                "rfr, knn, lr",
            ],
            data_frame_timestamp_column="_time",
        )

    if esp32_data is not None:
        write_api.write(
            bucket=bucket,
            record=esp32_data,
            data_frame_measurement_name="esp32_predictions",
            data_frame_tag_columns=[
                "rfr, knn, lr",
            ],
            data_frame_timestamp_column="_time",
        )

    else:
        print("No data to save to InfluxDB.")


def main():
    """
    Main function to do the predictions and print the model metrics for both weather and esp32 models.
    """
    # Load the trained models
    rfr_weather_model = joblib.load("trained_models/weather/rfr_weather_model.joblib")
    rfr_esp32_model = joblib.load("trained_models/esp32/rfr_esp32_model.joblib")

    knn_weather_model = joblib.load("trained_models/weather/knn_weather_model.joblib")
    knn_esp32_model = joblib.load("trained_models/esp32/knn_esp32_model.joblib")

    lr_weather_model = joblib.load("trained_models/weather/lr_weather_model.joblib")
    lr_esp32_model = joblib.load("trained_models/esp32/lr_esp32_model.joblib")

    # Load the test values for metrics
    X_test_weather, Y_test_weather = joblib.load(
        "trained_models/weather/test_data.joblib"
    )
    X_test_esp32, Y_test_esp32 = joblib.load("trained_models/esp32/test_data.joblib")

    # Weather/Esp32 features (if temp ual3 or temperature_c is NaN, drop it, useless)
    weather_data = fetch_weather_data()
    esp32_data = fetch_esp32_data()
    esp32_data = esp32_data.loc[esp32_data["temperature_c"] < 20].copy()

    meteo_by_hour = weather_data.set_index(
        pd.to_datetime(weather_data["_time"], utc=True)
    )["temp_open_meteo"]

    weather_data = weather_data.dropna(subset=["temp_ual3"])
    esp32_data = esp32_data.dropna(subset=["temperature_c"])

    X_weather = get_weather_features(weather_data)
    X_esp32 = get_esp32_features(esp32_data)

    # Predict the deviation via the trained models
    predicted_rfr_delta_weather = rfr_weather_model.predict(X_weather)
    predicted_rfr_delta_esp32 = rfr_esp32_model.predict(X_esp32)

    predicted_knn_delta_weather = knn_weather_model.predict(X_weather)
    predicted_knn_delta_esp32 = knn_esp32_model.predict(X_esp32)

    predicted_lr_delta_weather = lr_weather_model.predict(X_weather)
    predicted_lr_delta_esp32 = lr_esp32_model.predict(X_esp32)

    # Correct the temp_ual3 from weather and temperature_c from esp32
    weather_data["corrected_rfr_temp_ual3"] = (
        weather_data["temp_ual3"] + predicted_rfr_delta_weather
    )

    esp32_data["corrected_rfr_temp_esp32"] = (
        esp32_data["temperature_c"] + predicted_rfr_delta_esp32
    )

    weather_data["corrected_knn_temp_ual3"] = (
        weather_data["temp_ual3"] + predicted_knn_delta_weather
    )

    esp32_data["corrected_knn_temp_esp32"] = (
        esp32_data["temperature_c"] + predicted_knn_delta_esp32
    )

    weather_data["corrected_lr_temp_ual3"] = (
        weather_data["temp_ual3"] + predicted_lr_delta_weather
    )

    esp32_data["corrected_lr_temp_esp32"] = (
        esp32_data["temperature_c"] + predicted_lr_delta_esp32
    )

    # Map the meteo reference temperature to the esp32 data for comparison (9:37 -> 10:00, 10:37 -> 11:00, etc.)
    esp32_time = pd.to_datetime(esp32_data["_time"], utc=True)

    esp32_data["meteo_reference"] = (
        meteo_by_hour.dropna()
        .sort_index()
        .reindex(esp32_time, method="nearest", tolerance=pd.Timedelta(hours=1))
        .to_numpy()
    )

    # print_save_model_metrics(
    #     Y_test_weather,
    #     rfr_weather_model.predict(X_test_weather),
    #     "weather",
    #     "RandomForestRegressor",
    # )
    # print_save_model_metrics(
    #     Y_test_esp32,
    #     rfr_esp32_model.predict(X_test_esp32),
    #     "esp32",
    #     "RandomForestRegressor",
    # )

    # print_save_model_metrics(
    #     Y_test_weather,
    #     knn_weather_model.predict(X_test_weather),
    #     "weather",
    #     "KNN",
    # )
    # print_save_model_metrics(
    #     Y_test_esp32,
    #     knn_esp32_model.predict(X_test_esp32),
    #     "esp32",
    #     "KNN",
    # )

    # print_save_model_metrics(
    #     Y_test_weather,
    #     lr_weather_model.predict(X_test_weather),
    #     "weather",
    #     "LinearRegression",
    # )
    # print_save_model_metrics(
    #     Y_test_esp32,
    #     lr_esp32_model.predict(X_test_esp32),
    #     "esp32",
    #     "LinearRegression",
    # )

    drop_columns = [
        "result",
        "table",
        "_time",
        "_start",
        "_stop",
        "_measurement",
        "current_a",
        "soil_raw",
        "no2_lubw",
        "temp_messtation",
    ]
    weather_data = weather_data.drop(columns=drop_columns, errors="ignore")
    esp32_data = esp32_data.drop(columns=drop_columns, errors="ignore")

    print(weather_data.head(40))
    print(esp32_data.head(20))

    # TODO: Save once df looks good
    # Save the corrected data to InfluxDB
    # save_corrected_data_to_influxdb(weather_data, None)
    # save_corrected_data_to_influxdb(None, esp32_data)


if __name__ == "__main__":
    main()
