"""The Swiss Weather integration."""
from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_POLLEN_STATION_CODE
from .coordinator import SwissPollenDataCoordinator, SwissWeatherDataCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.WEATHER]


@dataclass
class SwissWeatherRuntimeData:
    """Runtime data for a Swiss Weather config entry."""

    weather_coordinator: SwissWeatherDataCoordinator
    pollen_coordinator: SwissPollenDataCoordinator | None = None


type SwissWeatherConfigEntry = ConfigEntry[SwissWeatherRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: SwissWeatherConfigEntry) -> bool:
    """Set up Swiss Weather from a config entry."""
    weather_coordinator = SwissWeatherDataCoordinator(hass, entry)
    await weather_coordinator.async_config_entry_first_refresh()

    pollen_coordinator: SwissPollenDataCoordinator | None = None
    if entry.data.get(CONF_POLLEN_STATION_CODE):
        pollen_coordinator = SwissPollenDataCoordinator(hass, entry)
        await pollen_coordinator.async_config_entry_first_refresh()

    entry.runtime_data = SwissWeatherRuntimeData(
        weather_coordinator=weather_coordinator,
        pollen_coordinator=pollen_coordinator,
    )

    _LOGGER.debug("Bootstrapped entry %s", entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SwissWeatherConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
