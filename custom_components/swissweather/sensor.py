from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
import logging
from typing import Any

from propcache.api import cached_property

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    MATCH_ALL,
    PERCENTAGE,
    Platform,
    UnitOfIrradiance,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from . import (
    SwissPollenDataCoordinator,
    SwissWeatherConfigEntry,
    SwissWeatherDataCoordinator,
)
from .const import (
    CONF_POLLEN_STATION_CODE,
    CONF_POST_CODE,
    CONF_STATION_CODE,
    CONF_WEATHER_WARNINGS_NUMBER,
    DOMAIN,
)
from .meteo import CurrentWeather, FloatValue, Warning, WarningLevel, WarningType, WeatherForecast
from .pollen import CurrentPollen, PollenLevel, get_pollen_level

_LOGGER = logging.getLogger(__name__)

@dataclass
class SwissWeatherSensorEntry:
    key: str
    description: str
    data_function: Callable[[CurrentWeather], StateType | datetime | Decimal]
    native_unit: str | None
    device_class: SensorDeviceClass
    state_class: SensorStateClass | None

@dataclass
class SwissPollenSensorEntry:
    key: str
    description: str
    data_function: Callable[[CurrentPollen], StateType | datetime | Decimal]
    device_class: SensorDeviceClass | None

def first_or_none(value: FloatValue | None) -> float | None:
    if value is None or len(value) < 1:
        return None
    return value[0]

FORECAST_FALLBACK_SENSOR_KEYS = frozenset({"time", "temperature"})

