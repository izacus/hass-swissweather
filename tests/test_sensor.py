"""Tests for SwissWeather sensor entities."""
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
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


class TestSwissPollenSensor(unittest.TestCase):
    """Test attributes of pollen sensors."""

    def setUp(self):
        self.device_info = DeviceInfo(identifiers={("swissweather", "swissweather-8001-SMA")})
        self.coordinator = MagicMock(data=None)

    def test_timestamp_sensor_attributes(self):
        """Test attributes of the pollen timestamp sensor."""
        entry = next(e for e in POLLEN_SENSORS if e.key == "pollen-time")
        sensor = SwissPollenSensor("8001", "PZH", self.device_info, entry, self.coordinator)

        self.assertEqual(sensor.unique_id, "pollen-8001.pollen-time")
        self.assertEqual(sensor.device_class, SensorDeviceClass.TIMESTAMP)
        self.assertIsNone(sensor.state_class)
        self.assertIsNone(sensor.native_unit_of_measurement)
        self.assertIsNone(sensor.suggested_display_precision)
        self.assertEqual(sensor.icon, "mdi:flower-pollen")

    def test_measurement_sensor_attributes(self):
        """Test attributes of a numeric pollen measurement sensor."""
        entry = next(e for e in POLLEN_SENSORS if e.key == "birch")
        sensor = SwissPollenSensor("8001", "PZH", self.device_info, entry, self.coordinator)

        self.assertEqual(sensor.unique_id, "pollen-8001.birch")
        self.assertIsNone(sensor.device_class)
        self.assertEqual(sensor.state_class, SensorStateClass.MEASUREMENT)
        self.assertEqual(sensor.native_unit_of_measurement, "p/m³")
        self.assertEqual(sensor.suggested_display_precision, 0)
        self.assertEqual(sensor.icon, "mdi:flower-pollen")
