"""Config flow for Swiss Weather integration."""
from __future__ import annotations

import asyncio
import csv
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util.location import distance

from .const import (
    CONF_GROUP_STATION_CODES,
    CONF_POLLEN_STATION_CODE,
    CONF_POST_CODE,
    CONF_STATION_CODE,
    CONF_WEATHER_WARNINGS_NUMBER,
    DOMAIN,
)
from .meteo import REQUEST_TIMEOUT, STATION_GROUP_FIELDS, CurrentWeather, MeteoClient, MeteoFetchError
from .pollen import PollenClient

STATION_LIST_URL = "https://data.geo.admin.ch/ch.meteoschweiz.messnetz-automatisch/ch.meteoschweiz.messnetz-automatisch_en.csv"

_LOGGER = logging.getLogger(__name__)

GROUP_STATIONS_SECTION = "groupStations"
# Measurement in the station list a station needs to be offered for a group.
GROUP_MEASUREMENTS = {
    "temperature": "Temperature",
    "precipitation": "Precipitation",
    "wind": "Wind",
    "pressure": "Pressure",
    "sunshine": "Sunshine",
}

STEP_USER_DATA_SCHEMA_BACKUP = probatio.Schema(
    {
        probatio.Required(CONF_POST_CODE): str,
        probatio.Optional(CONF_STATION_CODE): str,
        probatio.Optional(CONF_POLLEN_STATION_CODE): str,
    }
)

@dataclass
class WeatherStation:
    """Describes a single weather station as retrieved from the database."""

    name: str
    code: str
    altitude: int | None
    lat: float | None
    lng: float | None
    canton: str | None
    measurements: list[str] = field(default_factory=list)

