"""Tests for SwissWeather sensor entities."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.helpers.device_registry import DeviceInfo

from custom_components.swissweather.meteo import Warning, WarningLevel, WarningType
from custom_components.swissweather.sensor import (
    POLLEN_SENSORS,
    SENSORS,
    SwissPollenLevelSensor,
    SwissPollenSensor,
    SwissWeatherSensor,
    SwissWeatherSingleWarningLevelSensor,
    SwissWeatherSingleWarningSensor,
    SwissWeatherWarningsSensor,
    async_setup_entry,
)
from custom_components.swissweather.weather import SwissWeather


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

    def test_warnings_count_is_none_when_forecast_missing(self):
        """Test warnings count sensor returns None when forecast failed and 0 when empty."""
        device_info = DeviceInfo(identifiers={("swissweather", "swissweather-8001-SMA")})
        coordinator = MagicMock(data=(MagicMock(), None))
        sensor = SwissWeatherWarningsSensor("8001", device_info, coordinator)
        self.assertIsNone(sensor.native_value)

        coordinator.data = (MagicMock(), MagicMock(warnings=[]))
        self.assertEqual(sensor.native_value, 0)

    def test_warning_enum_states_are_lowercase_slugs(self):
        """Test single warning sensors emit lowercase slug keys for HA state translation."""
        warning = Warning(
            WarningType.AVALANCHES,
            WarningLevel.SIGNIFICANT_HAZARD,
            "Lawinengefahr",
            "Lawinengefahr",
            False,
            None,
            None,
            [],
        )
        self.coordinator.data = (None, MagicMock(warnings=[warning]))

        self.assertEqual(self.warning_sensor.native_value, "avalanches")
        self.assertEqual(self.level_sensor.native_value, "significant_hazard")
        self.assertIn("avalanches", self.warning_sensor.options)
        self.assertIn("slippery_roads", self.warning_sensor.options)
        self.assertIn("significant_hazard", self.level_sensor.options)

    def test_warning_attribute_values_are_lowercase_slugs(self):
        """Test warning sensor attributes emit lowercase slug keys for HA translation."""
        warning = Warning(
            WarningType.AVALANCHES,
            WarningLevel.SIGNIFICANT_HAZARD,
            "Lawinengefahr",
            "Lawinengefahr",
            False,
            None,
            None,
            [],
        )
        device_info = DeviceInfo(identifiers={("swissweather", "swissweather-6760")})
        coordinator = MagicMock(data=(None, MagicMock(warnings=[warning])), last_update_success=True)

        warnings_sensor = SwissWeatherWarningsSensor("6760", device_info, coordinator)
        single_sensor = SwissWeatherSingleWarningSensor("6760", 0, device_info, coordinator)

        attrs = warnings_sensor.extra_state_attributes
        self.assertEqual(attrs["warning_types"], ["avalanches"])
        self.assertEqual(attrs["warning_levels"], ["significant_hazard"])
        self.assertEqual(attrs["warning_levels_numeric"], [WarningLevel.SIGNIFICANT_HAZARD])

        single_attrs = single_sensor.extra_state_attributes
        self.assertEqual(single_attrs["level"], "significant_hazard")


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


class TestSensorRegistryCleanup(unittest.IsolatedAsyncioTestCase):
    """Test stale sensor entities are removed on setup after reconfigure."""

    async def test_removes_stale_pollen_and_warning_sensors(self):
        """Test removed pollen and warning sensors are cleaned up while active and weather entities stay."""
        hass = MagicMock()
        config_entry = MagicMock(
            entry_id="entry-1",
            data={"postCode": "8001", "stationCode": "SMA", "weatherWarningsNumber": 1},
            runtime_data=MagicMock(weather_coordinator=MagicMock(), pollen_coordinator=None),
        )
        registry = MagicMock()
        entries = [
            MagicMock(domain="sensor", unique_id="8001.temperature", entity_id="sensor.temperature_at_8001"),
            MagicMock(domain="sensor", unique_id="pollen-8001.birch", entity_id="sensor.pollen_birch_at_8001_pzh"),
            MagicMock(domain="sensor", unique_id="8001.warning.1", entity_id="sensor.weather_warning_2_at_8001"),
            MagicMock(domain="weather", unique_id="swiss_weather.8001", entity_id="weather.weather_at_8001"),
        ]
        async_add_entities = MagicMock()

        with (
            patch("custom_components.swissweather.sensor.er.async_get", return_value=registry),
            patch("custom_components.swissweather.sensor.er.async_entries_for_config_entry", return_value=entries),
        ):
            await async_setup_entry(hass, config_entry, async_add_entities)

        removed = [call.args[0] for call in registry.async_remove.call_args_list]
        self.assertEqual(removed, ["sensor.pollen_birch_at_8001_pzh", "sensor.weather_warning_2_at_8001"])
        async_add_entities.assert_called_once()

    async def test_omits_station_only_sensors_without_station_code(self):
        """Test only time, temperature, and warning sensors are created when no station is configured."""
        hass = MagicMock()
        config_entry = MagicMock(
            entry_id="entry-1",
            data={"postCode": "8001", "weatherWarningsNumber": 1},
            runtime_data=MagicMock(weather_coordinator=MagicMock(), pollen_coordinator=None),
        )
        registry = MagicMock()
        entries = [
            MagicMock(domain="sensor", unique_id="8001.temperature", entity_id="sensor.temperature_at_8001"),
            MagicMock(domain="sensor", unique_id="8001.wind_speed", entity_id="sensor.wind_speed_at_8001"),
        ]
        async_add_entities = MagicMock()

        with (
            patch("custom_components.swissweather.sensor.er.async_get", return_value=registry),
            patch("custom_components.swissweather.sensor.er.async_entries_for_config_entry", return_value=entries),
        ):
            await async_setup_entry(hass, config_entry, async_add_entities)

        added_unique_ids = [entity.unique_id for entity in async_add_entities.call_args.args[0]]
        self.assertEqual(
            added_unique_ids,
            ["8001.time", "8001.temperature", "8001.warnings", "8001.warning.0", "8001.warning.level.0"],
        )
        registry.async_remove.assert_called_once_with("sensor.wind_speed_at_8001")


class TestEntityLocalization(unittest.TestCase):
    """Test entity translation keys and preserved entity IDs."""

    def test_entity_ids_and_translation_keys(self):
        """Test all entities use translation_key with preserved legacy entity IDs."""
        device_info = DeviceInfo(identifiers={("swissweather", "swissweather-8001-SMA")})
        weather_coord = MagicMock(data=None)
        pollen_coord = MagicMock(data=None)

        weather_entity = SwissWeather(weather_coord, "8001", "SMA")
        self.assertTrue(weather_entity.has_entity_name)
        self.assertEqual(weather_entity.translation_key, "weather")
        self.assertEqual(weather_entity.entity_id, "weather.weather_at_8001")

        sensors = (
            [SwissWeatherSensor("8001", device_info, entry, weather_coord) for entry in SENSORS]
            + [SwissPollenSensor("8001", "PZH", device_info, entry, pollen_coord) for entry in POLLEN_SENSORS]
            + [SwissPollenLevelSensor("8001", "PZH", device_info, entry, pollen_coord) for entry in POLLEN_SENSORS if entry.device_class is None]
            + [
                SwissWeatherWarningsSensor("8001", device_info, weather_coord),
                SwissWeatherSingleWarningSensor("8001", 0, device_info, weather_coord),
                SwissWeatherSingleWarningSensor("8001", 1, device_info, weather_coord),
                SwissWeatherSingleWarningLevelSensor("8001", 0, device_info, weather_coord),
                SwissWeatherSingleWarningLevelSensor("8001", 1, device_info, weather_coord),
            ]
        )

        # Spot-check preserved entity IDs across all entity categories.
        by_uid = {s.unique_id: s for s in sensors}
        self.assertEqual(by_uid["8001.temperature"].entity_id, "sensor.temperature_at_8001")
        self.assertEqual(by_uid["8001.gust_peak1s"].entity_id, "sensor.wind_gusts_peak_1s_at_8001")
        self.assertEqual(by_uid["8001.pressure_qff"].entity_id, "sensor.air_pressure_sea_level_qff_at_8001")
        self.assertEqual(by_uid["8001.warnings"].entity_id, "sensor.weather_warnings_at_8001")
        self.assertEqual(by_uid["8001.warning.0"].entity_id, "sensor.most_severe_weather_warning_at_8001")
        self.assertEqual(by_uid["8001.warning.1"].entity_id, "sensor.weather_warning_2_at_8001")
        self.assertEqual(by_uid["8001.warning.1"].translation_placeholders, {"number": "2"})
        self.assertEqual(by_uid["8001.warning.level.0"].entity_id, "sensor.most_severe_weather_warning_level_at_8001")
        self.assertEqual(by_uid["8001.warning.level.1"].entity_id, "sensor.weather_warning_2_level_at_8001")
        self.assertEqual(by_uid["pollen-8001.pollen-time"].entity_id, "sensor.pollen_time_at_8001_pzh")
        self.assertEqual(by_uid["pollen-8001.birch"].entity_id, "sensor.pollen_birch_at_8001_pzh")
        self.assertEqual(by_uid["pollen-level-8001.birch"].entity_id, "sensor.pollen_birch_level_at_8001_pzh")

        comp_dir = WORKSPACE_ROOT / "custom_components" / "swissweather"
        translation_files = [comp_dir / "strings.json", *sorted((comp_dir / "translations").glob("*.json"))]
        for path in translation_files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn(weather_entity.translation_key, data["entity"]["weather"])
            for sensor in sensors:
                self.assertTrue(sensor.has_entity_name)
                self.assertIsNotNone(sensor.translation_key)
                self.assertIn(sensor.translation_key, data["entity"]["sensor"])
                if isinstance(
                    sensor,
                    (
                        SwissPollenLevelSensor,
                        SwissWeatherSingleWarningSensor,
                        SwissWeatherSingleWarningLevelSensor,
                    ),
                ):
                    state_translations = data["entity"]["sensor"][sensor.translation_key]["state"]
                    for option in sensor.options:
                        self.assertIn(option, state_translations)

            warnings_attrs = data["entity"]["sensor"]["warnings"]["state_attributes"]
            for warning_type in WarningType:
                self.assertIn(warning_type.name.lower(), warnings_attrs["warning_types"]["state"])
            for warning_level in WarningLevel:
                level_key = warning_level.name.lower()
                self.assertIn(level_key, warnings_attrs["warning_levels"]["state"])
                self.assertIn(
                    level_key,
                    data["entity"]["sensor"]["most_severe_weather_warning"]["state_attributes"]["level"]["state"],
                )
                self.assertIn(
                    level_key,
                    data["entity"]["sensor"]["weather_warning"]["state_attributes"]["level"]["state"],
                )
