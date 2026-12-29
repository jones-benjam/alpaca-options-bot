# Review of the bot's trades

Generated Mon Dec 28, 2026, 10:42 PM ET (market closed) by `python3 bot.py memory`. Do not edit by hand; it is rewritten every day.
This report is produced by fixed rules, not by an AI model. It describes what happened; it does not predict anything.

## Scoreboard

- **Sleeve:** $99,031 on $100,000 of capital (-$969).
- **Closed trades:** 6, of which 2 made money (33%).
- **Banked profit or loss:** -$287.
- **Typical winner and loser:** +$770 against -$457.
- **Best and worst:** #3 MSTR +$1,470, #2 NFLX -$732.
- **Market mood now:** bull.

## Against SPY, allowing for risk

Official closes from 2026-12-02 to 2026-12-24 (17 trading days).

| | Return |
|---|---|
| Midas's account | -0.76% |
| SPY | +0.45% |
| Risk-matched SPY | -0.04% |

Risk-matched SPY is SPY scaled to Midas's average net exposure, -7.9% of the account (average gross exposure was 34.9%). Exposure is an estimate from closing prices; each day is in `memory/exposure.csv`.

## Things to look at first

- Nothing flagged.

## Open bets

| Bet | Paid | Now | Result so far |
|---|---|---|---|
| 1 IWM 01/29 266C | $6.64 | $6.30 | -5% |
| 1 NFLX 01/29 63P | $4.35 | $2.70 | -38% |
| 1 MSTR 01/29 60P | $7.25 | $4.65 | -36% |
| 1 COIN 01/29 95P | $6.15 | $5.95 | -3% |
| 1 NVDA 02/05 140P | $9.40 | $7.50 | -20% |
| 1 AAPL 02/05 355C | $7.35 | $7.22 | -2% |

## Where the profit and loss came from

Closed trades only. With this few trades these tables show what happened, not what works.

### By kind of bet

| | Trades | Won | Profit |
|---|---|---|---|
| three-week bet | 6 | 2 of 6 | -$287 |

### By who chose it

| | Trades | Won | Profit |
|---|---|---|---|
| the rules alone | 6 | 2 of 6 | -$287 |

### By direction

| | Trades | Won | Profit |
|---|---|---|---|
| puts (bets on a fall) | 3 | 2 of 3 | +$808 |
| calls (bets on a rise) | 3 | 0 of 3 | -$1,095 |

### By the market's mood when the bet was placed

| | Trades | Won | Profit |
|---|---|---|---|
| rising | 4 | 2 of 4 | +$570 |
| falling | 1 | 0 of 1 | -$362 |
| mixed | 1 | 0 of 1 | -$495 |

### By the reason it was sold

| | Trades | Won | Profit |
|---|---|---|---|
| trailing stop | 2 | 2 of 2 | +$1,540 |
| rebalance+stop | 1 | 0 of 1 | -$238 |
| stop loss | 3 | 0 of 3 | -$1,589 |

## What the bot did with the AI trader's suggestions

Dionysus is the AI trader; Midas is the bot and its rules.

Picks of 3/5 or more are tried first the next trading day, if the rules still approve them. **Turned off (AI_PICKS=0).**

No suggestions yet.

## The trader's own picks, scored against the rules

Neither set is traded. Each pick is judged on what the stock did afterwards, in the direction of the pick. With only a handful of picks this is a scoreboard, not proof of skill.

| | Picks scored | Right after 1 day | Average 1-day move | Average 5-day move |
|---|---|---|---|---|
| Dionysus (AI persona) | 26 | 8 of 26 | -1.31% | -1.86% |
| The rules' top three | 48 | 23 of 48 | -0.06% | +0.51% |

## Where the rest of the memory lives

- `memory/trades.csv`: every trade, one row each.
- `memory/market.csv`: the market's mood and strongest signals, one row a day.
- `memory/exposure.csv`: how much market exposure Midas carried at each close.
- `memory/LESSONS.md`: what the team has learned so far, written by hand.
- `memory/candidates.csv`, `memory/news.csv`: each day's signals and headlines.
- `memory/DIARY.md`, `memory/TRADER_NOTES.md`, `memory/shadow_picks.csv`: written by the trader persona, a local AI model (see `trader.py`).
- `STRATEGY_LOG.md`: every rule change with its date and reason, and the daily record.
