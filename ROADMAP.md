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

## Next

**Phase 1: the rest of the risk engine (errors 2, 3, 8)**
- Trim back under the caps and the stress limits at 3:00 pm daily, not weekly.
- Drawdown brakes from the high-water mark: -10% halves the bet size, -15%
  stops new bets, -25% sells everything. Resuming takes a person's sign-off.
- Risk capital fixed on the first trading day of each month.
- After 4 losses in a row, halve the size until 2 winners or a new high.
- Dashboard: net/gross exposure, premium, stress results, independent bets,
  drawdown and brake level.
- A daily risk read (5-day volatility, the day's range, SPY against its
  200-day average, VIX against VIX3M) that sets size only, never direction.

**Phase 1b: operations (error 7)**
- Tests on every PR (GitHub Actions); branch protection, with your OK.
- A daily watchdog that opens a GitHub issue if Fly is down or stale, the Mac
  mini is quiet, the live code is not `main`, or a setting changed unlogged.
- The live git commit shown in `/api/state`; state changes logged once.
- `memory/config_changes.csv`: every setting that differs from the last run.

**Phase 2: instruments (error 4)**
- 45-day debit spreads (buy at the money, sell 0.25 delta) as one multi-leg
  order and one trade. The account is approved for level 3. Exits: 60% of
  max value, -50% stop, 21 days left, the signal turning.
- `data/earnings.json` and `data/macro_calendar.json`, updated weekly.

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
- Log-only for 2 weeks, then live with a person's veto. Scored monthly by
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
