"""Where a run's memory lives.

Two implementations, one interface:

* `FileStore`  - JSON files on disk, used by the CLI, the demo and the tests.
* `DynamoStore` - one DynamoDB table, used by the Lambda.

The behaviour that matters is the same in both: an alert is recorded once per
night, and anything that would warn twice or change the threshold becomes a
request that a person has to resolve.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FileStore:
    def __init__(self, path: str = "data/store.json"):
        self.path = path
        self.data = {"alerts": [], "requests": []}
        if os.path.exists(path):
            with open(path) as f:
                self.data = json.load(f)

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.data, f, indent=2)

    # alerts
    def alerts(self) -> list[dict]:
        return self.data["alerts"]

    def alerted_for(self, night: str) -> bool:
        return any(a["night"] == night for a in self.data["alerts"])

    def add_alert(self, alert: dict) -> None:
        self.data["alerts"].append(alert)
        self._save()

    # approvals
    def approvals(self) -> list[dict]:
        return self.data["requests"]

    def pending(self) -> list[dict]:
        return [r for r in self.data["requests"] if r["status"] == "pending"]

    def request(self, kind: str, night: str, payload: dict, reason: str) -> dict:
        for r in self.pending():
            if r["kind"] == kind and r["night"] == night:
                return r
        req = {"id": uuid.uuid4().hex[:8], "kind": kind, "night": night, "payload": payload,
               "reason": reason, "status": "pending", "created_at": _now()}
        self.data["requests"].append(req)
        self._save()
        return req

    def resolve(self, request_id: str, approved: bool, by: str = "owner") -> dict:
        for r in self.data["requests"]:
            if r["id"] == request_id:
                if r["status"] != "pending":
                    return r
                r["status"] = "approved" if approved else "rejected"
                r["resolved_at"] = _now()
                r["resolved_by"] = by
                self._save()
                return r
        raise KeyError(request_id)

    # state
    def save_state(self, state: dict) -> None:
        os.makedirs("web", exist_ok=True)
        with open(os.path.join("web", "state.json"), "w") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)


class AlreadyAlerted(RuntimeError):
    """This night already has an alert; a second one needs a person."""

    def __init__(self, night: str):
        super().__init__(f"an alert for {night} was already sent")
        self.night = night


def _plain(value):
    """DynamoDB returns numbers as Decimal, which json cannot write.

    Everything the dashboard shows is a plain float or int, so convert on the
    way out rather than teaching every caller about Decimal.
    """
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


class DynamoStore:
    """Same interface, one table. Used by the Lambda handlers."""

    def __init__(self, table_name: str | None = None):
        self.table_name = table_name or os.environ["FROST_TABLE"]
        self._table = None

    @property
    def table(self):
        if self._table is None:
            import boto3
            self._table = boto3.resource("dynamodb").Table(self.table_name)
        return self._table

    def _put(self, item: dict) -> None:
        self.table.put_item(Item=item)

    def alerts(self) -> list[dict]:
        from boto3.dynamodb.conditions import Attr
        resp = self.table.scan(FilterExpression=Attr("kind").eq("alert"))
        items = sorted(resp.get("Items", []), key=lambda i: i.get("night", ""))
        return [_plain(i) for i in items]

    def alerted_for(self, night: str) -> bool:
        return "Item" in self.table.get_item(Key={"id": f"alert#{night}"})

    def add_alert(self, alert: dict) -> None:
        """Write the alert only if this night has none.

        A conditional write, so two runs racing for the same night cannot both
        alert: the second one raises AlreadyAlerted and becomes an approval
        request instead.
        """
        from botocore.exceptions import ClientError
        try:
            self.table.put_item(
                Item={"id": f"alert#{alert['night']}", "kind": "alert", **alert},
                ConditionExpression="attribute_not_exists(id)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise AlreadyAlerted(alert["night"]) from exc
            raise

    def approvals(self) -> list[dict]:
        from boto3.dynamodb.conditions import Attr
        resp = self.table.scan(FilterExpression=Attr("kind").eq("approval"))
        items = sorted(resp.get("Items", []), key=lambda i: i.get("created_at", ""))
        return [_plain(i) for i in items]

    def pending(self) -> list[dict]:
        return [a for a in self.approvals() if a.get("status") == "pending"]

    def request(self, kind: str, night: str, payload: dict, reason: str) -> dict:
        existing = [r for r in self.pending() if r.get("req_kind") == kind and r.get("night") == night]
        if existing:
            return existing[0]
        req = {"id": f"approval#{uuid.uuid4().hex[:8]}", "kind": "approval", "req_kind": kind,
               "night": night, "payload": json.dumps(payload, ensure_ascii=False), "reason": reason,
               "status": "pending", "created_at": _now()}
        self._put(req)
        return req

    def resolve(self, request_id: str, approved: bool, by: str = "owner") -> dict:
        key = request_id if request_id.startswith("approval#") else f"approval#{request_id}"
        item = self.table.get_item(Key={"id": key}).get("Item")
        if not item:
            raise KeyError(request_id)
        if item["status"] != "pending":
            return item
        item.update({"status": "approved" if approved else "rejected",
                     "resolved_at": _now(), "resolved_by": by})
        self._put(item)
        return item

    def save_state(self, state: dict) -> None:
        self._put({"id": "state#latest", "kind": "state",
                   "payload": json.dumps(state, ensure_ascii=False)})
        bucket = os.environ.get("STATE_BUCKET")
        if bucket:
            # the dashboard is a static page in the same bucket, so the run
            # publishes the state it renders as a plain file next to it
            import boto3
            boto3.client("s3").put_object(
                Bucket=bucket, Key="state.json",
                Body=json.dumps(state, ensure_ascii=False).encode(),
                ContentType="application/json; charset=utf-8",
                CacheControl="no-store",
            )

    def latest_state(self) -> dict | None:
        item = self.table.get_item(Key={"id": "state#latest"}).get("Item")
        return json.loads(item["payload"]) if item else None
