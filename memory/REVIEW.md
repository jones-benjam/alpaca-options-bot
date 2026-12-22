# Review of the bot's trades

Generated Mon Dec 21, 2026, 11:39 PM ET (market closed) by `python3 bot.py memory`. Do not edit by hand; it is rewritten every day.
This report is produced by fixed rules, not by an AI model. It describes what happened; it does not predict anything.

## Scoreboard

- **Sleeve:** $100,136 on $100,000 of capital (+$136).
- **Closed trades:** 5, of which 1 made money (20%).
- **Banked profit or loss:** -$1,757.
- **Typical winner and loser:** +$70 against -$457.
- **Best and worst:** #1 COIN +$70, #2 NFLX -$732.
- **Market mood now:** bull.

## Things to look at first

- **Losing streak:** the last 4 closed trades all lost money.

## Open bets

| Bet | Paid | Now | Result so far |
|---|---|---|---|
| 1 MSTR 01/15 90P | $13.30 | $31.97 | +140% |
| 1 IWM 01/29 266C | $6.64 | $7.65 | +15% |
| 1 NFLX 01/29 63P | $4.35 | $3.60 | -17% |

## Where the profit and loss came from

Closed trades only. With this few trades these tables show what happened, not what works.

### By kind of bet

| | Trades | Won | Profit |
|---|---|---|---|
| three-week bet | 5 | 1 of 5 | -$1,757 |

### By who chose it

| | Trades | Won | Profit |
|---|---|---|---|
| the rules alone | 5 | 1 of 5 | -$1,757 |

### By direction

| | Trades | Won | Profit |
|---|---|---|---|
| puts (bets on a fall) | 2 | 1 of 2 | -$662 |
| calls (bets on a rise) | 3 | 0 of 3 | -$1,095 |

### By the market's mood when the bet was placed

| | Trades | Won | Profit |
|---|---|---|---|
| falling | 1 | 0 of 1 | -$362 |
| mixed | 1 | 0 of 1 | -$495 |
| rising | 3 | 1 of 3 | -$900 |

### By the reason it was sold

| | Trades | Won | Profit |
|---|---|---|---|
| trailing stop | 1 | 1 of 1 | +$70 |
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
| The rules' top three | 36 | 18 of 36 | +0.34% | +3.54% |

## Where the rest of the memory lives

- `memory/trades.csv`: every trade, one row each.
- `memory/market.csv`: the market's mood and strongest signals, one row a day.
- `memory/LESSONS.md`: what the team has learned so far, written by hand.
- `memory/candidates.csv`, `memory/news.csv`: each day's signals and headlines.
- `memory/DIARY.md`, `memory/TRADER_NOTES.md`, `memory/shadow_picks.csv`: written by the trader persona, a local AI model (see `trader.py`).
- `STRATEGY_LOG.md`: every rule change with its date and reason, and the daily record.
