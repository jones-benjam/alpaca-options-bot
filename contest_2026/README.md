# Contest run archive (Nov 9 to Dec 1, 2026)

**Closed.** This folder is a frozen record of the MSBC 5220 class contest.
Nothing here is read by the live bot, and nothing here counts in Run 2.
The only code that reads it is `trader.py selftest`, which uses these files
as fixed test data.

- **Code that traded:** git tag `contest-final` (commit `7e73bd2`).
  `git checkout contest-final` gives the bot exactly as it ran.
- **How the bot worked:** [BOT_README.md](BOT_README.md), the project README
  as it stood at the end of the contest.

## The setup

Midas traded a $50,000 sleeve of a shared $100,000 Alpaca paper account,
against the professor's SPY-only portfolio. Dionysus (gpt-oss:20b on a Mac
mini) suggested picks, and Midas's rules decided. The account had to beat SPY.

## How it ended

Halted early on **Tue Dec 1, 2026 at 3:00 pm ET** when the deadline moved up.

| | |
|---|---|
| Whole account at the halt | **$61,464** (-38.5% from $100,000) |
| SPY over the same period | +0.5% |
| Bot's sleeve at the halt | $14,641 (-70.7% on $50,000) |
| Peak | $238,173 whole account on Nov 20 (+138%) |
| Closed trades | 37, of which 15 won (40.5%); realized -$13,309 |
| Open at the halt | 63 SPY Dec 2 733P (the final bet), bought at $4.31, worth $0.81 (-$22,050). Closed by hand after the halt. |

The daily record in [STRATEGY_LOG.md](STRATEGY_LOG.md) runs through Nov 30.
Dec 1 had no official close yet when the bot stopped. The figures above come
from the bot's last snapshot, [final_state_2026-12-01.json](final_state_2026-12-01.json),
and its last log lines are in [final_logs_2026-12-01.txt](final_logs_2026-12-01.txt).

## What went wrong, in short

From the post-mortem that shaped Run 2:

- The momentum picker had no proven edge. Profit came from market direction.
- Nine "different" positions on Nov 20 were all puts on high-beta names: one bet.
- Sizing grew with profits and peaked at the top. One +4.6% SPY day cost about $89.6k.
- Rules changed in response to P&L, ending in a final all-in SPY put.
- Stops and the lead lock could not protect against gaps (Nov 25 cost $62.7k).
- Dionysus's traded picks lost $13.7k, yet his notes flagged the one-way book
  before it reversed. He was right about risk, but had no authority over it.

## What is here

| Path | What |
|---|---|
| [STRATEGY_LOG.md](STRATEGY_LOG.md) | Every rule change with its reason, and the daily record |
| [ROADMAP.md](ROADMAP.md) | The contest-era plan for Dionysus (superseded) |
| [SLIDES_OUTLINE.md](SLIDES_OUTLINE.md) | Outline for the class presentation |
| [BOT_README.md](BOT_README.md) | The bot's README at the end of the contest |
| `memory/` | Dionysus's and Midas's full memory: trades, picks and scores, market and news, diary, notes, lessons, reviews, settings changes |
| `pages/` | The last GitHub Pages build: live terminal, daily report, Dionysus's desk |
| `final_state_2026-12-01.json` | The bot's last dashboard snapshot |
| `final_logs_2026-12-01.txt` | The bot's last 100 log lines |

The daily option-chain archive (`archive/` at the repo root) also covers the
contest weeks. It stays at the root because it is market data, not contest
data, and Run 2's research lab reads it.
