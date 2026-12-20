"""Lambda handlers.

Three functions, thin wrappers around the same code the CLI runs:

* `nightly`  - fired by EventBridge at 18:00 IST. Pulls the forecast, decides,
               stores the state in DynamoDB, and publishes to SNS when the
               decision is a warning. A second warning for the same night is
               refused by a conditional write, and becomes an approval request.
* `api`      - the dashboard's only endpoint: the latest stored state.
* `subscribe` - the page's email form: adds an address to the alert topic.
               SNS mails it a confirmation link, and nothing is delivered
               until that link is clicked.

boto3 is imported inside the handlers so the local demo and the tests never
need it installed.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .. import districts as district_mod
from ..store import DynamoStore
from ..config import DEFAULT_SITE
from ..model import RidgeModel
from ..service import run
from ..sources import fetch_forecast, load_replay

SITE_TZ = ZoneInfo("Asia/Kolkata")


def _sns():
    import boto3
    return boto3.client("sns")


def _site_now() -> datetime:
    """Local time at the site, as a naive datetime like the hourly rows.

    Lambda runs on UTC; the forecast hours are keyed in Asia/Kolkata, so a run
    that started at 18:30 IST must not be treated as 18:30 UTC or the night it
    looks at slides by a day.
    """
    return datetime.now(SITE_TZ).replace(tzinfo=None)


def nightly(event=None, context=None) -> dict:
    site = DEFAULT_SITE
    model = RidgeModel.load(os.environ.get("MODEL_PATH", "model.json"))
    now = _site_now()
    if os.environ.get("FROSTLINE_MODE") == "replay":
        rows, meta = load_replay(os.environ.get("REPLAY_PATH", "data/replay_night.json"))
        source = meta["label"]
        if meta.get("night"):
            # the replay is one recorded stretch of hours: anchor the run to
            # the night it recorded, so the demo answers the same on any day
            now = datetime.fromisoformat(meta["night"])
    else:
        rows = fetch_forecast(site, days=7)
        source = "scheduled run"
    store = DynamoStore()
    state = run(site, rows, model, store, source=source, now=now)
    try:
        state["districts"] = district_mod.all_tonight(now)
    except Exception as exc:      # the default district still renders without this
        state["districts"] = []
        state["districts_error"] = str(exc)
    # run() saved the state before the districts were added, so save it again
    store.save_state(state)
    _publish_history(store)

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
    state = DynamoStore().latest_state()
    if not state:
        return {"statusCode": 404, "body": json.dumps({"error": "no run yet"})}
    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(state, ensure_ascii=False),
    }


# One @, a dot in the domain, no spaces. Deliberately loose: SNS is the judge
# of what an address is, and a rejection here should only catch typos.
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s.]{1,63}(\.[^@\s.]{1,63})+$")


def _json(status: int, payload: dict) -> dict:
    # No CORS header here on purpose: the function URL's own CORS configuration
    # answers the preflight and adds the one allow-origin header. Setting a
    # second one makes the browser see a duplicate header and refuse the
    # response, which is exactly how the page's fetch fails.
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json; charset=utf-8",
                    "cache-control": "no-store"},
        "body": json.dumps(payload, ensure_ascii=False),
    }


def subscribe(event=None, context=None) -> dict:
    """Put an address on the alert topic, and say plainly what happens next.

    SNS emails the address a confirmation link. The subscription stays pending
    until that link is clicked, so a success here means "check your inbox",
    never "you are subscribed". An address that is already subscribed simply
    gets another confirmation mail; SNS does not raise for it.
    """
    if ((event or {}).get("requestContext", {}).get("http", {}) or {}).get("method") == "OPTIONS":
        return _json(200, {"ok": True})   # only reached if the URL's CORS config is gone
    try:
        body = json.loads((event or {}).get("body") or "{}")
    except (TypeError, ValueError):
        return _json(400, {"ok": False, "error": "Send an email address."})
    if not isinstance(body, dict):
        return _json(400, {"ok": False, "error": "Send an email address."})
    email = str(body.get("email") or "").strip()
    if len(email) > 254 or not _EMAIL.match(email):
        return _json(400, {"ok": False, "error": "That does not look like an email address."})
    try:
        _sns().subscribe(
            TopicArn=os.environ["ALERT_TOPIC_ARN"],
            Protocol="email",
            Endpoint=email,
            ReturnSubscriptionArn=True,
        )
    except Exception as exc:            # the page gets a sentence, the log gets the type
        print(f"subscribe failed for one address: {type(exc).__name__}")
        return _json(502, {"ok": False,
                           "error": "The alert service did not answer. Try again in a minute."})
    return _json(200, {
        "ok": True,
        "email": email,
        "message": f"Confirmation link sent to {email}. The warning starts once you click it.",
    })


def _history_body(store) -> dict:
    approvals = store.approvals()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "alerts": store.alerts(),
        "approvals": approvals,
        "pending": [a for a in approvals if a.get("status") == "pending"],
    }


def _publish_history(store) -> None:
    """Write the same history the endpoint serves next to the page.

    The page can then read it without a cross-origin call, and the endpoint
    stays the live path for anyone whose browser allows it.
    """
    bucket = os.environ.get("STATE_BUCKET")
    if not bucket:
        return
    import boto3
    boto3.client("s3").put_object(
        Bucket=bucket, Key="history.json",
        Body=json.dumps(_history_body(store), ensure_ascii=False).encode(),
        ContentType="application/json; charset=utf-8",
        CacheControl="no-store",
    )


def history(event=None, context=None) -> dict:
    """Everything the run has done, read from the table when the page asks.

    The nightly writes a snapshot into state.json; this answers with the
    table as it is now, so an approval a person resolved this morning shows up
    without waiting for tonight's run.
    """
    body = _history_body(DynamoStore())
    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json; charset=utf-8",
                    "cache-control": "no-store"},
        "body": json.dumps(body, ensure_ascii=False),
    }


def approve(event=None, context=None) -> dict:
    """Approve or reject a pending request. Called by a person, not a schedule."""
    body = json.loads((event or {}).get("body") or "{}")
    store = DynamoStore()
    request_id = body.get("id")
    approved = bool(body.get("approved"))
    if not request_id:
        return {"statusCode": 400, "body": json.dumps({"error": "id required"})}
    result = store.resolve(request_id, approved=approved, by=body.get("by", "owner"))
    return {"statusCode": 200, "body": json.dumps(result)}