SENSORS: list[SwissWeatherSensorEntry] = [
    SwissWeatherSensorEntry("time", "Time", lambda weather: weather.date, None, SensorDeviceClass.TIMESTAMP, None),
    SwissWeatherSensorEntry("temperature", "Temperature", lambda weather: first_or_none(weather.airTemperature), UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("precipitation", "Precipitation", lambda weather: first_or_none(weather.precipitation), UnitOfPrecipitationDepth.MILLIMETERS, SensorDeviceClass.PRECIPITATION, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("sunshine", "Sunshine", lambda weather: first_or_none(weather.sunshine), UnitOfTime.MINUTES, SensorDeviceClass.DURATION, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("global_radiation", "Global Radiation", lambda weather: first_or_none(weather.globalRadiation), UnitOfIrradiance.WATTS_PER_SQUARE_METER, SensorDeviceClass.IRRADIANCE, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("humidity", "Relative Humidity", lambda weather: first_or_none(weather.relativeHumidity), PERCENTAGE, SensorDeviceClass.HUMIDITY, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("dew_point", "Dew Point", lambda weather: first_or_none(weather.dewPoint), UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("wind_direction", "Wind Direction", lambda weather: first_or_none(weather.windDirection), DEGREE, SensorDeviceClass.WIND_DIRECTION, SensorStateClass.MEASUREMENT_ANGLE),
    SwissWeatherSensorEntry("wind_speed", "Wind Speed", lambda weather: first_or_none(weather.windSpeed), UnitOfSpeed.KILOMETERS_PER_HOUR, SensorDeviceClass.WIND_SPEED, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("gust_peak1s", "Wind Gusts - Peak 1s", lambda weather: first_or_none(weather.gustPeak1s), UnitOfSpeed.KILOMETERS_PER_HOUR, SensorDeviceClass.WIND_SPEED, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("pressure", "Air Pressure", lambda weather: first_or_none(weather.pressureStationLevel), UnitOfPressure.HPA, SensorDeviceClass.ATMOSPHERIC_PRESSURE, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("pressure_qff", "Air Pressure - Sea Level (QFF)", lambda weather: first_or_none(weather.pressureSeaLevel), UnitOfPressure.HPA, SensorDeviceClass.ATMOSPHERIC_PRESSURE, SensorStateClass.MEASUREMENT),
    SwissWeatherSensorEntry("pressure_qnh", "Air Pressure - Sea Level (QNH)", lambda weather: first_or_none(weather.pressureSeaLevelAtStandardAtmosphere), UnitOfPressure.HPA, SensorDeviceClass.ATMOSPHERIC_PRESSURE, SensorStateClass.MEASUREMENT)
]

POLLEN_SENSORS: list[SwissPollenSensorEntry] = [
    SwissPollenSensorEntry("pollen-time", "Pollen Time", lambda pollen: pollen.timestamp, SensorDeviceClass.TIMESTAMP),
    SwissPollenSensorEntry("birch", "Pollen - Birch", lambda pollen: first_or_none(pollen.birch), None),
    SwissPollenSensorEntry("grasses", "Pollen - Grasses", lambda pollen: first_or_none(pollen.grasses), None),
    SwissPollenSensorEntry("alder", "Pollen - Alder", lambda pollen: first_or_none(pollen.alder), None),
    SwissPollenSensorEntry("hazel", "Pollen - Hazel", lambda pollen: first_or_none(pollen.hazel), None),
    SwissPollenSensorEntry("beech", "Pollen - Beech", lambda pollen: first_or_none(pollen.beech), None),
    SwissPollenSensorEntry("ash", "Pollen - Ash", lambda pollen: first_or_none(pollen.ash), None),
    SwissPollenSensorEntry("oak", "Pollen - Oak", lambda pollen: first_or_none(pollen.oak), None),
]

async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SwissWeatherConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = config_entry.runtime_data.weather_coordinator
    postCode: str = config_entry.data[CONF_POST_CODE]
    stationCode: str | None = config_entry.data.get(CONF_STATION_CODE)
    pollenStationCode: str | None = config_entry.data.get(CONF_POLLEN_STATION_CODE)
    numberOfWeatherWarnings: int | None = config_entry.data.get(CONF_WEATHER_WARNINGS_NUMBER)
    # Backwards compat
    if numberOfWeatherWarnings is None:
        numberOfWeatherWarnings = 1
    else:
        numberOfWeatherWarnings = int(numberOfWeatherWarnings)

    if stationCode is None:
        id_combo = f"{postCode}"
    else:
        id_combo = f"{postCode}-{stationCode}"
    deviceInfo = DeviceInfo(entry_type=DeviceEntryType.SERVICE, name=f"MeteoSwiss at {id_combo}", identifiers={(DOMAIN, f"swissweather-{id_combo}")})
    weather_sensors = SENSORS if stationCode else [s for s in SENSORS if s.key in FORECAST_FALLBACK_SENSOR_KEYS]
    entities: list[SensorEntity] = [SwissWeatherSensor(postCode, deviceInfo, sensorEntry, coordinator) for sensorEntry in weather_sensors]

    pollenCoordinator = config_entry.runtime_data.pollen_coordinator
    if pollenStationCode and pollenCoordinator is not None:
        entities += [SwissPollenSensor(postCode, pollenStationCode, deviceInfo, sensorEntry, pollenCoordinator) for sensorEntry in POLLEN_SENSORS]
        entities += [SwissPollenLevelSensor(postCode, pollenStationCode, deviceInfo, sensorEntry, pollenCoordinator) for sensorEntry in POLLEN_SENSORS if sensorEntry.device_class is None]

    entities.append(SwissWeatherWarningsSensor(postCode, deviceInfo, coordinator))
    for i in range(numberOfWeatherWarnings):
        entities.append(SwissWeatherSingleWarningSensor(postCode, i, deviceInfo, coordinator))
        entities.append(SwissWeatherSingleWarningLevelSensor(postCode, i, deviceInfo, coordinator))

    active_unique_ids = {entity.unique_id for entity in entities if entity.unique_id is not None}
    entity_registry = er.async_get(hass)
    for registry_entry in er.async_entries_for_config_entry(entity_registry, config_entry.entry_id):
        if registry_entry.domain == Platform.SENSOR and registry_entry.unique_id not in active_unique_ids:
            entity_registry.async_remove(registry_entry.entity_id)

    async_add_entities(entities)


class SwissWeatherSensor(CoordinatorEntity[SwissWeatherDataCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, post_code:str, device_info: DeviceInfo, sensor_entry:SwissWeatherSensorEntry, coordinator:SwissWeatherDataCoordinator) -> None:
        super().__init__(coordinator)
        self.entity_description = SensorEntityDescription(key=sensor_entry.key,
                                                          translation_key=sensor_entry.key,
                                                          native_unit_of_measurement=sensor_entry.native_unit,
                                                          device_class=sensor_entry.device_class,
                                                          state_class=sensor_entry.state_class)
        self._sensor_entry = sensor_entry
        self.entity_id = f"sensor.{slugify(f'{sensor_entry.description} at {post_code}')}"
        self._attr_unique_id = f"{post_code}.{sensor_entry.key}"
        self._attr_device_info = device_info
        self._attr_attribution = "Source: MeteoSwiss"

    @property
    def native_value(self) -> StateType | datetime | Decimal:
        if self.coordinator.data is None:
            return None
        currentState = self.coordinator.data[0]
        if currentState is None:
            return None
        return self._sensor_entry.data_function(currentState)

def get_warning_enum_to_name(value: Enum) -> str:
    return value.name.replace('_', ' ').capitalize()

def get_warnings_from_coordinator(
    coordinator_data: tuple[CurrentWeather | None, WeatherForecast | None] | None,
) -> list[Warning] | None:
    if coordinator_data is None or len(coordinator_data) < 2:
        return None
    if coordinator_data[1] is None:
        return None
    return coordinator_data[1].warnings

def get_color_for_warning_level(level: WarningLevel | None) -> str:
    """Returns icon color for the corresponding warning level."""
    if level is None:
        return "gray"
    if level in (WarningLevel.NO_OR_MINIMAL_HAZARD, WarningLevel.NO_DANGER):
        return "gray"
    if level == WarningLevel.MODERATE_HAZARD:
        return "amber"
    return "red"

class SwissWeatherWarningsSensor(CoordinatorEntity[SwissWeatherDataCoordinator], SensorEntity):
    """Shows count of current alterts and their content as attributes."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, post_code:str, device_info: DeviceInfo, coordinator:SwissWeatherDataCoordinator) -> None:
        super().__init__(coordinator)
        self.entity_description = SensorEntityDescription(key="warnings",
                                                          translation_key="warnings")
        self.entity_id = f"sensor.{slugify(f'Weather warnings at {post_code}')}"
        self._attr_unique_id = f"{post_code}.warnings"
        self._attr_device_info = device_info
        self._attr_attribution = "Source: MeteoSwiss"
        self._attr_suggested_display_precision = 0

    @property
    def native_value(self) -> StateType | Decimal:
        if self.coordinator.data is None or len(self.coordinator.data) < 2:
            return None

        warnings = get_warnings_from_coordinator(self.coordinator.data)
        if warnings is None:
            return None
        return len(warnings)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional state attributes."""
        warnings = get_warnings_from_coordinator(self.coordinator.data)
        if warnings is None:
            return None

        links = []
        for warning in warnings:
            for link in warning.links:
                links.append(link[1])

        return { 'warning_types': [get_warning_enum_to_name(warning.warningType) for warning in warnings],
                 'warning_levels': [get_warning_enum_to_name(warning.warningLevel) for warning in warnings],
                 'warning_levels_numeric': [warning.warningLevel for warning in warnings],
                 'warning_valid_from': [warning.validFrom for warning in warnings],
                 'warning_valid_to': [warning.validTo for warning in warnings],
                 'warning_texts': [warning.text for warning in warnings],
                 'warning_links': links }

    @cached_property
    def icon(self) -> str:
        return "mdi:alert"

class SwissWeatherSingleWarningSensor(CoordinatorEntity[SwissWeatherDataCoordinator], SensorEntity):
    """Shows type and detail of a weather warning."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})
    index = 0

    def __init__(self, post_code:str, index:int, device_info: DeviceInfo, coordinator:SwissWeatherDataCoordinator) -> None:
        super().__init__(coordinator)
        if index == 0:
            key = "warnings.most_severe"
            translation_key = "most_severe_weather_warning"
            entity_id_name = f"Most severe weather warning at {post_code}"
        else:
            key = f"warnings.{index}"
            translation_key = "weather_warning"
            entity_id_name = f"Weather warning {index + 1} at {post_code}"
            self._attr_translation_placeholders = {"number": str(index + 1)}

        self.index = index
        self.entity_description = SensorEntityDescription(key=key,
                                                          translation_key=translation_key,
                                                          device_class=SensorDeviceClass.ENUM)
        self.entity_id = f"sensor.{slugify(entity_id_name)}"
        self._attr_unique_id = f"{post_code}.warning.{index}"
        self._attr_device_info = device_info
        self._attr_attribution = "Source: MeteoSwiss"
        self._attr_options = [get_warning_enum_to_name(warningType) for warningType in WarningType]

    def _get_warning(self) -> Warning | None:
        warnings = get_warnings_from_coordinator(self.coordinator.data)
        if warnings is None:
            return None
        if len(warnings) < self.index + 1:
            return None
        return warnings[self.index]

    @property
    def native_value(self) -> StateType | Decimal:
        warning = self._get_warning()
        if warning is None:
            return None
        return get_warning_enum_to_name(warning.warningType)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional state attributes."""
        warning = self._get_warning()
        if warning is None:
            return None

        return {
            'level': get_warning_enum_to_name(warning.warningLevel),
            'level_numeric': warning.warningLevel,
            'text': warning.text,
            'html_text': warning.htmlText,
            'valid_from': warning.validFrom,
            'valid_to': warning.validTo,
            'links': warning.links,
            'outlook': warning.outlook,
            'icon_color': get_color_for_warning_level(warning.warningLevel)
        }

    @property
    def available(self) -> bool:
        return super().available and self._get_warning() is not None

    @cached_property
    def icon(self) -> str:
        return "mdi:alert"

class SwissWeatherSingleWarningLevelSensor(CoordinatorEntity[SwissWeatherDataCoordinator], SensorEntity):
    """Shows severity of the weather warning."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})
    index = 0

    def __init__(self, post_code:str, index:int, device_info: DeviceInfo, coordinator:SwissWeatherDataCoordinator) -> None:
        super().__init__(coordinator)
        if index == 0:
            key = "warnings.most_severe.level"
            translation_key = "most_severe_weather_warning_level"
            entity_id_name = f"Most severe weather warning level at {post_code}"
        else:
            key = f"warnings.{index}.level"
            translation_key = "weather_warning_level"
            entity_id_name = f"Weather warning {index + 1} level at {post_code}"
            self._attr_translation_placeholders = {"number": str(index + 1)}

        self.index = index
        self.entity_description = SensorEntityDescription(key=key,
                                                          translation_key=translation_key,
                                                          device_class=SensorDeviceClass.ENUM)
        self.entity_id = f"sensor.{slugify(entity_id_name)}"
        self._attr_unique_id = f"{post_code}.warning.level.{index}"
        self._attr_device_info = device_info
        self._attr_attribution = "Source: MeteoSwiss"
        self._attr_options = [get_warning_enum_to_name(warningType) for warningType in WarningLevel]

    def _get_warning(self) -> Warning | None:
        warnings = get_warnings_from_coordinator(self.coordinator.data)
        if warnings is None:
            return None
        if len(warnings) < self.index + 1:
            return None
        return warnings[self.index]

    @property
    def native_value(self) -> StateType | Decimal:
        warning = self._get_warning()
        if warning is None:
            return None
        return get_warning_enum_to_name(warning.warningLevel)

    @property
    def available(self) -> bool:
        return super().available and self._get_warning() is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional state attributes."""
        warning = self._get_warning()
        if warning is None:
            return None
        return {
            'numeric': warning.warningLevel,
            'icon_color': get_color_for_warning_level(warning.warningLevel)
        }

    @cached_property
    def icon(self) -> str:
        return "mdi:alert"

class SwissPollenSensor(CoordinatorEntity[SwissPollenDataCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, post_code:str, station_code: str, device_info: DeviceInfo, sensor_entry:SwissPollenSensorEntry, coordinator:SwissPollenDataCoordinator) -> None:
        super().__init__(coordinator)
        state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
        unit: str | None = "p/m³"
        if sensor_entry.device_class is SensorDeviceClass.TIMESTAMP:
            state_class = None
            unit = None
        translation_key = "pollen_time" if sensor_entry.key == "pollen-time" else f"pollen_{sensor_entry.key}"
        self.entity_description = SensorEntityDescription(key=sensor_entry.key,
                                                        translation_key=translation_key,
                                                        native_unit_of_measurement=unit,
                                                        state_class=state_class)
        self._sensor_entry = sensor_entry
        self.entity_id = f"sensor.{slugify(f'{sensor_entry.description} at {post_code} - {station_code}')}"
        self._attr_unique_id = f"pollen-{post_code}.{sensor_entry.key}"
        self._attr_device_info = device_info
        self._attr_device_class = sensor_entry.device_class
        if sensor_entry.device_class is not SensorDeviceClass.TIMESTAMP:
            self._attr_suggested_display_precision = 0
        self._attr_attribution = "Source: MeteoSwiss"

    @property
    def native_value(self) -> StateType | datetime | Decimal:
        if self.coordinator.data is None:
            return None
        currentState = self.coordinator.data
        return self._sensor_entry.data_function(currentState)

    @cached_property
    def icon(self) -> str:
        return "mdi:flower-pollen"

def get_color_for_pollen_level(level: PollenLevel | None) -> str:
    """Returns icon color for the corresponding pollen level."""
    if level in (PollenLevel.MEDIUM,):
        return "amber"
    if level in (PollenLevel.STRONG, PollenLevel.VERY_STRONG):
        return "red"
    return "gray"

class SwissPollenLevelSensor(CoordinatorEntity[SwissPollenDataCoordinator], SensorEntity):

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, post_code:str, station_code: str, device_info: DeviceInfo, sensor_entry:SwissPollenSensorEntry, coordinator:SwissPollenDataCoordinator) -> None:
        super().__init__(coordinator)
        self.entity_description = SensorEntityDescription(key=sensor_entry.key,
                                                        translation_key=f"pollen_level_{sensor_entry.key}",
                                                        device_class=SensorDeviceClass.ENUM)
        self._sensor_entry = sensor_entry
        self.entity_id = f"sensor.{slugify(f'{sensor_entry.description} level at {post_code} - {station_code}')}"
        self._attr_unique_id = f"pollen-level-{post_code}.{sensor_entry.key}"
        self._attr_device_info = device_info
        self._attr_options = [PollenLevel.NONE, PollenLevel.LOW, PollenLevel.MEDIUM, PollenLevel.STRONG, PollenLevel.VERY_STRONG]
        self._attr_attribution = "Source: MeteoSwiss"

    @property
    def native_value(self) -> StateType | Decimal:
        if self.coordinator.data is None:
            return None
        currentState = self.coordinator.data
        value = self._sensor_entry.data_function(currentState)
        if not isinstance(value, (int, float)):
            return None
        return get_pollen_level(value, self._sensor_entry.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional state attributes."""
        if self.coordinator.data is None:
            return None
        currentState = self.coordinator.data
        value = self._sensor_entry.data_function(currentState)
        level = get_pollen_level(value, self._sensor_entry.key) if isinstance(value, (int, float)) else None
        return {
            'icon_color': get_color_for_pollen_level(level)
        }

    @cached_property
    def icon(self) -> str:
        return "mdi:flower-pollen-outline"
