# FrostLine

**Tonight's frost warning for one field, calibrated to the station on the ground, in Hindi, before the damage is done.**

Demo (offline, one command, about a second): `make demo` — replays a real night from a winter the model never saw.
With a network connection: `make run` fetches tonight's forecast for Hissar, Haryana and writes the same report.

The number, on three winters the model never saw (323 nights, 41 of them at or below 4 °C at the Hissar station):
the raw forecast number caught **9 of 41**. FrostLine caught **30**, with 15 false alarms instead of 22 for a
single-bias-corrected forecast. Average error predicting the station's minimum: **1.06 °C vs 1.99 °C** for the raw forecast.

---

## What it does

A farmer in Hissar reads 5 °C on a weather app and does nothing. The field drops to 1.6 °C and the crop is gone.
FrostLine does four things, in this order:

1. **Reads tonight's forecast** for the field's coordinates (Open-Meteo, hourly, local time).
2. **Predicts what the station will actually read**, not what the forecast grid says. A ridge model over six
   evening-before features — forecast minimum, minimum dew point, wind, cloud, humidity, and how far the
   temperature is forecast to fall after 6 pm — trained on earlier winters at that station.
3. **Decides in code.** `warning` at or below 4 °C (the cold-wave level for the plains), `watch` within 1.5 °C,
   `clear` otherwise. The decision is a comparison, not a model's opinion.
4. **Writes the advisory.** A language model turns the decision into three sentences of rural Hindi. It is given
   the numbers and told not to change the decision; anything it returns is rejected if it contains a number that
   was not passed in, and the deterministic template is used instead. The output says which of the two produced it.

The dashboard shows tonight, the next four nights, why the decision came out the way it did, and every alert sent.

## Why this is not just "the forecast, again"

The forecast grid and the field do not read the same number. At Hissar the grid runs about 2 °C warmer than the
station, and on clear, calm nights the gap gets wider — exactly the nights that frost. FrostLine learns the gap and
the conditions that widen it.

A second thing is guarded: an alert for a night is sent once. Warning the same field twice for the same night, or
changing the frost threshold, creates an **approval request** that a person has to approve (`make approvals`,
`make approve ID=<id>`). Nothing re-alerts or reconfigures itself.

## Judging criteria → where it lives

| Criterion | Where it is |
| --- | --- |
| Idea and impact | One field, one night, one number the farmer acts on. The gap between the app's number and the field's number is the whole product (`frostline/decision.py`). |
| Built on AWS | Running: EventBridge fires a Lambda every evening at 18:00 IST, the run is stored in DynamoDB, an alert would go out through SNS, and the dashboard is a static S3 site that shows the stored state. `frostline/aws/` holds the handlers, `infra/cloudformation.yaml` is the stack, `deploy.py` builds the same thing from a terminal. The handlers and the local CLI call the same `service.run`. |
| Design and usability | One screen: tonight's level, the two numbers side by side, the advisory in Hindi, the next four nights, and why (`web/index.html`). |
| The execution | `make demo` runs end to end in about a second, offline. `make test` runs 18 tests, including one that fails if the model stops beating the raw forecast on the held-out winters. |
| The demo video | Under three minutes, built around one replay of 17 December 2024: the app said 5.2 °C, FrostLine said 3.3 °C, the station recorded 1.6 °C. |

## The benchmark, in full

`make evaluate` rebuilds `results/benchmark.md` from the cached data.

| rule | mean absolute error (C) |
| --- | --- |
| raw forecast | 1.99 |
| bias corrected forecast | 1.18 |
| frostline | 1.06 |

**Threshold 4.0 °C — 41 cold nights in the held-out winters**

| rule | caught | false alarms | missed | POD | FAR | CSI |
| --- | --- | --- | --- | --- | --- | --- |
| raw forecast | 9 | 4 | 32 | 0.22 | 0.31 | 0.20 |
| bias corrected forecast | 32 | 22 | 9 | 0.78 | 0.41 | 0.51 |
| frostline | 30 | 15 | 11 | 0.73 | 0.33 | 0.54 |

**Threshold 3.0 °C — 20 cold nights in the held-out winters**

