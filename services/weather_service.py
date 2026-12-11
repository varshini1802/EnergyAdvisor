import time
from datetime import datetime, timezone, timedelta
from threading import Lock
import requests

# India Standard Time (UTC+05:30)
IST = timezone(timedelta(hours=5, minutes=30))

CITY_COORDINATES = {
    "bangalore": {
        "name": "Bangalore",
        "display_name": "Bengaluru, Karnataka",
        "latitude": 12.9716,
        "longitude": 77.5946,
    },
    "bengaluru": {
        "name": "Bangalore",
        "display_name": "Bengaluru, Karnataka",
        "latitude": 12.9716,
        "longitude": 77.5946,
    },
    "chennai": {
        "name": "Chennai",
        "display_name": "Chennai, Tamil Nadu",
        "latitude": 13.0827,
        "longitude": 80.2707,
    },
    "delhi": {
        "name": "Delhi",
        "display_name": "Delhi, India",
        "latitude": 28.6139,
        "longitude": 77.2090,
    },
}

WMO_WEATHER_CODES = {
    0: "Clear Sky",
    1: "Mainly Clear",
    2: "Partly Cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing Rime Fog",
    51: "Light Drizzle",
    53: "Moderate Drizzle",
    55: "Dense Drizzle",
    56: "Freezing Drizzle",
    57: "Dense Freezing Drizzle",
    61: "Slight Rain",
    63: "Moderate Rain",
    65: "Heavy Rain",
    66: "Light Freezing Rain",
    67: "Heavy Freezing Rain",
    71: "Slight Snow",
    73: "Moderate Snow",
    75: "Heavy Snow",
    77: "Snow Grains",
    80: "Slight Rain Showers",
    81: "Moderate Rain Showers",
    82: "Violent Rain Showers",
    85: "Slight Snow Showers",
    86: "Heavy Snow Showers",
    95: "Thunderstorm",
    96: "Thunderstorm with Hail",
    99: "Severe Thunderstorm with Hail",
}

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_TTL_SECONDS = 600  # 10 minutes
REQUEST_TIMEOUT = (3.0, 6.0)

_WEATHER_CACHE = {}
_CACHE_LOCK = Lock()


def map_weather_code(code):
    """Map WMO weather interpretation code to a human-readable condition."""
    if code is None:
        return "Unknown"
    return WMO_WEATHER_CODES.get(int(code), f"Condition Code {code}")


def get_city_coordinates(city):
    """Return coordinate metadata for a supported city."""
    if not city:
        return None
    return CITY_COORDINATES.get(city.strip().lower())


def clear_weather_cache():
    """Clear the live weather cache (primarily for testing)."""
    with _CACHE_LOCK:
        _WEATHER_CACHE.clear()


def fetch_live_weather(city, force_refresh=False):
    """
    Fetch current live weather and a 3-day short-term forecast for a city via Open-Meteo.

    Uses in-memory TTL caching to avoid excessive external calls.
    Never fabricates live weather on error: returns stale cached data (explicitly marked)
    if a previous live fetch succeeded, or an unavailable state otherwise.
    """
    coords = get_city_coordinates(city)
    if not coords:
        return {
            "city": city,
            "display_city": city,
            "available": False,
            "status": "unsupported_city",
            "is_stale": False,
            "source": "Open-Meteo",
            "current": None,
            "forecast": [],
            "last_updated": None,
            "error": f"Live weather coordinates not configured for '{city}'.",
        }

    cache_key = coords["name"].lower()
    now_monotonic = time.monotonic()

    with _CACHE_LOCK:
        cached = _WEATHER_CACHE.get(cache_key)
        if cached and not force_refresh:
            age = now_monotonic - cached["fetched_at_monotonic"]
            if age < CACHE_TTL_SECONDS:
                payload = dict(cached["data"])
                payload["cache_hit"] = True
                payload["cache_age_seconds"] = int(age)
                return payload

    params = {
        "latitude": coords["latitude"],
        "longitude": coords["longitude"],
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code",
        "forecast_days": 3,
        "timezone": "Asia/Kolkata",
    }

    try:
        resp = requests.get(OPEN_METEO_URL, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        raw = resp.json()

        current_raw = raw.get("current") or {}
        if not current_raw or current_raw.get("temperature_2m") is None:
            raise ValueError("Incomplete current weather payload from Open-Meteo.")

        daily_raw = raw.get("daily") or {}
        dates = daily_raw.get("time") or []
        max_temps = daily_raw.get("temperature_2m_max") or []
        min_temps = daily_raw.get("temperature_2m_min") or []
        codes = daily_raw.get("weather_code") or []

        forecast = []
        for idx, day_str in enumerate(dates):
            forecast.append({
                "date": day_str,
                "temp_max_c": max_temps[idx] if idx < len(max_temps) else None,
                "temp_min_c": min_temps[idx] if idx < len(min_temps) else None,
                "condition": map_weather_code(codes[idx] if idx < len(codes) else None),
            })

        retrieved_iso = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
        result = {
            "city": coords["name"],
            "display_city": coords["display_name"],
            "coordinates": {
                "latitude": coords["latitude"],
                "longitude": coords["longitude"],
            },
            "available": True,
            "status": "live",
            "is_stale": False,
            "cache_hit": False,
            "cache_age_seconds": 0,
            "source": "Open-Meteo API",
            "current": {
                "temperature_c": round(float(current_raw.get("temperature_2m")), 1),
                "feels_like_c": round(float(current_raw["apparent_temperature"]), 1)
                if current_raw.get("apparent_temperature") is not None
                else None,
                "humidity_pct": round(float(current_raw["relative_humidity_2m"]), 0)
                if current_raw.get("relative_humidity_2m") is not None
                else None,
                "wind_speed_kmh": round(float(current_raw["wind_speed_10m"]), 1)
                if current_raw.get("wind_speed_10m") is not None
                else None,
                "weather_code": current_raw.get("weather_code"),
                "condition": map_weather_code(current_raw.get("weather_code")),
                "observation_time": current_raw.get("time"),
            },
            "forecast": forecast,
            "last_updated": retrieved_iso,
            "error": None,
        }

        with _CACHE_LOCK:
            _WEATHER_CACHE[cache_key] = {
                "fetched_at_monotonic": time.monotonic(),
                "data": result,
            }

        return dict(result)

    except Exception as exc:
        with _CACHE_LOCK:
            cached = _WEATHER_CACHE.get(cache_key)
            if cached:
                stale_payload = dict(cached["data"])
                stale_payload["available"] = True
                stale_payload["status"] = "stale"
                stale_payload["is_stale"] = True
                stale_payload["cache_hit"] = True
                stale_payload["error"] = f"Live weather refresh failed ({type(exc).__name__}); showing last retrieved reading."
                return stale_payload

        return {
            "city": coords["name"],
            "display_city": coords["display_name"],
            "coordinates": {
                "latitude": coords["latitude"],
                "longitude": coords["longitude"],
            },
            "available": False,
            "status": "unavailable",
            "is_stale": False,
            "cache_hit": False,
            "source": "Open-Meteo API",
            "current": None,
            "forecast": [],
            "last_updated": None,
            "error": f"Unable to retrieve live weather from Open-Meteo ({type(exc).__name__}).",
        }
