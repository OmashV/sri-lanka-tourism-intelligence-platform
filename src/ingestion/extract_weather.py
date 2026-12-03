
import json
import logging
from pathlib import Path

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

API_URL = "https://archive-api.open-meteo.com/v1/archive"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIR = PROJECT_ROOT / "data" / "raw"

PARAMS = {
    "latitude": 6.9271,
    "longitude": 79.8612,
    "start_date": "2025-01-01",
    "end_date": "2025-12-31",
    "daily": (
        "temperature_2m_max,"
        "temperature_2m_min,"
        "precipitation_sum"
    ),
    "timezone": "Asia/Colombo"
}


def extract_weather():
    logging.info("Starting weather data extraction")

    response = requests.get(
        API_URL,
        params=PARAMS,
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    if "daily" not in data or not data["daily"].get("time"):
        raise ValueError("No daily weather data received")

    logging.info(
        "Extracted %s daily records",
        len(data["daily"]["time"])
    )

    return data


def save_raw_data(data):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    output_file = OUTPUT_DIR / "colombo_weather_2025.json"

    with output_file.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)

    logging.info("Raw data saved to %s", output_file)


if __name__ == "__main__":
    try:
        weather_data = extract_weather()
        save_raw_data(weather_data)

    except Exception:
        logging.exception("Weather ingestion failed")
        raise
