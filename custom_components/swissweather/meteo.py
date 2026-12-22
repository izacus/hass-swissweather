from collections.abc import Mapping
import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import IntEnum
import itertools
import logging
from typing import Any

import aiohttp

from .helpers import WarnOnce

logger = logging.getLogger(__name__)


class MeteoFetchError(Exception):
    """Raised when fetching data from MeteoSwiss fails."""

CURRENT_CONDITION_URL= 'https://data.geo.admin.ch/ch.meteoschweiz.messwerte-aktuell/VQHA80.csv'

FORECAST_URL= "https://app-prod-ws.meteoswiss-app.ch/v2/plzDetail?plz={:<06d}"
FORECAST_USER_AGENT = "android-31 ch.admin.meteoswiss-2160000"

# Total and connect timeout for outgoing async requests.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20, sock_connect=10)
# Languages MeteoSwiss publishes its data in.
SUPPORTED_LANGUAGES = ("de", "fr", "it", "en")
DEFAULT_LANGUAGE = "en"
# Fields of CurrentWeather that can be taken from a different station, grouped by measurement.
STATION_GROUP_FIELDS = {
    "temperature": ("airTemperature", "relativeHumidity", "dewPoint"),
    "precipitation": ("precipitation",),
    "wind": ("windDirection", "windSpeed", "gustPeak1s"),
    "pressure": ("pressureStationLevel", "pressureSeaLevel", "pressureSeaLevelAtStandardAtmosphere"),
    "sunshine": ("sunshine", "globalRadiation"),
}

"""
Maps a Home Assistant language tag onto a language MeteoSwiss supports.

Home Assistant hands out tags like "de", "de-CH" or "pt-BR"; MeteoSwiss only
serves de, fr, it and en. Anything else falls back to English.
"""
def to_meteoswiss_language(language: str | None) -> str:
    if not language:
        return DEFAULT_LANGUAGE

    base = language.replace("_", "-").split("-")[0].lower()
    if base in SUPPORTED_LANGUAGES:
        return base

    logger.debug("Language %s is not served by MeteoSwiss, falling back to %s.",
                 language, DEFAULT_LANGUAGE)
    return DEFAULT_LANGUAGE

CONDITION_CLASSES = {
    "clear-night": [101],
    "cloudy": [5,35,105,126,135],
    "fog": [27,28,127,128],
    "hail": [],
    "lightning": [12,36,40,41,112,136,140,141],
    "lightning-rainy": [13,23,24,25,32,38,113,123,124,125,138],
    "partlycloudy": [2,3,4,102,103,104],
    "pouring": [20,120],
    "rainy": [6,9,14,17,29,33,106,109,114,117,129,132,133],
    "snowy": [8,11,16,19,22,30,34,37,42,108,111,116,119,122,130,134,137,142],
    "snowy-rainy": [7,10,15,18,21,31,39,107,110,115,118,121,131,139],
    "sunny": [1,26],
    "windy": [],
    "windy-variant": [],
    "exceptional": [],
}

ICON_TO_CONDITION_MAP : dict[int, str] =  {i: k for k, v in CONDITION_CLASSES.items() for i in v}

# MeteoSwiss uses 32767 (Int16 max) as a "no data" sentinel in the plzDetail currentWeather block.
MISSING_VALUE_SENTINEL = 32767


"""
Returns float or None
"""
def to_float(string: str | int | float | None) -> float | None:
    if string is None:
        return None

    # Awesome CSV dataset.
    if string == '-':
        return None

    try:
        return float(string)
    except ValueError:
        logger.exception("Failed to convert value %s", string)
        return None

def to_int(string: str | int | float | None) -> int | None:
    if string is None:
        return None

    # Awesome CSV dataset.
    if string == '-':
        return None

    try:
        return int(string)
    except ValueError:
        logger.exception("Failed to convert value %s", string)
        return None

type FloatValue = tuple[float | None, str | None]