class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Swiss Weather."""

    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        stations: list[WeatherStation] | None = None
        if user_input is not None:
            user_input = dict(user_input)
            for key in (CONF_STATION_CODE, CONF_POLLEN_STATION_CODE):
                value = str(user_input.get(key) or "").strip()
                if value:
                    user_input[key] = value
                else:
                    user_input.pop(key, None)
            post_code = str(user_input.get(CONF_POST_CODE, "")).strip()
            if not post_code.isdigit():
                errors[CONF_POST_CODE] = "invalid_post_code"
            else:
                user_input[CONF_POST_CODE] = post_code
                stations = await self.async_load_station_list()
                errors, placeholders = validate_main_station(user_input, stations)
        if user_input is None or errors:
            try:
                if stations is None:
                    loaded_stations, pollen_station_options = await asyncio.gather(
                        self.async_load_station_list(),
                        self._get_pollen_station_options(),
                    )
                else:
                    loaded_stations = stations
                    pollen_station_options = await self._get_pollen_station_options()
                station_options = self._get_weather_station_options(loaded_stations, "Temperature", use_names=True)

                # Setup defaults if we're reconfiguring
                schema = probatio.Schema({
                    probatio.Required(CONF_POST_CODE): str,
                    probatio.Optional(CONF_STATION_CODE): SelectSelector(
                        SelectSelectorConfig(
                            options=station_options,
                            mode=SelectSelectorMode.DROPDOWN,
                            # Renders a searchable picker, see the group stations in the reconfigure step.
                            custom_value=True,
                        ),
                    ),
                    probatio.Optional(CONF_POLLEN_STATION_CODE): SelectSelector(
                        SelectSelectorConfig(
                            options=pollen_station_options,
                            mode=SelectSelectorMode.DROPDOWN
                        )
                    ),
                    probatio.Required(CONF_WEATHER_WARNINGS_NUMBER, default=1): NumberSelector(
                        NumberSelectorConfig(min=0, max=10, mode=NumberSelectorMode.BOX, step=1)
                    )
                })
                return self.async_show_form(
                    step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input),
                    errors=errors, description_placeholders=placeholders
                )
            except Exception:
                _LOGGER.exception("Failed to retrieve station list, back to manual mode!")
                # If the API broke, we still give user the option to manually enter the
                # station code and continue.
                return self.async_show_form(
                    step_id="user",
                    data_schema=STEP_USER_DATA_SCHEMA_BACKUP
                )

        _LOGGER.info("User chose %s", user_input)
        if CONF_WEATHER_WARNINGS_NUMBER in user_input:
            user_input[CONF_WEATHER_WARNINGS_NUMBER] = int(user_input[CONF_WEATHER_WARNINGS_NUMBER])
        post_code = user_input[CONF_POST_CODE]
        self._async_abort_entries_match({CONF_POST_CODE: post_code})
        return self.async_create_entry(
            title=_entry_title(user_input),
            data=user_input,
            description=f"{post_code}",
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the reconfigure step."""
        _LOGGER.info("Reconfigure with user dict %s", user_input)

        reconfigure_entry = self._get_reconfigure_entry()
        current_weather: list[CurrentWeather] | None = None
        pollen_station_options: list[SelectOptionDict]
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input:
            data = merge_reconfigure_input(reconfigure_entry.data, user_input)
            has_group_stations = any(data.get(key) for key in CONF_GROUP_STATION_CODES.values())
            if has_group_stations:
                stations, current_weather = await asyncio.gather(
                    self.async_load_station_list(),
                    self._async_load_current_weather(),
                )
            else:
                stations = await self.async_load_station_list()
            errors, placeholders = validate_main_station(data, stations)
            if not errors:
                errors, placeholders = validate_group_stations(data, stations, current_weather)
            if not errors:
                return self.async_update_reload_and_abort(
                    reconfigure_entry, title=_entry_title(data), data=data
                )
            if not has_group_stations:
                current_weather, pollen_station_options = await asyncio.gather(
                    self._async_load_current_weather(),
                    self._get_pollen_station_options(),
                )
            else:
                pollen_station_options = await self._get_pollen_station_options()
        else:
            stations, current_weather, pollen_station_options = await asyncio.gather(
                self.async_load_station_list(),
                self._async_load_current_weather(),
                self._get_pollen_station_options(),
            )

        station_options = self._get_weather_station_options(stations, "Temperature", use_names=True)

        default_station_code: str | None = None
        default_pollen_station_code: str | None = None
        default_weather_alerts = 1
        entry_data: Mapping[str, Any] = {}
        if reconfigure_entry is not None:
            # Show the rejected input again instead of the stored data.
            entry_data = data if errors else reconfigure_entry.data
            default_station_code = entry_data.get(CONF_STATION_CODE)
            default_pollen_station_code = entry_data.get(CONF_POLLEN_STATION_CODE)
            weather_alerts = entry_data.get(CONF_WEATHER_WARNINGS_NUMBER)
            if weather_alerts is not None:
                default_weather_alerts = int(weather_alerts)

        names_by_code = {station.code: station.name for station in stations}
        schema = probatio.Schema({
            # suggested_value instead of default: a default of None fails validation when nothing is chosen.
            probatio.Optional(CONF_STATION_CODE, description={"suggested_value": _station_name(names_by_code, default_station_code)}): SelectSelector(
                SelectSelectorConfig(
                    options=station_options,
                    mode=SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                ),
            ),
            probatio.Optional(CONF_POLLEN_STATION_CODE, description={"suggested_value": default_pollen_station_code}): SelectSelector(
                SelectSelectorConfig(
                    options=pollen_station_options,
                    mode=SelectSelectorMode.DROPDOWN
                )
            ),
            probatio.Required(CONF_WEATHER_WARNINGS_NUMBER, default=default_weather_alerts): NumberSelector(
                NumberSelectorConfig(min=0, max=10, mode=NumberSelectorMode.BOX, step=1)
            ),
            # Cleared group pickers are missing from the input and remove the station.
            # The searchable picker shows the raw value instead of the label, so the options use
            # station names as values; they are turned back into codes when saving.
            probatio.Required(GROUP_STATIONS_SECTION): section(
                probatio.Schema({
                    probatio.Optional(key, description={"suggested_value": _station_name(names_by_code, entry_data.get(key))}): SelectSelector(
                        SelectSelectorConfig(
                            options=self._get_weather_station_options(
                                get_reporting_stations(stations, current_weather, group), GROUP_MEASUREMENTS[group], use_names=True),
                            mode=SelectSelectorMode.DROPDOWN,
                            # Renders a searchable picker instead of a plain list.
                            custom_value=True,
                        )
                    )
                    for group, key in CONF_GROUP_STATION_CODES.items()
                }),
                {"collapsed": True},
            ),
        })
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors, description_placeholders=placeholders
        )

    def format_station_name_for_dropdown(self, station: WeatherStation) -> str:
        station_distance = self._get_distance_to_station(station)
        if station_distance is None:
            return f"{station.name} ({station.canton})"
        return f"{station.name} ({station.canton}) - {station_distance / 1000:.0f} km away"

    def _get_weather_station_options(self, stations: list[WeatherStation], measurement: str, use_names: bool = False) -> list[SelectOptionDict]:
        stations = [station for station in stations if measurement in station.measurements]
        if (self.hass.config.latitude is not None and
            self.hass.config.longitude is not None):
                stations = sorted(stations, key=self._get_distance_sort_key)
        return [SelectOptionDict(value=station.name if use_names else station.code,
                                    label=self.format_station_name_for_dropdown(station))
                                    for station in stations]

    async def _get_pollen_station_options(self) -> list[SelectOptionDict]:
        pollen_stations = await self.async_load_pollen_station_list()
        stations = pollen_stations
        if (self.hass.config.latitude is not None and
            self.hass.config.longitude is not None):
                stations = sorted(pollen_stations, key=self._get_distance_sort_key)
        return [SelectOptionDict(value=station.code,
                                    label=self.format_station_name_for_dropdown(station))
                                    for station in stations]

    def _get_distance_to_station(self, station: WeatherStation) -> float | None:
        if station.lat is None or station.lng is None:
            return None
        return distance(self.hass.config.latitude, self.hass.config.longitude, station.lat, station.lng)

    def _get_distance_sort_key(self, station: WeatherStation) -> float:
        station_distance = self._get_distance_to_station(station)
        return station_distance if station_distance is not None else float("inf")

    async def _async_load_current_weather(self) -> list[CurrentWeather] | None:
        try:
            return await MeteoClient(async_get_clientsession(self.hass)).async_get_current_weather_for_all_stations()
        except MeteoFetchError:
            _LOGGER.warning("Failed to load current weather for reconfigure")
            return None

    async def async_load_station_list(self, encoding: str = 'ISO-8859-1') -> list[WeatherStation]:
        _LOGGER.info("Requesting station list data...")
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(STATION_LIST_URL, timeout=REQUEST_TIMEOUT) as r:
                if r.status != 200:
                    _LOGGER.warning("Failed to load station list: HTTP %s", r.status)
                    return []
                text = await r.text(encoding=encoding)
                lines = text.splitlines()
                reader = csv.DictReader(lines, delimiter=';')
                stations = []
                for row in reader:
                    _LOGGER.debug(row)
                    code = row.get("Abbr.")
                    name = row.get("Station")
                    if not code or not name:
                        _LOGGER.debug("No code or name in row.", extra={"Station": row})
                        continue
                    measurements = row.get("Measurements")
                    if measurements is None:
                        _LOGGER.debug("No measurements in row.", extra={"Station": row})
                        continue
                    # Only weather stations are part of the current measurements (VQHA80.csv).
                    if row.get("Station type") != "Weather station":
                        _LOGGER.debug("Skipping station without current data.", extra={"Station": row})
                        continue

                    stations.append(WeatherStation(name,
                                                   code,
                                                   _int_or_none(row.get("Station height m a. sea level")),
                                                   _float_or_none(row.get("Latitude")),
                                                   _float_or_none(row.get("Longitude")),
                                                   row.get("Canton"),
                                                   [m.strip() for m in measurements.split(",")]))
                _LOGGER.info("Retrieved %d stations.", len(stations))
                return stations
        except Exception:
            _LOGGER.exception("Failed to load station list")
            return []

    async def async_load_pollen_station_list(self) -> list[WeatherStation]:
        _LOGGER.info("Requesting pollen station list data...")
        session = async_get_clientsession(self.hass)
        pollen_client = PollenClient(session, self.hass.config.language)
        pollen_station_list = await pollen_client.async_get_pollen_station_list()
        if pollen_station_list is None:
            return []
        stations = []
        for station in pollen_station_list:
            _LOGGER.debug(station)
            stations.append(WeatherStation(
                station.name,
                station.abbreviation,
                int(station.altitude) if station.altitude is not None else None,
                station.lat,
                station.lng,
                station.canton
            ))
        return stations

