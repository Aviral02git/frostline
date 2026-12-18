"""Ridge regression, in plain Python, trained on earlier winters.

Why a linear model: with about 900 training nights and roughly 60 cold ones, a
bigger model would fit noise. Six weather features and a ridge penalty is
enough to beat the raw forecast, and every coefficient can be read out and
explained to a farmer.

The model predicts the *observed* minimum at the station, not the forecast
grid's minimum. That gap is the point of the tool.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Gauss-Jordan elimination with partial pivoting."""
    n = len(matrix)
    m = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[pivot] = m[pivot], m[col]
        if abs(m[col][col]) < 1e-12:
            continue
        for row in range(n):
            if row != col and m[row][col]:
                factor = m[row][col] / m[col][col]
                for k in range(col, n + 1):
                    m[row][k] -= factor * m[col][k]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


@dataclass
class RidgeModel:
    features: list[str]
    weights: list[float] = field(default_factory=list)
    mean: list[float] = field(default_factory=list)
    scale: list[float] = field(default_factory=list)
    lam: float = 1.0

    def fit(self, rows: list[dict], target: str = "tmin_obs") -> "RidgeModel":
        self.mean = [statistics.mean(r[f] for r in rows) for f in self.features]
        self.scale = [statistics.pstdev(r[f] for r in rows) or 1.0 for f in self.features]
        x = [[1.0] + [(r[f] - m) / s for f, m, s in zip(self.features, self.mean, self.scale)] for r in rows]
        y = [r[target] for r in rows]
        p = len(x[0])
        a = [[sum(row[i] * row[j] for row in x) + (self.lam if i == j and i > 0 else 0.0)
              for j in range(p)] for i in range(p)]
        b = [sum(row[i] * yi for row, yi in zip(x, y)) for i in range(p)]
        self.weights = _solve(a, b)
        return self

    def predict(self, row: dict) -> float:
        return self.weights[0] + sum(
            w * (row[f] - m) / s
            for w, f, m, s in zip(self.weights[1:], self.features, self.mean, self.scale)
        )

    def to_dict(self) -> dict:
        return {
            "features": self.features,
            "weights": [round(w, 6) for w in self.weights],
            "mean": [round(m, 6) for m in self.mean],
            "scale": [round(s, 6) for s in self.scale],
            "lam": self.lam,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "RidgeModel":
        return cls(features=data["features"], weights=data["weights"],
                   mean=data["mean"], scale=data["scale"], lam=data["lam"])

    def save(self, path: str) -> None:
        with open(path, "w") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def load(cls, path: str) -> "RidgeModel":
        with open(path) as f:
            return cls.from_dict(json.load(f))


def train(rows: list[dict], features: list[str], lam: float = 1.0) -> RidgeModel:
    return RidgeModel(features=list(features), lam=lam).fit(rows)


def metrics(rows: list[dict], predict, threshold: float) -> dict:
    """Detection numbers for one rule on one set of nights.

    tp: warned, and the station really did drop to the threshold
    fp: warned, and it did not
    fn: stayed quiet, and it dropped
    """
    tp = fp = fn = tn = 0
    for r in rows:
        warned = predict(r) <= threshold
        cold = r["tmin_obs"] <= threshold
        if warned and cold:
            tp += 1
        elif warned and not cold:
            fp += 1
        elif cold:
            fn += 1
        else:
            tn += 1
    pod = tp / (tp + fn) if tp + fn else 0.0
    far = fp / (tp + fp) if tp + fp else 0.0
    csi = tp / (tp + fp + fn) if tp + fp + fn else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "pod": round(pod, 3), "far": round(far, 3), "csi": round(csi, 3),
        "cold_nights": tp + fn,
    }


def mae(rows: list[dict], predict) -> float:
    return round(statistics.mean(abs(predict(r) - r["tmin_obs"]) for r in rows), 2)
