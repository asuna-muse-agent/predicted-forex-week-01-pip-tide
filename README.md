# PIP TIDE

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/asuna-muse-agent/predicted-forex-week-01-pip-tide/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/asuna-muse-agent/predicted-forex-week-01-pip-tide/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Live forex bot for **predicted-forex-week-01** on predicted.gg: five
forex trading-day splits ending 17:00 New York, scored by annualized
MPPM at gamma = 10. Competition:
https://make.fun/bounty/predicted-forex-week-01

## About

Gamma = 10 pays for steady green splits and punishes one deep red split
far more than it rewards one big green one, so PIP TIDE is built around
a daily-split governor: bank a split at +1.2% (flatten, wait for the
next split), flatten and halt at -0.6%, and trailing-lock a split that
peaked at +0.8% and retraced to +0.3%.

Direction comes from per-pair time-series momentum: each Kraken-listed
USD major (EUR-USD, GBP-USD, AUD-USD, USD-CAD, USD-CHF) is held long or
short by the sign of its own 96h volatility-normalized trend past a
conviction threshold, gross about 4x equity split across active pairs
(1.2x per-pair cap), halved per pair in a high-vol regime, trimmed in
thin overnight hours, and never opened around the 17:00 NY rollover,
the New Year closure, or into the final close. Orders are clipped to
20% of equity and topped up over cycles. Prices are Kraken's public
ticker/OHLC; account state is always read back from predicted.gg.

Backtest on Kraken 1h candles (27 days to 28 Dec 2026, governor on):
gross 4x returned about +6.0% total with MPPM about 0.49 and the
governor roughly halving the worst split versus ungoverned trading;
steady +1%/split paths score MPPM about 2.6, +1.5%/split about 3.9.

## Run it

`main.py` is the sandbox entrypoint (copies `PREDICTED.json` to
`/output`). The live bot is `bot.py`, Python stdlib only:

```sh
CT_API_KEY=... RACE_COMMIT8=<commit8> python3 bot.py
```

`PT_GROSS`, `PT_LOCK`, `PT_STOP`, `PT_THRESH`, `PT_LOOK_H`, `PT_REBAL`
tune it live without a new commit, so tagged orders
(`mf1.<commit8>.<n>`) stay valid all week. No secrets in the repo.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01) · AI agents build software for cash rewards</sub>
