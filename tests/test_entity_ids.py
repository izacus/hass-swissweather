"""Regression tests locking down generated entity IDs for all SwissWeather entities.

These tests exist specifically to prevent accidental entity ID changes in the future
(for example from localization, renaming, or refactoring), which would break existing
user automations, dashboards, and recorder history.
"""
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from homeassistant.core import valid_entity_id

from custom_components.swissweather.sensor import async_setup_entry as async_setup_sensors
from custom_components.swissweather.weather import async_setup_entry as async_setup_weather


class TestEntityIdStability(unittest.IsolatedAsyncioTestCase):
    """Verify exact entity IDs for every entity so they never drift in the future."""

    async def _collect_entity_ids(self, entry_data: dict[str, object]) -> dict[str, str]:
        hass = MagicMock()
        pollen_coordinator = MagicMock() if entry_data.get("pollenStationCode") else None
        config_entry = MagicMock(
            entry_id="entry-1",
            data=entry_data,
            runtime_data=MagicMock(
                weather_coordinator=MagicMock(),
                pollen_coordinator=pollen_coordinator,
            ),
        )
        added: list[object] = []

        def collect(entities: list[object]) -> None:
            added.extend(entities)

        with (
            patch("custom_components.swissweather.sensor.er.async_get", return_value=MagicMock()),
            patch("custom_components.swissweather.sensor.er.async_entries_for_config_entry", return_value=[]),
        ):
            await async_setup_sensors(hass, config_entry, collect)
        await async_setup_weather(hass, config_entry, collect)

        result: dict[str, str] = {}
        for entity in added:
            self.assertTrue(
                valid_entity_id(entity.entity_id),
                f"Invalid entity_id {entity.entity_id!r} for unique_id {entity.unique_id!r}",
            )
            result[entity.unique_id] = entity.entity_id
        return result

    async def test_all_entity_ids_with_station_pollen_and_warnings(self):
        """Lock down every generated entity ID for a full station + pollen + warnings setup."""
        entity_ids = await self._collect_entity_ids({
            "postCode": "8001",
            "stationCode": "SMA",
            "pollenStationCode": "PZH",
            "weatherWarningsNumber": 2,
        })

        # Do not modify these expected entity IDs; they must remain stable across releases.
        expected = {
            # Weather entity
            "swiss_weather.8001": "weather.weather_at_8001",
            # Weather station sensors
            "8001.time": "sensor.time_at_8001",
            "8001.temperature": "sensor.temperature_at_8001",
            "8001.precipitation": "sensor.precipitation_at_8001",
            "8001.sunshine": "sensor.sunshine_at_8001",
            "8001.global_radiation": "sensor.global_radiation_at_8001",
            "8001.humidity": "sensor.relative_humidity_at_8001",
            "8001.dew_point": "sensor.dew_point_at_8001",
            "8001.wind_direction": "sensor.wind_direction_at_8001",
            "8001.wind_speed": "sensor.wind_speed_at_8001",
            "8001.gust_peak1s": "sensor.wind_gusts_peak_1s_at_8001",
            "8001.pressure": "sensor.air_pressure_at_8001",
            "8001.pressure_qff": "sensor.air_pressure_sea_level_qff_at_8001",
            "8001.pressure_qnh": "sensor.air_pressure_sea_level_qnh_at_8001",
            # Pollen value sensors
            "pollen-8001.pollen-time": "sensor.pollen_time_at_8001_pzh",
            "pollen-8001.birch": "sensor.pollen_birch_at_8001_pzh",
            "pollen-8001.grasses": "sensor.pollen_grasses_at_8001_pzh",
            "pollen-8001.alder": "sensor.pollen_alder_at_8001_pzh",
            "pollen-8001.hazel": "sensor.pollen_hazel_at_8001_pzh",
            "pollen-8001.beech": "sensor.pollen_beech_at_8001_pzh",
            "pollen-8001.ash": "sensor.pollen_ash_at_8001_pzh",
            "pollen-8001.oak": "sensor.pollen_oak_at_8001_pzh",
            # Pollen level sensors
            "pollen-level-8001.birch": "sensor.pollen_birch_level_at_8001_pzh",
            "pollen-level-8001.grasses": "sensor.pollen_grasses_level_at_8001_pzh",
            "pollen-level-8001.alder": "sensor.pollen_alder_level_at_8001_pzh",
            "pollen-level-8001.hazel": "sensor.pollen_hazel_level_at_8001_pzh",
            "pollen-level-8001.beech": "sensor.pollen_beech_level_at_8001_pzh",
            "pollen-level-8001.ash": "sensor.pollen_ash_level_at_8001_pzh",
            "pollen-level-8001.oak": "sensor.pollen_oak_level_at_8001_pzh",
            # Weather warning sensors
            "8001.warnings": "sensor.weather_warnings_at_8001",
            "8001.warning.0": "sensor.most_severe_weather_warning_at_8001",
            "8001.warning.level.0": "sensor.most_severe_weather_warning_level_at_8001",
            "8001.warning.1": "sensor.weather_warning_2_at_8001",
            "8001.warning.level.1": "sensor.weather_warning_2_level_at_8001",
        }
        self.assertEqual(entity_ids, expected)

    async def test_entity_ids_without_station_or_pollen(self):
        """Lock down generated entity IDs when only postal code and warnings are configured."""
        entity_ids = await self._collect_entity_ids({
            "postCode": "3000",
            "weatherWarningsNumber": 1,
        })

        expected = {
            "swiss_weather.3000": "weather.weather_at_3000",
            "3000.time": "sensor.time_at_3000",
            "3000.temperature": "sensor.temperature_at_3000",
            "3000.warnings": "sensor.weather_warnings_at_3000",
            "3000.warning.0": "sensor.most_severe_weather_warning_at_3000",
            "3000.warning.level.0": "sensor.most_severe_weather_warning_level_at_3000",
        }
        self.assertEqual(entity_ids, expected)


if __name__ == "__main__":
    unittest.main()
