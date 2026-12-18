"""The districts the dashboard offers, each with its own calibrated model.

`data/districts.json` is built once by `scripts/build_districts.py` and
committed: the coordinates, the GHCN station each district is calibrated to,
how far that station is, the fitted coefficients, and the score on the winters
the model never saw. Nothing here geocodes or trains at request time.

A district whose station is too far away, or whose held-out winters hold too
few cold nights to say anything, is in the file with `usable: false` and the
reason. The page does not offer those, and says why if asked.
"""
from __future__ import annotations

import json
import os

from .advisory import build as build_advisory
from .config import Site
from .decision import decide
from .features import night_features
from .model import RidgeModel
from .notify import example as sms_example, sms_body
from .service import outlook
from .sources import fetch_forecast, to_hourly_map

PATH = os.environ.get("DISTRICTS_PATH", "data/districts.json")


def load(path: str | None = None) -> list[dict]:
    with open(path or PATH) as f:
        return json.load(f)["districts"]


def site_of(d: dict) -> Site:
    return Site(name=f"{d['district']}, {d['state']}", lat=d["lat"], lon=d["lon"],
                station=d["station_id"], station_name=d["station"])


def model_of(d: dict) -> RidgeModel:
    m = d["model"]
    return RidgeModel(m["features"], m["weights"], m["mean"], m["scale"])


def tonight(d: dict, now, days: int = 5) -> dict:
    """Tonight and the next nights for one district, from the live forecast."""
    site = site_of(d)
    rows = fetch_forecast(site, days=days + 1)
    hourly = to_hourly_map(rows)
    nights = outlook(hourly, site, model_of(d), nights=days, start=now)
    if not nights:
        raise RuntimeError("no usable forecast hours")
    first = nights[0]
    decision = decide(first["night"], first["predicted_min_c"], first["forecast_min_c"],
                      site.threshold_c, first["features"])
    advisory = build_advisory(decision, site.name)
    sms = {"tonight": sms_body(decision, d["district"])}
    if decision.level != "warning":
        # a warm night still has to show the product, so carry the wording the
        # tool would have sent on a real warning night
        sms["example"] = sms_example(d["district"])
    return {
        "district": d["district"],
        "state": d["state"],
        "station": d["station"],
        "station_id": d["station_id"],
        "distance_km": d["distance_km"],
        "station_years": d.get("station_years"),
        "benchmark": d.get("benchmark"),
        "tonight": {
            "night": decision.night,
            "level": decision.level,
            "predicted_min_c": decision.predicted_min_c,
            "forecast_min_c": decision.forecast_min_c,
            "threshold_c": decision.threshold_c,
            "margin_c": decision.margin_c,
            "reasons": decision.reasons,
            "advisory": advisory,
        },
        "sms": sms,
        "outlook": nights,
    }


def all_tonight(now, days: int = 5) -> list[dict]:
    """Every usable district. One district failing does not sink the run."""
    out = []
    for d in load():
        if not d.get("usable"):
            continue
        try:
            out.append(tonight(d, now, days=days))
        except Exception as exc:                      # keep the rest, report the gap
            out.append({"district": d["district"], "state": d["state"],
                        "error": str(exc)})
    return out
