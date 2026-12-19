"""One nightly run: forecast in, decision and advisory out.

The run is deliberately small: it looks at the next few nights, decides for
each, and only raises an alert when the decision says warning. A second alert
for the same night, or any change to the threshold, becomes an approval
request instead of an action.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from .advisory import build as build_advisory
from .config import Site
from .decision import decide
from .features import night_features
from .model import RidgeModel
from .sources import to_hourly_map

def outlook(hourly: dict, site: Site, model: RidgeModel, nights: int = 5,
            start: datetime | None = None) -> list[dict]:
    """Predicted minimum for the next few nights, one row each."""
    start = start or datetime.now()
    rows = []
    for i in range(nights):
        morning = (start + timedelta(days=i + 1)).replace(hour=8, minute=0, second=0, microsecond=0)
        feats = night_features(hourly, morning)
        if feats is None:
            continue
        predicted = model.predict(feats)
        decision = decide(morning.date().isoformat(), predicted, feats["tmin_fc"], site.threshold_c, feats)
        rows.append({
            "night": decision.night,
            "predicted_min_c": decision.predicted_min_c,
            "forecast_min_c": decision.forecast_min_c,
            "level": decision.level,
            "margin_c": decision.margin_c,
            "features": {k: round(v, 2) for k, v in feats.items()},
            "reasons": decision.reasons,
        })
    return rows


def run(site: Site, rows: list[dict], model: RidgeModel, store,
        source: str = "live", now: datetime | None = None) -> dict:
    now = now or datetime.now()
    hourly = to_hourly_map(rows)
    nights = outlook(hourly, site, model, nights=5, start=now)
    if not nights:
        raise RuntimeError("no usable forecast hours for the next nights")

    tonight = nights[0]
    decision = decide(tonight["night"], tonight["predicted_min_c"], tonight["forecast_min_c"],
                      site.threshold_c, tonight["features"])
    advisory = build_advisory(decision, site.name)

    already = store.alerted_for(decision.night)
    action = "none"
    request = None
    if decision.level == "warning":
        if already:
            request = store.request(
                kind="re_alert",
                night=decision.night,
                payload=decision.to_dict(),
                reason="an alert was already sent for this night; sending another needs a person to approve it",
            )
            action = "approval_requested"
        else:
            try:
                store.add_alert({
                    "night": decision.night,
                    "sent_at": now.isoformat(timespec="seconds"),
                    "level": decision.level,
                    "predicted_min_c": decision.predicted_min_c,
                })
                action = "alert_sent"
            except Exception as exc:
                # the table refused the write because this night already has an
                # alert: treat it exactly like the check-then-write case
                if exc.__class__.__name__ != "AlreadyAlerted":
                    raise
                request = store.request(
                    kind="re_alert",
                    night=decision.night,
                    payload=decision.to_dict(),
                    reason="an alert was already sent for this night; sending another needs a person to approve it",
                )
                action = "approval_requested"

    state = {
        "generated_at": now.isoformat(timespec="seconds"),
        "source": source,
        "site": {"name": site.name, "lat": site.lat, "lon": site.lon,
                 "station": site.station, "threshold_c": site.threshold_c},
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
        "outlook": nights,
        "action": action,
        "approval": request,
        "pending_approvals": store.pending(),
        "approvals": store.approvals(),
        "alerts_sent": store.alerts()[-10:],
    }
    store.save_state(state)
    return state
