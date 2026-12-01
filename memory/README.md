# Memory (Run 2)

Two writers, never the same file:

- **GitHub's daily job** writes Midas's records here: `trades.csv`,
  `market.csv`, `candidates.csv`, `news.csv`, `REVIEW.md`, `shadow_scores.csv`
  (`python3 bot.py memory`).
- **The Mac mini** writes Dionysus's memory into one SQLite database,
  `dionysus.db`, which stays on that machine (git-ignored, backed up to
  `backup/` nightly). Once a day it commits `log/YYYY-MM.jsonl`: every new row
  of the day as one line of JSON, the public audit trail of what he knew and
  said. See `dionysus_memory.py`.

His working files (`DIARY.md`, `TRADER_NOTES.md`, `shadow_picks.csv`,
`desk.json`, `calls.jsonl` and so on) are written on the Mac mini, loaded into
the database each night, and never committed.

`PERSONA.md` and `personas/` define his character, not anything he learned.

The contest's memory is in [../contest_2026/memory/](../contest_2026/memory/)
and is loaded into his database marked `run=contest`.
