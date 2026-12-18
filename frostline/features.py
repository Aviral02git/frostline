"""Turn hourly weather into one row per night.

A "night" is the window a farmer actually worries about: 18:00 on the evening
before through 08:00 on the morning of the label date. The label for that
night comes from the observed station minimum for the morning date, which is
never used as an input.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta

HOURS = ("temperature_2m", "dew_point_2m", "wind_speed_10m", "cloud_cover", "relative_humidity_2m")


def load_hourly(path: str = "data/openmeteo_hourly.csv") -> dict[datetime, dict[str, float]]:
    out: dict[datetime, dict[str, float]] = {}
    with open(path) as f:
        for row in csv.DictReader(f):
            t = datetime.fromisoformat(row["time"])
            out[t] = {k: float(row[k]) for k in HOURS if row[k] not in ("", None)}
    return out


def load_tmin(path: str = "data/ghcn_tmin.csv") -> dict[str, float]:
    out: dict[str, float] = {}
    with open(path) as f:
        for row in csv.DictReader(f):
            out[row["date"]] = float(row["tmin_c"])
    return out


def night_features(hourly: dict[datetime, dict[str, float]], morning: datetime) -> dict[str, float] | None:
    """Features available for the night that ends on `morning` at 08:00."""
    start = morning - timedelta(hours=14)  # 18:00 the evening before
    window = []
    t = start
    while t <= morning.replace(hour=8, minute=0):
        if t in hourly:
            window.append(hourly[t])
        t += timedelta(hours=1)
    if len(window) < 12:
        return None
    temps = [h["temperature_2m"] for h in window]
    dews = [h["dew_point_2m"] for h in window]
    return {
        "tmin_fc": min(temps),
        "tdmin_fc": min(dews),
        "wind_mean": sum(h["wind_speed_10m"] for h in window) / len(window),
        "cloud_mean": sum(h["cloud_cover"] for h in window) / len(window),
        "rh_mean": sum(h["relative_humidity_2m"] for h in window) / len(window),
        "t18": hourly.get(start, window[0])["temperature_2m"],
        "drop": hourly.get(start, window[0])["temperature_2m"] - min(temps),
        "hours_le4": sum(1 for x in temps if x <= 4.0),
        "td_gap": min(temps) - min(dews),
    }


def build_nights(hourly_path: str = "data/openmeteo_hourly.csv",
                 tmin_path: str = "data/ghcn_tmin.csv") -> list[dict]:
    hourly = load_hourly(hourly_path)
    tmin = load_tmin(tmin_path)
    rows: list[dict] = []
    for date_str, obs in sorted(tmin.items()):
        # the morning the label belongs to: the 08:00 reading of that date
        morning = datetime.fromisoformat(date_str).replace(hour=8, minute=0)
        feats = night_features(hourly, morning)
        if feats is None:
            continue
        feats["date"] = date_str
        feats["tmin_obs"] = obs
        rows.append(feats)
    return rows


def winter_of(date_str: str) -> str:
    """The winter a date belongs to: 2023-11-15 -> '2023-24'."""
    d = datetime.fromisoformat(date_str)
    year = d.year if d.month >= 8 else d.year - 1
    return f"{year}-{(year + 1) % 100:02d}"


def write_csv(rows: list[dict], path: str = "data/nights.csv") -> None:
    if not rows:
        return
    keys = list(rows[0].keys())
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    rows = build_nights()
    write_csv(rows)
    winters = {}
    for r in rows:
        w = winter_of(r["date"])
        winters.setdefault(w, [0, 0])
        winters[w][0] += 1
        winters[w][1] += int(r["tmin_obs"] <= 2.0)
    print("nights", len(rows))
    for w, (n, pos) in sorted(winters.items()):
        print(f"  {w}: {n} nights, {pos} at or below 2.0C observed")
