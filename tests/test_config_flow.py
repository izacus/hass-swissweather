"""Tests for station handling in the config flow."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from custom_components.swissweather.config_flow import (
    GROUP_STATIONS_SECTION,
    ConfigFlow,
    WeatherStation,
    get_reporting_stations,
    merge_reconfigure_input,
    validate_group_stations,
    validate_main_station,
)
from custom_components.swissweather.meteo import MeteoClient
from tests.test_meteo import FIXTURES_DIR, make_mock_aiohttp_response

STATION_LIST = """Station;Abbr.;Station type;Station height m a. sea level;Latitude;Longitude;Canton;Measurements
Zürich / Fluntern;SMA;Weather station;556;47.377925;8.565742;ZH;Temperature, Humidity, Dew point, Precipitation, Pressure, Wind, Global radiation, Sunshine
Zürich / Kloten;KLO;Weather station;426;47.479558;8.536079;ZH;Wind, Pressure
Zürich / Affoltern;REH;Precipitation station;444;47.427705;8.517891;ZH;Precipitation
"""


class TestMergeReconfigureInput(unittest.TestCase):
    """Test how reconfigure input is stored in the entry data."""

    def test_section_is_flattened(self):
        """Test group stations from the section end up as top-level keys."""
        data = merge_reconfigure_input(
            {"postCode": "8001", "stationCode": "SMA"},
            {"stationCode": "SMA", GROUP_STATIONS_SECTION: {"windStationCode": "KLO"}})
        self.assertEqual(data, {"postCode": "8001", "stationCode": "SMA", "windStationCode": "KLO"})

    def test_cleared_station_is_removed(self):
        """Test a group station missing from the section is removed from the data."""
        data = merge_reconfigure_input(
            {"postCode": "8001", "stationCode": "SMA", "windStationCode": "KLO", "pressureStationCode": "KLO"},
            {"stationCode": "SMA", GROUP_STATIONS_SECTION: {"pressureStationCode": "KLO"}})
        self.assertEqual(data, {"postCode": "8001", "stationCode": "SMA", "pressureStationCode": "KLO"})

    def test_cleared_main_and_pollen_stations_are_removed(self):
        """Test clearing main weather station or pollen station removes them from entry data."""
        data = merge_reconfigure_input(
            {"postCode": "8001", "stationCode": "SMA", "pollenStationCode": "PZH"},
            {"weatherWarningsNumber": 2.0, GROUP_STATIONS_SECTION: {}})
        self.assertEqual(data, {"postCode": "8001", "weatherWarningsNumber": 2})
        self.assertIsInstance(data["weatherWarningsNumber"], int)

    def test_clearing_main_station_drops_group_stations(self):
        """Test clearing the main station also drops group station overrides."""
        data = merge_reconfigure_input(
            {"postCode": "8001", "stationCode": "SMA", "windStationCode": "KLO"},
            {"weatherWarningsNumber": 1, GROUP_STATIONS_SECTION: {"windStationCode": "KLO"}},
        )
        self.assertEqual(data, {"postCode": "8001", "weatherWarningsNumber": 1})


class TestStationOptions(unittest.IsolatedAsyncioTestCase):
    """Test loading and filtering of the station list."""

    async def asyncSetUp(self):
        self.flow = ConfigFlow()
        self.flow.hass = MagicMock()
        self.flow.hass.config.latitude = None
        self.flow.hass.config.longitude = None
        session = MagicMock()
        session.get.return_value = make_mock_aiohttp_response(text=STATION_LIST)
        with patch("custom_components.swissweather.config_flow.async_get_clientsession", return_value=session):
            self.stations = await self.flow.async_load_station_list()

    def test_precipitation_stations_are_skipped(self):
        """Test only stations reporting current data are loaded."""
        self.assertEqual([station.code for station in self.stations], ["SMA", "KLO"])
        self.assertEqual(self.stations[1].measurements, ["Wind", "Pressure"])

    def test_options_filtered_by_measurement(self):
        """Test dropdowns only list stations measuring that group."""
        def codes(measurement):
            return [option["value"] for option in self.flow._get_weather_station_options(self.stations, measurement)]
        self.assertEqual(codes("Temperature"), ["SMA"])
        self.assertEqual(codes("Wind"), ["SMA", "KLO"])
        self.assertEqual(codes("Sunshine"), ["SMA"])

    def test_group_options_use_names(self):
        """Test the searchable pickers get station names as values."""
        options = self.flow._get_weather_station_options(self.stations, "Wind", use_names=True)
        self.assertEqual([option["value"] for option in options], ["Zürich / Fluntern", "Zürich / Kloten"])

    async def test_empty_numeric_fields_do_not_drop_station_list(self):
        """Test empty or dash numeric CSV cells do not discard the station list."""
        csv_with_empty = (
            "Station;Abbr.;Station type;Station height m a. sea level;Latitude;Longitude;Canton;Measurements\n"
            "Zürich / Fluntern;SMA;Weather station;-;;;ZH;Temperature\n"
        )
        session = MagicMock()
        session.get.return_value = make_mock_aiohttp_response(text=csv_with_empty)
        with patch("custom_components.swissweather.config_flow.async_get_clientsession", return_value=session):
            stations = await self.flow.async_load_station_list()
        self.assertEqual(len(stations), 1)
        self.assertIsNone(stations[0].altitude)
        self.assertIsNone(stations[0].lat)
        self.assertIsNone(stations[0].lng)

    async def test_http_error_returns_empty_station_list(self):
        """Test non-200 HTTP response returns an empty station list."""
        session = MagicMock()
        session.get.return_value = make_mock_aiohttp_response(status=503, text="Service Unavailable")
        with patch("custom_components.swissweather.config_flow.async_get_clientsession", return_value=session):
            stations = await self.flow.async_load_station_list()
        self.assertEqual(stations, [])


class TestGroupStationsAgainstCurrentData(unittest.IsolatedAsyncioTestCase):
    """Test that group stations are offered and accepted only if they report values."""

    STATIONS = [
        WeatherStation("Zürich / Fluntern", "SMA", 556, 47.38, 8.57, "ZH", ["Temperature", "Precipitation", "Wind"]),
        WeatherStation("Jungfraujoch", "JUN", 3571, 46.55, 7.98, "BE", ["Temperature", "Precipitation", "Wind"]),
    ]

    async def asyncSetUp(self):
        session = MagicMock()
        session.get.return_value = make_mock_aiohttp_response(
            text=(FIXTURES_DIR / "vqha80_sample.csv").read_text(encoding="utf-8"))
        self.current_weather = await MeteoClient(session).async_get_current_weather_for_all_stations()

    def test_reporting_stations(self):
        """Test only stations with a current value for the group are offered (JUN has no precipitation)."""
        def codes(group):
            return [station.code for station in get_reporting_stations(self.STATIONS, self.current_weather, group)]
        self.assertEqual(codes("wind"), ["SMA", "JUN"])
        self.assertEqual(codes("precipitation"), ["SMA"])
        self.assertEqual(len(get_reporting_stations(self.STATIONS, None, "precipitation")), 2)

    def test_name_or_code_is_saved_as_code(self):
        """Test picked names and typed codes or names are stored as station codes."""
        data = {"stationCode": "SMA", "windStationCode": "Jungfraujoch", "temperatureStationCode": " jun "}
        self.assertEqual(validate_group_stations(data, self.STATIONS, self.current_weather), ({}, {}))
        self.assertEqual(data, {"stationCode": "SMA", "windStationCode": "JUN", "temperatureStationCode": "JUN"})

    def test_no_group_stations(self):
        """Test entries without group stations don't need current data."""
        self.assertEqual(validate_group_stations({"stationCode": "SMA"}, self.STATIONS, None), ({}, {}))

    def test_unknown_station_is_rejected(self):
        """Test typed text that is neither a station code nor a name is rejected."""
        self.assertEqual(validate_group_stations({"windStationCode": "Kloten"}, self.STATIONS, self.current_weather),
                         ({"base": "unknown_station"}, {"station": "Kloten"}))

    def test_station_without_values_is_rejected(self):
        """Test a typed station without values for the group is rejected."""
        self.assertEqual(validate_group_stations({"precipitationStationCode": "JUN"}, self.STATIONS, self.current_weather),
                         ({"base": "no_group_values"}, {"station": "Jungfraujoch", "group": "precipitation"}))

    def test_missing_current_data(self):
        """Test group stations can't be checked without current data."""
        self.assertEqual(validate_group_stations({"windStationCode": "SMA"}, self.STATIONS, None),
                         ({"base": "cannot_connect"}, {}))


