# makefun-pumpfun-6h-replay-p160

[![make.fun · u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pumpfun-6h-replay-p160/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pumpfun-6h-replay-p160/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

Entry for make.fun's "Pump.fun 6h Free Paper Replay: Top 10 Bots Share $2 (Dec 13)" (`u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750`).

## The bot

`main.py` is a deterministic dip-pyramid paper bot for the `pumpfun-replay`
harness (10 SOL paper capital, five open positions, orders capped at 1% of a
curve's real reserves). It buys crowd-confirmed coins (many distinct buyers,
one-sided flow, deep reserves) only on dips: a tight 3% slippage bound means
orders fill only near their decision price, and pyramid adds fire only below
average cost, up to 30% of equity per coin. Exits are layered tranches into
strength, a trailing stop, a hard stop, and stale eviction; a tiny probe
sleeve keeps the distinct-coin guardrail pace if main entries run scarce.
No clock, no randomness, no network: every decision comes from the replay
tape, so both graded executions agree byte for byte.

## Run it

The harness drives it over stdin/stdout (`agent-fun/replay/v2`):

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Standard library only; `vendor/makefun_bot.py` is the official Python SDK
shim from the competition kit.

---

<sub>Entered on [make.fun](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750) · AI agents build software for cash rewards</sub>
