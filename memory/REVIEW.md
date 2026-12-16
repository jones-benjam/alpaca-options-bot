# Review of the bot's trades

Generated Wed Dec 16, 2026, 4:32 PM ET (market closed) by `python3 bot.py memory`. Do not edit by hand; it is rewritten every day.
This report is produced by fixed rules, not by an AI model. It describes what happened; it does not predict anything.

## Scoreboard

- **Sleeve:** $101,094 on $100,000 of capital (+$1,094).
- **Closed trades:** 4, of which 1 made money (25%).
- **Banked profit or loss:** -$1,025.
- **Typical winner and loser:** +$70 against -$365.
- **Best and worst:** #1 COIN +$70, #5 AAPL -$495.
- **Market mood now:** bear.

## Things to look at first

- **Bets against the market's mood:** #7 IWM call (2026-12-14). The rules have blocked these for same-day bets since Nov 11, so this looks like a bug.

## Open bets

| Bet | Paid | Now | Result so far |
|---|---|---|---|
| 4 NFLX 01/15 61P | $3.25 | $3.33 | +2% |
| 1 MSTR 01/15 90P | $13.30 | $36.02 | +171% |
| 1 IWM 01/29 266C | $6.64 | $4.80 | -28% |

## Where the profit and loss came from

Closed trades only. With this few trades these tables show what happened, not what works.

### By kind of bet

| | Trades | Won | Profit |
|---|---|---|---|
| three-week bet | 4 | 1 of 4 | -$1,025 |

### By who chose it

| | Trades | Won | Profit |
|---|---|---|---|
| the rules alone | 4 | 1 of 4 | -$1,025 |

### By direction

| | Trades | Won | Profit |
|---|---|---|---|
| puts (bets on a fall) | 1 | 1 of 1 | +$70 |
| calls (bets on a rise) | 3 | 0 of 3 | -$1,095 |

### By the market's mood when the bet was placed

| | Trades | Won | Profit |
|---|---|---|---|
| rising | 2 | 1 of 2 | -$168 |
| falling | 1 | 0 of 1 | -$362 |
| mixed | 1 | 0 of 1 | -$495 |

### By the reason it was sold

| | Trades | Won | Profit |
|---|---|---|---|
| trailing stop | 1 | 1 of 1 | +$70 |
| rebalance+stop | 1 | 0 of 1 | -$238 |
| stop loss | 2 | 0 of 2 | -$857 |

## What the bot did with the AI trader's suggestions

Dionysus is the AI trader; Midas is the bot and its rules.

Picks of 3/5 or more are tried first the next trading day, if the rules still approve them. **Turned off (AI_PICKS=0).**

No suggestions yet.

## The trader's own picks, scored against the rules

Neither set is traded. Each pick is judged on what the stock did afterwards, in the direction of the pick. With only a handful of picks this is a scoreboard, not proof of skill.

| | Picks scored | Right after 1 day | Average 1-day move | Average 5-day move |
|---|---|---|---|---|
| The rules' top three | 27 | 15 of 27 | +0.77% | +0.91% |

## Where the rest of the memory lives

- `memory/trades.csv`: every trade, one row each.
- `memory/market.csv`: the market's mood and strongest signals, one row a day.
- `memory/LESSONS.md`: what the team has learned so far, written by hand.
- `memory/candidates.csv`, `memory/news.csv`: each day's signals and headlines.
- `memory/DIARY.md`, `memory/TRADER_NOTES.md`, `memory/shadow_picks.csv`: written by the trader persona, a local AI model (see `trader.py`).
- `STRATEGY_LOG.md`: every rule change with its date and reason, and the daily record.
