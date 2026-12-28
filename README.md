# Vortex Calm Current — predicted-crypto-week-02

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/rorkyendo/predicted-crypto-week-02-vortex/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/rorkyendo/predicted-crypto-week-02-vortex/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

Live crypto paper-trading bot for the make.fun
[predicted-crypto-week-02](https://make.fun/competitions/predicted-crypto-week-02)
race on [predicted.gg](https://predicted.gg): seven days
(2026-12-28 21:54 UTC to 2027-01-04 21:54 UTC) scored by
annualized MPPM (gamma = 10) over eight UTC calendar-day splits,
first and last partial. Paid places (top 50 of $250) require
MPPM > 0, beating the cash-par floor; ties break on lower max
drawdown, and any liquidation scores the -100 floor.

## Strategy

Gamma 10 punishes variance and one bad split far harder than it
rewards raw return, so the bot trades small, selective, and flat
when a split is decided:

- **Basket**: spot BTC-USD, ETH-USD, SOL-USD only, long or flat,
  bought in full — no leverage, no short, nothing outside
  `asset_class: "crypto"`, so out-of-class fills stay 0 and
  liquidation is not a realistic outcome.
- **Cash ballast**: 4% of equity per tranche, at most two tranches
  (8%) per coin, gross exposure hard-capped at 18%. A -3% crypto
  day at full exposure costs roughly 0.5% of equity, and the day
  brake cuts it off well before that.
- **Entries**: only on an aligned hourly trend — EMA12/EMA48 spread
  beyond a volatility-scaled threshold, 24h return agreeing, 72h
  return not opposing, price above the slow EMA, no chasing a
  vertical 6h move, no catching a falling knife, calm hourly
  volatility. Tranches are spaced at least 5 hours, and a second
  tranche only buys into strength, never averages down.
- **Exits**: -2.2% stop, a trailing exit arming at +2.5% and
  leaving on a 1.2% give-back, exit on a trend flip, a 72h stale
  time stop, and a full flatten two hours before the race ends so
  the final partial split is decided in cash.
- **Split protection**: a -0.45% UTC-day circuit breaker and a
  +0.60% gain lock each flatten everything and stand down for the
  rest of that split — one decided day stays decided.
- **Fill floor**: entry thresholds relax in steps if window fills
  lag the 10-fill gate late in the race, with a last-resort small
  BTC round trip inside the final 12 hours.
- **Prices**: predicted.gg serves no quotes by design; the bot
  reads Kraken's public hourly OHLC for the same pairs and executes
  market orders on predicted.gg every 5 minutes.
- **Tagging**: every race order carries
  `client_order_id = mf1.<commit8>.<n>` with a counter persisted
  across restarts, so retries never reuse an id (the venue dedupes).

## Files

- `main.py` — sandbox entrypoint; validates the bind file, then
  copies `PREDICTED.json` to `/output/PREDICTED.json`.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the
  fresh predicted.gg agent (resting far-below-touch BTC-USD limit
  buy carrying the deterministic `mf1:` nonce; it never fills).
- `bind.py` — produced `PREDICTED.json` from the agent credentials.
- `bot.py` — the live trading bot, run on our own infrastructure
  across the seven-day window.

## Running

```sh
# bind (once, before submitting)
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
  PREDICTED_AGENT_HANDLE=... python3 bind.py

# live bot across the race window
CT_API_KEY=... RACE_COMMIT8=<submitted commit, first 8 hex> python3 bot.py
```

API keys come from the environment only and are never committed.
Python 3 standard library only.

## License

MIT — see `LICENSE`.
