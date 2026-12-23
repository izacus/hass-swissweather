"""Coordinates updates for weather data."""

import asyncio
from dataclasses import replace
import datetime
import logging
from datetime import UTC, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_GROUP_STATION_CODES,
    CONF_POLLEN_STATION_CODE,
    CONF_POST_CODE,
    CONF_STATION_CODE,
    DOMAIN,
)
from .helpers import WarnOnce
from .meteo import (
    CurrentWeather,
    FloatValue,
    MeteoClient,
    MeteoFetchError,
    Warning,
    WeatherForecast,
    to_meteoswiss_language,
)
from .pollen import POLLEN_TYPE_FIELDS, POLLEN_UNIT, CurrentPollen, PollenClient

_LOGGER = logging.getLogger(__name__)

MAX_STALE_UPDATES = 3

class SwissWeatherDataCoordinator(DataUpdateCoordinator[tuple[CurrentWeather | None, WeatherForecast | None] | None]):
    """Coordinates data loads for all sensors."""

    _client : MeteoClient

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        self._station_code = config_entry.data.get(CONF_STATION_CODE)
        self._group_station_codes = {group: config_entry.data[key]
                                     for group, key in CONF_GROUP_STATION_CODES.items()
                                     if config_entry.data.get(key)}
        self._post_code = config_entry.data[CONF_POST_CODE]
        session = async_get_clientsession(hass)
        self._client = MeteoClient(session, hass.config.language)
        self._station_failures = 0
        self._forecast_failures = 0
        self._total_failures = 0
        self._warn_once = WarnOnce(_LOGGER)
        update_interval = timedelta(minutes=10)
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=config_entry,
                         update_interval=update_interval)

    async def _async_fetch_station(
        self, prev_state: CurrentWeather | None
    ) -> tuple[CurrentWeather | None, bool]:
        if self._station_code is None:
            _LOGGER.debug("Station code not set, not loading current state.")
            return (None, False)
        _LOGGER.info("Loading current weather state for %s", self._station_code)
        try:
            state = await self._client.async_get_current_weather_for_stations(
                self._station_code, self._group_station_codes
            )
        except MeteoFetchError as err:
            self._station_failures += 1
            self._warn_once.warn("station", "Failed to update current weather state: %s", err)
            stale_state = prev_state if prev_state is not None and prev_state.station is not None else None
            return (stale_state if self._station_failures < MAX_STALE_UPDATES else None, True)
        _LOGGER.debug("Current state: %s", state)
        self._station_failures = 0
        self._warn_once.clear("station")
        return (state, False)

    async def _async_fetch_forecast(
        self, prev_forecast: WeatherForecast | None
    ) -> tuple[WeatherForecast | None, bool]:
        _LOGGER.info("Loading current forecast for %s", self._post_code)
        try:
            forecast = await self._client.async_get_forecast(self._post_code)
        except MeteoFetchError as err:
            self._forecast_failures += 1
            self._warn_once.warn("forecast", "Failed to update weather forecast: %s", err)
            return (prev_forecast if self._forecast_failures < MAX_STALE_UPDATES else None, True)
        _LOGGER.debug("Current forecast: %s", forecast)
        self._forecast_failures = 0
        self._warn_once.clear("forecast")
        return (forecast, False)

    async def _async_update_data(self) -> tuple[CurrentWeather | None, WeatherForecast | None]:
        self._client.language = to_meteoswiss_language(self.hass.config.language)
        prev_state, prev_forecast = self.data if self.data is not None else (None, None)

        (current_state, station_failed), (current_forecast, forecast_failed) = await asyncio.gather(
            self._async_fetch_station(prev_state),
            self._async_fetch_forecast(prev_forecast),
        )

        all_failed = forecast_failed and (self._station_code is None or station_failed)
        if all_failed:
            self._total_failures += 1
            if self.data is None or self._total_failures >= MAX_STALE_UPDATES:
                raise UpdateFailed("Failed to update weather data from MeteoSwiss")
        else:
            self._total_failures = 0

        if current_state is None and current_forecast is not None and current_forecast.current is not None:
            current = current_forecast.current
            current_state = CurrentWeather(
                None, current.timestamp, current.currentTemperature,
                None, None, None, None, None, None, None, None, None, None, None,
            )

        if current_forecast is not None and current_forecast.warnings is not None:
            # Remove all warnings that have expired and sort them via severity.
            filtered_warnings = self._sort_filter_weather_alerts(current_forecast.warnings)
            if filtered_warnings != current_forecast.warnings:
                current_forecast = replace(current_forecast, warnings=filtered_warnings)

        return (current_state, current_forecast)

    def _sort_filter_weather_alerts(self, warnings:list[Warning]) -> list[Warning]:
        in_count = len(warnings)
        now = datetime.datetime.now(UTC)
        valid_warnings = [warning for warning in warnings
                          if (warning.validTo is None or warning.validTo >= now)]
        valid_warnings = sorted(valid_warnings, key=lambda warning: warning.warningLevel, reverse=True)
        _LOGGER.info("Weather warnings - in: %d filtered: %d", in_count, len(valid_warnings))
        return valid_warnings


