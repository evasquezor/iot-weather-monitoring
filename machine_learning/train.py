import os, joblib, pandas as pd
from dotenv import load_dotenv
from influxdb_client import InfluxDBClient
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from models.knn import create_knnregressor
from models.linear_regression import create_linear_regression
from models.random_forest import create_rfregressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline

load_dotenv()

# TODO: Integrate the 2 other KNN and linear regression


def fetch_weather_data():
    """
    Fetch weather data from InfluxDB.

    Returns:
        DataFrame: A pandas DataFrame containing the fetched weather data.
    """
    # Config
    url = "https://eu-central-1-1.aws.cloud2.influxdata.com"
    token = os.getenv("INFLUXDB_TOKEN")
    org = "Dev Team"
    bucket = "iot-weather-monitoring"

    # Fetch data from InfluxDB
    with InfluxDBClient(url=url, token=token, org=org) as client:
        query_api = client.query_api()
        query = f'from(bucket:"{bucket}") |> range(start: -90d) |> filter(fn: (r) => r._measurement == "hourly_comparison_v2") |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value") |> sort(columns: ["_time"])'
        weather_result = query_api.query_data_frame(query)

        # If result is empty, return None.
        if weather_result.empty:
            print("No data found for weather query.")
            return None

    return weather_result


def fetch_esp32_data():
    """
    Fetch esp32 data from InfluxDB.

    Returns:
        DataFrame: A pandas DataFrame containing the fetched esp32 data.
    """
    # Config
    url = "https://eu-central-1-1.aws.cloud2.influxdata.com"
    token = os.getenv("INFLUXDB_TOKEN")
    org = "Dev Team"
    bucket = "iot_insights_stations"

    # Fetch data from InfluxDB
    with InfluxDBClient(url=url, token=token, org=org) as client:
        query_api = client.query_api()
        query = f'from(bucket:"{bucket}") |> range(start: -90d) |> filter(fn: (r) => r._measurement == "sensor_data") |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value") |> sort(columns: ["_time"])'
        esp32_result = query_api.query_data_frame(query)

        # If result is empty, return None. Else if result is a list, concat to dataframe
        if not esp32_result:
            print("No data found for the specified query.")
            return None
        elif isinstance(esp32_result, list):
            esp32_result = pd.concat(esp32_result, ignore_index=True)

    return esp32_result


def train_model(weather_data, esp32_data, mode):
    """
    Train a machine learning model using the provided weather and esp32 data.

    Args:
        weather_data (DataFrame): DataFrame containing weather data.
        esp32_data (DataFrame): Converted dataFrame containing esp32 data.
        mode (str): Mode sets which value is to be predicted as Y.
    """
    # Goal: Predict the deviation of temperature_c from esp32_data, temp_ual3 from hourly_comparison_v2 to open_meteo_temperature_c
    # & Predict the deviation based on Nitrogen dioxide (no2) from esp32_data, no2_lubw, no2_ual3_a_adc from hourly_comparison_v2 to open_meteo_humidity
    if mode == "temp_weather":
        # X input features are hour, correct temp from meteo, temp from messtation. No2 from ual3_a/w for time trends.
        X = get_weather_features(weather_data)

        # Zielvariable Y is the deviation to predict (T_delta = T_open_meteo - T_ual3)
        Y = weather_data["temp_open_meteo"] - weather_data["temp_ual3"]

        # Remove rows with missing target values
        valid_rows = Y.notna()
        X = X.loc[valid_rows]
        Y = Y.loc[valid_rows]

        # Train-test split 80% train, 20% test size
        X_train, X_test, Y_train, Y_test = train_test_split(
            X, Y, test_size=0.2, shuffle=False
        )

        # RFR model with imputer for missing values by taking median and adding an indicator for missing values
        rfr = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True), create_rfregressor()
        )

        # KNN uses scaler to scale features so it says how far it is from the average (of that feature, e.g. -1, 0, 1, 1.3 etc.).
        knn = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True),
            StandardScaler(),
            create_knnregressor("weather"),
        )

        lr = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True),
            create_linear_regression(),
        )

        rfr.fit(X_train, Y_train)
        knn.fit(X_train, Y_train)
        lr.fit(X_train, Y_train)

        # Save the trained models and test data
        joblib.dump(rfr, "trained_models/weather/rfr_weather_model.joblib")
        joblib.dump(knn, "trained_models/weather/knn_weather_model.joblib")
        joblib.dump(lr, "trained_models/weather/lr_weather_model.joblib")
        joblib.dump((X_test, Y_test), "trained_models/weather/test_data.joblib")

    elif mode == "temp_esp32":
        # X input features are hour, humidity, light, power, energy from esp32_data. (temp > 20 cutoff)
        esp32_data = esp32_data.loc[esp32_data["temperature_c"] < 20].copy()
        X = get_esp32_features(esp32_data)

        # Zielvariable Y is the deviation to predict (T_delta = T_open_meteo - T_esp32)
        weather_temperature = weather_data.set_index(
            pd.to_datetime(weather_data["_time"], utc=True)
        )["temp_open_meteo"]

        # Match the collection workflow's hour-ending timestamps.
        esp32_time = pd.to_datetime(esp32_data["_time"], utc=True)
        esp32_hour = esp32_time.dt.floor("min").dt.ceil("h")
        Y = esp32_hour.map(weather_temperature) - esp32_data["temperature_c"]

        # Remove rows with missing target values
        valid_rows = Y.notna()
        X = X.loc[valid_rows]
        Y = Y.loc[valid_rows]

        # Train-test split 80% train, 20% test size
        X_train, X_test, Y_train, Y_test = train_test_split(
            X, Y, test_size=0.2, shuffle=False
        )

        rfr = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True), create_rfregressor()
        )

        knn = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True),
            StandardScaler(),
            create_knnregressor("esp32"),
        )

        lr = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True),
            create_linear_regression(),
        )

        rfr.fit(X_train, Y_train)
        knn.fit(X_train, Y_train)
        lr.fit(X_train, Y_train)

        joblib.dump(rfr, "trained_models/esp32/rfr_esp32_model.joblib")
        joblib.dump(knn, "trained_models/esp32/knn_esp32_model.joblib")
        joblib.dump(lr, "trained_models/esp32/lr_esp32_model.joblib")
        joblib.dump((X_test, Y_test), "trained_models/esp32/test_data.joblib")


def get_weather_features(weather_data):
    """
    Extract features from weather data for prediction to reduce reduntant code
    """
    hour = pd.to_datetime(weather_data["_time"], utc=True).dt.hour
    return weather_data[
        [
            "temp_open_meteo",
            # "no2_lubw",
            # "no2_ual3_a_adc",
            "no2_ual3_w_adc",
        ]
    ].assign(hour=hour)


def get_esp32_features(esp32_data):
    hour = pd.to_datetime(esp32_data["_time"], utc=True).dt.hour
    return esp32_data[["humidity_pct", "light_raw", "power_w", "energy_wh"]].assign(
        hour=hour
    )


def main():
    """
    Main function to fetch weather and esp32 data & train the model saved in trained_models for predict script to seperately to use
    """
    weather_data = fetch_weather_data()
    esp32_data = fetch_esp32_data()

    train_model(weather_data, esp32_data, mode="temp_weather")
    train_model(weather_data, esp32_data, mode="temp_esp32")


if __name__ == "__main__":
    main()
