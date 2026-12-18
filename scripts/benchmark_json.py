"""Turn the committed benchmark into the JSON the dashboard shows.

The page must not carry numbers that somebody typed twice. This reads
`results/benchmark.md`, which `make evaluate` writes from the cached data, and
emits `web/benchmark.json`. If the benchmark changes, the page changes with it.

    python3 scripts/benchmark_json.py
"""
from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MD = os.path.join(ROOT, "results", "benchmark.md")
OUT = os.path.join(ROOT, "web", "benchmark.json")


def tables(text: str) -> list[tuple[str, list[list[str]]]]:
    """Every markdown table with the heading above it."""
    found = []
    heading = ""
    rows: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("#"):
            if rows:
                found.append((heading, rows))
                rows = []
            heading = line.lstrip("#").strip()
            continue
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            rows.append(cells)
        elif rows:
            found.append((heading, rows))
            rows = []
    if rows:
        found.append((heading, rows))
    return found


def as_table(rows: list[list[str]]) -> list[dict]:
    header = rows[0]
    return [dict(zip(header, r)) for r in rows[1:]]


def slug(key: str) -> str:
    """'false alarms' -> 'false_alarms', 'POD' -> 'pod', 'bias-corrected caught' -> 'bias_corrected_caught'."""
    key = key.replace("bias-corrected", "bias corrected")
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")


def num(value: str):
    try:
        f = float(value)
    except ValueError:
        return value
    return int(f) if f == int(f) else f


def main() -> int:
    text = open(MD).read()
    fit = re.search(r"Fitted on (\d+) nights \(([^)]+)\); reported on (\d+) nights it never saw \(([^)]+)\)", text)
    if not fit:
        print("could not read the sample sizes out of results/benchmark.md", file=sys.stderr)
        return 1
    fitted, fit_winters, held, held_winters = fit.groups()

    error: dict[str, float] = {}
    alerts: dict[str, dict] = {}
    winters: list[dict] = []
    threshold = None
    cold_nights = None

    for heading, rows in tables(text):
        data = as_table(rows)
        if not data:
            continue
        keys = list(data[0])
        if keys[:2] == ["rule", "mean absolute error (C)"]:
            for r in data:
                error[r["rule"]] = num(r["mean absolute error (C)"])
        elif keys[:3] == ["rule", "caught", "false alarms"]:
            m = re.search(r"threshold ([\d.]+) C . (\d+) cold nights", heading)
            if m and float(m.group(1)) == 4.0:
                threshold = float(m.group(1))
                cold_nights = int(m.group(2))
                for r in data:
                    alerts[r["rule"]] = {slug(k): num(v) for k, v in r.items() if k != "rule"}
        elif keys[:2] == ["winter", "nights"]:
            winters = [{slug(k): num(v) for k, v in r.items()} for r in data]

    rules = []
    for name in error:
        row = {"rule": name, "mae_c": error[name]}
        row.update(alerts.get(name, {}))
        rules.append(row)

    payload = {
        "source": "results/benchmark.md",
        "fitted_nights": int(fitted),
        "fitted_winters": fit_winters,
        "held_out_nights": int(held),
        "held_out_winters": held_winters,
        "threshold_c": threshold,
        "cold_nights": cold_nights,
        "rules": rules,
        "winters": winters,
    }
    with open(OUT, "w") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")
    print(f"wrote {os.path.relpath(OUT, ROOT)} from {os.path.relpath(MD, ROOT)}")
    for r in rules:
        print(f"  {r['rule']}: mae {r.get('mae_c')}, caught {r.get('caught')}, false alarms {r.get('false_alarms')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