class SwissPollenDataCoordinator(DataUpdateCoordinator[CurrentPollen | None]):
    """Coordinates loading of pollen data."""

    _client: PollenClient

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        self._pollen_station_code = config_entry.data.get(CONF_POLLEN_STATION_CODE)
        session = async_get_clientsession(hass)
        self._client = PollenClient(session, hass.config.language)
        self._type_failures: dict[str, int] = {}
        self._total_failures = 0
        self._has_loaded = False
        self._warn_once = WarnOnce(_LOGGER)
        update_interval = timedelta(minutes=60)
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=config_entry,
                         update_interval=update_interval, always_update=False)

    async def _async_update_data(self) -> CurrentPollen | None:
        if self._pollen_station_code is None:
            _LOGGER.debug("Pollen code not set, not loading current state.")
            return None

        self._client.language = to_meteoswiss_language(self.hass.config.language)
        _LOGGER.info("Loading current pollen state for %s", self._pollen_station_code)
        prev = self.data
        raw = await self._client.async_get_current_pollen_for_station_types(self._pollen_station_code)

        if all(isinstance(res, MeteoFetchError) for res in raw.values()):
            self._total_failures += 1
            for _, field_name in POLLEN_TYPE_FIELDS:
                self._type_failures[field_name] = self._type_failures.get(field_name, 0) + 1
            if (prev is None and not self._has_loaded) or self._total_failures >= MAX_STALE_UPDATES:
                raise UpdateFailed("Failed to update pollen data from MeteoSwiss")
            self._warn_once.warn("all", "All pollen fetches failed, keeping stale data")
            return prev

        self._total_failures = 0
        self._has_loaded = True
        self._warn_once.clear("all")
        values: dict[str, FloatValue] = {}
        fresh_timestamps: list[datetime.datetime] = []
        used_stale = False

        for _, field_name in POLLEN_TYPE_FIELDS:
            res = raw[field_name]
            if isinstance(res, MeteoFetchError):
                self._type_failures[field_name] = self._type_failures.get(field_name, 0) + 1
                self._warn_once.warn(field_name, "Failed to update pollen %s: %s", field_name, res)
                if prev is not None and self._type_failures[field_name] < MAX_STALE_UPDATES:
                    values[field_name] = getattr(prev, field_name)
                    used_stale = True
                else:
                    values[field_name] = (None, POLLEN_UNIT)
            else:
                self._type_failures[field_name] = 0
                self._warn_once.clear(field_name)
                values[field_name] = (res[0], POLLEN_UNIT)
                if res[1] is not None:
                    fresh_timestamps.append(res[1])

        if all(val[0] is None for val in values.values()):
            return None

        # Only advance the shared timestamp when every pollen type is fresh.
        if used_stale and prev is not None:
            timestamp = prev.timestamp
        else:
            timestamp = max(fresh_timestamps) if fresh_timestamps else None

        return CurrentPollen(
            self._pollen_station_code,
            timestamp,
            values["birch"],
            values["grasses"],
            values["alder"],
            values["hazel"],
            values["beech"],
            values["ash"],
            values["oak"],
        )