| rule | caught | false alarms | missed | POD | FAR | CSI |
| --- | --- | --- | --- | --- | --- | --- |
| raw forecast | 2 | 0 | 18 | 0.10 | 0.00 | 0.10 |
| bias corrected forecast | 15 | 21 | 5 | 0.75 | 0.58 | 0.37 |
| frostline | 12 | 9 | 8 | 0.60 | 0.43 | 0.41 |

Winter by winter, at the 4 °C level (so one good winter cannot carry the result):

| winter | nights | cold nights | raw caught | bias-corrected caught | frostline caught | frostline false alarms |
| --- | --- | --- | --- | --- | --- | --- |
| 2022-23 | 107 | 17 | 5 | 13 | 11 | 4 |
| 2023-24 | 113 | 13 | 4 | 12 | 11 | 10 |
| 2024-25 | 103 | 11 | 0 | 7 | 8 | 1 |

How it is measured, fixed before the first run:

- **Target**: the observed daily minimum at station IN006031000 (Hissar), from NOAA GHCN-Daily. The label never
  comes from the same source as the features.
- **Features**: Open-Meteo hourly values for the same coordinates, over the night window 18:00 → 08:00.
- **Split by date**: fitted on 2019-20, 2020-21, 2021-22; reported only on 2022-23, 2023-24, 2024-25.
- **Threshold** 4.0 °C chosen before the first run and not tuned afterwards. 3.0 °C is reported as a second row.
- **Baselines**: the raw forecast number (what a farmer reads), and the same number after one constant bias
  correction (a fairer strawman). Both are on the same nights.

### What the numbers do not say

- The labels are **observed air temperature at a station**, not frost measured at crop height. A screen reading of
  4 °C can mean a frozen leaf or a fine one. FrostLine is a cold-risk tool, not a frost instrument.
- The features are **reanalysis standing in for a forecast**. In production the tool reads the live forecast API;
  for past nights no forecast archive exists, so reanalysis is used and it is a perfect-prognosis input. Part of the
  gain over the raw number is reanalysis bias, which is why the bias-corrected baseline is printed next to it.
- One station, three held-out winters, 41 cold nights. This is enough to show the tool works and not enough to
  promise it will work in another district. Running `fetch_data.py` with another GHCN station and coordinates is
  the way to find out.
- On very clear, very calm nights the model still runs warm: 17 December 2024 it predicted 3.3 °C against an
  observed 1.6 °C. It warned, but by less than the night deserved.

## Deployment status: running

The dashboard is live:

**http://frostline-app-dashboardbucket-rbvkhjr3ob7a.s3-website.ap-southeast-2.amazonaws.com**

What runs there, in the `frostline-app` CloudFormation stack (region `ap-southeast-2`):

| Piece | What it does |
| --- | --- |
| EventBridge `frostline-evening` | `cron(30 12 * * ? *)`, which is 18:00 Asia/Kolkata, once a night |
| Lambda `frostline-nightly` | fetches the live Open-Meteo forecast for Hissar, predicts each of the next five nights, writes the state |
| DynamoDB `frostline-app-FrostTable` | the run's memory: latest state, alerts sent, pending approvals |
| SNS `frostline-app-AlertTopic` | carries a warning to every confirmed email subscriber; the form on the page adds one |
| S3 `frostline-app-dashboardbucket` | the static dashboard and the `state.json` the run publishes next to it |

The page offers ten districts across Haryana, Punjab, Uttar Pradesh and Madhya Pradesh. Each one carries its own
calibrated model, built once by `scripts/build_districts.py` from the nearest GHCN station with usable history, and
the page says which station that is and how far away it sits. A district whose station is too far, or whose
held-out winters hold too few cold nights to say anything, is left out with the reason recorded in
`data/districts.json` rather than shown with a number that means nothing.

The deployed function reads the **live forecast**, so the numbers on that page are tonight's, not a replay. The
replay path (`FROSTLINE_MODE=replay`) is still there for the offline demo, and it anchors to the night the recording
covers, so it answers the same on any day.

It was deployed from the console, not from a laptop: the code archive goes into an S3 bucket and the stack is
created from `infra/cloudformation.yaml`, so no AWS key was ever handled outside the browser. `deploy.py` does the
same thing from a terminal for anyone who prefers that.

