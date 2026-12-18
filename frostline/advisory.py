"""The farmer's advisory.

The language model writes the sentences; it never chooses the alert, the night,
the temperature or the action. Every number it is allowed to mention is passed
in, and anything it writes is checked against that list before it is shown. If
the check fails, or no model is configured, the deterministic template is used
and the output says so.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from .decision import Decision

ACTIONS = {
    "warning": {
        "hi": "आज रात खेत को ढकें या हल्की सिंचाई करें, और सुबह 2 से 6 बजे के बीच खेत पर नज़र रखें।",
        "en": "Cover the crop or give a light irrigation tonight, and check the field between 2 and 6 am.",
    },
    "watch": {
        "hi": "आज रात तापमान गिर सकता है। बोरी और पुआल तैयार रखें, और सुबह के तापमान पर नज़र रखें।",
        "en": "The night may turn cold. Keep sacks and straw ready and watch the morning temperature.",
    },
    "clear": {
        "hi": "आज रात पाले का खतरा नहीं है। कोई काम की ज़रूरत नहीं।",
        "en": "No frost risk tonight. Nothing to do.",
    },
}


def allowed_numbers(decision: Decision) -> set[str]:
    values = {decision.predicted_min_c, decision.forecast_min_c, decision.threshold_c, abs(decision.margin_c)}
    return {f"{v:g}" for v in values}


def _numbers_in(text: str) -> set[str]:
    return {m.group(0) for m in re.finditer(r"\d+(?:\.\d+)?", text)}


def template(decision: Decision, site_name: str) -> dict:
    body_hi = (
        f"{site_name}: आज रात के लिए अनुमानित न्यूनतम तापमान {decision.predicted_min_c:g}°C है, "
        f"जबकि मौसम ऐप {decision.forecast_min_c:g}°C दिखा रहा है। "
        f"पाले का स्तर {decision.threshold_c:g}°C है। {ACTIONS[decision.level]['hi']}"
    )
    body_en = (
        f"{site_name}: the predicted minimum for tonight is {decision.predicted_min_c:g} C, "
        f"while the weather app shows {decision.forecast_min_c:g} C. "
        f"The frost level is {decision.threshold_c:g} C. {ACTIONS[decision.level]['en']}"
    )
    return {"hi": body_hi, "en": body_en, "mode": "template"}


def _llm(decision: Decision, site_name: str) -> dict | None:
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        return None
    facts = {
        "place": site_name,
        "predicted_minimum_c": decision.predicted_min_c,
        "weather_app_minimum_c": decision.forecast_min_c,
        "frost_threshold_c": decision.threshold_c,
        "level": decision.level,
        "action_en": ACTIONS[decision.level]["en"],
        "reasons": decision.reasons,
    }
    prompt = (
        "Write a frost advisory for a farmer, in Hindi (Devanagari), three short sentences, "
        "plain rural Hindi, no greetings. Use only the facts in this JSON and do not invent any "
        "number, date, crop or place that is not in it. The decision is already made; do not "
        "change it or soften it.\n\n" + json.dumps(facts, ensure_ascii=False)
    )
    body = json.dumps({
        "model": os.environ.get("FROSTLINE_LLM_MODEL", "llama-3.1-8b-instant"),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 220,
    }).encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
        text = data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
    if _numbers_in(text) - allowed_numbers(decision):
        return None  # it invented a number: fall back rather than publish it
    return {"hi": text, "en": template(decision, site_name)["en"], "mode": "llm"}


def build(decision: Decision, site_name: str) -> dict:
    return _llm(decision, site_name) or template(decision, site_name)
