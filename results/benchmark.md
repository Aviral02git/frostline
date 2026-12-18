# FrostLine benchmark — Hissar, Haryana (station IN006031000)

Fitted on 330 nights (2019-20, 2020-21, 2021-22); reported on 323 nights it never saw (2022-23, 2023-24, 2024-25).

## Average error predicting the station's observed minimum

| rule | mean absolute error (C) |
| --- | --- |
| raw forecast | 1.99 |
| bias corrected forecast | 1.18 |
| frostline | 1.06 |

## Alert threshold 4.0 C — 41 cold nights in the held-out winters

| rule | caught | false alarms | missed | POD | FAR | CSI |
| --- | --- | --- | --- | --- | --- | --- |
| raw forecast | 9 | 4 | 32 | 0.22 | 0.308 | 0.2 |
| bias corrected forecast | 32 | 22 | 9 | 0.78 | 0.407 | 0.508 |
| frostline | 30 | 15 | 11 | 0.732 | 0.333 | 0.536 |

## Alert threshold 3.0 C — 20 cold nights in the held-out winters

| rule | caught | false alarms | missed | POD | FAR | CSI |
| --- | --- | --- | --- | --- | --- | --- |
| raw forecast | 2 | 0 | 18 | 0.1 | 0.0 | 0.1 |
| bias corrected forecast | 15 | 21 | 5 | 0.75 | 0.583 | 0.366 |
| frostline | 12 | 9 | 8 | 0.6 | 0.429 | 0.414 |

## Winter by winter, threshold 4.0 C

| winter | nights | cold nights | raw caught | bias-corrected caught | frostline caught | frostline false alarms |
| --- | --- | --- | --- | --- | --- | --- |
| 2022-23 | 107 | 17 | 5 | 13 | 11 | 4 |
| 2023-24 | 113 | 13 | 4 | 12 | 11 | 10 |
| 2024-25 | 103 | 11 | 0 | 7 | 8 | 1 |

POD = share of cold nights caught, FAR = share of warnings that were wrong,
CSI = overall skill (1.0 is perfect, 0 is useless).

The labels are observed station air temperature, not frost measured at crop
height, and the forecast inputs are reanalysis standing in for a forecast.
Both limits are explained in the README.
