"""Pick the districts the dashboard offers, and calibrate each one.

Run once, offline, and commit the result (`data/districts.json`). Nothing here
runs at request time: geocoding and station matching happen now, so the page
never waits on a geocoder and never shows a number from a station it did not
name.

For each district:

1. Geocode the district with Open-Meteo's geocoder.
2. Take the nearest GHCN station that has daily TMIN for the recent winters,
   from NOAA's own station inventory (no guessing, no probing).
3. Build the same night features the benchmark uses, at that station's
   coordinates, and fit the same ridge model on the tuning winters.
4. Score it on the held-out winters, and keep the score. A district whose
   station is far away or whose history is thin keeps its honest numbers
   rather than being quietly dropped.

    python3 scripts/build_districts.py
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import evaluate                       # the same winter definition and split the benchmark uses
from frostline.config import FEATURES
from frostline.features import night_features, winter_of
from frostline.model import RidgeModel, mae, metrics

GHCN = os.path.join(ROOT, "data", "ghcnd")
START, END = "2019-10-01", "2025-06-30"
TUNE = tuple(sorted(evaluate.TUNE_WINTERS))
TEST = tuple(sorted(evaluate.TEST_WINTERS))
MAX_DISTANCE_KM = 150.0
MIN_HELD_OUT_COLD_NIGHTS = 4   # below this a score is noise, not a claim
HOURLY = ["temperature_2m", "dew_point_2m", "wind_speed_10m", "cloud_cover", "relative_humidity_2m"]

# The wheat belt, west to east. Names are the districts a person would say.
DISTRICTS = [
    ("Hisar", "Haryana"),
    ("Sirsa", "Haryana"),
    ("Karnal", "Haryana"),
    ("Rohtak", "Haryana"),
    ("Bathinda", "Punjab"),
    ("Ludhiana", "Punjab"),
    ("Amritsar", "Punjab"),
    ("Patiala", "Punjab"),
    ("Meerut", "Uttar Pradesh"),
    ("Aligarh", "Uttar Pradesh"),
    ("Bareilly", "Uttar Pradesh"),
    ("Gwalior", "Madhya Pradesh"),
    ("Ujjain", "Madhya Pradesh"),
    ("Indore", "Madhya Pradesh"),
]


def get_json(url: str, timeout: int = 120):
    req = urllib.request.Request(url, headers={"User-Agent": "frostline/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_stations() -> dict[str, dict]:
    out = {}
    with open(os.path.join(GHCN, "ghcnd-stations.txt")) as f:
        for line in f:
            if not line.startswith("IN"):
                continue
            out[line[0:11].strip()] = {
                "id": line[0:11].strip(),
                "lat": float(line[12:20]),
                "lon": float(line[21:30]),
                "name": line[41:71].strip(),
            }
    return out


def load_tmin_coverage() -> dict[str, tuple[int, int]]:
    """Station -> (first year, last year) with daily TMIN, from the inventory."""
    out = {}
    with open(os.path.join(GHCN, "ghcnd-inventory.txt")) as f:
        for line in f:
            if not line.startswith("IN"):
                continue
            if line[31:35].strip() != "TMIN":
                continue
            sid = line[0:11].strip()
            first, last = int(line[36:40]), int(line[41:45])
            if sid in out:
                first = min(first, out[sid][0])
                last = max(last, out[sid][1])
            out[sid] = (first, last)
    return out


def geocode(name: str, state: str) -> tuple[float, float] | None:
    q = urllib.parse.urlencode({"name": name, "count": 8, "countryCode": "IN", "language": "en"})
    data = get_json("https://geocoding-api.open-meteo.com/v1/search?" + q, timeout=30)
    results = data.get("results") or []
    for r in results:
        admin = (r.get("admin1") or "").lower()
        if state.lower().split()[0] in admin:
            return r["latitude"], r["longitude"]
    if results:
        return results[0]["latitude"], results[0]["longitude"]
    return None


def fetch_ghcn(station: str) -> dict[str, float]:
    url = ("https://www.ncei.noaa.gov/access/services/data/v1?dataset=daily-summaries"
           f"&stations={station}&startDate={START}&endDate={END}&dataTypes=TMIN&format=json")
    rows = get_json(url)
    out = {}
    for r in rows:
        raw = r.get("TMIN")
        if raw in (None, ""):
            continue
        out[r["DATE"]] = round(float(raw) / 10.0, 1)
    return out


def fetch_hourly(lat: float, lon: float) -> dict[datetime, dict[str, float]]:
    params = {"latitude": lat, "longitude": lon, "start_date": START, "end_date": END,
              "hourly": ",".join(HOURLY), "timezone": "Asia/Kolkata"}
    data = get_json("https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params))
    hours = data["hourly"]
    out = {}
    for i, t in enumerate(hours["time"]):
        out[datetime.fromisoformat(t)] = {k: float(hours[k][i]) for k in HOURLY if hours[k][i] is not None}
    return out


def build(district: str, state: str, stations: dict, coverage: dict) -> dict:
    loc = geocode(district, state)
    if not loc:
        return {"district": district, "state": state, "usable": False, "why": "could not geocode the district"}
    lat, lon = loc

    candidates = []
    for sid, (first, last) in coverage.items():
        if sid not in stations or last < 2024 or first > 2020:
            continue
        st = stations[sid]
        d = haversine_km(lat, lon, st["lat"], st["lon"])
        if d <= MAX_DISTANCE_KM:
            candidates.append((d, sid))
    if not candidates:
        return {"district": district, "state": state, "lat": lat, "lon": lon, "usable": False,
                "why": f"no GHCN station with TMIN history within {MAX_DISTANCE_KM:.0f} km"}
    distance, sid = min(candidates)
    st = stations[sid]

    tmin = fetch_ghcn(sid)
    hourly = fetch_hourly(st["lat"], st["lon"])
    rows = []
    for date_str, obs in sorted(tmin.items()):
        morning = datetime.fromisoformat(date_str).replace(hour=8, minute=0)
        feats = night_features(hourly, morning)
        if feats is None:
            continue
        feats["date"] = date_str
        feats["tmin_obs"] = obs
        rows.append(feats)

    # the benchmark counts only the winter months (November to February); a
    # district score has to use the same nights or the two numbers disagree
    rows = [r for r in rows if evaluate.in_winter(r)]
    tune = [r for r in rows if winter_of(r["date"]) in TUNE]
    test = [r for r in rows if winter_of(r["date"]) in TEST]
    if len(tune) < 200 or len(test) < 150:
        return {"district": district, "state": state, "lat": lat, "lon": lon, "usable": False,
                "station": st["name"], "station_id": sid, "distance_km": round(distance, 1),
                "why": f"too few nights at {st['name']} ({len(tune)} tuning, {len(test)} held out)"}

    model = RidgeModel(list(FEATURES), lam=1.0).fit(tune)
    bias = sum(r["tmin_fc"] - r["tmin_obs"] for r in tune) / len(tune)   # as evaluate.py does it
    rules = {
        "frostline": model.predict,
        "raw_forecast": lambda r: r["tmin_fc"],
        "bias_corrected": lambda r: r["tmin_fc"] - bias,
    }
    scored = {}
    for name, fn in rules.items():
        m = metrics(test, fn, 4.0)
        scored[name] = {"caught": m["tp"], "false_alarms": m["fp"],
                        "cold_nights": m["cold_nights"], "mae_c": round(mae(test, fn), 2)}
    if scored["frostline"]["cold_nights"] < MIN_HELD_OUT_COLD_NIGHTS:
        return {"district": district, "state": state, "lat": lat, "lon": lon, "usable": False,
                "station": st["name"].title(), "station_id": sid, "distance_km": round(distance, 1),
                "why": (f"{st['name'].title()} saw only {scored['frostline']['cold_nights']} cold nights in the "
                        f"held-out winters, too few to claim a score")}

    return {
        "district": district,
        "state": state,
        "lat": round(lat, 3),
        "lon": round(lon, 3),
        "usable": True,
        "station": st["name"].title(),
        "station_id": sid,
        "distance_km": round(distance, 1),
        "station_years": f"{coverage[sid][0]}-{coverage[sid][1]}",
        "model": {"features": model.features, "weights": model.weights,
                  "mean": model.mean, "scale": model.scale},
        "benchmark": {"held_out_nights": len(test),
                      "cold_nights": scored["frostline"]["cold_nights"], **scored},
    }


def main() -> int:
    stations = load_stations()
    coverage = load_tmin_coverage()
    print(f"{len(stations)} Indian stations, {len(coverage)} with TMIN history")
    out = []
    for district, state in DISTRICTS:
        try:
            row = build(district, state, stations, coverage)
        except Exception as exc:                      # a district that fails is reported, not hidden
            row = {"district": district, "state": state, "usable": False, "why": f"failed: {exc}"}
        flag = "ok " if row.get("usable") else "no "
        extra = (f"{row.get('station')} {row.get('distance_km')} km, "
                 f"{row['benchmark']['frostline']['caught']}/{row['benchmark']['cold_nights']} caught, "
                 f"mae {row['benchmark']['frostline']['mae_c']}"
                 if row.get("usable") else row.get("why", ""))
        print(f"  {flag}{district}, {state}: {extra}")
        out.append(row)
        time.sleep(4)      # Open-Meteo's archive API rate-limits bursts
    path = os.path.join(ROOT, "data", "districts.json")
    with open(path, "w") as f:
        json.dump({"source": "scripts/build_districts.py", "districts": out}, f, indent=2)
        f.write("\n")
    print(f"wrote {os.path.relpath(path, ROOT)}: {sum(1 for r in out if r.get('usable'))} usable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
