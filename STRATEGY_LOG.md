# Strategy log: Run 2 (long-term evaluation)

A plain-English record of what Midas does in Run 2, every change made to it and
why, and how the account moved each day. Newest changes are at the bottom of
each section. All times are US Eastern.

The contest run (Nov 9 to Dec 1, 2026) is closed. Its full log is in
[contest_2026/STRATEGY_LOG.md](contest_2026/STRATEGY_LOG.md) and its code is
the git tag `contest-final`. Nothing from it counts in Run 2's numbers.

## The goal

**Run 2 is research, not a contest.** Can a rules-based options bot, with an
AI risk desk, beat the market (SPY) **consistently**? That means on a
risk-adjusted basis, out of sample, over months rather than weeks. Every
trade, shadow trade and risk flag is a data point toward the answer. Success
is a trustworthy answer, whether it turns out to be yes or no. The criteria
for yes, no and inconclusive were written down before any results, in
[POLICY.md](POLICY.md).

Midas trades a new Alpaca paper account on its own, using the whole account
value. The limits it must stay inside are in [POLICY.md](POLICY.md).

## The strategy in plain English (from Dec 2, 2026)

- **What it buys:** an option about 45 days from expiry, at the money, on a
  stock in its list of 16. It is sold with 21 days left, at a -50% stop, by the
  trailing and profit-taking rules, or if the signal turns.
- **Which way:** each stock's return from 12 months ago to 1 month ago. Up
  means a call, down means a put. This momentum rule is the **control**: the
  baseline every other idea must beat. It is not believed to have an edge.
- **How big:** each bet's premium, which is the most it can lose, is at most
  1.5% of the account. Profits are not recycled into bigger bets.
- **Risk checks before every entry:** SPY-equivalent exposure at most 30% net
  and 60% gross; option value at most 20%; a 5% SPY move may cost at most 5%,
  and a 15% move in one stock at most 2%; at most 2 related stocks and 5 bets
  the same way. A bet that would break a limit is cut to the size that fits,
  or skipped (`x_risk_...` in the log).
- **Same-day (0DTE) bets:** still on, at 0.5% each, and under evaluation.
  They must pass the same checks, which in practice rarely allow one (see below).
- **Brakes (from Dec 2, Phase 1):** measured from the account's highest value
  so far. At -10%, new bets are halved; at -15%, no new bets; at -25%, it sells
  everything with limit orders and stops until a person resumes it.
- **Steady sizing:** bet sizes are a share of the account's value at the start of
  each month, so a good week does not make the next bets bigger. Four losing
  trades in a row halve them until two winners. On days when SPY is below its
  200-day average or has been swinging hard, they are halved too.
- **3 pm trim:** if winners have grown the book past a limit, it is sold back
  inside before the overnight gap (`x_rebalance`).
- **Floor:** at a 25% loss from the start it also sells everything and stops.
- **Dionysus:** no say over trades, sizes or settings. His new role as a
  reduce-only risk officer comes in a later phase.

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

### Tue Dec 1, 2026, 4:30 pm: What went wrong in the contest, measured (no rule change)

- **What:** Eight errors from the contest, each measured on real data before
  deciding what to change. Scripts and details:
  [research/contest_review/](research/contest_review/).
  1. **No stock-picking edge.** Profit came from market direction (a +1.8%
     average favourable move from the market vs +0.7% from selection, which
     was indistinguishable from luck). Every faster market-mood signal tested
     on 2021-26 read the market slightly the wrong way; volatility, not
     direction, is what can be read day to day. Momentum measured against
     sector funds did not help either.
  2. **One bet disguised as nine.** On Nov 20 the book was about -930% of the
     sleeve in SPY-equivalent exposure: 1.6 independent bets. Position counts
     would not have caught it; an exposure cap would.
  3. **Bets grew with the sleeve.** The same trades at fixed size would have
     ended +53% instead of -71%; at 1.5% max loss, the worst drop was -7%.
  4. **The option punished being right.** On 2,190 real-price trades, a
     14-day option lost money 42% of the time the stock moved the right way,
     a 45-day at-the-money option 22%, a 45-day debit spread 9%. None has an
     edge on its own; the spread needs about 6 times fewer trades to show one.
  5. **Rules changed after P&L.** There were 13 changes in 15 trading days, each
     within a day of a big move. Risk went up after gains and swung back and
     forth after losses, and some changes went live through Fly secrets
     without review.
  6. **Dionysus warned, without authority.** His notes flagged the one-way
     book on Nov 18-20 while his picks added more puts. A 5-day block on new
     puts would have saved about $9k; the bigger loss came from positions
     already held.
  7. **Silent failures.** 114 of 213 commits were automated, the Mac mini
     went quiet for about 4.5 days unnoticed, and failing tests reached a PR.
  8. **Gaps.** A 5% SPY day is about 1 in 500, and one stock can gap 19% on
     its own. Selling at the Nov 25 gap open was not the mistake; the loss
     happened overnight. The defence is sizing before the gap.
