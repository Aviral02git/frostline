"""Everything the tool needs to know about the place it is watching."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Site:
    name: str
    lat: float
    lon: float
    station: str          # GHCN station used for calibration and for the benchmark labels
    station_name: str
    threshold_c: float = 4.0   # a frost-risk night: observed minimum at or below this


DEFAULT_SITE = Site(
    name="Hissar, Haryana",
    lat=29.167,
    lon=75.733,
    station="IN006031000",
    station_name="Hissar",
    threshold_c=4.0,
)

# The features the model uses. Every one of them is a number a forecast gives
# you the evening before; none of them is an observation of the night itself.
FEATURES = [
    "tmin_fc",      # forecast minimum temperature through the night
    "tdmin_fc",     # forecast minimum dew point: how much moisture the air can lose
    "wind_mean",    # wind mixes the surface air; calm nights run colder
    "cloud_mean",   # clear skies radiate heat away; cloudy nights stay warm
    "rh_mean",      # humidity through the night
    "drop",         # how far the temperature is forecast to fall after 18:00
]

WATCH_MARGIN_C = 1.5   # predicted this close above the threshold: a watch, not a warning
