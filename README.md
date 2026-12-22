# Midas and Dionysus: options bot and LLM risk desk on Alpaca paper trading

Midas is a rules-based options bot. Dionysus is a local LLM (gpt-oss:20b,
run with Ollama on a Mac mini) that works alongside it. Everything trades on
an Alpaca **paper** account; the paper endpoint is hard-coded, and nothing
here can reach a live account.

**Live dashboard: [msbc5220-optbot.fly.dev](https://msbc5220-optbot.fly.dev)**, served
by the bot itself on Fly.io. Dionysus's desk is at
[/dionysus](https://msbc5220-optbot.fly.dev/dionysus), his memory at
[/dionysus/memory](https://msbc5220-optbot.fly.dev/dionysus/memory), and the raw data at
[/api/state](https://msbc5220-optbot.fly.dev/api/state).

**Reviewing this project?** Start with the
[research overview](https://msbc5220-optbot.fly.dev/about): the research
questions, system design, experimental design, risk controls, the contest
post-mortem, reproducibility and limitations, with links into the code. A copy on GitHub Pages,
[jones-benjam.github.io/alpaca-options-bot](https://jones-benjam.github.io/alpaca-options-bot/),
reads the same live data and adds the daily report.

## The question

**Run 2 is research, not a contest.** Can a rules-based options bot, with an
AI risk desk, beat the market (SPY) **consistently**? That means on a
risk-adjusted basis, out of sample, over months rather than weeks. Every
trade, shadow trade and risk flag is a data point toward the answer. Success
is a trustworthy answer, whether it turns out to be yes or no. How the answer
will be judged was written down before any results: [POLICY.md](POLICY.md).

## Two runs, one line

| | Contest run | Run 2 |
|---|---|---|
| When | Nov 9 to Dec 1, 2026 | From Dec 2026, about six months |
| Account | $50k sleeve of a shared $100k paper account | A new paper account, the bot's alone, sized off the whole account value |
| Goal | Beat SPY in three weeks | Find out whether a bot can beat SPY consistently, risk-adjusted, out of sample, at a survivable size, gathering about 1,000 data points |
| Dionysus | Suggested picks, could tune settings | Risk desk: may recommend reducing risk, never increasing it |
| Result | Account -38.5% vs SPY +0.5% at the halt | Running since Dec 2, 2026 |
| Where | [contest_2026/](contest_2026/) and git tag `contest-final` | Everything else in this repo |

**The line:** the contest ended on **Tue Dec 1, 2026 at 3:00 pm ET**, when
Midas was stopped. Everything the contest produced (its log, memory, pages,
final snapshot and roadmap) is frozen in `contest_2026/`, and the exact code
that traded is the git tag `contest-final`. The root of the repo belongs to
Run 2, and Run 2's numbers start from zero on the new account.

## Status

**Run 2 is live** (Phases 0 and 1). The contest's features are off. Midas
checks exposure, premium, a stress test and concentration before every
entry, inside the limits in [POLICY.md](POLICY.md), with drawdown brakes and
a 3 pm trim. Dionysus writes as Midas's risk officer: his notes and picks
are recorded and scored, and he has no say over trades yet. The
strategy in plain English is at the top of [STRATEGY_LOG.md](STRATEGY_LOG.md);
what comes next is in [ROADMAP.md](ROADMAP.md). Why each choice was made:
[research/contest_review/](research/contest_review/).

What runs, and where:
- **Fly.io:** one machine runs Midas and serves the dashboard. Its secrets
  hold only the paper keys and `DIONYSUS_TOKEN`.
- **GitHub Actions:** `Daily journal` (after each close), `Tests` (every pull
  request and push to main, Python 3.9 and 3.12) and `Watchdog` (several
  times a day, as GitHub allows, and after each journal: opens a `watchdog` issue if Midas or the Mac mini needs a person).
- **Mac mini:** Dionysus's desk notes every 30 minutes, his nightly run, the
  daily option archive, and the weekly earnings calendar.

### Weekly checklist (a person)
- Read any open `watchdog` issue.
- Check the dashboard's risk numbers and the log for `x_risk_` and `POLICY:` lines.
- Glance at `data/earnings.json` (refreshed weekly) for the next reports.

## Layout

| Path | What |
|---|---|
| `bot.py` | Midas: signals, entries, exits, the ledger rebuilt from Alpaca |
| `config.py` | Every setting; each can be overridden by an environment variable of the same name (risk settings need `RISK_OVERRIDE_REASON`) |
| `risk.py`, `POLICY.md` | The risk engine (exposure, premium, stress test, concentration) and the hard limits Midas enforces at startup |
| `exposure.py` | Midas's exposure at each close (`memory/exposure.csv`) and the risk-matched SPY |
| `alpaca.py` | The paper-trading API client |
| `trader.py` | Dionysus: the local-LLM side. Logs every model call (model build, prompt hash, temperature) |
| `dionysus_memory.py` | His memory: one SQLite database on the Mac mini, recall by situation, full-text search, the daily audit log, and pushes to the inbox |
| `memory.py`, `memory/` | Midas's trade table and review (written by GitHub's daily job), and `memory/log/`, Dionysus's committed audit trail |
| `live.py`, `dashboard.py`, `docs/` | The live dashboard, Dionysus's inbox (`/api/dionysus`) and the GitHub Pages report |
| `archive.py`, `archive/` | Daily option-chain snapshots, kept as research data for both runs. `archive/backup/` holds days GitHub saved because the Mac mini did not |
| `events.py`, `data/` | Earnings (weekly, Alpha Vantage) and Fed/CPI/jobs calendars |
| `watchdog.py`, `.github/workflows/` | Health checks that open and close a GitHub issue; the test, journal and watchdog jobs |
| `backtest_signal.py`, `measure_option_cost.py` | Research tools |
| `research/contest_review/` | The measurements behind Run 2's design, one script per finding |
| `sim_test.py` | Offline tests with a fake broker |
| `mac_mini/`, `MAC_MINI_SETUP.md` | Dionysus's machine: setup and scheduled jobs |
| `contest_2026/` | The frozen contest run |

## How Dionysus's memory works

- **One database, on the Mac mini.** Facts from Midas, every model call,
  picks, risk flags, what each led to, and his notes live in
  `memory/dionysus.db`, backed up nightly. The contest is loaded too, marked
  `run=contest`, so he can learn from it without it counting in Run 2.
- **Recall by situation.** Before a review he gets today's facts plus the
  five past days whose book looked most like today's, and what happened in
  the five trading days after each. Prompts stay the same size however long
  the run goes.
- **No git as a messenger.** The Mac mini posts his outputs and a heartbeat
  to the bot's inbox every 30 minutes (`DIONYSUS_TOKEN`, a Fly secret, guards
  it). If he goes quiet the dashboard says so, and Midas trades on without him.
- **One writer per file.** GitHub's daily job writes Midas's records; the Mac
  mini commits only `memory/log/` (one readable line per row, once a day) and
  `archive/`.

## Run it

```bash
python3 sim_test.py                      # offline tests with a fake broker, no keys
python3 trader.py selftest               # Dionysus's plumbing, with a stand-in model
python3 dionysus_memory.py selftest      # his memory, offline
python3 events.py selftest               # calendars, offline
python3 watchdog.py selftest             # the watchdog's checks and issue handling, offline
python3 check_options.py                 # confirm the account can trade options
python3 bot.py run --dry-run --once      # show what it would do, send nothing
python3 bot.py status                    # P&L, positions, recent trades
```

Keys are read from `.env` (copy `.env.example`) or from the environment, and
never go in the repository or in chat. Python 3.9+; no packages to install.

## Cloud (Fly.io)

The live copy runs on Fly.io as one small worker (`fly.toml`).

```bash
fly secrets set ALPACA_API_KEY=... ALPACA_SECRET_KEY=... -a msbc5220-optbot
fly deploy --ha=false
fly scale count 1 -a msbc5220-optbot     # start
fly scale count 0 -a msbc5220-optbot     # stop
```

**Only one live copy may ever run.** Two copies would both trade the same
account.

## Known limits

- The free data plan gives approximate ("indicative") option quotes, so paper
  fills are somewhat optimistic.
- The contest found no edge in the momentum signal: over five years its picks
  were right about as often as random names. Run 2 treats it as the control
  to beat, not as a working strategy.
- The risk numbers use Black-Scholes at each option's quoted implied
  volatility, and betas from 60 days of prices: estimates, not guarantees. A
  gap bigger than the stress test's 5% (SPY) or 15% (one stock) can still cost
  more than its limit.
- A same-day option is about 37% SPY-equivalent per contract, so the 30% net
  cap blocks almost every same-day bet.
- Single options on high-priced stocks (AMD, AVGO) cost more than one bet's
  1.5% budget, so they are skipped until debit spreads arrive (Phase 2).
- Earnings dates come from Alpha Vantage's free calendar, which lists a
  report only once the company has scheduled it; `config.py` keeps a
  hand-entered fallback, and the earlier date wins.