- **What it decided:** the fixes below (Phase 0 now), and the plan in
  [ROADMAP.md](ROADMAP.md).

### Tue Dec 1, 2026, 7:00 pm: Run 2, Phase 0, with the first risk checks

- **What:** The contest's machinery is off: final bet, top-up, lead lock,
  dip calls, put switching, end date, and Dionysus's picks, cash-freeing and
  settings changes. Run 2 starts on Dec 2 with $100,000 on a new account.
  Momentum switches to 12-1 month and no longer depends on the market's mood.
  Options are about 45 days out, at the money, sold with 21 days left; stop
  -50%. Bets are 1.5% of the account (contest: 40%); same-day bets 0.5%
  (contest: 30%). New `risk.py` checks exposure, premium, the stress test and
  concentration before every entry. New [POLICY.md](POLICY.md) holds the hard
  limits: Midas refuses to start outside them, or if a risk setting is set
  through Fly secrets without a stated reason. The five contest overrides on
  Fly were removed. Broadcom's Dec 9 earnings date is entered.
- **Why:** The measurements above. This is a starting point sized for
  measuring, not for winning.
- **Effect:** On Dec 1's real option chains, the first day's book would be
  about 4 small positions: net exposure +13%, gross 52%, options 4.7% of the
  account, and about +/-1% on a 5% SPY move. AMD and AVGO are skipped because
  one contract costs more than 1.5% (spreads fix that). A same-day bet is
  about 37% SPY-equivalent per contract, so the net cap blocks it almost
  always; whether to keep that is a decision for the monthly review.

### Tue Dec 1, 2026, 9:00 pm: Phase 1, the rest of the risk engine

