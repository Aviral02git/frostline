"""Approval gate.

Two things are never done silently: warning the same field twice for the same
night, and changing the frost threshold. Both create a request that a person
has to approve. The store is a JSON file locally and the same shape goes into
DynamoDB when this runs on AWS.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone


class ApprovalStore:
    def __init__(self, path: str = "data/approvals.json"):
        self.path = path
        self.data = {"requests": []}
        if os.path.exists(path):
            with open(path) as f:
                self.data = json.load(f)

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.data, f, indent=2)

    def pending(self) -> list[dict]:
        return [r for r in self.data["requests"] if r["status"] == "pending"]

    def request(self, kind: str, night: str, payload: dict, reason: str) -> dict:
        for r in self.pending():
            if r["kind"] == kind and r["night"] == night:
                return r
        req = {
            "id": uuid.uuid4().hex[:8],
            "kind": kind,
            "night": night,
            "payload": payload,
            "reason": reason,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.data["requests"].append(req)
        self._save()
        return req

    def resolve(self, request_id: str, approved: bool, by: str = "owner") -> dict:
        for r in self.data["requests"]:
            if r["id"] == request_id:
                if r["status"] != "pending":
                    return r
                r["status"] = "approved" if approved else "rejected"
                r["resolved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                r["resolved_by"] = by
                self._save()
                return r
        raise KeyError(request_id)
