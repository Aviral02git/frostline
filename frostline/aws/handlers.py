"""Lambda handlers.

Two functions, both thin wrappers around the same code the CLI runs:

* `nightly`  - fired by EventBridge at 18:00 IST. Pulls the forecast, decides,
               stores the state in DynamoDB, and publishes to SNS when the
               decision is a warning. A second warning for the same night is
               refused by a conditional write, and becomes an approval request.
* `api`      - the dashboard's only endpoint: the latest stored state.

boto3 is imported inside the handlers so the local demo and the tests never
need it installed.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from ..approval import ApprovalStore
from ..config import DEFAULT_SITE
from ..model import RidgeModel
from ..service import run
from ..sources import fetch_forecast

STATE_ITEM = "state#latest"


def _table():
    import boto3
    return boto3.resource("dynamodb").Table(os.environ["FROST_TABLE"])


def _sns():
    import boto3
    return boto3.client("sns")


def nightly(event=None, context=None) -> dict:
    site = DEFAULT_SITE
    model = RidgeModel.load(os.environ.get("MODEL_PATH", "model.json"))
    rows = fetch_forecast(site, days=7)
    store = ApprovalStore(os.environ.get("APPROVALS_PATH", "/tmp/approvals.json"))
    state = run(site, rows, model, store, source="scheduled run")

    table = _table()
    table.put_item(Item={
        "id": STATE_ITEM,
        "generated_at": state["generated_at"],
        "payload": json.dumps(state, ensure_ascii=False),
    })

    published = False
    if state["action"] == "alert_sent":
        _sns().publish(
            TopicArn=os.environ["ALERT_TOPIC_ARN"],
            Subject=f"Frost warning: {state['tonight']['night']}",
            Message=state["tonight"]["advisory"]["en"],
        )
        published = True

    return {"night": state["tonight"]["night"], "level": state["tonight"]["level"],
            "action": state["action"], "published": published}


def api(event=None, context=None) -> dict:
    table = _table()
    item = table.get_item(Key={"id": STATE_ITEM}).get("Item")
    if not item:
        return {"statusCode": 404, "body": json.dumps({"error": "no run yet"})}
    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": item["payload"],
    }


def approve(event=None, context=None) -> dict:
    """Approve or reject a pending request. Called by a person, not a schedule."""
    body = json.loads((event or {}).get("body") or "{}")
    store = ApprovalStore(os.environ.get("APPROVALS_PATH", "/tmp/approvals.json"))
    request_id = body.get("id")
    approved = bool(body.get("approved"))
    if not request_id:
        return {"statusCode": 400, "body": json.dumps({"error": "id required"})}
    result = store.resolve(request_id, approved=approved, by=body.get("by", "owner"))
    return {"statusCode": 200, "body": json.dumps(result)}
