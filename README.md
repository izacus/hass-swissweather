<p align="center">
  <img src="custom_components/swissweather/brand/icon.png" alt="Swiss Weather" width="128" />
</p>

<h1 align="center">Swiss Weather (MeteoSwiss) for Home Assistant</h1>

Home Assistant custom integration for [MeteoSwiss](https://www.meteoschweiz.admin.ch/#tab=forecast-map) weather measurements, forecasts, warnings, and pollen data.

## Features

- **Current weather measurements** (from MeteoSwiss automated weather stations):
  - Temperature, relative humidity, and dew point
  - Precipitation
  - Sunshine duration and global radiation
  - Wind speed, wind direction, and 1s peak gusts
  - Air pressure (station, QFF, and QNH)
- **Per-group station overrides:** Optionally pull individual measurement groups (temperature, precipitation, wind, pressure, sunshine) from different stations via the Reconfigure flow when your nearest station does not measure everything.
- **Hourly and daily forecasts:** 8-day daily forecast and hourly forecast (including precipitation, wind, and sunshine) for any Swiss postal code.
- **Weather warnings:** Warning count sensor plus configurable per-warning type and severity sensors with details, validity times, and links.
- **Pollen data:** Hourly pollen concentrations (`p/m³`) and official MeteoSwiss load classes for birch, grasses, alder, hazel, beech, ash, and oak.
- **Language support:** Localized config flow, entity names, pollen load classes, and upstream MeteoSwiss warning texts in **English, German, French, and Italian**, following your Home Assistant language setting.

## Requirements

- Home Assistant **2026.10.0** or newer.

## Installation

[![Open your Home Assistant instance and open a repository inside the Home Assistant Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=izacus&repository=hass-swissweather&category=integration)

### With Home Assistant Marketplace

1. Go to **Settings > Marketplace** in Home Assistant (or click the button above).
2. Search for **Swiss Weather** and select it. (If it does not appear, add `https://github.com/izacus/hass-swissweather` as a custom repository of category **Integration**.)
3. Click **Download**.
4. Restart Home Assistant.

## Configuration

Go to **Settings > Devices & services > Add integration** and search for **Swiss Weather**:

- **Postal code for forecast data:** Swiss postal code used for forecasts and weather warnings (e.g. `8001` for Zurich).
- **Weather station for current weather state (optional):** Automated measurement station for current weather values, sorted by distance to your Home Assistant location. Pick a station at a similar altitude (for example, Fluntern or Kloten rather than Uetliberg for Zurich). If omitted, only temperature and timestamp are populated from the forecast.
- **Pollen measuring station (optional):** Station for hourly pollen counts and load levels.
- **Number of weather warnings to show as separate entities:** Number of separate warning/level sensor pairs to create (default `1`, for the most severe active warning; up to `10`).

### Reconfiguring

Open the integration entry and select **Reconfigure** to change or clear the weather station, pollen station, warning count, or to configure **Measurements from other stations** (per-group station overrides).

## Example Weather Warning Card

Example [Mushroom](https://github.com/piitaya/lovelace-mushroom) template card displaying the most severe active warning with a badge when multiple warnings are active:

```yaml
type: custom:mushroom-template-card
entity: sensor.most_severe_weather_warning_at_8000
icon: mdi:alert
primary: "{{ states('sensor.most_severe_weather_warning_at_8000') }} - {{ states('sensor.most_severe_weather_warning_level_at_8000') }}"
secondary: "{{ state_attr('sensor.most_severe_weather_warning_at_8000', 'text') }}"
color: >
  {{ state_attr('sensor.most_severe_weather_warning_level_at_8000', 'icon_color') }}
badge_color: red
badge_icon: |
  {% set number_of_warnings = states('sensor.weather_warnings_at_8000') | int(0) %}
  {% if number_of_warnings > 9 %}
    mdi:numeric-9-plus
  {% elif number_of_warnings > 1 %}
    mdi:numeric-{{ number_of_warnings }}
  {% endif %}
multiline_secondary: true
tap_action:
  action: more-info
visibility:
  - condition: state
    entity: sensor.most_severe_weather_warning_at_8000
    state_not: unavailable
```
