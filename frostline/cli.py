"""Command line entry points.

    python3 -m frostline.cli demo      # cached forecast, no network, about a second
    python3 -m frostline.cli run       # live forecast for the site
    python3 -m frostline.cli evaluate  # rebuild the benchmark numbers
    python3 -m frostline.cli approvals # what is waiting for a person
    python3 -m frostline.cli approve <id> | reject <id>
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta

from .approval import ApprovalStore
from .config import DEFAULT_SITE
from .model import RidgeModel
from .service import run
from .sources import fetch_forecast, load_replay


def _observed(night: str):
    import csv
    try:
        with open("data/nights.csv") as f:
            for row in csv.DictReader(f):
                if row["date"] == night:
                    return float(row["tmin_obs"])
    except FileNotFoundError:
        return None
    return None


def _print_state(state: dict) -> None:
    t = state["tonight"]
    print(f"\n{state['site']['name']} — night of {t['night']}")
    print(f"  FrostLine predicts a minimum of {t['predicted_min_c']} C")
    print(f"  the weather app shows        {t['forecast_min_c']} C")
    print(f"  frost level                  {t['threshold_c']} C")
    print(f"  decision                     {t['level'].upper()} (margin {t['margin_c']} C)")
    print(f"  why: " + "; ".join(t["reasons"]))
    print(f"\n  Hindi advisory ({t['advisory']['mode']}):\n    {t['advisory']['hi']}")
    print(f"  English:\n    {t['advisory']['en']}")
    print("\n  Next nights:")
    for row in state["outlook"][1:]:
        print(f"    {row['night']}: {row['predicted_min_c']:>5} C predicted "
              f"({row['forecast_min_c']} C app)  {row['level']}")
    print(f"\n  action: {state['action']}")
    if state.get("approval"):
        print(f"  waiting for approval: {state['approval']['id']} — {state['approval']['reason']}")


def main(argv: list[str]) -> int:
    store = ApprovalStore()
    cmd = argv[1] if len(argv) > 1 else "demo"
    site = DEFAULT_SITE
    model = RidgeModel.load("model.json")

    if cmd in ("demo", "demo-gate"):
        # a replay is a fresh scenario: forget alerts sent for the replayed night
        if os.path.exists("data/alerts.json"):
            os.remove("data/alerts.json")
        rows, meta = load_replay("data/replay_night.json")
        print(f"\n{meta['label']}")
        evening = datetime.fromisoformat(meta["night"] + "T18:00") - timedelta(days=1)
        state = run(site, rows, model, store, source=meta["label"], now=evening)
        _print_state(state)
        if cmd == "demo-gate":
            print("\n  running the same night again, as a scheduler would...")
            state = run(site, rows, model, store, source=meta["label"], now=evening)
            print(f"  action: {state['action']}")
            if state.get("approval"):
                print(f"  waiting for approval: {state['approval']['id']} — {state['approval']['reason']}")
        truth = _observed(meta["night"])
        if truth is not None:
            print(f"\n  what the station actually recorded that morning: {truth} C")
        return 0
    if cmd == "run":
        rows = fetch_forecast(site, days=7)
        state = run(site, rows, model, store, source="live Open-Meteo forecast")
        _print_state(state)
        return 0
    if cmd == "evaluate":
        import evaluate
        evaluate.main()
        return 0
    if cmd == "approvals":
        print(json.dumps(store.pending(), indent=2, ensure_ascii=False))
        return 0
    if cmd in ("approve", "reject"):
        if len(argv) < 3:
            print("usage: approve <id> | reject <id>")
            return 2
        req = store.resolve(argv[2], approved=(cmd == "approve"))
        print(json.dumps(req, indent=2, ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
