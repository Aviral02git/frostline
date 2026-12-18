"""Download the two independent data sources FrostLine is built on.

* Observed daily minimum temperature: NOAA GHCN-Daily, station IN022021900
  (Hissar, Haryana). This is the label source and it is never an input.
* Hourly weather: Open-Meteo historical archive (ERA5 reanalysis) at the
  station's own coordinates, so features and labels describe the same place.

Run: python3 fetch_data.py
Writes data/ghcn_tmin.csv and data/openmeteo_hourly.csv
"""
import csv
import json
import os
import urllib.parse
import urllib.request

STATION = "IN006031000"
LAT, LON = 29.167, 75.733
START, END = "2019-10-01", "2025-06-30"
HOURLY = HOURLY_FIELDS = ["temperature_2m", "dew_point_2m", "wind_speed_10m", "cloud_cover", "relative_humidity_2m"]


def fetch_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "frostline-benchmark/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def fetch_ghcn() -> None:
    os.makedirs("data", exist_ok=True)
    url = ("https://www.ncei.noaa.gov/access/services/data/v1?dataset=daily-summaries"
           f"&stations={STATION}&startDate={START}&endDate={END}&dataTypes=TMIN&format=json")
    rows = fetch_json(url)
    with open("data/ghcn_tmin.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "tmin_c"])
        for r in rows:
            raw = r.get("TMIN")
            if raw in (None, ""):
                continue
            w.writerow([r["DATE"], round(float(raw) / 10.0, 1)])
    print("ghcn rows", len(rows))


def fetch_openmeteo() -> None:
    os.makedirs("data", exist_ok=True)
    params = {
        "latitude": LAT, "longitude": LON,
        "start_date": START, "end_date": END,
        "hourly": ",".join(HOURLY),
        "timezone": "Asia/Kolkata",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params)
    data = fetch_json(url)
    hours = data["hourly"]
    with open("data/openmeteo_hourly.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time"] + HOURLY)
        for i, t in enumerate(hours["time"]):
            w.writerow([t] + [hours[k][i] for k in HOURLY])
    print("openmeteo hours", len(hours["time"]))


REPLAY_NIGHT = "2024-12-17"   # a real held-out night the forecast got badly wrong


def build_replay(night: str = REPLAY_NIGHT) -> None:
    """Cut a few days of the downloaded archive around one real night.

    The demo replays this night so the tool can be shown warning correctly on a
    night when the raw forecast said there was nothing to worry about. Nothing
    is invented: these are the same hours the benchmark uses.
    """
    from datetime import date, timedelta
    import csv as _csv

    d = date.fromisoformat(night)
    lo = (d - timedelta(days=2)).isoformat()
    hi = (d + timedelta(days=3)).isoformat()
    rows = []
    with open("data/openmeteo_hourly.csv") as f:
        for row in _csv.DictReader(f):
            if lo <= row["time"][:10] <= hi:
                rows.append({"time": row["time"],
                             **{k: (float(row[k]) if row[k] not in ("", None) else None)
                                for k in HOURLY_FIELDS}})
    with open("data/replay_night.json", "w") as f:
        json.dump({
            "label": f"replay of {night}, a real night from the held-out winter 2024-25",
            "night": night,
            "hours": rows,
        }, f)
    print("replay hours", len(rows))
