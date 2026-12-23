"""The Swiss Weather integration."""
from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from .const import (
    CONF_POLLEN_STATION_CODE,
    CONF_POST_CODE,
    CONF_STATION_CODE,
    DOMAIN,
)
from .coordinator import SwissPollenDataCoordinator, SwissWeatherDataCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.WEATHER]


@dataclass
class SwissWeatherRuntimeData:
    """Runtime data for a Swiss Weather config entry."""

    weather_coordinator: SwissWeatherDataCoordinator
    pollen_coordinator: SwissPollenDataCoordinator | None = None


type SwissWeatherConfigEntry = ConfigEntry[SwissWeatherRuntimeData]


def build_device_info(post_code: str, station_code: str | None) -> DeviceInfo:
    """Build DeviceInfo for a Swiss Weather config entry."""
    id_combo = f"{post_code}" if station_code is None else f"{post_code}-{station_code}"
    return DeviceInfo(
        entry_type=DeviceEntryType.SERVICE,
        identifiers={(DOMAIN, f"swissweather-{id_combo}")},
        manufacturer="MeteoSwiss",
        name=f"MeteoSwiss at {id_combo}",
        configuration_url="https://www.meteoswiss.admin.ch/",
    )


async def async_setup_entry(hass: HomeAssistant, entry: SwissWeatherConfigEntry) -> bool:
    """Set up Swiss Weather from a config entry."""
    weather_coordinator = SwissWeatherDataCoordinator(hass, entry)
    await weather_coordinator.async_config_entry_first_refresh()

    pollen_coordinator: SwissPollenDataCoordinator | None = None
    if entry.data.get(CONF_POLLEN_STATION_CODE):
        pollen_coordinator = SwissPollenDataCoordinator(hass, entry)
        await pollen_coordinator.async_refresh()

    entry.runtime_data = SwissWeatherRuntimeData(
        weather_coordinator=weather_coordinator,
        pollen_coordinator=pollen_coordinator,
    )

    _LOGGER.debug("Bootstrapped entry %s", entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    post_code = entry.data[CONF_POST_CODE]
    station_code = entry.data.get(CONF_STATION_CODE)
    id_combo = f"{post_code}" if station_code is None else f"{post_code}-{station_code}"
    current_identifier = (DOMAIN, f"swissweather-{id_combo}")
    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if current_identifier not in device.identifiers:
            device_registry.async_remove_device(device.id)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: SwissWeatherConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
