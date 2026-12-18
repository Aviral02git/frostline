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
from .approval import ApprovalStore
from .config import Site
from .decision import decide
from .features import night_features
from .model import RidgeModel
from .sources import to_hourly_map

STATE_PATH = "web/state.json"
ALERTS_PATH = "data/alerts.json"


def _load_alerts() -> dict:
    if os.path.exists(ALERTS_PATH):
        with open(ALERTS_PATH) as f:
            return json.load(f)
    return {"sent": []}


def _save_alerts(data: dict) -> None:
    os.makedirs("data", exist_ok=True)
    with open(ALERTS_PATH, "w") as f:
        json.dump(data, f, indent=2)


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


def run(site: Site, rows: list[dict], model: RidgeModel, store: ApprovalStore,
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

    alerts = _load_alerts()
    already = any(a["night"] == decision.night for a in alerts["sent"])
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
            alerts["sent"].append({
                "night": decision.night,
                "sent_at": now.isoformat(timespec="seconds"),
                "level": decision.level,
                "predicted_min_c": decision.predicted_min_c,
            })
            _save_alerts(alerts)
            action = "alert_sent"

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
        "alerts_sent": alerts["sent"][-10:],
    }
    os.makedirs("web", exist_ok=True)
    with open(STATE_PATH, "w") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    return state
