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

### Tue Dec 1, 2026, 6:00 pm: Dionysus gets a real memory (no rule change)

- **What:** Dionysus's memory moves from a dozen Markdown and CSV files in
  git to one SQLite database on the Mac mini (`dionysus_memory.py`). It holds
  Midas's daily facts, every model call (with the model's build and a hash of
  the prompt), picks, risk flags, outcomes and his notes, searchable by text.
  He recalls the five past days whose book looked most like today's and what
  followed. The contest is loaded too, marked as contest data. His outputs
  and a heartbeat go to a token-protected inbox on the Fly app every 30
  minutes instead of a git commit each time. The Mac mini commits only a
  daily log and the market archive; GitHub's daily job writes Midas's
  records. His nightly settings-tuning step is off unless `AI_TUNING=1`.
- **Why:** The contest's file memory caused merge conflicts and conflict
  markers (Nov 24), about 13 commits a day, prompts that grew every day, and
  a Mac mini that went quiet for days without anyone noticing.
- **Effect:** No change to trading. The dashboard shows when the Mac mini
  last checked in. Nothing Dionysus sends can place an order or change a
  setting.

## Daily record

Written automatically after each close once Run 2 is trading.

| Date | Whole account | Account day | Bot's sleeve | Sleeve day | Sleeve profit | SPY day | SPY since start | Holding at close | Trades |
|---|---|---|---|---|---|---|---|---|---|