@dataclass
class StationInfo:
    name: str
    abbreviation: str
    type: str | None
    altitude: float | None
    lat: float | None
    lng: float | None
    canton: str | None

    def __str__(self) -> str:
        return f"Station {self.abbreviation} - [Name: {self.name}, Lat: {self.lat}, Lng: {self.lng}, Canton: {self.canton}]"

@dataclass
class CurrentWeather:
    station: str | None
    date: datetime | None
    airTemperature: FloatValue | None
    precipitation: FloatValue | None
    sunshine: FloatValue | None
    globalRadiation: FloatValue | None
    relativeHumidity: FloatValue | None
    dewPoint: FloatValue | None
    windDirection: FloatValue | None
    windSpeed: FloatValue | None
    gustPeak1s: FloatValue | None
    pressureStationLevel: FloatValue | None
    pressureSeaLevel: FloatValue | None
    pressureSeaLevelAtStandardAtmosphere: FloatValue | None

@dataclass
class CurrentState:
    currentTemperature: FloatValue
    currentIcon: int | None
    currentCondition: str | None # None if icon is unrecognized.
    timestamp: datetime | None = None

@dataclass
class Forecast:
    timestamp: datetime
    icon: int | None
    condition: str | None # None if icon is unrecognized.
    temperatureMax: FloatValue
    temperatureMin: FloatValue
    precipitation: FloatValue
    precipitationProbability: FloatValue | None
    # Only available for hourly forecast
    temperatureMean: FloatValue | None = None
    windSpeed: FloatValue | None = None
    windDirection: FloatValue | None = None
    windGustSpeed: FloatValue | None = None
    sunshine: FloatValue | None = None

class WarningLevel(IntEnum):
    NO_DANGER = 0
    NO_OR_MINIMAL_HAZARD = 1
    MODERATE_HAZARD = 2
    SIGNIFICANT_HAZARD = 3
    SEVERE_HAZARD = 4
    VERY_SEVERE_HAZARD = 5

class WarningType(IntEnum):
    WIND = 0
    THUNDERSTORMS = 1
    RAIN = 2
    SNOW = 3
    SLIPPERY_ROADS = 4
    FROST = 5
    THAW = 6
    HEAT_WAVES = 7
    AVALANCHES = 8
    EARTHQUAKES = 9
    FOREST_FIRES = 10
    FLOOD = 11
    DROUGHT = 12
    UNKNOWN = 99

@dataclass
class Warning:
    warningType: WarningType
    warningLevel: WarningLevel
    text: str | None
    htmlText: str | None
    outlook: bool
    validFrom: datetime | None
    validTo: datetime | None
    links: list[tuple[str | None, str | None]]

@dataclass
class WeatherForecast:
    current: CurrentState | None
    dailyForecast: list[Forecast] | None
    hourlyForecast: list[Forecast] | None
    sunrise: list[datetime] | None
    sunset: list[datetime] | None
    warnings: list[Warning] | None

