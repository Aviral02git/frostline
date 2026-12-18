"""The benchmark behind the number in the README.

Rules of the measurement, fixed before any number was looked at:
  * target: the observed minimum temperature at the station, never a model value
  * the model is fitted only on the earlier winters and reported only on the
    winters it never saw
  * the alert threshold is 4.0 C, the cold-wave level for the plains, chosen
    before the first run and not tuned afterwards
  * three rules are scored on the same held-out nights: the raw forecast number
    a farmer would read, the same number after a single bias correction, and
    FrostLine

Run: python3 evaluate.py
"""
from __future__ import annotations

import json
import statistics

from frostline.config import DEFAULT_SITE, FEATURES
from frostline.features import build_nights, winter_of, write_csv
from frostline.model import mae, metrics, train

TUNE_WINTERS = {"2019-20", "2020-21", "2021-22"}
TEST_WINTERS = {"2022-23", "2023-24", "2024-25"}
WINTER_MONTHS = {11, 12, 1, 2}


def in_winter(row: dict) -> bool:
    return int(row["date"][5:7]) in WINTER_MONTHS


def main() -> None:
    nights = [r for r in build_nights() if in_winter(r)]
    write_csv(nights, "data/nights.csv")
    tune = [r for r in nights if winter_of(r["date"]) in TUNE_WINTERS]
    test = [r for r in nights if winter_of(r["date"]) in TEST_WINTERS]

    model = train(tune, FEATURES)
    model.save("model.json")

    bias = statistics.mean(r["tmin_fc"] - r["tmin_obs"] for r in tune)
    rules = {
        "raw_forecast": lambda r: r["tmin_fc"],
        "bias_corrected_forecast": lambda r: r["tmin_fc"] - bias,
        "frostline": lambda r: model.predict(r),
    }

    results = {
        "site": DEFAULT_SITE.name,
        "station": DEFAULT_SITE.station,
        "station_name": DEFAULT_SITE.station_name,
        "tune_winters": sorted(TUNE_WINTERS),
        "test_winters": sorted(TEST_WINTERS),
        "tune_nights": len(tune),
        "test_nights": len(test),
        "bias_correction_c": round(bias, 2),
        "thresholds": {},
        "mae_test": {},
    }
    for name, fn in rules.items():
        results["mae_test"][name] = mae(test, fn)
    for threshold in (4.0, 3.0):
        key = f"{threshold:.1f}"
        results["thresholds"][key] = {
            "cold_nights_test": sum(1 for r in test if r["tmin_obs"] <= threshold),
            "rules": {name: metrics(test, fn, threshold) for name, fn in rules.items()},
        }
        # the same rules, winter by winter, so one good winter cannot carry the result
        results["thresholds"][key]["by_winter"] = {}
        for winter in sorted(TEST_WINTERS):
            rows_w = [r for r in test if winter_of(r["date"]) == winter]
            results["thresholds"][key]["by_winter"][winter] = {
                "nights": len(rows_w),
                "cold_nights": sum(1 for r in rows_w if r["tmin_obs"] <= threshold),
                "rules": {name: metrics(rows_w, fn, threshold) for name, fn in rules.items()},
            }

    with open("results/benchmark.json", "w") as f:
        json.dump(results, f, indent=2)

    lines = [
        f"# FrostLine benchmark — {DEFAULT_SITE.name} (station {DEFAULT_SITE.station})",
        "",
        f"Fitted on {len(tune)} nights ({', '.join(sorted(TUNE_WINTERS))}); "
        f"reported on {len(test)} nights it never saw ({', '.join(sorted(TEST_WINTERS))}).",
        "",
        "## Average error predicting the station's observed minimum",
        "",
        "| rule | mean absolute error (C) |",
        "| --- | --- |",
    ]
    for name, value in results["mae_test"].items():
        lines.append(f"| {name.replace('_', ' ')} | {value} |")
    for threshold in ("4.0", "3.0"):
        block = results["thresholds"][threshold]
        lines += [
            "",
            f"## Alert threshold {threshold} C — {block['cold_nights_test']} cold nights in the held-out winters",
            "",
            "| rule | caught | false alarms | missed | POD | FAR | CSI |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for name, m in block["rules"].items():
            lines.append(
                f"| {name.replace('_', ' ')} | {m['tp']} | {m['fp']} | {m['fn']} | "
                f"{m['pod']} | {m['far']} | {m['csi']} |"
            )
    lines += ["", "## Winter by winter, threshold 4.0 C", "",
              "| winter | nights | cold nights | raw caught | bias-corrected caught | frostline caught | frostline false alarms |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for winter, block in results["thresholds"]["4.0"]["by_winter"].items():
        r = block["rules"]
        lines.append(
            f"| {winter} | {block['nights']} | {block['cold_nights']} | {r['raw_forecast']['tp']} | "
            f"{r['bias_corrected_forecast']['tp']} | {r['frostline']['tp']} | {r['frostline']['fp']} |"
        )
    lines += [
        "",
        "POD = share of cold nights caught, FAR = share of warnings that were wrong,",
        "CSI = overall skill (1.0 is perfect, 0 is useless).",
        "",
        "The labels are observed station air temperature, not frost measured at crop",
        "height, and the forecast inputs are reanalysis standing in for a forecast.",
        "Both limits are explained in the README.",
    ]
    with open("results/benchmark.md", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