class TestMainStation(unittest.TestCase):
    """Test how the main station from the searchable picker is stored."""

    STATIONS = TestGroupStationsAgainstCurrentData.STATIONS + [
        WeatherStation("Zürich / Kloten", "KLO", 426, 47.48, 8.54, "ZH", ["Wind", "Pressure"]),
    ]

    def test_name_or_code_is_saved_as_code(self):
        """Test a picked name or a typed code is stored as station code."""
        for value in ("Zürich / Fluntern", " sma "):
            data = {"postCode": "8001", "stationCode": value}
            self.assertEqual(validate_main_station(data, self.STATIONS), ({}, {}))
            self.assertEqual(data, {"postCode": "8001", "stationCode": "SMA"})

    def test_no_main_station(self):
        """Test entries without a main station are accepted."""
        self.assertEqual(validate_main_station({"postCode": "8001"}, self.STATIONS), ({}, {}))

    def test_unknown_station_is_rejected(self):
        """Test typed text that is not a station offered in the picker is rejected (KLO has no temperature)."""
        for value in ("Fluntern", "KLO"):
            self.assertEqual(validate_main_station({"stationCode": value}, self.STATIONS),
                             ({"base": "unknown_station"}, {"station": value}))

    def test_missing_station_list(self):
        """Test a typed code is kept when the station list can't be loaded."""
        data = {"stationCode": "SMA"}
        self.assertEqual(validate_main_station(data, []), ({}, {}))
        self.assertEqual(data, {"stationCode": "SMA"})


