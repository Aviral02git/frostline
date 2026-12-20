"""Tests that protect the two things this project claims.

1. The benchmark number is real: the model is fitted on the tuning winters only,
   and it still beats the raw forecast on winters it never saw.
2. The pipeline behaves: the night window is the same one the benchmark uses,
   the decision is made in code, the advisory cannot invent numbers, and a
   second alert for the same night needs a person to approve it.
"""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import evaluate
from frostline.advisory import build as build_advisory, template
from frostline.store import FileStore
from frostline.config import DEFAULT_SITE, FEATURES
from frostline.decision import decide
from frostline.features import build_nights, night_features, winter_of
from frostline.model import RidgeModel, metrics, train
from frostline.service import run
from frostline.sources import load_replay, to_hourly_map


def _nights():
    rows = [r for r in build_nights() if evaluate.in_winter(r)]
    return rows


class BenchmarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = _nights()
        cls.tune = [r for r in cls.rows if winter_of(r["date"]) in evaluate.TUNE_WINTERS]
        cls.test = [r for r in cls.rows if winter_of(r["date"]) in evaluate.TEST_WINTERS]
        cls.model = train(cls.tune, FEATURES)

    def test_split_has_no_overlap(self):
        self.assertFalse(set(evaluate.TUNE_WINTERS) & set(evaluate.TEST_WINTERS))
        self.assertGreater(len(self.test), 200)

    def test_model_beats_raw_forecast_on_held_out_winters(self):
        model = metrics(self.test, self.model.predict, DEFAULT_SITE.threshold_c)
        raw = metrics(self.test, lambda r: r["tmin_fc"], DEFAULT_SITE.threshold_c)
        self.assertGreater(model["csi"], raw["csi"])
        self.assertGreater(model["pod"], raw["pod"])

    def test_committed_model_matches_a_fresh_fit(self):
        committed = RidgeModel.load(os.path.join(ROOT, "model.json"))
        for row in self.test[:50]:
            self.assertAlmostEqual(committed.predict(row), self.model.predict(row), places=3)


class WindowTest(unittest.TestCase):
    def test_replay_features_equal_benchmark_features(self):
        """The demo must score the same night the same way the benchmark did."""
        rows, meta = load_replay(os.path.join(ROOT, "data/replay_night.json"))
        hourly = to_hourly_map(rows)
        feats = night_features(hourly, datetime.fromisoformat(meta["night"] + "T08:00"))
        with open(os.path.join(ROOT, "data/nights.csv")) as f:
            row = next(r for r in csv.DictReader(f) if r["date"] == meta["night"])
        for key in FEATURES:
            self.assertAlmostEqual(feats[key], float(row[key]), places=2, msg=key)


class DecisionTest(unittest.TestCase):
    def test_levels(self):
        f = {"cloud_mean": 10, "wind_mean": 3, "td_gap": 1, "drop": 8}
        self.assertEqual(decide("2024-12-17", 3.0, 5.2, 4.0, f).level, "warning")
        self.assertEqual(decide("2024-12-17", 4.8, 5.2, 4.0, f).level, "watch")
        self.assertEqual(decide("2024-12-17", 7.0, 5.2, 4.0, f).level, "clear")

    def test_reasons_are_filled(self):
        d = decide("2024-12-17", 3.0, 5.2, 4.0, {"cloud_mean": 5, "wind_mean": 2, "td_gap": 1, "drop": 9})
        self.assertTrue(d.reasons)


class AdvisoryTest(unittest.TestCase):
    def test_template_mentions_the_real_numbers(self):
        d = decide("2024-12-17", 3.3, 5.2, 4.0, {"cloud_mean": 0, "wind_mean": 3, "td_gap": 1, "drop": 10})
        out = template(d, DEFAULT_SITE.name)
        self.assertIn("3.3", out["hi"])
        self.assertIn("5.2", out["hi"])
        self.assertIn("4", out["hi"])

    def test_advisory_never_changes_the_decision(self):
        d = decide("2024-12-17", 3.3, 5.2, 4.0, {"cloud_mean": 0, "wind_mean": 3, "td_gap": 1, "drop": 10})
        out = build_advisory(d, DEFAULT_SITE.name)
        self.assertEqual(out["mode"], "template")  # no model key in tests
        self.assertEqual(d.level, "warning")


