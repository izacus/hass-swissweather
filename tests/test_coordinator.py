"""Tests for SwissWeather data coordinators."""
from datetime import UTC, datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.swissweather.coordinator import (
    MAX_STALE_UPDATES,
    SwissWeatherDataCoordinator,
)
from custom_components.swissweather.meteo import (
    CurrentState,
    CurrentWeather,
    MeteoFetchError,
    WeatherForecast,
)


def make_weather(ts: datetime, temp: float = 15.0) -> CurrentWeather:
    return CurrentWeather(
        "SMA", ts, (temp, "°C"), (0.0, "mm"), None, None, (60.0, "%"),
        None, None, None, None, None, None, None,
    )


def make_forecast(ts: datetime, temp: float = 14.0) -> WeatherForecast:
    return WeatherForecast(
        CurrentState((temp, "°C"), 1, "sunny", ts),
        [], [], [], [], [],
    )


class TestSwissWeatherDataCoordinator(unittest.IsolatedAsyncioTestCase):
    """Test error handling and stale-data retention in SwissWeatherDataCoordinator."""

    def _make_coordinator(self, station_code: str | None = "SMA") -> SwissWeatherDataCoordinator:
        hass = MagicMock()
        hass.config.language = "en"
        entry = MagicMock()
        entry.data = {"postCode": "8001"}
        if station_code is not None:
            entry.data["stationCode"] = station_code
        with patch("custom_components.swissweather.coordinator.async_get_clientsession"):
            coordinator = SwissWeatherDataCoordinator(hass, entry)
        coordinator._client = MagicMock()
        return coordinator

    async def test_initial_total_failure_raises_update_failed(self):
        """Test initial setup raises UpdateFailed when all configured sources fail."""
        coordinator = self._make_coordinator()
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))
        coordinator._client.async_get_forecast = AsyncMock(side_effect=MeteoFetchError("down"))

        with self.assertRaises(UpdateFailed):
            await coordinator._async_update_data()

    async def test_initial_partial_failure_returns_available_data(self):
        """Test initial setup succeeds with forecast when station fails."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        forecast = make_forecast(t0, temp=16.5)
        coordinator = self._make_coordinator()
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))
        coordinator._client.async_get_forecast = AsyncMock(return_value=forecast)

        state, res_forecast = await coordinator._async_update_data()
        self.assertIs(res_forecast, forecast)
        self.assertIsNotNone(state)
        self.assertEqual(state.airTemperature, (16.5, "°C"))
        self.assertEqual(state.date, t0)

    async def test_partial_station_failure_keeps_stale_station_and_timestamp(self):
        """Test station outage keeps stale station data with its older timestamp for grace cycles."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        t1 = datetime(2026, 10, 4, 8, 10, tzinfo=UTC)
        t2 = datetime(2026, 10, 4, 8, 20, tzinfo=UTC)
        t3 = datetime(2026, 10, 4, 8, 30, tzinfo=UTC)
        initial_station = make_weather(t0, temp=15.0)
        coordinator = self._make_coordinator()
        coordinator.data = (initial_station, make_forecast(t0))
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))

        # Grace cycles keep the older station reading and its t0 timestamp.
        for ts in (t1, t2):
            fresh_forecast = make_forecast(ts, temp=17.0)
            coordinator._client.async_get_forecast = AsyncMock(return_value=fresh_forecast)
            state, res_forecast = await coordinator._async_update_data()
            self.assertIs(state, initial_station)
            self.assertEqual(state.date, t0)
            self.assertIs(res_forecast, fresh_forecast)
            coordinator.data = (state, res_forecast)

        # On the MAX_STALE_UPDATES-th failure, station drops to forecast fallback.
        fresh_forecast = make_forecast(t3, temp=18.0)
        coordinator._client.async_get_forecast = AsyncMock(return_value=fresh_forecast)
        state, res_forecast = await coordinator._async_update_data()
        self.assertIsNone(state.station)
        self.assertEqual(state.airTemperature, (18.0, "°C"))
        self.assertEqual(state.date, t3)

    async def test_total_failure_keeps_stale_data_then_raises_update_failed(self):
        """Test total outage keeps stale data for grace cycles before raising UpdateFailed."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        initial_station = make_weather(t0)
        initial_forecast = make_forecast(t0)
        coordinator = self._make_coordinator()
        coordinator.data = (initial_station, initial_forecast)
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))
        coordinator._client.async_get_forecast = AsyncMock(side_effect=MeteoFetchError("down"))

        for _ in range(MAX_STALE_UPDATES - 1):
            state, forecast = await coordinator._async_update_data()
            self.assertIs(state, initial_station)
            self.assertEqual(state.date, t0)
            self.assertIs(forecast, initial_forecast)
            coordinator.data = (state, forecast)

        with self.assertRaises(UpdateFailed):
            await coordinator._async_update_data()

    async def test_recovery_resets_failure_counters(self):
        """Test a successful refresh resets consecutive failure counters."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        t1 = datetime(2026, 10, 4, 8, 20, tzinfo=UTC)
        coordinator = self._make_coordinator()
        coordinator.data = (make_weather(t0), make_forecast(t0))
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))
        coordinator._client.async_get_forecast = AsyncMock(side_effect=MeteoFetchError("down"))

        # Fail MAX_STALE_UPDATES - 1 times, then recover.
        for _ in range(MAX_STALE_UPDATES - 1):
            coordinator.data = await coordinator._async_update_data()

        fresh_station = make_weather(t1, temp=20.0)
        fresh_forecast = make_forecast(t1, temp=20.0)
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(return_value=fresh_station)
        coordinator._client.async_get_forecast = AsyncMock(return_value=fresh_forecast)
        state, forecast = await coordinator._async_update_data()
        self.assertIs(state, fresh_station)
        self.assertEqual(state.date, t1)
        coordinator.data = (state, forecast)

        # Next single failure should keep fresh data instead of immediately raising UpdateFailed.
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))
        coordinator._client.async_get_forecast = AsyncMock(side_effect=MeteoFetchError("down"))
        state, forecast = await coordinator._async_update_data()
        self.assertIs(state, fresh_station)
        self.assertIs(forecast, fresh_forecast)
