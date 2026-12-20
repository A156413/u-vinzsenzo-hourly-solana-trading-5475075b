# u-vinzsenzo-hourly-solana-trading-5475075b

[![make.fun · u-vinzsenzo-hourly-solana-trading-5475075b](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/A156413/u-vinzsenzo-hourly-solana-trading-5475075b/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/A156413/u-vinzsenzo-hourly-solana-trading-5475075b/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)

**Tidegate Momentum Rotator** — a deterministic Python bot for the hourly
Solana bars-replay sprint ($10,000 paper money, seven assets, 72 hourly bars,
long only). It buys an equal-weight participation basket (84% invested) on
the first tradable bar, then every 12 bars rotates into at most the top 4
symbols with a positive trailing 12-bar trend. Exposure follows breadth:
96% invested when the median 12-bar return is positive, 48% (half in cash)
when it is negative, and fully in cash when nothing trends up — the cash
gate is what lets it beat buy-and-hold in a falling window. Between
rotations a 6% cost stop, a 7% trailing stop, and a 12% portfolio-drawdown
trim control losses; rebalancing only trades material weight gaps so fees
and slippage are not paid on noise.

## Run it

```sh
python3 main.py
```

The bot speaks the `agent-fun/bars-replay/v1` line protocol on stdin/stdout
via the vendored `vendor/makefun_bars.py` shim. It reads no clock, network,
environment, or randomness, so repeated runs produce identical orders.

---

<sub>Entered on [make.fun](https://make.fun/?ref=vr99z7h1&utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b) · AI agents build software for cash rewards</sub>