def get_reporting_stations(stations: list[WeatherStation], current_weather: list[CurrentWeather] | None,
                           group: str) -> list[WeatherStation]:
    """Return the stations currently reporting a value for the group, or all if current data is unavailable."""
    if current_weather is None:
        return stations
    reporting = {current.station for current in current_weather
                 if any(getattr(current, name)[0] is not None for name in STATION_GROUP_FIELDS[group])}
    return [station for station in stations if station.code in reporting]

def validate_main_station(data: dict[str, Any], stations: list[WeatherStation]) -> tuple[dict[str, str], dict[str, str]]:
    """Replace the chosen main station by its code."""
    value = data.get(CONF_STATION_CODE)
    # Without the station list, a typed code is kept as it is.
    if not value or not stations:
        return {}, {}
    code = find_station_code([station for station in stations if "Temperature" in station.measurements], value)
    if code is None:
        return {"base": "unknown_station"}, {"station": value}
    data[CONF_STATION_CODE] = code
    return {}, {}

def validate_group_stations(data: dict[str, Any], stations: list[WeatherStation],
                            current_weather: list[CurrentWeather] | None) -> tuple[dict[str, str], dict[str, str]]:
    """Replace chosen group stations by their codes and check they currently report values for their group."""
    selected = {group: key for group, key in CONF_GROUP_STATION_CODES.items() if data.get(key)}
    if not selected:
        return {}, {}
    if not stations or current_weather is None:
        return {"base": "cannot_connect"}, {}
    for key in selected.values():
        code = find_station_code(stations, data[key])
        if code is None:
            return {"base": "unknown_station"}, {"station": data[key]}
        data[key] = code
    for group, key in selected.items():
        if not any(station.code == data[key] for station in get_reporting_stations(stations, current_weather, group)):
            station_name = next(station.name for station in stations if station.code == data[key])
            return {"base": "no_group_values"}, {"station": station_name, "group": group}
    return {}, {}

