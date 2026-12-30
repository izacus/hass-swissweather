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
- **Language support:** Localized config flow, entity names, weather warning types and severity levels, pollen load classes, and upstream MeteoSwiss warning texts in **English, German, French, and Italian**, following your Home Assistant language setting.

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

## Example Dashboard Cards

Replace `8001` (postal code) and `pzh` (pollen station) with the entity IDs from your configuration. Both examples use the built-in Home Assistant `markdown` card and `state_translated()` so all labels follow your Home Assistant language.

### Weather Warning Card

Displays the most severe active warning as a color-coded alert box (with a `+N` suffix when multiple warnings are active) and hides itself when no warning is active:

```yaml
type: markdown
content: |
  {%- set warning = 'sensor.most_severe_weather_warning_at_8001' -%}
  {%- set level = 'sensor.most_severe_weather_warning_level_at_8001' -%}
  {%- set count = states('sensor.weather_warnings_at_8001') | int(0) -%}
  {%- set severity = state_attr(warning, 'level_numeric') | int(0) -%}
  {%- set alert_type = 'error' if severity >= 3 else ('warning' if severity == 2 else 'info') -%}
  {%- set extra = ' (+' ~ (count - 1) ~ ')' if count > 1 else '' -%}
  <ha-alert alert-type="{{ alert_type }}" title="{{ state_translated(warning) }} — {{ state_translated(level) }}{{ extra }}">
    {{ state_attr(warning, 'text') or '' }}
  </ha-alert>
visibility:
  - condition: state
    entity: sensor.most_severe_weather_warning_at_8001
    state_not: unavailable
```

### Pollen Levels Card

Displays active pollen types with their localized load class, severity color, and hourly concentration (`p/m³`):

```yaml
type: markdown
title: Pollen
content: |
  {%- set types = ['birch', 'grasses', 'alder', 'hazel', 'beech', 'ash', 'oak'] -%}
  {%- set ns = namespace(active=false) -%}
  {%- for pollen in types -%}
    {%- set level_id = 'sensor.pollen_' ~ pollen ~ '_level_at_8001_pzh' -%}
    {%- set count_id = 'sensor.pollen_' ~ pollen ~ '_at_8001_pzh' -%}
    {%- set level = states(level_id) -%}
    {%- if level not in ['unknown', 'unavailable', 'none'] -%}
      {%- set ns.active = true -%}
      {%- set alert_type = 'error' if level in ['strong', 'very_strong'] else ('warning' if level == 'medium' else 'info') -%}
  <ha-alert alert-type="{{ alert_type }}" title="{{ entity_name(count_id) }} — {{ state_translated(level_id) }}">
    {{ states(count_id) }} {{ state_attr(count_id, 'unit_of_measurement') }}
  </ha-alert>
  {% endif -%}
  {%- endfor -%}
  {%- if not ns.active -%}
  {{ state_translated('sensor.pollen_birch_level_at_8001_pzh') }}
  {%- endif -%}
```

## Example Automation

Forecasts are not exposed as entity attributes. Use the `weather.get_forecasts` action to read them in automations. This example sends a notification at 20:00 when more than 6 mm of rain is forecast for the next 24 hours:

```yaml
alias: Rain forecast notification
triggers:
  - trigger: time
    at: "20:00:00"
actions:
  - action: weather.get_forecasts
    target:
      entity_id: weather.weather_at_8001
    data:
      type: hourly
    response_variable: forecast
  - variables:
      rain_24h: >
        {{ forecast['weather.weather_at_8001'].forecast[:24]
           | map(attribute='precipitation', default=0) | map('float', 0) | sum | round(1) }}
  - condition: template
    value_template: "{{ rain_24h > 6 }}"
  - action: notify.notify
    data:
      message: "{{ rain_24h }} mm of rain forecast for the next 24 hours."
```

Use `type: daily` instead to get one entry per day.
