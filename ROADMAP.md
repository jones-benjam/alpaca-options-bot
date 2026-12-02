# Roadmap: Run 2

About six months, from Dec 2, 2026. Each step comes from a measured contest
error ([research/contest_review/](research/contest_review/)). Rules change only
at the monthly review, with out-of-sample evidence ([POLICY.md](POLICY.md)).

## Done before day one

- **Contest archived** (`contest_2026/`, tag `contest-final`).
- **Dionysus's memory:** one database on the Mac mini, recall by situation, a
  token-protected inbox on the Fly app, a heartbeat, and a daily audit log.
- **Phase 0:** contest features off, the new account, 12-1 month momentum as
  the control, 45-day options sold at 21 days, 1.5% max loss per bet.
- **First risk checks** (part of Phase 1): exposure caps, premium cap, stress
  test, concentration caps, checked before every entry; POLICY.md enforced at
  startup.

- **Phase 1:** the 3 pm trim, drawdown brakes from the high-water mark
  (-10/-15/-25%), monthly risk capital, losing-streak halving, a daily risk
  read (SPY's 200-day average and 5-day volatility; size only), and the
  dashboard's risk panel.

## Next

**Priority (Dec 2):** the research question needs about 1,000 data points,
and live trading gives about 40 in six months (POLICY.md). So the order is:
1. Phase 2's debit spreads, which carry less exposure per bet, so more bets
   fit under the caps.
2. Phase 3's shadow books, with many virtual trades a month under the same
   risk engine.
3. Per-trade attribution into market, sector and stock parts.
4. A risk-matched SPY on the dashboard.

Phase 1's open items and the rest follow.


**Phase 1, still open**
- VIX against VIX3M in the risk read (needs a data source outside Alpaca).
- "Independent bets" on the dashboard (needs pairwise correlations).

**Phase 1b: operations (error 7)**
- Done Dec 1: tests on every PR (Python 3.9 and 3.12), and a watchdog every
  30 minutes that opens a GitHub issue if Midas is down or stale, the Mac mini
  is quiet, or a brake fires. Still open: branch protection (with your OK),
  and alerting when the live code is not `main` or a setting changed unlogged.
- The live git commit shown in `/api/state`; state changes logged once.
- `memory/config_changes.csv`: every setting that differs from the last run.

**Phase 2: instruments (error 4)**
- 45-day debit spreads (buy at the money, sell 0.25 delta) as one multi-leg
  order and one trade. The account is approved for level 3. Exits: 60% of
  max value, -50% stop, 21 days left, the signal turning.
- Done Dec 1: `data/earnings.json` (weekly, Alpha Vantage) and
  `data/macro_calendar.json` (official Fed, CPI and jobs dates).

**Phase 3: the lab (error 1)**
- Strategy interface; momentum ported as the control.
- Walk-forward tests on real option prices, with costs, and a trial log with
  the deflated Sharpe ratio.
- Shadow books (every name, every month) on live prices with the same risk
  engine. Live trades alone (about 40 in six months) cannot prove an edge.
- Every closed trade split into market, sector and stock parts.
- Candidates: index put spreads (the volatility premium), momentum with a
  volatility filter, and a sentiment overlay.
- A strategy gets capital only if it beats SPY out of sample, has a deflated
  Sharpe above 0, and holds up in 3+ months of shadow trading.

**Phase 4: Dionysus as risk officer (errors 6, 1)**
- Reduce-only actions: block a direction or a symbol (at most 5 days), or
  cut a position by up to 50% a day. Nothing he outputs can add risk.
- He covers what the caps cannot measure: events, linked stories, bad data.
  Every flag cites a fact Midas re-checks.
- Log-only for 2 weeks, then applied automatically; a person can still veto. Scored monthly by
  what the blocked trades or trimmed positions would have made.
- Picks recorded and scored only, until 400+ beat the rules at p < 0.05.
- Sentiment scores and a weekly letter, every number checked.

## Timeline

| Month | Milestones |
|---|---|
| 1 (Dec) | Phase 0 live at small size; Phase 1 and 1b; Dionysus log-only |
| 2 | Phase 2 spreads; the lab and shadow books running |
| 3 | First formal review: compare the control with candidates |
| 4-5 | Promote only what passes; raise limits at most +25% a month after a clean month |
| 6 | Final review: deflated Sharpe, worst drawdown, information ratio vs SPY, the risk officer's cost or benefit, the pick test. Continue, redesign or stop |

The contest-era roadmap is in [contest_2026/ROADMAP.md](contest_2026/ROADMAP.md).