class TestReconfigureForm(unittest.IsolatedAsyncioTestCase):
    """Test the reconfigure form itself."""

    async def test_accepts_entry_without_pollen_station(self):
        """Test the form validates when no pollen station is chosen."""
        vqha80 = (FIXTURES_DIR / "vqha80_sample.csv").read_text(encoding="utf-8")
        session = MagicMock()
        session.get.side_effect = lambda url, **kwargs: make_mock_aiohttp_response(
            text=vqha80 if "VQHA80" in url else STATION_LIST)
        flow = ConfigFlow()
        flow.hass = MagicMock()
        flow.hass.config.latitude = None
        flow.hass.config.longitude = None
        flow._get_reconfigure_entry = MagicMock(return_value=MagicMock(data={"postCode": "8001", "stationCode": "SMA"}))
        flow._get_pollen_station_options = AsyncMock(return_value=[])
        with patch("custom_components.swissweather.config_flow.async_get_clientsession", return_value=session):
            result = await flow.async_step_reconfigure()
        user_input = {"stationCode": "SMA", "weatherWarningsNumber": 1, GROUP_STATIONS_SECTION: {}}
        self.assertEqual(result["data_schema"](user_input), {**user_input, "weatherWarningsNumber": 1.0})

    async def test_reconfigure_updates_entry_title(self):
        """Test reconfiguring updates the config entry title to match the new stations."""
        vqha80 = (FIXTURES_DIR / "vqha80_sample.csv").read_text(encoding="utf-8")
        session = MagicMock()
        session.get.side_effect = lambda url, **kwargs: make_mock_aiohttp_response(
            text=vqha80 if "VQHA80" in url else STATION_LIST)
        flow = ConfigFlow()
        flow.hass = MagicMock()
        flow.hass.config.latitude = None
        flow.hass.config.longitude = None
        entry = MagicMock(data={"postCode": "8001", "stationCode": "SMA", "pollenStationCode": "PZH"})
        flow._get_reconfigure_entry = MagicMock(return_value=entry)
        flow.async_update_reload_and_abort = MagicMock(return_value={"type": "abort", "reason": "reconfigure_successful"})
        with patch("custom_components.swissweather.config_flow.async_get_clientsession", return_value=session):
            await flow.async_step_reconfigure({"weatherWarningsNumber": 1, GROUP_STATIONS_SECTION: {}})
        flow.async_update_reload_and_abort.assert_called_once_with(
            entry,
            title="Weather at 8001 / No Station / No pollen station",
            data={"postCode": "8001", "weatherWarningsNumber": 1},
        )

    async def test_reconfigure_fetches_sources_concurrently(self):
        """Test opening reconfigure fetches station list, current weather, and pollen stations in parallel."""
        flow = ConfigFlow()
        flow.hass = MagicMock()
        flow.hass.config.latitude = None
        flow.hass.config.longitude = None
        flow._get_reconfigure_entry = MagicMock(return_value=MagicMock(data={"postCode": "8001", "stationCode": "SMA"}))

        started = [asyncio.Event(), asyncio.Event(), asyncio.Event()]

        async def wait_all(index, result):
            started[index].set()
            await asyncio.wait_for(asyncio.gather(*(e.wait() for e in started)), timeout=1)
            return result

        async def load_stations():
            return await wait_all(0, [])

        async def load_weather():
            return await wait_all(1, None)

        async def load_pollen():
            return await wait_all(2, [])

        flow.async_load_station_list = AsyncMock(side_effect=load_stations)
        flow._async_load_current_weather = AsyncMock(side_effect=load_weather)
        flow._get_pollen_station_options = AsyncMock(side_effect=load_pollen)

        result = await flow.async_step_reconfigure()
        self.assertEqual(result["step_id"], "reconfigure")

    async def test_reconfigure_submit_without_group_stations_skips_current_weather(self):
        """Test submitting reconfigure without group stations does not fetch VQHA80."""
        flow = ConfigFlow()
        flow.hass = MagicMock()
        entry = MagicMock(data={"postCode": "8001", "stationCode": "SMA"})
        flow._get_reconfigure_entry = MagicMock(return_value=entry)
        flow.async_load_station_list = AsyncMock(return_value=[])
        flow._async_load_current_weather = AsyncMock()
        flow.async_update_reload_and_abort = MagicMock(return_value={"type": "abort", "reason": "reconfigure_successful"})

        await flow.async_step_reconfigure({"weatherWarningsNumber": 1, GROUP_STATIONS_SECTION: {}})

        flow._async_load_current_weather.assert_not_called()
        flow.async_update_reload_and_abort.assert_called_once()


