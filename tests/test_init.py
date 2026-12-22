"""Tests for SwissWeather integration setup."""
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from custom_components.swissweather import async_setup_entry
from custom_components.swissweather.const import DOMAIN


class TestDeviceRegistryCleanup(unittest.IsolatedAsyncioTestCase):
    """Test stale devices are removed on setup after reconfigure."""

    async def test_removes_stale_device_when_station_changes(self):
        """Test old station device is removed while the current station device is kept."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        entry = MagicMock(
            entry_id="entry-1",
            data={"postCode": "8001", "stationCode": "BER"},
        )
        weather_coordinator = MagicMock()
        weather_coordinator.async_config_entry_first_refresh = AsyncMock()

        registry = MagicMock()
        devices = [
            MagicMock(id="dev-old", identifiers={(DOMAIN, "swissweather-8001-SMA")}),
            MagicMock(id="dev-current", identifiers={(DOMAIN, "swissweather-8001-BER")}),
        ]

        with (
            patch("custom_components.swissweather.SwissWeatherDataCoordinator", return_value=weather_coordinator),
            patch("custom_components.swissweather.dr.async_get", return_value=registry),
            patch("custom_components.swissweather.dr.async_entries_for_config_entry", return_value=devices),
        ):
            result = await async_setup_entry(hass, entry)

        self.assertTrue(result)
        registry.async_remove_device.assert_called_once_with("dev-old")

    async def test_pollen_refresh_does_not_block_entry_setup(self):
        """Test optional pollen coordinator uses non-blocking async_refresh on setup."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        entry = MagicMock(
            entry_id="entry-1",
            data={"postCode": "8001", "stationCode": "SMA", "pollenStationCode": "PZH"},
        )
        weather_coordinator = MagicMock()
        weather_coordinator.async_config_entry_first_refresh = AsyncMock()
        pollen_coordinator = MagicMock()
        pollen_coordinator.async_refresh = AsyncMock()
        pollen_coordinator.async_config_entry_first_refresh = AsyncMock()

        registry = MagicMock()
        with (
            patch("custom_components.swissweather.SwissWeatherDataCoordinator", return_value=weather_coordinator),
            patch("custom_components.swissweather.SwissPollenDataCoordinator", return_value=pollen_coordinator),
            patch("custom_components.swissweather.dr.async_get", return_value=registry),
            patch("custom_components.swissweather.dr.async_entries_for_config_entry", return_value=[]),
        ):
            result = await async_setup_entry(hass, entry)

        self.assertTrue(result)
        weather_coordinator.async_config_entry_first_refresh.assert_awaited_once()
        pollen_coordinator.async_refresh.assert_awaited_once()
        pollen_coordinator.async_config_entry_first_refresh.assert_not_called()
        hass.config_entries.async_forward_entry_setups.assert_awaited_once()