class RunTest(unittest.TestCase):
    def _run(self, store_path: str, rows, meta):
        store = FileStore(store_path)
        evening = datetime.fromisoformat(meta["night"] + "T18:00")
        from datetime import timedelta
        model = RidgeModel.load(os.path.join(ROOT, "model.json"))
        return run(DEFAULT_SITE, rows, model, store,
                   source="test", now=evening - timedelta(days=1)), store

    def test_first_warning_sends_and_second_needs_approval(self):
        rows, meta = load_replay(os.path.join(ROOT, "data/replay_night.json"))
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("data", exist_ok=True)
                os.makedirs("web", exist_ok=True)
                first, store = self._run("data/approvals.json", rows, meta)
                self.assertEqual(first["action"], "alert_sent")
                second, store = self._run("data/approvals.json", rows, meta)
                self.assertEqual(second["action"], "approval_requested")
                pending = store.pending()
                self.assertEqual(len(pending), 1)
                resolved = store.resolve(pending[0]["id"], approved=True)
                self.assertEqual(resolved["status"], "approved")
            finally:
                os.chdir(cwd)

    def test_hisar_district_matches_the_benchmark(self):
        """The page shows two numbers for Hisar. They must be the same number.

        The district entry is built by scripts/build_districts.py and the
        benchmark block by results/benchmark.md; both claim the same station
        and the same held-out winters, so a disagreement here is a bug.
        """
        import re
        with open(os.path.join(ROOT, "data", "districts.json")) as f:
            hisar = [d for d in json.load(f)["districts"] if d["district"] == "Hisar"][0]
        with open(os.path.join(ROOT, "results", "benchmark.md")) as f:
            md = f.read()
        # the detection table, not the average-error table that also starts "| frostline |"
        match = re.search(r"^\| frostline \| (\d+) \| (\d+) \| (\d+) \|", md, re.M)
        self.assertIsNotNone(match, "no frostline row in the detection table")
        caught, false_alarms, missed = (int(g) for g in match.groups())
        cold_nights = caught + missed
        self.assertEqual(hisar["benchmark"]["cold_nights"], cold_nights)
        self.assertEqual(hisar["benchmark"]["frostline"]["caught"], caught)
        self.assertEqual(hisar["benchmark"]["frostline"]["false_alarms"], false_alarms)
        self.assertAlmostEqual(hisar["benchmark"]["frostline"]["mae_c"], 1.06, places=2)
        committed = RidgeModel.load(os.path.join(ROOT, "model.json"))
        self.assertEqual([round(w, 6) for w in hisar["model"]["weights"]],
                         [round(w, 6) for w in committed.weights])

    def test_state_carries_the_approval_history(self):
        rows, meta = load_replay(os.path.join(ROOT, "data/replay_night.json"))
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("data", exist_ok=True)
                os.makedirs("web", exist_ok=True)
                self._run("data/approvals.json", rows, meta)
                state, _ = self._run("data/approvals.json", rows, meta)
                # the second run asked a person instead of alerting again, and
                # the page can see both the alert and the open request
                self.assertEqual(state["action"], "approval_requested")
                self.assertEqual(len(state["alerts_sent"]), 1)
                self.assertEqual(len(state["pending_approvals"]), 1)
                self.assertEqual(state["approvals"][0]["status"], "pending")
            finally:
                os.chdir(cwd)

    def test_dynamo_numbers_are_plain_json(self):
        from decimal import Decimal
        from frostline.store import _plain
        self.assertEqual(_plain({"a": Decimal("8.2"), "b": Decimal("3"), "c": [Decimal("1.5")]}),
                         {"a": 8.2, "b": 3, "c": [1.5]})
        json.dumps(_plain({"n": Decimal("8.2")}))

    def test_a_racing_second_alert_becomes_an_approval(self):
        """The table refuses the second write; the run must not send twice."""
        from datetime import timedelta
        from frostline.store import AlreadyAlerted
        rows, meta = load_replay(os.path.join(ROOT, "data/replay_night.json"))
        model = RidgeModel.load(os.path.join(ROOT, "model.json"))

        class RacingStore(FileStore):
            def alerted_for(self, night):
                return False          # the check says "nothing sent yet"

            def add_alert(self, alert):
                raise AlreadyAlerted(alert["night"])   # but the write is refused

        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("web", exist_ok=True)
                evening = datetime.fromisoformat(meta["night"])
                store = RacingStore("data/race.json")
                state = run(DEFAULT_SITE, rows, model, store,
                            source="test", now=evening - timedelta(days=1))
                self.assertEqual(state["action"], "approval_requested")
                self.assertEqual(len(store.pending()), 1)
            finally:
                os.chdir(cwd)

    def test_state_file_is_written(self):
        rows, meta = load_replay(os.path.join(ROOT, "data/replay_night.json"))
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("data", exist_ok=True)
                os.makedirs("web", exist_ok=True)
                self._run("data/approvals.json", rows, meta)
                with open("web/state.json") as f:
                    state = json.load(f)
                self.assertIn("tonight", state)
                self.assertEqual(state["site"]["station"], DEFAULT_SITE.station)
            finally:
                os.chdir(cwd)


