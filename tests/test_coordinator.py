"""Tests for SwissWeather data coordinators."""
import asyncio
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
    SwissPollenDataCoordinator,
    SwissWeatherDataCoordinator,
)
from custom_components.swissweather.meteo import (
    CurrentState,
    CurrentWeather,
    MeteoFetchError,
    Warning,
    WarningLevel,
    WarningType,
    WeatherForecast,
)
from custom_components.swissweather.pollen import POLLEN_TYPE_FIELDS, POLLEN_UNIT, CurrentPollen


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

    async def test_no_station_does_not_log_warning(self):
        """Test missing optional station code logs at debug instead of warning."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        coordinator = self._make_coordinator(station_code=None)
        coordinator._client.async_get_forecast = AsyncMock(return_value=make_forecast(t0))

        with self.assertLogs("custom_components.swissweather.coordinator", level="DEBUG") as logs:
            await coordinator._async_update_data()

        self.assertFalse(any(r.levelname == "WARNING" for r in logs.records))
        self.assertTrue(any("Station code not set" in r.getMessage() for r in logs.records))

    async def test_consecutive_failures_warn_once_then_debug(self):
        """Test repeated weather fetch failures warn once and downgrade repeats to debug."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        coordinator = self._make_coordinator()
        coordinator.data = (make_weather(t0), make_forecast(t0))
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))
        coordinator._client.async_get_forecast = AsyncMock(return_value=make_forecast(t0))

        with self.assertLogs("custom_components.swissweather.coordinator", level="DEBUG") as logs:
            coordinator.data = await coordinator._async_update_data()
            coordinator.data = await coordinator._async_update_data()

        station_records = [r for r in logs.records if "Failed to update current weather state" in r.getMessage()]
        self.assertEqual([r.levelname for r in station_records], ["WARNING", "DEBUG"])

        # After recovery, a subsequent failure warns again.
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(return_value=make_weather(t0))
        coordinator.data = await coordinator._async_update_data()
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down again"))
        with self.assertLogs("custom_components.swissweather.coordinator", level="WARNING") as logs:
            await coordinator._async_update_data()
        self.assertEqual(len(logs.records), 1)

    async def test_station_and_forecast_fetched_concurrently(self):
        """Test station weather and forecast requests overlap instead of running sequentially."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        coordinator = self._make_coordinator()
        station_started = asyncio.Event()
        forecast_started = asyncio.Event()

        async def slow_station(*_args):
            station_started.set()
            await asyncio.wait_for(forecast_started.wait(), timeout=1)
            return make_weather(t0)

        async def slow_forecast(*_args):
            forecast_started.set()
            await asyncio.wait_for(station_started.wait(), timeout=1)
            return make_forecast(t0)

        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=slow_station)
        coordinator._client.async_get_forecast = AsyncMock(side_effect=slow_forecast)

        state, forecast = await coordinator._async_update_data()
        self.assertIsNotNone(state)
        self.assertIsNotNone(forecast)

    async def test_warning_filtering_does_not_mutate_previous_forecast(self):
        """Test expiring warnings on stale forecast does not mutate cached previous data in place."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        expired_warning = Warning(
            WarningType.WIND,
            WarningLevel.MODERATE_HAZARD,
            "Old wind warning",
            "Old wind warning",
            False,
            datetime(2020, 1, 1, tzinfo=UTC),
            datetime(2020, 1, 2, tzinfo=UTC),
            [],
        )
        initial_forecast = WeatherForecast(
            CurrentState((14.0, "°C"), 1, "sunny", t0),
            [], [], [], [], [expired_warning],
        )
        coordinator = self._make_coordinator()
        coordinator.data = (make_weather(t0), initial_forecast)
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(return_value=make_weather(t0))
        coordinator._client.async_get_forecast = AsyncMock(side_effect=MeteoFetchError("down"))

        _, res_forecast = await coordinator._async_update_data()
        self.assertIsNotNone(res_forecast)
        self.assertEqual(res_forecast.warnings, [])
        self.assertEqual(initial_forecast.warnings, [expired_warning])

    async def test_forecast_fallback_state_is_not_reused_as_stale_station(self):
        """Test synthetic forecast-only state updates to fresh forecast on repeated station failures."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        t1 = datetime(2026, 10, 4, 8, 10, tzinfo=UTC)
        coordinator = self._make_coordinator()
        coordinator._client.async_get_current_weather_for_stations = AsyncMock(side_effect=MeteoFetchError("down"))

        # Poll 1 (startup): station fails, forecast succeeds -> synthetic CurrentWeather(station=None).
        coordinator._client.async_get_forecast = AsyncMock(return_value=make_forecast(t0, temp=14.0))
        state, forecast = await coordinator._async_update_data()
        self.assertIsNotNone(state)
        self.assertIsNone(state.station)
        self.assertEqual(state.airTemperature, (14.0, "°C"))
        self.assertEqual(state.date, t0)
        coordinator.data = (state, forecast)

        # Poll 2: station still fails, fresh forecast arrives -> must update to t1/16.0 instead of freezing on t0.
        coordinator._client.async_get_forecast = AsyncMock(return_value=make_forecast(t1, temp=16.0))
        state, _ = await coordinator._async_update_data()
        self.assertIsNotNone(state)
        self.assertIsNone(state.station)
        self.assertEqual(state.airTemperature, (16.0, "°C"))
        self.assertEqual(state.date, t1)


class TestSwissPollenDataCoordinator(unittest.IsolatedAsyncioTestCase):
    """Test error handling, stale data, and shared timestamp in SwissPollenDataCoordinator."""

    def _make_coordinator(self) -> SwissPollenDataCoordinator:
        hass = MagicMock()
        hass.config.language = "en"
        entry = MagicMock()
        entry.data = {"postCode": "8001", "pollenStationCode": "PZH"}
        with patch("custom_components.swissweather.coordinator.async_get_clientsession"):
            coordinator = SwissPollenDataCoordinator(hass, entry)
        coordinator._client = MagicMock()
        return coordinator

    def _make_pollen(self, ts: datetime, value: float = 10.0) -> CurrentPollen:
        return CurrentPollen(
            "PZH", ts,
            (value, POLLEN_UNIT), (value, POLLEN_UNIT), (value, POLLEN_UNIT),
            (value, POLLEN_UNIT), (value, POLLEN_UNIT), (value, POLLEN_UNIT),
            (value, POLLEN_UNIT),
        )

    async def test_off_season_empty_pollen_does_not_raise_update_failed(self):
        """Test HTTP 200 with no current pollen values returns None without raising UpdateFailed."""
        coordinator = self._make_coordinator()
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: (None, None) for _, field in POLLEN_TYPE_FIELDS}
        )
        self.assertIsNone(await coordinator._async_update_data())

    async def test_language_syncs_with_hass_config_on_refresh(self):
        """Test changing hass.config.language updates the client language on refresh."""
        coordinator = self._make_coordinator()
        coordinator.hass.config.language = "fr-CH"
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: (None, None) for _, field in POLLEN_TYPE_FIELDS}
        )
        await coordinator._async_update_data()
        self.assertEqual(coordinator._client.language, "fr")

        weather_coordinator = TestSwissWeatherDataCoordinator()._make_coordinator(station_code=None)
        weather_coordinator.hass.config.language = "de-CH"
        weather_coordinator._client.async_get_forecast = AsyncMock(return_value=make_forecast(datetime(2026, 10, 4, 8, 0, tzinfo=UTC)))
        await weather_coordinator._async_update_data()
        self.assertEqual(weather_coordinator._client.language, "de")

    async def test_off_season_transient_failure_uses_grace_cycles(self):
        """Test transient total failures after an off-season load keep None during grace cycles."""
        coordinator = self._make_coordinator()
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: (None, None) for _, field in POLLEN_TYPE_FIELDS}
        )
        coordinator.data = await coordinator._async_update_data()
        self.assertIsNone(coordinator.data)

        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: MeteoFetchError("down") for _, field in POLLEN_TYPE_FIELDS}
        )
        for _ in range(MAX_STALE_UPDATES - 1):
            self.assertIsNone(await coordinator._async_update_data())

        with self.assertRaises(UpdateFailed):
            await coordinator._async_update_data()

    async def test_initial_total_pollen_failure_raises_update_failed(self):
        """Test initial setup raises UpdateFailed when all pollen fetches fail."""
        coordinator = self._make_coordinator()
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: MeteoFetchError("down") for _, field in POLLEN_TYPE_FIELDS}
        )
        with self.assertRaises(UpdateFailed):
            await coordinator._async_update_data()

    async def test_partial_pollen_failure_keeps_older_shared_timestamp(self):
        """Test shared pollen timestamp stays at the older time while any type is stale."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        t1 = datetime(2026, 10, 4, 9, 0, tzinfo=UTC)
        t2 = datetime(2026, 10, 4, 10, 0, tzinfo=UTC)
        coordinator = self._make_coordinator()
        coordinator.data = self._make_pollen(t0, value=10.0)

        # Birch fails while the other 6 pollen types return fresh t1 values.
        partial = {field: (25.0, t1) for _, field in POLLEN_TYPE_FIELDS}
        partial["birch"] = MeteoFetchError("timeout")
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(return_value=partial)

        result = await coordinator._async_update_data()
        self.assertIsNotNone(result)
        self.assertEqual(result.birch, (10.0, POLLEN_UNIT))
        self.assertEqual(result.grasses, (25.0, POLLEN_UNIT))
        self.assertEqual(result.timestamp, t0)
        coordinator.data = result

        # Once all types succeed again, the shared timestamp advances to t2.
        all_fresh = {field: (30.0, t2) for _, field in POLLEN_TYPE_FIELDS}
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(return_value=all_fresh)

        result = await coordinator._async_update_data()
        self.assertIsNotNone(result)
        self.assertEqual(result.birch, (30.0, POLLEN_UNIT))
        self.assertEqual(result.timestamp, t2)

    async def test_total_pollen_failure_keeps_stale_then_raises_update_failed(self):
        """Test total pollen outage keeps stale data for grace cycles before raising UpdateFailed."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        initial = self._make_pollen(t0, value=10.0)
        coordinator = self._make_coordinator()
        coordinator.data = initial
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: MeteoFetchError("down") for _, field in POLLEN_TYPE_FIELDS}
        )

        for _ in range(MAX_STALE_UPDATES - 1):
            result = await coordinator._async_update_data()
            self.assertIs(result, initial)
            self.assertEqual(result.timestamp, t0)

        with self.assertRaises(UpdateFailed):
            await coordinator._async_update_data()

    async def test_consecutive_pollen_failures_warn_once_then_debug(self):
        """Test repeated pollen fetch failures warn once and downgrade repeats to debug."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        coordinator = self._make_coordinator()
        coordinator.data = self._make_pollen(t0)
        partial = {field: (20.0, t0) for _, field in POLLEN_TYPE_FIELDS}
        partial["birch"] = MeteoFetchError("timeout")
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(return_value=partial)

        with self.assertLogs("custom_components.swissweather.coordinator", level="DEBUG") as logs:
            coordinator.data = await coordinator._async_update_data()
            coordinator.data = await coordinator._async_update_data()

        birch_records = [r for r in logs.records if "Failed to update pollen birch" in r.getMessage()]
        self.assertEqual([r.levelname for r in birch_records], ["WARNING", "DEBUG"])

    async def test_pollen_timestamp_uses_latest_across_types(self):
        """Test shared pollen timestamp uses the newest measurement across all types."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        t1 = datetime(2026, 10, 4, 9, 0, tzinfo=UTC)
        coordinator = self._make_coordinator()
        mixed = {field: (10.0, t0) for _, field in POLLEN_TYPE_FIELDS}
        mixed["oak"] = (20.0, t1)
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(return_value=mixed)

        result = await coordinator._async_update_data()
        self.assertIsNotNone(result)
        self.assertEqual(result.timestamp, t1)

    async def test_partial_recovery_after_total_outage_does_not_resurrect_stale_values(self):
        """Test types that stay down after a full outage drop stale data instead of reusing old readings."""
        t0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
        t_recover = datetime(2026, 10, 5, 8, 0, tzinfo=UTC)
        coordinator = self._make_coordinator()
        coordinator.data = self._make_pollen(t0, value=10.0)
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(
            return_value={field: MeteoFetchError("down") for _, field in POLLEN_TYPE_FIELDS}
        )

        # Exhaust grace cycles and fail with UpdateFailed (DataUpdateCoordinator keeps self.data).
        for _ in range(MAX_STALE_UPDATES - 1):
            coordinator.data = await coordinator._async_update_data()
        with self.assertRaises(UpdateFailed):
            await coordinator._async_update_data()

        # One type recovers while the other 6 stay down; those 6 must be None, not stale t0 data.
        partial: dict = {field: MeteoFetchError("down") for _, field in POLLEN_TYPE_FIELDS}
        partial["birch"] = (25.0, t_recover)
        coordinator._client.async_get_current_pollen_for_station_types = AsyncMock(return_value=partial)

        result = await coordinator._async_update_data()
        self.assertIsNotNone(result)
        self.assertEqual(result.birch, (25.0, POLLEN_UNIT))
        self.assertEqual(result.grasses, (None, POLLEN_UNIT))
        self.assertEqual(result.timestamp, t_recover)