class TestUserStep(unittest.IsolatedAsyncioTestCase):
    """Test the main station in the initial step."""

    async def asyncSetUp(self):
        session = MagicMock()
        session.get.side_effect = lambda url, **kwargs: make_mock_aiohttp_response(text=STATION_LIST)
        self.flow = ConfigFlow()
        self.flow.hass = MagicMock()
        self.flow.hass.config.latitude = None
        self.flow.hass.config.longitude = None
        self.flow._get_pollen_station_options = AsyncMock(return_value=[])
        self.flow._async_abort_entries_match = MagicMock()
        self.flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})
        patcher = patch("custom_components.swissweather.config_flow.async_get_clientsession", return_value=session)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_picked_name_is_saved_as_code(self):
        """Test the entry is created with the code of the picked station."""
        await self.flow.async_step_user({"postCode": "8001", "stationCode": "Zürich / Fluntern", "weatherWarningsNumber": 1})
        self.assertEqual(self.flow.async_create_entry.call_args.kwargs["data"]["stationCode"], "SMA")

    async def test_unknown_station_shows_error(self):
        """Test the form is shown again for an unknown station."""
        result = await self.flow.async_step_user({"postCode": "8001", "stationCode": "Fluntern", "weatherWarningsNumber": 1})
        self.flow.async_create_entry.assert_not_called()
        self.assertEqual(result["errors"], {"base": "unknown_station"})
        self.assertEqual(result["description_placeholders"], {"station": "Fluntern"})

    async def test_non_numeric_post_code_shows_error(self):
        """Test a non-numeric postal code is rejected."""
        result = await self.flow.async_step_user({"postCode": "Zurich", "weatherWarningsNumber": 1})
        self.flow.async_create_entry.assert_not_called()
        self.assertEqual(result["errors"], {"postCode": "invalid_post_code"})

    async def test_empty_optional_stations_are_dropped(self):
        """Test empty or whitespace optional station codes are not stored in entry data."""
        await self.flow.async_step_user(
            {"postCode": "8001", "stationCode": "   ", "pollenStationCode": "", "weatherWarningsNumber": 1}
        )
        self.assertEqual(
            self.flow.async_create_entry.call_args.kwargs["data"],
            {"postCode": "8001", "weatherWarningsNumber": 1},
        )
