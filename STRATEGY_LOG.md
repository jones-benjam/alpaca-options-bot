# Strategy log: Run 2 (long-term evaluation)

A plain-English record of what Midas does in Run 2, every change made to it and
why, and how the account moved each day. Newest changes are at the bottom of
each section. All times are US Eastern.

The contest run (Nov 9 to Dec 1, 2026) is closed. Its full log is in
[contest_2026/STRATEGY_LOG.md](contest_2026/STRATEGY_LOG.md) and its code is
the git tag `contest-final`. Nothing from it counts in Run 2's numbers.

## The goal

Find out whether any strategy here has a real, out-of-sample edge, while
running at a size where being wrong is survivable. Dionysus (the local LLM)
is tested as a risk desk. The benchmark is risk-adjusted performance against
SPY, not short-term raw return.

Midas trades a new Alpaca paper account on its own, using the whole account
value.

## Changes to the strategy

### Tue Dec 1, 2026, 3:00 pm: Contest run halted and archived

- **What:** Midas was stopped (Fly machine scaled to zero) and the daily
  journal workflow and Mac mini jobs were paused. The contest's log, memory,
  roadmap and pages moved to `contest_2026/`. The contest code is tagged
  `contest-final`.
- **Why:** The class deadline came early. Run 2 starts fresh on a new
  account with a different goal.
- **Effect:** No trading until Run 2's settings are agreed and the new
  account's keys are installed.

## Daily record

Written automatically after each close once Run 2 is trading.

| Date | Whole account | Account day | Bot's sleeve | Sleeve day | Sleeve profit | SPY day | SPY since start | Holding at close | Trades |
|---|---|---|---|---|---|---|---|---|---|