class MeteoClient:
    session: aiohttp.ClientSession
    language: str = DEFAULT_LANGUAGE

    """
    Initializes the client.

    Languages available are en, de, fr and it. Any other tag (including full
    Home Assistant tags such as "de-CH") is normalized to one of those.
    """
    def __init__(self, session: aiohttp.ClientSession, language: str | None = DEFAULT_LANGUAGE) -> None:
        self.session = session
        self.language = to_meteoswiss_language(language)
        self._warn_once = WarnOnce(logger)

    async def async_get_current_weather_for_all_stations(self) -> list[CurrentWeather] | None:
        logger.debug("Retrieving current weather for all stations ...")
        data = await self._async_get_csv_rows_for_url(CURRENT_CONDITION_URL)
        if data is None:
            return None
        weather = []
        for row in data:
            item = self._get_current_data_for_row(row)
            if item is not None:
                weather.append(item)
        return weather

    async def async_get_current_weather_for_station(self, station: str | None) -> CurrentWeather | None:
        logger.debug("Retrieving current weather...")
        data = await self._async_get_current_weather_line_for_station(station)
        if data is None:
            self._warn_once.warn(("station", station), "Couldn't find data for station %s", station)
            return None

        self._warn_once.clear(("station", station))
        return self._get_current_data_for_row(data)

    """
    Returns current weather of the main station, with measurement groups taken from other stations.

    group_stations maps a key of STATION_GROUP_FIELDS to a station code. Values the
    group station doesn't report are kept from the main station.
    """
    async def async_get_current_weather_for_stations(self, station: str | None, group_stations: dict[str, str]) -> CurrentWeather | None:
        if station is None:
            return None
        logger.debug("Retrieving current weather for %s with group stations %s", station, group_stations)
        rows = await self._async_get_csv_rows_for_url(CURRENT_CONDITION_URL)
        if rows is None:
            return None
        main_row = self._find_row_for_station(rows, station)
        if main_row is None:
            self._warn_once.warn(("station", station), "Couldn't find data for station %s", station)
            return None
        self._warn_once.clear(("station", station))
        weather = self._get_current_data_for_row(main_row)
        if weather is None:
            return None

        for group, group_station in group_stations.items():
            group_row = self._find_row_for_station(rows, group_station)
            group_weather = self._get_current_data_for_row(group_row) if group_row is not None else None
            if group_weather is None:
                self._warn_once.warn((group, group_station), "Couldn't find data for %s station %s", group, group_station)
                continue
            self._warn_once.clear((group, group_station))
            for field in STATION_GROUP_FIELDS[group]:
                value = getattr(group_weather, field)
                if value is not None and value[0] is not None:
                    setattr(weather, field, value)
        return weather

    def _get_current_data_for_row(self, csv_row: Mapping[str, str]) -> CurrentWeather | None:
        timestamp_raw = csv_row.get('Date', None)
        if not timestamp_raw:
            return None
        try:
            timestamp = datetime.strptime(timestamp_raw, '%Y%m%d%H%M').replace(tzinfo=UTC)
        except (ValueError, TypeError):
            logger.warning("Failed to parse date %s from row", timestamp_raw)
            return None

        return CurrentWeather(
            csv_row.get('Station/Location'),
            timestamp,
            (to_float(csv_row.get('tre200s0', None)), "°C") ,
            (to_float(csv_row.get('rre150z0', None)), "mm"),
            (to_float(csv_row.get('sre000z0', None)), "min"),
            (to_float(csv_row.get('gre000z0', None)), "W/m²"),
            (to_float(csv_row.get('ure200s0', None)), '%'),
            (to_float(csv_row.get('tde200s0', None)), '°C'),
            (to_float(csv_row.get('dkl010z0', None)), '°'),
            (to_float(csv_row.get('fu3010z0', None)), 'km/h'),
            (to_float(csv_row.get('fu3010z1', None)), 'km/h'),
            (to_float(csv_row.get('prestas0', None)), 'hPa'),
            (to_float(csv_row.get('pp0qffs0', None)), 'hPa'),
            (to_float(csv_row.get('pp0qnhs0', None)), 'hPa'),
        )


    ## Forecast
    async def async_get_forecast(self, postCode: int | str) -> WeatherForecast | None:
        forecastJson = await self._async_get_forecast_json(postCode, self.language)
        logger.debug("Forecast JSON: %s", forecastJson)
        if forecastJson is None:
            return None

        currentState = self._get_current_state(forecastJson)
        dailyForecast = self._get_daily_forecast(forecastJson)
        hourlyForecast = self._get_hourly_forecast(forecastJson)
        warnings = self._get_weather_warnings(forecastJson)

        graph = forecastJson.get("graph")
        graph_dict = graph if isinstance(graph, dict) else {}

        sunrises = None
        sunriseJson = graph_dict.get("sunrise")
        if sunriseJson is not None and isinstance(sunriseJson, list):
            sunrises = []
            for epoch in sunriseJson:
                try:
                    sunrises.append(datetime.fromtimestamp(epoch / 1000, UTC))
                except (ValueError, TypeError, OSError):
                    pass

        sunsets = None
        sunsetJson = graph_dict.get("sunset")
        if sunsetJson is not None and isinstance(sunsetJson, list):
            sunsets = []
            for epoch in sunsetJson:
                try:
                    sunsets.append(datetime.fromtimestamp(epoch / 1000, UTC))
                except (ValueError, TypeError, OSError):
                    pass

        return WeatherForecast(currentState, dailyForecast, hourlyForecast, sunrises, sunsets, warnings)

    def _get_current_state(self, forecastJson: dict[str, Any]) -> CurrentState | None:
        currentWeather = forecastJson.get("currentWeather")
        if not isinstance(currentWeather, dict):
            return None

        currentIcon = to_int(currentWeather.get('iconV2', None))
        if currentIcon == MISSING_VALUE_SENTINEL:
            currentIcon = None
        currentCondition = None
        if currentIcon is not None:
            currentCondition = ICON_TO_CONDITION_MAP.get(currentIcon)

        if currentCondition is None:
            legacyIcon = to_int(currentWeather.get('icon', None))
            if legacyIcon is not None and legacyIcon != MISSING_VALUE_SENTINEL:
                legacyCondition = ICON_TO_CONDITION_MAP.get(legacyIcon)
                if legacyCondition is not None:
                    currentIcon = legacyIcon
                    currentCondition = legacyCondition

        currentTemperature = to_float(currentWeather.get('temperature'))
        if currentTemperature == MISSING_VALUE_SENTINEL:
            currentTemperature = None

        timestamp: datetime | None = None
        time_raw = currentWeather.get('time')
        if time_raw is not None:
            try:
                timestamp = datetime.fromtimestamp(time_raw / 1000, UTC)
            except (ValueError, TypeError, OSError):
                pass

        return CurrentState(
            (currentTemperature, "°C"),
            currentIcon, currentCondition, timestamp)

    def _get_daily_forecast(self, forecastJson: dict[str, Any]) -> list[Forecast] | None:
        forecast: list[Forecast] = []
        if "forecast" not in forecastJson or not isinstance(forecastJson["forecast"], list):
            return forecast

        for dailyJson in forecastJson["forecast"]:
            if not isinstance(dailyJson, dict) or "dayDate" not in dailyJson:
                continue
            try:
                timestamp = datetime.strptime(dailyJson["dayDate"], '%Y-%m-%d').replace(tzinfo=UTC)
            except (ValueError, TypeError):
                logger.warning("Failed to parse dayDate: %s", dailyJson.get("dayDate"))
                continue
            icon = to_int(dailyJson.get('iconDay', None))
            condition = ICON_TO_CONDITION_MAP.get(icon) if icon is not None else None
            temperatureMax = (to_float(dailyJson.get('temperatureMax', None)), "°C")
            temperatureMin = (to_float(dailyJson.get('temperatureMin', None)), "°C")
            precipitation = (to_float(dailyJson.get('precipitation', None)), "mm/h")
            forecast.append(Forecast(timestamp, icon, condition, temperatureMax, temperatureMin, precipitation, None))
        return forecast

    def _get_hourly_forecast(self, forecastJson: dict[str, Any]) -> list[Forecast] | None:
        graphJson = forecastJson.get("graph", None)
        if graphJson is None or not isinstance(graphJson, dict):
            return None

        startTimestampEpoch = to_int(graphJson.get('start', None))
        if startTimestampEpoch is None:
            return None
        try:
            startTimestamp = datetime.fromtimestamp(startTimestampEpoch / 1000, UTC)
        except (ValueError, TypeError, OSError):
            return None

        forecast = []
        temperatureMaxList = [ (value, "°C") for value in (graphJson.get("temperatureMax1h") or [])]
        temperatureMeanList = [ (value, "°C") for value in (graphJson.get("temperatureMean1h") or [])]
        temperatureMinList = [ (value, "°C") for value in (graphJson.get("temperatureMin1h") or [])]
        windGustSpeedList = [ (value, "km/h") for value in (graphJson.get("gustSpeed1h") or [])]
        windSpeedList = [ (value, "km/h") for value in (graphJson.get("windSpeed1h") or [])]
        sunshineList = [ (value, "min/h") for value in (graphJson.get("sunshine1h") or [])]

        precipitationList: list[FloatValue] = []
        precipitation10mList = graphJson.get("precipitation10m")
        precipitation1hList = graphJson.get("precipitation1h")
        if precipitation1hList and precipitation10mList:
            # Precipitation behaves a bit differently - the 1h values are offset after the 10m values(start vs. startLowResolution) so the
            # 10min values need to be averaged to 1h and prepended to get the correct timestamp.
            precip10m = list(precipitation10mList)
            # We usually have one less value in the 10m list, so append the "next" value to get a full chunk for averaging.
            precip10m.append(precipitation1hList[0])
            # Average 10m values in chunks of 6 to get hourly data.
            hourly_precip: list[float | None] = []
            for i in range(0, len(precip10m), 6):
                chunk = [v for v in precip10m[i:i+6] if v is not None]
                hourly_precip.append(sum(chunk) / len(chunk) if chunk else None)
            # Drop the values to make the list the same size as other hourlies.
            lenDiff = max(0, len(temperatureMeanList) - len(precipitation1hList))
            logger.debug("Need to leave %d 10min datapoints out of %d (%d pre merge)", lenDiff, len(hourly_precip), len(precip10m))
            del hourly_precip[lenDiff:]
            logger.debug("List: %s", str(hourly_precip))
            # Now append hourly data
            hourly_precip += precipitation1hList
            # And convert to right data type
            precipitationList = [(value, "mm/h") for value in hourly_precip]
            logger.debug("Calculated precipitation - %d 10-mins, %d hourlies into %d total", len(precipitation10mList), len(precipitation1hList), len(precipitationList))

        # We get icons only once every 3 hours so we need to expand each elemen 3-times to match
        weatherIcon3h = graphJson.get("weatherIcon3h") or []
        windDirection3h = graphJson.get("windDirection3h") or []
        precipitationProbability3h = graphJson.get("precipitationProbability3h") or []

        iconList = list(itertools.chain.from_iterable(itertools.repeat(x, 3) for x in weatherIcon3h))
        windDirectionlist = list(itertools.chain.from_iterable(itertools.repeat((x, "°"), 3) for x in windDirection3h))
        precipitationProbabilityList = list(itertools.chain.from_iterable(itertools.repeat((x, "%"), 3) for x in precipitationProbability3h))

        # Use the shortest non-empty core series so missing arrays don't wipe out the forecast.
        core_lengths = [
            len(lst)
            for lst in (temperatureMaxList, temperatureMeanList, temperatureMinList, precipitationList, iconList)
            if lst
        ]
        minForecastHours = min(core_lengths) if core_lengths else 0
        timestampList = [ startTimestamp + timedelta(hours=value) for value in range(minForecastHours) ]

        for i in range(minForecastHours):
            icon = iconList[i] if i < len(iconList) else None
            forecast.append(Forecast(
                timestampList[i],
                icon,
                ICON_TO_CONDITION_MAP.get(icon) if icon is not None else None,
                temperatureMaxList[i] if i < len(temperatureMaxList) else (None, "°C"),
                temperatureMinList[i] if i < len(temperatureMinList) else (None, "°C"),
                precipitationList[i] if i < len(precipitationList) else (None, "mm/h"),
                precipitationProbability=precipitationProbabilityList[i] if i < len(precipitationProbabilityList) else None,
                windSpeed=windSpeedList[i] if i < len(windSpeedList) else None,
                windDirection=windDirectionlist[i] if i < len(windDirectionlist) else None,
                windGustSpeed=windGustSpeedList[i] if i < len(windGustSpeedList) else None,
                temperatureMean=temperatureMeanList[i] if i < len(temperatureMeanList) else None,
                sunshine=sunshineList[i] if i < len(sunshineList) else None,
            ))
        return forecast

    def _get_weather_warnings(self, forecastJson: dict[str, Any]) -> list[Warning]:
        warningsJson = forecastJson.get("warnings", None)
        if warningsJson is None or not isinstance(warningsJson, list):
            return []

        warnings = []
        for warningJson in warningsJson:
            if not isinstance(warningJson, dict):
                continue
            try:
                warningType = to_int(warningJson.get("warnType"))
                warningLevel = to_int(warningJson.get("warnLevel"))
                if warningType is None or warningLevel is None:
                    continue

                validFrom = None
                validTo = None
                validFromEpoch = to_int(warningJson.get("validFrom"))
                validToEpoch = to_int(warningJson.get("validTo"))
                if validFromEpoch is not None:
                    try:
                        validFrom = datetime.fromtimestamp(validFromEpoch / 1000, UTC)
                    except (ValueError, TypeError, OSError):
                        pass
                if validToEpoch is not None:
                    try:
                        validTo = datetime.fromtimestamp(validToEpoch / 1000, UTC)
                    except (ValueError, TypeError, OSError):
                        pass

                try:
                    type = WarningType(warningType)
                except ValueError:
                    type = WarningType.UNKNOWN

                try:
                    level = WarningLevel(warningLevel)
                except ValueError:
                    logger.warning("Unknown warning level %s, skipping warning", warningLevel)
                    continue

                links = warningJson.get("links") or []
                links_parsed = [
                    (link.get("text"), link.get("url"))
                    for link in links
                    if isinstance(link, dict)
                ]

                warning = Warning(
                    type,
                    level,
                    warningJson.get("text"),
                    warningJson.get("htmlText"),
                    bool(warningJson.get("outlook")),
                    validFrom,
                    validTo,
                    links_parsed)
                warnings.append(warning)
            except Exception:
                logger.exception("Failed to parse warning")
        return warnings

    async def _async_get_current_weather_line_for_station(self, station: str | None) -> dict[str, str] | None:
        if station is None:
            return None
        rows = await self._async_get_csv_rows_for_url(CURRENT_CONDITION_URL)
        if rows is None:
            return None
        return self._find_row_for_station(rows, station)

    def _find_row_for_station(self, rows: list[dict[str, str]], station: str) -> dict[str, str] | None:
        return next((row for row in rows
            if isinstance(row, dict) and (row.get('Station/Location') or '').casefold() == station.casefold()), None)

    async def _async_get_csv_rows_for_url(self, url: str, encoding: str = 'utf-8') -> list[dict[str, str]]:
        try:
            logger.debug("Requesting station data from %s...", url)
            async with self.session.get(url, timeout=REQUEST_TIMEOUT) as r:
                if r.status != 200:
                    raise MeteoFetchError(f"Failed to fetch CSV from {url}: HTTP {r.status}")
                text = await r.text(encoding=encoding)
                return list(csv.DictReader(text.splitlines(), delimiter=';'))
        except (aiohttp.ClientError, TimeoutError) as err:
            raise MeteoFetchError(f"Connection failure fetching {url}") from err

    async def _async_get_forecast_json(self, postCode: int | str, language: str) -> dict[str, Any]:
        try:
            url = FORECAST_URL.format(int(postCode))
        except ValueError as err:
            raise MeteoFetchError(f"Invalid postal code: {postCode}") from err

        try:
            logger.debug("Requesting forecast data from %s...", url)
            async with self.session.get(url, headers =
                { "User-Agent": FORECAST_USER_AGENT,
                    "Accept-Language": language,
                    "Accept": "application/json" },
                timeout = REQUEST_TIMEOUT) as r:
                if r.status != 200:
                    raise MeteoFetchError(f"Failed to fetch forecast from {url}: HTTP {r.status}")
                data: dict[str, Any] = await r.json()
                return data
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise MeteoFetchError(f"Connection failure or invalid JSON from {url}") from err
