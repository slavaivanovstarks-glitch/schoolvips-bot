"""Сервис получения текущей погоды через Open-Meteo (бесплатно, без API-ключа, на русском)."""

from __future__ import annotations

from dataclasses import dataclass

import aiohttp

_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# Расшифровка кодов погоды WMO
_WMO_DESCRIPTIONS: dict[int, tuple[str, str]] = {
    0: ("☀️", "Ясно"),
    1: ("🌤", "Преимущественно ясно"),
    2: ("⛅", "Переменная облачность"),
    3: ("☁️", "Пасмурно"),
    45: ("🌫", "Туман"),
    48: ("🌫", "Изморозь / туман"),
    51: ("🌦", "Лёгкая морось"),
    53: ("🌦", "Умеренная морось"),
    55: ("🌧", "Сильная морось"),
    56: ("🌧", "Ледяная морось"),
    57: ("🌧", "Сильная ледяная морось"),
    61: ("🌦", "Небольшой дождь"),
    63: ("🌧", "Умеренный дождь"),
    65: ("🌧", "Сильный дождь"),
    66: ("🌧", "Ледяной дождь"),
    67: ("🌧", "Сильный ледяной дождь"),
    71: ("🌨", "Небольшой снег"),
    73: ("❄️", "Умеренный снег"),
    75: ("❄️", "Сильный снегопад"),
    77: ("🌨", "Снежные зёрна"),
    80: ("🌦", "Кратковременный дождь"),
    81: ("🌧", "Ливень"),
    82: ("⛈", "Сильный ливень"),
    85: ("🌨", "Снежный заряд"),
    86: ("❄️", "Сильный снежный заряд"),
    95: ("⛈", "Гроза"),
    96: ("⛈", "Гроза с небольшим градом"),
    99: ("⛈", "Гроза с сильным градом"),
}


@dataclass(slots=True)
class WeatherData:
    city: str
    region: str
    country: str
    temperature: float
    feels_like: float
    humidity: int
    wind_speed: float
    pressure_mmhg: int
    emoji: str
    description: str


def describe_wmo_code(code: int) -> tuple[str, str]:
    return _WMO_DESCRIPTIONS.get(int(code), ("🌡", "Переменная погода"))


async def fetch_weather(city_query: str, timeout_sec: float = 8.0) -> tuple[WeatherData | None, str | None]:
    """
    Получить текущую погоду по названию города.
    Возвращает: (WeatherData | None, error_message | None).
    """
    clean_city = city_query.strip().strip("\"'«»")
    if not clean_city:
        return None, "Укажите название города."

    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            # 1. Геокодирование города (получаем координаты, точное имя и страну на русском)
            geo_params = {
                "name": clean_city,
                "count": 1,
                "language": "ru",
                "format": "json",
            }
            async with session.get(_GEOCODE_URL, params=geo_params) as resp:
                if resp.status != 200:
                    return None, "Сервис погоды временно недоступен. Попробуйте чуть позже."
                geo_json = await resp.json()

            results = geo_json.get("results") or []
            if not results:
                return None, f"Город «{clean_city}» не найден. Проверьте правильность написания."

            place = results[0]
            lat = place["latitude"]
            lon = place["longitude"]
            city_name = place.get("name") or clean_city
            region = place.get("admin1") or ""
            country = place.get("country") or place.get("country_code") or "Неизвестно"

            # 2. Запрос текущей погоды по координатам
            wx_params = {
                "latitude": lat,
                "longitude": lon,
                "current": (
                    "temperature_2m,relative_humidity_2m,apparent_temperature,"
                    "weather_code,wind_speed_10m,pressure_msl"
                ),
                "wind_speed_unit": "ms",
                "timezone": "auto",
            }
            async with session.get(_FORECAST_URL, params=wx_params) as resp:
                if resp.status != 200:
                    return None, "Не удалось получить прогноз погоды. Попробуйте позже."
                wx_json = await resp.json()

            cur = wx_json.get("current") or {}
            temp = float(cur.get("temperature_2m", 0.0))
            feels = float(cur.get("apparent_temperature", temp))
            humidity = int(round(float(cur.get("relative_humidity_2m", 0))))
            wind = float(cur.get("wind_speed_10m", 0.0))
            pressure_hpa = float(cur.get("pressure_msl", 1013.25))
            pressure_mmhg = int(round(pressure_hpa * 0.750062))
            emoji, desc = describe_wmo_code(int(cur.get("weather_code", 0)))

            return (
                WeatherData(
                    city=city_name,
                    region=region,
                    country=country,
                    temperature=temp,
                    feels_like=feels,
                    humidity=humidity,
                    wind_speed=wind,
                    pressure_mmhg=pressure_mmhg,
                    emoji=emoji,
                    description=desc,
                ),
                None,
            )
    except aiohttp.ClientError:
        return None, "Ошибка подключения к сервису погоды. Попробуйте чуть позже."
    except Exception:
        return None, "Не удалось загрузить погоду. Попробуйте повторить запрос."
