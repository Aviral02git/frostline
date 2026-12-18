"""The decision. It happens here, in code, and it is boring on purpose.

The model predicts a number; this module turns that number into one of three
states against a fixed threshold, and lists the reasons in the order a farmer
would check them. Nothing about the wording of the advisory can change the
decision.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

from .config import WATCH_MARGIN_C

LEVELS = ("clear", "watch", "warning")


@dataclass
class Decision:
    night: str
    predicted_min_c: float
    forecast_min_c: float
    threshold_c: float
    level: str
    margin_c: float
    reasons: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def decide(night: str, predicted_min_c: float, forecast_min_c: float,
           threshold_c: float, features: dict) -> Decision:
    margin = round(predicted_min_c - threshold_c, 2)
    if predicted_min_c <= threshold_c:
        level = "warning"
    elif predicted_min_c <= threshold_c + WATCH_MARGIN_C:
        level = "watch"
    else:
        level = "clear"

    reasons = []
    if features.get("cloud_mean", 100) < 30:
        reasons.append("clear sky through the night, so the ground loses heat fast")
    if features.get("wind_mean", 99) < 6:
        reasons.append("almost no wind, so cold air settles on the field")
    if features.get("td_gap", 99) < 3:
        reasons.append("the air is already close to its dew point, so it cannot hold much more cold")
    if features.get("drop", 0) > 6:
        reasons.append(f"the temperature is forecast to fall about {features['drop']:.0f} C after 6 pm")
    if not reasons:
        reasons.append("wind and cloud are keeping the night warmer than the forecast number suggests")

    return Decision(
        night=night,
        predicted_min_c=round(predicted_min_c, 1),
        forecast_min_c=round(forecast_min_c, 1),
        threshold_c=threshold_c,
        level=level,
        margin_c=margin,
        reasons=reasons,
    )
