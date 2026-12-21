"""Tests for the SwissWeather weather entity."""
import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.swissweather.weather import SwissWeather


class TestSwissWeatherEntity(unittest.TestCase):
    """Test current values exposed by the weather entity."""

    def test_current_gust_and_dew_point(self):
        """Test that gust speed and dew point come from the current station data."""
        current = MagicMock(gustPeak1s=(7.6, "km/h"), dewPoint=(12.1, "°C"))
        coordinator = MagicMock(data=(current, None))
        entity = SwissWeather(coordinator, "8001", "SMA")
        self.assertEqual(entity.native_wind_gust_speed, 7.6)
        self.assertEqual(entity.native_dew_point, 12.1)

    def test_no_data(self):
        """Test that gust speed and dew point are None without data."""
        coordinator = MagicMock(data=None)
        entity = SwissWeather(coordinator, "8001", "SMA")
        self.assertIsNone(entity.native_wind_gust_speed)
        self.assertIsNone(entity.native_dew_point)


class TestSwissWeatherForecast(unittest.IsolatedAsyncioTestCase):
    """Test the forecasts exposed by the weather entity."""

    def setUp(self):
        self.timestamp = datetime.datetime.now(tz=datetime.UTC).replace(
            minute=0, second=0, microsecond=0) + datetime.timedelta(hours=1)
        hourly = MagicMock(
            timestamp=self.timestamp,
            condition="sunny",
            temperatureMean=(17.0, "°C"),
            temperatureMin=(15.0, "°C"),
            precipitation=(10.0, "mm/h"),
            precipitationProbability=(50.4, "%"),
            windSpeed=(10.0, "km/h"),
            windGustSpeed=(20.0, "km/h"),
            windDirection=(180.0, "°"),
            sunshine=(45.0, "min/h"),
        )
        daily = MagicMock(
            timestamp=self.timestamp,
            condition="rainy",
            temperatureMax=(20.0, "°C"),
            temperatureMin=(9.0, "°C"),
            precipitation=(2.5, "mm/h"),
            precipitationProbability=None,
        )
        forecast = MagicMock(hourlyForecast=[hourly], dailyForecast=[daily])
        self.entity = SwissWeather(MagicMock(data=(None, forecast)), "8001", "SMA")

    async def test_hourly_forecast(self):
        """Test the hourly forecast."""
        forecast = await self.entity.async_forecast_hourly()
        self.assertEqual(len(forecast), 1)
        self.assertEqual(forecast[0]["datetime"], self.timestamp.isoformat())
        self.assertEqual(forecast[0]["condition"], "sunny")
        self.assertEqual(forecast[0]["native_temperature"], 17.0)
        self.assertEqual(forecast[0]["native_wind_speed"], 10.0)
        self.assertEqual(forecast[0]["native_wind_gust_speed"], 20.0)
        self.assertEqual(forecast[0]["native_precipitation"], 10.0)
        self.assertEqual(forecast[0]["precipitation_probability"], 50)
        self.assertEqual(forecast[0]["wind_bearing"], 180.0)
        self.assertEqual(forecast[0]["sunshine"], 45.0)

    async def test_daily_forecast(self):
        """Test the daily forecast."""
        forecast = await self.entity.async_forecast_daily()
        self.assertEqual(len(forecast), 1)
        self.assertEqual(forecast[0]["condition"], "rainy")
        self.assertEqual(forecast[0]["native_temperature"], 20.0)
        self.assertEqual(forecast[0]["native_templow"], 9.0)
        self.assertNotIn("sunshine", forecast[0])

    async def test_hourly_forecast_unit_conversion(self):
        """Test that native forecast values including wind gust speed convert to user units."""
        self.entity.hass = MagicMock()
        self.entity.hass.config.units = US_CUSTOMARY_SYSTEM
        raw_forecast = await self.entity.async_forecast_hourly()
        converted = self.entity._convert_forecast(raw_forecast)
        self.assertEqual(converted[0]["wind_speed"], 6.21)
        self.assertEqual(converted[0]["wind_gust_speed"], 12.43)
        self.assertEqual(converted[0]["precipitation"], 0.39)

    async def test_no_forecast(self):
        """Test that forecasts are None without data."""
        entity = SwissWeather(MagicMock(data=None), "8001", "SMA")
        self.assertIsNone(await entity.async_forecast_hourly())
        self.assertIsNone(await entity.async_forecast_daily())