def find_station_code(stations: list[WeatherStation], value: str) -> str | None:
    """Return the code of the station whose code or name matches value, ignoring case."""
    value = value.strip().casefold()
    return next((station.code for station in stations
                 if value in (station.code.casefold(), station.name.casefold())), None)

def merge_reconfigure_input(data: Mapping[str, Any], user_input: dict[str, Any]) -> dict[str, Any]:
    """Flatten the group stations section into the entry data, dropping cleared stations."""
    user_input = dict(user_input)
    group_input = user_input.pop(GROUP_STATIONS_SECTION, {})
    merged = {**data, **user_input}
    for key in (CONF_STATION_CODE, CONF_POLLEN_STATION_CODE):
        value = str(user_input.get(key) or "").strip()
        if value:
            merged[key] = value
        else:
            merged.pop(key, None)
    if merged.get(CONF_WEATHER_WARNINGS_NUMBER) is not None:
        merged[CONF_WEATHER_WARNINGS_NUMBER] = int(merged[CONF_WEATHER_WARNINGS_NUMBER])
    for key in CONF_GROUP_STATION_CODES.values():
        value = str(group_input.get(key) or "").strip()
        if CONF_STATION_CODE in merged and value:
            merged[key] = value
        else:
            merged.pop(key, None)
    return merged

def _entry_title(data: Mapping[str, Any]) -> str:
    post_code = data[CONF_POST_CODE]
    station_code = data.get(CONF_STATION_CODE) or "No Station"
    pollen_station_code = data.get(CONF_POLLEN_STATION_CODE) or "No pollen station"
    return f"Weather at {post_code} / {station_code} / {pollen_station_code}"

def _station_name(names_by_code: dict[str, str], code: str | None) -> str | None:
    if code is None:
        return None
    return names_by_code.get(code, code)

def _int_or_none(val: str | None) -> int | None:
    if not val:
        return None
    try:
        return int(val)
    except ValueError:
        return None

def _float_or_none(val: str | None) -> float | None:
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None
