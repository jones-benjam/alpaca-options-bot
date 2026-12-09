# Review of the bot's trades

Generated Wed Dec 9, 2026, 12:46 AM ET (market closed) by `python3 bot.py memory`. Do not edit by hand; it is rewritten every day.
This report is produced by fixed rules, not by an AI model. It describes what happened; it does not predict anything.

## Scoreboard

- **Sleeve:** $101,924 on $100,000 of capital (+$1,924).
- **Closed trades:** 1, of which 0 made money (0%).
- **Banked profit or loss:** -$238.
- **Best and worst:** #4 IWM -$238, #4 IWM -$238.
- **Market mood now:** bear.

## Things to look at first

- **Bets against the market's mood:** #6 IWM call (2026-12-08). The rules have blocked these for same-day bets since Nov 11, so this looks like a bug.

## Open bets

| Bet | Paid | Now | Result so far |
|---|---|---|---|
| 1 COIN 01/15 110P | $11.50 | $16.71 | +45% |
| 4 NFLX 01/15 61P | $3.25 | $3.53 | +8% |
| 1 MSTR 01/15 90P | $13.30 | $27.06 | +103% |
| 1 AAPL 01/15 355C | $9.55 | $10.68 | +12% |
| 1 IWM 01/22 271C | $7.16 | $7.56 | +6% |

## Where the profit and loss came from

Closed trades only. With this few trades these tables show what happened, not what works.

### By kind of bet

| | Trades | Won | Profit |
|---|---|---|---|
| three-week bet | 1 | 0 of 1 | -$238 |

### By who chose it

| | Trades | Won | Profit |
|---|---|---|---|
| the rules alone | 1 | 0 of 1 | -$238 |

### By direction

| | Trades | Won | Profit |
|---|---|---|---|
| calls (bets on a rise) | 1 | 0 of 1 | -$238 |

### By the market's mood when the bet was placed

| | Trades | Won | Profit |
|---|---|---|---|
| rising | 1 | 0 of 1 | -$238 |

### By the reason it was sold

| | Trades | Won | Profit |
|---|---|---|---|
| rebalance+stop | 1 | 0 of 1 | -$238 |

## What the bot did with the AI trader's suggestions

Dionysus is the AI trader; Midas is the bot and its rules.

Picks of 3/5 or more are tried first the next trading day, if the rules still approve them. **Turned off (AI_PICKS=0).**

No suggestions yet.

## The trader's own picks, scored against the rules

Neither set is traded. Each pick is judged on what the stock did afterwards, in the direction of the pick. With only a handful of picks this is a scoreboard, not proof of skill.

| | Picks scored | Right after 1 day | Average 1-day move | Average 5-day move |
|---|---|---|---|---|
| The rules' top three | 12 | 4 of 12 | -1.26% | +0.99% |

## Where the rest of the memory lives

- `memory/trades.csv`: every trade, one row each.
- `memory/market.csv`: the market's mood and strongest signals, one row a day.
- `memory/LESSONS.md`: what the team has learned so far, written by hand.
- `memory/candidates.csv`, `memory/news.csv`: each day's signals and headlines.
- `memory/DIARY.md`, `memory/TRADER_NOTES.md`, `memory/shadow_picks.csv`: written by the trader persona, a local AI model (see `trader.py`).
- `STRATEGY_LOG.md`: every rule change with its date and reason, and the daily record.
