# Midas and Dionysus: options bot and LLM risk desk on Alpaca paper trading

Midas is a rules-based options bot. Dionysus is a local LLM (gpt-oss:20b,
run with Ollama on a Mac mini) that works alongside it. Everything trades on
an Alpaca **paper** account; the paper endpoint is hard-coded, and nothing
here can reach a live account.

## Two runs, one line

| | Contest run | Run 2 |
|---|---|---|
| When | Nov 9 to Dec 1, 2026 | From Dec 2026, about six months |
| Account | $50k sleeve of a shared $100k paper account | A new paper account, the bot's alone, sized off the whole account value |
| Goal | Beat SPY in three weeks | Find out whether any strategy has a real out-of-sample edge, at a survivable size |
| Dionysus | Suggested picks, could tune settings | Risk desk: may recommend reducing risk, never increasing it |
| Result | Account -38.5% vs SPY +0.5% at the halt | Not started |
| Where | [contest_2026/](contest_2026/) and git tag `contest-final` | Everything else in this repo |

**The line:** the contest ended on **Tue Dec 1, 2026 at 3:00 pm ET**, when
Midas was stopped. Everything the contest produced (its log, memory, pages,
final snapshot and roadmap) is frozen in `contest_2026/`, and the exact code
that traded is the git tag `contest-final`. The root of the repo belongs to
Run 2, and Run 2's numbers start from zero on the new account.

## Status

**Halted.** Run 2 starts once its first changes are agreed and the new
account's keys are installed. Until those changes ship, the code at the
root still behaves like the contest bot (see
[contest_2026/BOT_README.md](contest_2026/BOT_README.md)), so it must not be
started against the new account yet.

Paused while halted:
- Fly.io: `msbc5220-optbot` is scaled to zero machines.
- GitHub Actions: the "Daily journal" workflow is disabled.
- Mac mini: Dionysus's scheduled jobs are unloaded.

Plan: [ROADMAP.md](ROADMAP.md). Change record and daily results:
[STRATEGY_LOG.md](STRATEGY_LOG.md).

## Layout

| Path | What |
|---|---|
| `bot.py` | Midas: signals, entries, exits, the ledger rebuilt from Alpaca |
| `config.py` | Every setting; each can be overridden by an environment variable of the same name |
| `alpaca.py` | The paper-trading API client |
| `trader.py` | Dionysus: the local-LLM side. Logs every model call (model build, prompt hash, temperature) |
| `dionysus_memory.py` | His memory: one SQLite database on the Mac mini, recall by situation, full-text search, the daily audit log, and pushes to the inbox |
| `memory.py`, `memory/` | Midas's trade table and review (written by GitHub's daily job), and `memory/log/`, Dionysus's committed audit trail |
| `live.py`, `dashboard.py`, `docs/` | The live dashboard, Dionysus's inbox (`/api/dionysus`) and the GitHub Pages report |
| `archive.py`, `archive/` | Daily option-chain snapshots, kept as research data for both runs |
| `backtest_signal.py`, `measure_option_cost.py` | Research tools |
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
