"""Tests for SwissWeather sensor entities."""
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from homeassistant.helpers.device_registry import DeviceInfo

from custom_components.swissweather.meteo import Warning, WarningLevel, WarningType
from custom_components.swissweather.sensor import (
    POLLEN_SENSORS,
    SwissPollenSensor,
    SwissWeatherSingleWarningLevelSensor,
    SwissWeatherSingleWarningSensor,
)


class TestSwissWeatherWarningAvailability(unittest.TestCase):
    """Test availability of single weather warning sensors."""

    def setUp(self):
        warning = Warning(
            WarningType.WIND,
            WarningLevel.MODERATE_HAZARD,
            "Wind warning",
            "Wind warning",
            False,
            None,
            None,
            [],
        )
        forecast = MagicMock(warnings=[warning])
        self.coordinator = MagicMock(data=(None, forecast), last_update_success=True)
        device_info = DeviceInfo(identifiers={("swissweather", "swissweather-8001-SMA")})
        self.warning_sensor = SwissWeatherSingleWarningSensor("8001", 0, device_info, self.coordinator)
        self.level_sensor = SwissWeatherSingleWarningLevelSensor("8001", 0, device_info, self.coordinator)

    def test_available_when_coordinator_succeeds_and_warning_present(self):
        """Test warning sensors are available when coordinator succeeded and a warning exists."""
        self.assertTrue(self.warning_sensor.available)
        self.assertTrue(self.level_sensor.available)

    def test_unavailable_when_coordinator_update_failed(self):
        """Test warning sensors become unavailable when coordinator update fails."""
        self.coordinator.last_update_success = False
        self.assertFalse(self.warning_sensor.available)
        self.assertFalse(self.level_sensor.available)


class TestSwissPollenSensorPrecision(unittest.TestCase):
    """Test suggested display precision on pollen sensors."""

    def test_timestamp_sensor_has_no_display_precision(self):
        """Test pollen timestamp sensor does not set suggested display precision."""
        device_info = DeviceInfo(identifiers={("swissweather", "swissweather-8001-SMA")})
        coordinator = MagicMock(data=None)
        timestamp_entry = next(entry for entry in POLLEN_SENSORS if entry.key == "pollen-time")
        birch_entry = next(entry for entry in POLLEN_SENSORS if entry.key == "birch")

        timestamp_sensor = SwissPollenSensor("8001", "PZH", device_info, timestamp_entry, coordinator)
        birch_sensor = SwissPollenSensor("8001", "PZH", device_info, birch_entry, coordinator)

        self.assertIsNone(timestamp_sensor.suggested_display_precision)
        self.assertEqual(birch_sensor.suggested_display_precision, 0)