- **What:** Drawdown brakes from the high-water mark (rebuilt each day from
  Alpaca's own end-of-day values, so restarts lose nothing): -10% halves new
  bets, -15% stops them, -25% sells everything and stops. The brake's sales use
  limit orders (the mid price, then the bid), never market orders, and retry on
  the next pass. A brake needs three passes in a row, and garbage quotes cannot
  fake one. A 3 pm trim sells the book back inside every limit before the
  overnight gap. Bet size is set from the account's value at the start of the
  month. Four losers in a row halve bets until two winners or a new high. A
  daily risk read halves bets when SPY is below its 200-day average or its last
  5 days were wilder than 25% a year. The dashboard's risk panel replaces the
  lead lock's: the brake, distance from the high, every limit and how much of
  it is used, the stress results and the next bet's size. "Kill switch" is now
  logged once when it starts, not every minute.
- **Why:** Contest errors 2, 3 and 8 (see the review above): exposure that grew
  as winners grew, bets that grew with profits, and a loss that came overnight.
  The thresholds are the spec's, set before Run 2 traded, not fitted to results.
  The risk read's two conditions are the two measured in the review: below the
  200-day average, next-month volatility ran about twice as high, and recent
  volatility predicts next week's (+0.51).
- **Effect:** The account starts at its high, so no brake. The risk read is
  worked out each morning from the closes so far: on Dec 1's figures it would
  halve bets, because SPY's last 5 days still included Nov 23's +4.6% (35% a
  year). That day leaves the window on Dec 2. VIX against VIX3M is not yet part
  of the read, because it needs a data source outside Alpaca.

### Tue Dec 1, 2026, 8:00 pm: Dionysus writes as Midas's risk officer (no rule change)

- **What:**
  - **His character:** Dionysus now plays Midas's risk officer, set out in
    `memory/personas/risk_officer.md`. The contest's trader character, which
    always wanted more size, stays unchanged in `memory/PERSONA.md`.
  - **His picks:** he is told they are recorded and scored, never traded, and
    he is no longer asked to name winners to sell. Only he picks; the two rival
    personas are off.
  - **His diary:** it ends with "Biggest risk I see" and "I'll watch tomorrow".
  - **His facts:** the facts he works from describe Midas's book, not his own.
    His live desk facts include Midas's risk numbers against each limit, and
    the contest's "lead" over SPY is gone.
  - **Temperatures:** 0.2 for picks, 0.4 for writing (they were 0.5 to 0.8).
  - **Reliability:** the nightly job carries on if his writing step fails.
- **Why:** In Run 2, Midas acts on none of his picks, and his role is a
  reduce-only risk officer. The contest prompts told him his picks were traded
  and pushed him toward bigger bets. Lower temperatures make his outputs easier
  to repeat and compare. Contest error 7: one failed step silenced the rest of
  the nightly job.
- **Effect:** None on trading. Midas acts on nothing he writes until the risk
  officer (Phase 4) is built, and then only on reduce-only flags it has
  checked itself.

### Tue Dec 1, 2026, 9:30 pm: A watchdog, event dates and tests on every change (safety, no rule change)

- **What:**
  - **Watchdog:** a GitHub job checks every 30 minutes that Midas answers on
    Fly with fresh data, that the Mac mini has checked in within 90 minutes,
    and that no drawdown brake or kill switch has fired. A problem must show
    twice, 10 minutes apart. It then opens one issue labelled "watchdog",
    which GitHub emails, updates it only when the problems change, and closes
    it on recovery (`watchdog.py`).
  - **Event dates:** `data/macro_calendar.json` holds the official Fed, CPI
    and jobs-report dates for Dec 2026 to Dec 2027, read from the Federal
    Reserve's and BLS's pages on Dec 1. The 2027 Fed dates are marked
    tentative, as the Fed's page says. The Mac mini refreshes
    `data/earnings.json` once a week from Alpha Vantage's free earnings
    calendar. Its key stays in the Mac mini's `.env` and never goes into
    GitHub or Fly.
  - **Midas's earnings guard:** it now reads that file once a day and uses the
    earlier of its date and the hand-entered one in config. Anything
    malformed is dropped. If the file can't be read, config's dates still
    apply.
  - **Dionysus:** he sees the events of the next 10 days in his facts.
  - **Tests:** every pull request and every push to main runs all the
    offline tests on Python 3.9 and 3.12.
- **Why:** Contest error 7 (silent failures: the Mac mini was off for days and
  nobody knew, and failing tests reached a PR). Contest error 8 (gaps):
  earnings and macro releases cause the overnight moves the stress test
  guards against. The risk officer (Phase 4) needs these dates.
- **Effect on trading:** Only the earnings guard. A stock with a report
  within 5 days gets no new bet and is sold before the report, now including
  stocks whose dates weren't entered by hand. Nothing else changes.

### Tue Dec 1, 2026, 11:00 pm: Market news and data on the dashboard; how Dionysus runs (no rule change)

- **What:**
  - **Midas's dashboard:** a new MARKET section.
    - A chart of each of Midas's stocks' change today, with a table of price,
      5-day change, 12-1 momentum (Midas's signal), trend and next earnings.
    - Upcoming events: the Fed, CPI and jobs reports, and earnings.
    - Headlines for Midas's stocks from Alpaca's free news feed, refreshed
      every 10 minutes.
  - **Dionysus's page:** a new HIS MACHINE AND MODEL section.
    - The model (gpt-oss:20b, 20.9B parameters, MXFP4), the Mac mini (Apple
      M4 Pro, 24 GB) and his median speed.
    - A chart of the speed of each model call, and one of what his calls were
      for.
    - A strip of his check-ins over the last 24 hours, and the size of his
      memory.
  - The page's introduction and "how he works" steps now describe his Run 2
    role.
  - **Where the data comes from:** the Mac mini's heartbeat now carries these
    details, never prompts or replies. Each model call also records its
    generation time.
- **Why:** To see at a glance what could move the book, and whether Dionysus
  is running well: speed, check-ins, and what the model is doing.
- **Effect on trading:** None. Headlines are background only, and Midas's
  rules don't read them.

### Tue Dec 1, 2026, 11:30 pm: A read-only window into Dionysus's memory (no rule change)

- **What:** A new page, `/dionysus/memory`, linked from both dashboards. It
  shows the newest rows of each table in his database (notes, picks, flags,
  outcomes, facts, model calls), the row counts for Run 2 and the contest, and
  what his memory recall gives him today. It has a search box and a run
  filter. The Mac mini sends this read-only copy with each check-in. Long text
  is cut short, the copy is kept under 480 KB, and the database itself never
  leaves the Mac mini.
- **Why:** To see what he knows and remembers without logging in to the Mac
  mini. Everything shown is already in the public audit log
  (`memory/log/`).
- **Effect on trading:** None.

### Tue Dec 1, 2026, 11:45 pm: A research overview for reviewers, and a tidier repository (no rule change)

- **What:** A new page, `/about`, linked from every dashboard page. It covers
  the research questions, the system design (with a diagram), the
  experimental design and evidence gates, the risk controls, the model's role
  and safeguards, the contest post-mortem with its measurements,
  reproducibility, and the limitations. It links into the code and shows live
  status. The README and roadmap now describe what is actually running, and
  the 18 merged work branches on GitHub were removed.
- **Why:** The project is shared with a professor for review.
- **Effect on trading:** None.

### Wed Dec 2, 2026, 4:00 pm: The goal restated as a research question (no rule change)

- **What:** The same goal statement now appears in the README, POLICY.md, this
  log, the dashboard's footer, the research overview page, the daily report
  and Dionysus's persona. POLICY.md pre-registers how the answer will be judged:
  - **Benchmarks:** SPY, and a risk-matched SPY scaled to Midas's actual
    exposure.
  - **Measures:** Sharpe ratio, deflated Sharpe, information ratio and worst
    drop, plus a split of each trade into market, sector and stock parts.
  - **Three sources that must agree:** the lab, the shadow books and live
    trading.
  - **Verdicts:** yes, no or inconclusive, each defined, at the final review
    around June 1, 2027.

  The dashboard's "lead over SPY" tile now reads "vs SPY". "Market mood"
  became an "evidence" tile: data points against the ~1,000 target, trading
  days, and from 20 days on, Sharpe against SPY's and the information ratio.
  The dashboard's daily history now covers the whole run instead of the last
  month. Dionysus's persona says why his notes matter: they are evidence, so
  they must be accurate rather than hopeful.
- **Why:** The pivot from the contest to research was in the docs but not on the
  website, in the report, or in what the AI is told. Criteria written down
  before results cannot drift with them (contest error 5).
- **Effect:** No change to trading. Two findings are queued for the Jan 4
  monthly review, as POLICY.md requires for rule changes:
  1. **Same-day (0DTE) bets** never fit under the 30% net cap, so they produce
     no data. Proposal: give them their own premium-only limit as an experiment,
     or switch them off and say so.
  2. **Data volume is the binding constraint.** On day one the caps allowed 5
     single options; the trim then sold one. The roadmap now puts debit spreads
     (Phase 2: less exposure per bet, so more bets fit) and shadow books
     (Phase 3: many virtual trades a month) ahead of everything else.

### Sat Dec 19, 2026: Two fixes from a check-up (bug fixes, no rule change)

- **What:**
  - **The watchdog's recheck** compared whole messages. "Quiet for 163.2
    hours" and, 10 minutes later, "quiet for 163.4 hours" didn't match, so it
    reported all clear. It now compares what each problem is about, ignoring
    its numbers.
  - **Midas's daily review** flagged any bet against the market's mood as
    "looks like a bug". That was a contest-era rule. In Run 2 only same-day
    bets must follow the mood; three-week bets take their direction from 12-1
    momentum. The review now flags only same-day bets.
- **Why:**
  - **The watchdog:** the Mac mini restarted on Dec 13 (probably a power
    interruption) and, because FileVault is on, waited at the login screen
    until Dec 19. Dionysus wrote nothing for a week, and the watchdog's recheck
    bug meant no alert was sent. Market archives for Dec 14 to 18 were missed.
  - **The review:** the false flag reached Dionysus's facts, and on Dec 11
    and 14 his diary called the legitimate IWM call a bug.
- **Effect on trading:** None.

### Mon Dec 21, 2026, 11:45 pm: Profit taking reviewed; a change proposed for Jan 4 (no rule change)

- **What:** Midas has been giving gains back. COIN's put reached +101% and
  sold at +6%; NFLX's puts reached +40% and were stopped out at -56%; MSTR's
  put reached +192% and would only sell at about +75%. Three causes:
  - **The take-profit can't fire:** it needs 2+ contracts, and nearly every
    Run 2 position is one.
  - **The trailing stop arms late and loose:** it only starts at +100% and
    then allows a 40% drop.
  - **Nothing protects gains between +40% and +100%.**

  A replay of 9 pre-listed profit-taking rules on 556 real price paths
  (2024-26, chosen on one half, judged on the other) found no rule that
  reliably raises the average return. "Sell all at +75%" was best on the first
  half and failed on the second. One rule held up in both halves: a 25%
  trailing stop that starts at +30%. It keeps the average and raises the win
  rate from 36% to 46%. It cuts "up 40%+ then finished at a loss" from 31% to
  12% and lifts the median trade from -39% to -10% (later half). Details:
  [research/profit_taking/](research/profit_taking/).
- **Proposal for the Jan 4 review:** set `CORE_TRAIL_FROM` from 1.00 to 0.30
  and `CORE_TRAIL` from 0.40 to 0.25. It lowers risk, so POLICY.md would allow
  it at once; the user chose to decide it at the review.
- **The Jan 4 review agenda so far:**
  1. This profit-taking change.
  2. Same-day (0DTE) bets: their own premium-only limit, or switch them off
     (the net cap blocks them all).
  3. Phase 2 debit spreads, to fit more bets under the caps (data volume).
- **Effect:** none until the review. MSTR's put sells by Mon Dec 28 at the
  latest (its time stop) under the current rules.

### Tue Dec 22, 2026: watchdog alerts are assigned to the owner (no rule change)

- **What:** Each watchdog issue is now assigned to the repository's owner.
- **Why:** The first test alert opened its issue, but nobody was notified: GitHub notifies people
  who watch a repository or are assigned, and the owner was neither. A real alert would have
  gone unseen.
- **Effect on trading:** none.

### Tue Dec 22, 2026: five bugs and gaps from the review fixed (no rule change)

- **What:** (1) Dionysus's picks are scored, read from his committed audit log. (2) The watchdog
  also runs after each journal and can send a test alert; GitHub saves the day's option chains
  when the Mac mini does not. (3) `memory/exposure.csv` records Midas's exposure at every close,
  back to Dec 2, and the daily review shows the risk-matched SPY that POLICY.md promises.
  (4) Dionysus's desk facts are unambiguous, and a note that contradicts the live data is
  rewritten or dropped. (5) The review counts a losing streak in the order trades were sold.
- **Why:** Found in the check of Run 2 so far. Details: [reviews/2027-01-04.md](reviews/2027-01-04.md).
- **Effect on trading:** none. Midas's signals, sizes, exits and limits are untouched, and the
  program running on Fly does not change.

### Tue Dec 22, 2026, 12:30 am: Jan 4 review prepared; Dec 21's finding corrected (no rule change)

- **What:** A full check of Run 2 so far, and the agenda for the monthly review:
  [reviews/2027-01-04.md](reviews/2027-01-04.md). It replaces the agenda in the entry above.
- **Correction:** The entry above says a 25% trailing stop from +30% held up out of sample.
  It did not: it was picked after seeing both halves, and a paired test shows no measurable
  gain (+0.2%, +/-3.1%). On its real path it would have sold MSTR at +65%. It is no longer
  recommended for Jan 4.
- **Proposed for Jan 4:** debit spreads once built and tested, a signal averaged over 5 days
  at each end, a 5-session wait after a stop, and same-day bets switched off.
- **Effect:** none until approved.

## Daily record

Written automatically after each close once Run 2 is trading.

| Date | Whole account | Account day | Bot's sleeve | Sleeve day | Sleeve profit | SPY day | SPY since start | Holding at close | Trades |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-02 | $100,018 | +0.02% | $100,018 | n/a | +$18 | -0.04% | -0.04% | 1 COIN 01/15 110P (-3%), 4 NFLX 01/15 61P (+3%), 1 MSTR 01/15 90P (-1%), 1 IWM 01/15 280C (-2%), 1 AAPL 01/15 355C (-0%) | Bought 1 COIN 01/15 110P at $11.50; Bought 4 NFLX 01/15 61P at $3.25; Bought 1 MSTR 01/15 90P at $13.30; Bought 2 IWM 01/15 280C at $5.35; Bought 1 AAPL 01/15 355C at $9.55; Sold 1 IWM 01/15 280C at $5.65 (+$30) |
| 2026-12-03 | $101,505 | +1.49% | $101,505 | n/a | +$1,505 | +0.03% | -0.02% | 1 COIN 01/15 110P (+61%), 4 NFLX 01/15 61P (+6%), 1 MSTR 01/15 90P (+69%), 1 IWM 01/15 280C (-2%), 1 AAPL 01/15 355C (-22%) | No trades |
| 2026-12-04 | $102,807 | +1.28% | $102,807 | +1.28% | +$2,807 | -1.47% | -1.49% | 1 COIN 01/15 110P (+91%), 4 NFLX 01/15 61P (+37%), 1 MSTR 01/15 90P (+111%), 1 IWM 01/15 280C (-6%), 1 AAPL 01/15 355C (-21%) | No trades |
| 2026-12-07 | $101,914 | -0.87% | $101,914 | -0.87% | +$1,914 | -0.97% | -2.44% | 1 COIN 01/15 110P (+50%), 4 NFLX 01/15 61P (+19%), 1 MSTR 01/15 90P (+101%), 1 IWM 01/15 280C (-36%), 1 AAPL 01/15 355C (-9%) | No trades |
| 2026-12-08 | $101,859 | -0.05% | $101,860 | -0.05% | +$1,860 | +0.48% | -1.97% | 1 COIN 01/15 110P (+45%), 4 NFLX 01/15 61P (+8%), 1 MSTR 01/15 90P (+102%), 1 AAPL 01/15 355C (+12%), 1 IWM 01/22 271C (+0%) | Sold 1 IWM 01/15 280C at $2.67 (-$268); Bought 1 IWM 01/22 271C at $7.16 |
| 2026-12-09 | $100,866 | -0.97% | $100,867 | -0.97% | +$867 | +0.01% | -1.97% | 4 NFLX 01/15 61P (+2%), 1 MSTR 01/15 90P (+70%), 1 AAPL 01/15 355C (+1%), 1 IWM 01/22 271C (+10%) | Sold 1 COIN 01/15 110P at $12.20 (+$70) |
| 2026-12-10 | $100,551 | -0.31% | $100,552 | -0.31% | +$552 | -2.92% | -4.83% | 4 NFLX 01/15 61P (+2%), 1 MSTR 01/15 90P (+103%), 1 AAPL 01/15 355C (-46%), 1 IWM 01/22 271C (-31%) | No trades |
| 2026-12-11 | $100,400 | -0.15% | $100,401 | -0.15% | +$401 | +0.27% | -4.57% | 4 NFLX 01/15 61P (-26%), 1 MSTR 01/15 90P (+126%), 1 IWM 01/22 271C (-38%) | Sold 1 AAPL 01/15 355C at $4.60 (-$495) |
| 2026-12-14 | $100,707 | +0.31% | $100,708 | +0.31% | +$708 | -1.13% | -5.65% | 4 NFLX 01/15 61P (+5%), 1 MSTR 01/15 90P (+132%), 1 IWM 01/29 266C (-12%) | Sold 1 IWM 01/22 271C at $3.54 (-$362); Bought 1 IWM 01/29 266C at $6.64 |
| 2026-12-15 | $101,058 | +0.35% | $101,059 | +0.66% | +$1,059 | -1.27% | -6.85% | 4 NFLX 01/15 61P (+15%), 1 MSTR 01/15 90P (+152%), 1 IWM 01/29 266C (-20%) | No trades |
| 2026-12-16 | $101,004 | -0.05% | $101,005 | -0.05% | +$1,005 | +1.10% | -5.82% | 4 NFLX 01/15 61P (+0%), 1 MSTR 01/15 90P (+173%), 1 IWM 01/29 266C (-42%) | No trades |
| 2026-12-17 | $100,612 | -0.39% | $100,613 | -0.39% | +$613 | +3.30% | -2.72% | 4 NFLX 01/15 61P (-17%), 1 MSTR 01/15 90P (+139%), 1 IWM 01/29 266C (+2%) | No trades |
| 2026-12-18 | $100,476 | -0.14% | $100,477 | -0.14% | +$477 | +1.48% | -1.28% | 4 NFLX 01/15 61P (-37%), 1 MSTR 01/15 90P (+139%), 1 IWM 01/29 266C (+20%) | No trades |
| 2026-12-21 | $100,101 | -0.37% | $100,102 | -0.37% | +$102 | +0.58% | -0.71% | 1 MSTR 01/15 90P (+141%), 1 IWM 01/29 266C (+7%), 1 NFLX 01/29 63P (-14%) | Sold 4 NFLX 01/15 61P at $1.42 (-$732); Bought 1 NFLX 01/29 63P at $4.35 |
| 2026-12-22 | $99,585 | -0.52% | $99,586 | -0.52% | -$414 | -0.40% | -1.10% | 1 IWM 01/29 266C (-6%), 1 NFLX 01/29 63P (-20%) | Sold 1 MSTR 01/15 90P at $28.00 (+$1,470) |
| 2026-12-23 | $99,413 | -0.17% | $99,414 | -0.17% | -$586 | +0.80% | -0.31% | 1 IWM 01/29 266C (-3%), 1 NFLX 01/29 63P (-34%), 1 MSTR 01/29 60P (-18%) | Bought 1 MSTR 01/29 60P at $7.25 |
| 2026-12-24 | $99,234 | -0.18% | $99,235 | -0.18% | -$765 | +0.76% | +0.45% | 1 IWM 01/29 266C (+10%), 1 NFLX 01/29 63P (-44%), 1 MSTR 01/29 60P (-41%), 1 COIN 01/29 95P (-9%) | Bought 1 COIN 01/29 95P at $6.15 |
| 2026-12-28 | $99,065 | -0.17% | $99,066 | -0.17% | -$934 | -0.20% | +0.25% | 1 IWM 01/29 266C (-7%), 1 NFLX 01/29 63P (-37%), 1 MSTR 01/29 60P (-36%), 1 COIN 01/29 95P (+1%), 1 NVDA 02/05 140P (-19%), 1 AAPL 02/05 355C (-1%) | Bought 1 NVDA 02/05 140P at $9.40; Bought 1 AAPL 02/05 355C at $7.35 |
| 2026-12-29 | $99,277 | +0.21% | $99,278 | +0.21% | -$722 | -0.33% | -0.07% | 1 IWM 01/29 266C (-19%), 1 NFLX 01/29 63P (-17%), 1 MSTR 01/29 60P (-30%), 1 COIN 01/29 95P (+16%), 1 NVDA 02/05 140P (-11%), 1 AAPL 02/05 355C (-2%) | No trades |
| 2026-12-30 | $99,234 | -0.04% | $99,235 | -0.04% | -$765 | -0.90% | -0.97% | 1 IWM 01/29 266C (-45%), 1 NFLX 01/29 63P (-14%), 1 MSTR 01/29 60P (-30%), 1 COIN 01/29 95P (+35%), 1 NVDA 02/05 140P (+6%), 1 AAPL 02/05 355C (-22%) | No trades |
| 2026-12-31 (as of 15:25 ET) | $98,998 | -0.24% | $99,000 | -0.24% | -$1,000 | -0.90% | -1.87% | 1 NFLX 01/29 63P (-11%), 1 COIN 01/29 95P (+24%), 1 NVDA 02/05 140P (+15%), 1 AAPL 02/05 355C (-30%), 1 IWM 02/12 262C (-6%) | Sold 1 IWM 01/29 266C at $3.30 (-$334); Bought 1 IWM 02/12 262C at $6.15; Sold 1 MSTR 01/29 60P at $3.55 (-$370) |