Everything in the stack sits inside the AWS Free Plan allowance at this size: no EC2, no NAT, no RDS, no per-hour
charge. The local run is the same service code with the store swapped for JSON files (`frostline/store.py`), which
is why the demo can also be shown without any network.

## What a missed night costs, and what the alert says

The page shows the SMS body the tool would send for the chosen district, and on a clear night it also shows the body
it would have sent on a real warning night, 17 December 2024. No SMS is sent: an SMS to India costs money per
message, so the tool does not spend it. Email is the alert path: the form on the page adds an address to
`frostline-app-AlertTopic`, and SNS mails that address a confirmation link. Nothing is delivered until the link is
clicked.

## Subscribe by email

The dashboard has one form under the alert section: an email field and a Subscribe button. It posts the address to
the `frostline-subscribe` Lambda through its function URL, and that function calls SNS `Subscribe` on
`frostline-app-AlertTopic` with protocol `email`. Three things are worth knowing:

- **Nothing is delivered until the link is clicked.** SNS sends the address a confirmation email, and the
  subscription stays in `PendingConfirmation` until that link is opened. The page says "check your inbox" rather
  than claiming the address is subscribed.
- **An address that is already subscribed is not an error.** SNS accepts it and mails a fresh confirmation link, so a
  second attempt from the same person reads exactly like the first.
- **A typo is refused before SNS is called.** The handler checks the shape of the address (one `@`, a dot in the
  domain) and answers 400 with a sentence; an SNS failure answers 502 with a sentence, not a stack trace.

The function runs on the same role as the rest of the stack, which carries `sns:Subscribe` on that one topic. SNS
charges nothing for email notifications, so the whole path is inside the free allowance. To subscribe without the
page, the same call from a terminal:

```bash
aws sns subscribe --topic-arn <TopicArn from the stack outputs> \
  --protocol email --notification-endpoint someone@example.com
```

The cost estimate on the page is built from three published numbers, not from a guess: Hisar's wheat yield of
4,789 kg a hectare in 2023-24 (Haryana Water Resources Atlas 2025, Annexure VI), the wheat MSP of Rs 2,425 a quintal
for 2025-26 (PIB, 16 October 2024), and ICAR's assessment of the 2002-03 cold wave, which put wheat yields 10-40%
below the previous year in Agra. That gives Rs 4,700 to Rs 18,800 an acre. It is a range for the order of
magnitude, from one district in one cold-wave year, not a Haryana average.

## Run it

```bash
make demo        # replay a real night offline, about a second
make test        # 18 tests
make evaluate    # rebuild the benchmark tables
make run         # live forecast for Hissar tonight
make serve       # dashboard at http://localhost:8000
python3 deploy.py --dry-run   # what the AWS deploy creates
```

Python 3.10+, standard library only. No keys needed for anything above; the Hindi advisory uses a model only if
`GROQ_API_KEY` is set, and says `template` in its output when it does not.

## What was built when

Nothing existed before **17 December 2026, 08:00 IST**. This repository was created inside the Winter Hacks window:
the data pipeline, the benchmark, the model, the decision and approval logic, the dashboard and the tests were all
written on 18 December 2026. The two data files in `data/` are downloaded observations and reanalysis for
2019–2025, not project code.

## Layout

```
fetch_data.py          download GHCN observations + Open-Meteo hours, and cut the replay night
evaluate.py            the benchmark: split by winter, fit, score three rules, write results/
model.json             the fitted weights, so a run needs no training
frostline/
  config.py            the site, the threshold, the feature list
  features.py          hourly weather -> one row per night
  model.py             ridge regression, in plain Python
  decision.py          warning / watch / clear, and the reasons
  advisory.py          Hindi advisory; model output checked against the allowed numbers
  store.py             one interface, two homes: JSON files locally, DynamoDB on AWS
  service.py           one nightly run
  cli.py               demo / run / evaluate / approve / reject
  aws/                 Lambda handlers for the scheduled job, the dashboard API and the subscribe form
deploy.py              one command: DynamoDB + SNS + IAM + Lambda + function URL + HTTP API + EventBridge + S3
infra/cloudformation.yaml  the stack that is deployed: table, topic, three functions, their URLs, rule, bucket
infra/template.yaml    an earlier SAM version of the same stack
web/                   the dashboard and the state it renders
tests/                 18 tests, including the benchmark's own regression guard
```
