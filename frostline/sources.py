"""Where tonight's weather comes from."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime

from .config import Site

HOURLY_FIELDS = ["temperature_2m", "dew_point_2m", "wind_speed_10m", "cloud_cover", "relative_humidity_2m"]


def fetch_forecast(site: Site, days: int = 7, timeout: int = 20) -> list[dict]:
    """Open-Meteo forecast for the site, hourly, local time."""
    params = {
        "latitude": site.lat,
        "longitude": site.lon,
        "hourly": ",".join(HOURLY_FIELDS),
        "timezone": "Asia/Kolkata",
        "forecast_days": days,
        "past_days": 1,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "frostline/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    hours = data["hourly"]
    out = []
    for i, t in enumerate(hours["time"]):
        out.append({"time": t, **{k: hours[k][i] for k in HOURLY_FIELDS}})
    return out


def to_hourly_map(rows: list[dict]) -> dict[datetime, dict[str, float]]:
    out: dict[datetime, dict[str, float]] = {}
    for row in rows:
        t = datetime.fromisoformat(row["time"])
        out[t] = {k: float(row[k]) for k in HOURLY_FIELDS if row.get(k) is not None}
    return out


def load_replay(path: str) -> tuple[list[dict], dict]:
    """A recorded stretch of hours used for the offline demo."""
    with open(path) as f:
        data = json.load(f)
    meta = {"label": data.get("label", "recorded hours"), "night": data.get("night")}
    return data["hours"], meta