class SubscribeTest(unittest.TestCase):
    """The page's email form: a typo is refused, a real address goes to SNS.

    The handler is called the way a function URL calls it, with boto3 stubbed,
    so the test never needs AWS credentials or a network.
    """

    def setUp(self):
        from frostline.aws import handlers
        self.handlers = handlers
        self._sns_before = handlers._sns
        os.environ["ALERT_TOPIC_ARN"] = "arn:aws:sns:ap-southeast-2:000000000000:frostline-app-AlertTopic"
        self.addCleanup(os.environ.pop, "ALERT_TOPIC_ARN", None)
        self.addCleanup(setattr, handlers, "_sns", self._sns_before)

    def _post(self, body):
        return self.handlers.subscribe(
            {"body": body, "requestContext": {"http": {"method": "POST"}}},
            None)

    def test_a_typo_is_refused_before_sns_is_called(self):
        calls = []
        self.handlers._sns = lambda: calls.append(1)
        for bad in ("", "farmer", "farmer@", "farmer@example", "two @spaces.com"):
            r = self._post(json.dumps({"email": bad}))
            self.assertEqual(r["statusCode"], 400, bad)
            self.assertFalse(json.loads(r["body"])["ok"])
        self.assertEqual(calls, [])

    def test_a_real_address_is_subscribed_by_email_and_told_to_confirm(self):
        seen = {}

        class Stub:
            def subscribe(self, **kw):
                seen.update(kw)
                return {"SubscriptionArn": "pending confirmation"}

        self.handlers._sns = lambda: Stub()
        r = self._post(json.dumps({"email": "farmer@example.com"}))
        self.assertEqual(r["statusCode"], 200)
        body = json.loads(r["body"])
        self.assertTrue(body["ok"])
        self.assertIn("confirmation", body["message"].lower())
        self.assertEqual(seen["Protocol"], "email")
        self.assertEqual(seen["Endpoint"], "farmer@example.com")
        self.assertEqual(seen["TopicArn"], os.environ["ALERT_TOPIC_ARN"])

    def test_sns_failure_is_a_sentence_not_a_crash(self):
        class Broken:
            def subscribe(self, **kw):
                raise RuntimeError("sns said no")

        self.handlers._sns = lambda: Broken()
        r = self._post(json.dumps({"email": "farmer@example.com"}))
        self.assertEqual(r["statusCode"], 502)
        self.assertFalse(json.loads(r["body"])["ok"])

    def test_a_body_that_is_not_json_is_handled(self):
        r = self._post("not json")
        self.assertEqual(r["statusCode"], 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
