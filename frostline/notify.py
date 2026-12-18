"""The alert as it would leave the tool.

One function builds the message body, so the page, the CLI and the nightly run
all show the same words. Nothing here sends anything: the nightly publishes to
an SNS topic and a person decides who is subscribed to it.
"""
from __future__ import annotations

from .advisory import ACTIONS
from .decision import Decision

MAX_SMS_CHARS = 160


def sms_body(decision: Decision, district: str) -> dict:
    """The Hindi SMS for one night, with its length in characters.

    Hindi in Unicode is not GSM-7, so an SMS of this kind is sent as UCS-2:
    70 characters per part, not 160. Both numbers are reported rather than
    guessed at, because "one SMS" is a claim about cost.
    """
    action = ACTIONS[decision.level]["hi"]
    text = (f"FrostLine {district}: {decision.night} ki raat {decision.predicted_min_c:g}°C "
            f"(pala star {decision.threshold_c:g}°C). {action}")
    n = len(text)
    return {
        "text": text,
        "chars": n,
        "gsm7_parts": max(1, -(-n // MAX_SMS_CHARS)),
        "ucs2_parts": max(1, -(-n // 70)),
    }


# The night the demo and the video are built on: a real night from the held-out
# winter 2024-25, when the model warned at 3.3 C and the station recorded 1.6 C.
EXAMPLE_NIGHT = Decision(
    night="2024-12-17",
    predicted_min_c=3.3,
    forecast_min_c=5.2,
    threshold_c=4.0,
    level="warning",
    margin_c=0.7,
    reasons=[],
)


def example(district: str) -> dict:
    body = sms_body(EXAMPLE_NIGHT, district)
    body["night"] = EXAMPLE_NIGHT.night
    return body
