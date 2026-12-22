# Review of the bot's trades

Generated Tue Dec 22, 2026, 2:49 PM ET by `python3 bot.py memory`. Do not edit by hand; it is rewritten every day.
This report is produced by fixed rules, not by an AI model. It describes what happened; it does not predict anything.

## Scoreboard

- **Sleeve:** $100,024 on $100,000 of capital (+$24).
- **Closed trades:** 5, of which 1 made money (20%).
- **Banked profit or loss:** -$1,757.
- **Typical winner and loser:** +$70 against -$457.
- **Best and worst:** #1 COIN +$70, #2 NFLX -$732.
- **Market mood now:** bull.

## Against SPY, allowing for risk

Official closes from 2026-12-02 to 2026-12-21 (14 trading days).

| | Return |
|---|---|
| Midas's account | +0.10% |
| SPY | -0.71% |
| Risk-matched SPY | +0.08% |

Risk-matched SPY is SPY scaled to Midas's average net exposure, -10.7% of the account (average gross exposure was 38.0%). Exposure is an estimate from closing prices; each day is in `memory/exposure.csv`.

## Things to look at first

- Nothing flagged.

## Open bets

| Bet | Paid | Now | Result so far |
|---|---|---|---|
| 1 MSTR 01/15 90P | $13.30 | $32.50 | +144% |
| 1 IWM 01/29 266C | $6.64 | $6.22 | -6% |
| 1 NFLX 01/29 63P | $4.35 | $3.38 | -22% |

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
| Dionysus (AI persona) | 17 | 5 of 17 | -1.71% | -1.63% |
| The rules' top three | 39 | 19 of 39 | +0.21% | +3.39% |

## Where the rest of the memory lives

- `memory/trades.csv`: every trade, one row each.
- `memory/market.csv`: the market's mood and strongest signals, one row a day.
- `memory/exposure.csv`: how much market exposure Midas carried at each close.
- `memory/LESSONS.md`: what the team has learned so far, written by hand.
- `memory/candidates.csv`, `memory/news.csv`: each day's signals and headlines.
- `memory/DIARY.md`, `memory/TRADER_NOTES.md`, `memory/shadow_picks.csv`: written by the trader persona, a local AI model (see `trader.py`).
- `STRATEGY_LOG.md`: every rule change with its date and reason, and the daily record.
