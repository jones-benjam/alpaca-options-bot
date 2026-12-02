#!/usr/bin/env python3
"""Dionysus's memory: one SQLite database on the Mac mini.

The contest kept his memory as a dozen Markdown and CSV files committed to git
by scheduled jobs. That caused merge conflicts, a commit every half hour, and
prompts that grew every day because whole files were pasted in. Run 2 keeps
everything in one local database instead:

    facts     what Midas recorded each day: the book, the market, the daily row
    calls     every model call: model, model digest, prompt hash, temperature, reply
    picks     his picks (recorded and scored only; they never place orders)
    flags     his risk flags and what happened to each (applied, discarded, vetoed)
    outcomes  what a pick, trade or flag led to, at each horizon
    notes     his diary, notes, desk notes and the team's lessons (full-text searchable)

He recalls by situation, not by reading everything: `recall` finds the past
days whose book looked most like today's (same stocks, same groups of related
stocks, the same lean towards calls or puts, the same market regime) and says
what happened in the five trading days after each. So a prompt stays the same
size on day 5 and on day 150.

Nothing here talks to the broker. Midas and the dashboard get his outputs
through `push`, which posts small JSON documents to the Fly app's inbox
(live.py, /api/dionysus). Once a day `export` writes the run's new rows to
memory/log/YYYY-MM.jsonl, which is committed: the public audit trail of what
he knew and said. The database itself stays on the Mac mini (git-ignored),
with daily copies in memory/backup/.

    python3 dionysus_memory.py init             # create the database
    python3 dionysus_memory.py import-contest   # load contest_2026/ (marked run=contest)
    python3 dionysus_memory.py ingest           # load today's files and model calls
    python3 dionysus_memory.py recall [DAY]     # past days most like DAY's book
    python3 dionysus_memory.py search WORDS     # full-text search of his notes
    python3 dionysus_memory.py export           # write memory/log/ for this month
    python3 dionysus_memory.py backup           # copy the database to memory/backup/
    python3 dionysus_memory.py push desk heartbeat   # send to the Fly inbox
    python3 dionysus_memory.py stats            # row counts by run
    python3 dionysus_memory.py selftest         # offline test, no network
"""
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MEMORY = ROOT / "memory"
DB_PATH = Path(os.environ.get("DIONYSUS_DB", MEMORY / "dionysus.db"))
LOG_DIR = MEMORY / "log"
BACKUP_DIR = MEMORY / "backup"
CALLS = MEMORY / "calls.jsonl"          # trader.py appends one line per model call
CONTEST = ROOT / "contest_2026"
RUN = os.environ.get("RUN_NAME", "run2")
KEEP_BACKUPS = 14
HORIZON = 5                              # trading days looked ahead in recall

# Groups of stocks that tend to move together. Phase 1's risk engine will own
# this list in config.py; until then this copy is used.
CLUSTERS = {
    "crypto": {"COIN", "MSTR"},
    "semis": {"NVDA", "AMD", "AVGO"},
    "megacap_tech": {"AAPL", "MSFT", "GOOGL", "META", "AMZN", "NFLX"},
    "index": {"SPY", "QQQ", "IWM"},
    "TSLA": {"TSLA"},
    "PLTR": {"PLTR"},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
  day TEXT, run TEXT, kind TEXT, body TEXT, PRIMARY KEY (day, run, kind));
CREATE TABLE IF NOT EXISTS calls (
  id TEXT PRIMARY KEY, at TEXT, run TEXT, task TEXT, model TEXT, digest TEXT,
  prompt_hash TEXT, temperature REAL, structured INTEGER, seconds REAL, tokens INTEGER, reply TEXT);
CREATE TABLE IF NOT EXISTS picks (
  day TEXT, run TEXT, name TEXT, symbol TEXT, direction TEXT, conviction INTEGER,
  horizon INTEGER, why TEXT, PRIMARY KEY (day, run, name, symbol, direction));
CREATE TABLE IF NOT EXISTS flags (
  id TEXT PRIMARY KEY, day TEXT, run TEXT, type TEXT, severity INTEGER, claim TEXT,
  metric TEXT, value REAL, midas_value REAL, action TEXT, target TEXT, reduce_pct REAL,
  days INTEGER, status TEXT, reason TEXT, call_id TEXT);
CREATE TABLE IF NOT EXISTS outcomes (
  ref TEXT, horizon TEXT, value REAL, note TEXT, day TEXT, run TEXT, PRIMARY KEY (ref, horizon));
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, day TEXT, run TEXT, author TEXT, kind TEXT, text TEXT,
  UNIQUE (day, run, author, kind, text));
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(text, content='notes', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
  INSERT INTO notes_fts(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
  INSERT INTO notes_fts(notes_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
"""


# ---- the database ---------------------------------------------------------------
def connect(path=None):
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def add_fact(con, day, kind, body, run=RUN):
    con.execute("INSERT OR REPLACE INTO facts VALUES (?,?,?,?)", (day, run, kind, json.dumps(body, sort_keys=True)))


def fact(con, day, kind, run=None):
    q = "SELECT body FROM facts WHERE day=? AND kind=?" + (" AND run=?" if run else "") + " ORDER BY run LIMIT 1"
    row = con.execute(q, (day, kind, run) if run else (day, kind)).fetchone()
    return json.loads(row["body"]) if row else None


def add_note(con, day, author, kind, text, run=RUN):
    text = (text or "").strip()
    if text:
        con.execute("INSERT OR IGNORE INTO notes (day, run, author, kind, text) VALUES (?,?,?,?,?)",
                    (day, run, author, kind, text))


def add_pick(con, day, name, symbol, direction, conviction, why="", horizon=HORIZON, run=RUN):
    con.execute("INSERT OR REPLACE INTO picks VALUES (?,?,?,?,?,?,?,?)",
                (day, run, name, symbol, direction, int(conviction or 0), horizon, why))


def add_outcome(con, ref, horizon, value, note="", day=None, run=RUN):
    con.execute("INSERT OR REPLACE INTO outcomes VALUES (?,?,?,?,?,?)", (ref, horizon, value, note, day, run))


def add_flag(con, flag, day, status="logged", reason="", midas_value=None, call_id=None, run=RUN):
    """Store one risk flag. Its id is a hash of its content, so re-storing it is harmless."""
    ev = flag.get("evidence") or {}
    fid = hashlib.sha256(json.dumps([day, flag], sort_keys=True).encode()).hexdigest()[:12]
    con.execute("INSERT OR REPLACE INTO flags VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        fid, day, run, flag.get("type"), flag.get("severity"), flag.get("claim"), ev.get("metric"),
        ev.get("value"), midas_value, flag.get("action"), flag.get("symbol_or_position"),
        flag.get("reduce_pct"), flag.get("days"), status, reason, call_id))
    return fid


# ---- reading the project's files ------------------------------------------------
def read_csv(path):
    if not Path(path).exists():
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def sections(path):
    """[(day, body)] for each '## YYYY-MM-DD...' section of a Markdown file."""
    if not Path(path).exists():
        return []
    parts = re.split(r"^## (\d{4}-\d{2}-\d{2})[^\n]*\n", Path(path).read_text(), flags=re.M)
    return [(parts[i], parts[i + 1].strip()) for i in range(1, len(parts) - 1, 2)]


def bullets(text):
    return [re.sub(r"\s+", " ", b).strip() for b in re.split(r"^\s*- ", text, flags=re.M)[1:] if b.strip()]


def money(text):
    m = re.search(r"-?\$?-?[\d,]+(?:\.\d+)?", (text or "").replace("−", "-"))
    return float(re.sub(r"[$,]", "", m.group(0))) if m else None


def pct(text):
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?=%)", text or "")
    return float(m.group(0)) / 100 if m else None


def daily_rows(log_path):
    rows = []
    for line in Path(log_path).read_text().splitlines() if Path(log_path).exists() else []:
        if re.match(r"^\| \d{4}-\d{2}-\d{2}", line):
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(c) >= 10:
                rows.append({"day": c[0][:10], "account": money(c[1]), "account_day": pct(c[2]),
                             "sleeve": money(c[3]), "spy_day": pct(c[6]), "spy_total": pct(c[7]),
                             "holding": c[8]})
    return rows


def cluster_of(symbol):
    return next((name for name, members in CLUSTERS.items() if symbol in members), symbol)


def book_on(trades, day):
    """The positions held at the close of `day`, rebuilt from the trade table."""
    held = [t for t in trades if (t.get("opened") or "")[:10] <= day
            and ((t.get("closed") or "")[:10] > day or not t.get("closed"))]
    calls = sum(float(t.get("cost") or 0) for t in held if t.get("direction") == "call")
    puts = sum(float(t.get("cost") or 0) for t in held if t.get("direction") == "put")
    return {
        "positions": [{"symbol": t["underlying"], "direction": t["direction"], "engine": t.get("engine"),
                       "cost": float(t.get("cost") or 0)} for t in held],
        "symbols": sorted({t["underlying"] for t in held}),
        "clusters": sorted({cluster_of(t["underlying"]) for t in held}),
        # +1 means every dollar is in calls, -1 every dollar in puts.
        "lean": round((calls - puts) / (calls + puts), 3) if calls + puts else 0.0,
    }


# ---- loading ---------------------------------------------------------------------
def ingest_folder(con, folder, log_path, run):
    """Load one run's files. Safe to repeat: rows are replaced, never duplicated."""
    folder = Path(folder)
    trades = read_csv(folder / "trades.csv")
    rows = daily_rows(log_path)
    market = {r["date"]: r for r in read_csv(folder / "market.csv")}
    for r in rows:
        day = r["day"]
        add_fact(con, day, "daily", r, run)
        add_fact(con, day, "book", book_on(trades, day), run)
        if day in market:
            add_fact(con, day, "market", market[day], run)
    by_day = {}
    for c in read_csv(folder / "candidates.csv"):
        by_day.setdefault(c["date"], []).append(c)
    for day, cands in by_day.items():
        add_fact(con, day, "candidates", cands, run)
    by_day = {}
    for n in read_csv(folder / "news.csv"):
        by_day.setdefault((n.get("time") or "")[:10], []).append(n)
    for day, news in by_day.items():
        if day:
            add_fact(con, day, "news", news, run)
    for t in trades:
        if t.get("status") == "closed" and t.get("profit_pct"):
            add_outcome(con, f"trade:{run}:{t['id']}", "final", float(t["profit_pct"]) / 100,
                        f"{t['underlying']} {t['direction']} {t.get('engine')} via {t.get('source') or 'rules'}",
                        (t.get("closed") or "")[:10], run)
    for p in read_csv(folder / "shadow_picks.csv"):
        add_pick(con, p["date"], p["name"], p["symbol"], p["direction"], p.get("conviction"), p.get("why", ""), run=run)
    for s in read_csv(folder / "shadow_scores.csv"):
        ref = f"pick:{run}:{s['date']}:{s['who']}:{s['symbol']}:{s['direction']}"
        for h in ("1d", "3d", "5d"):
            if s.get(f"move_{h}_pct") not in (None, ""):
                add_outcome(con, ref, h, float(s[f"move_{h}_pct"]) / 100, "directional move", s["date"], run)
    for day, body in sections(folder / "DIARY.md"):
        add_note(con, day, "Dionysus", "diary", body, run)
    for day, body in sections(folder / "TRADER_NOTES.md"):
        for b in bullets(body):
            add_note(con, day, "Dionysus", "note", b, run)
    lessons = folder / "LESSONS.md"
    if lessons.exists():
        for b in bullets(lessons.read_text()):
            m = re.search(r"\((\w{3}) (\d{1,2})[^)]*\)\s*$", b)
            day = dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {rows[0]['day'][:4]}", "%b %d %Y").date().isoformat() \
                if m and rows else (rows[0]["day"] if rows else "")
            add_note(con, day, "team", "lesson", b, run)
    desk = folder / "desk.json"
    if desk.exists():
        d = json.loads(desk.read_text())
        for n in d.get("notes") or []:
            add_note(con, (n.get("at") or "")[:10], d.get("name", "Dionysus"), "desk", n.get("text"), run)
        for h in (d.get("tuning") or {}).get("history") or []:
            add_note(con, h.get("proposed", ""), h.get("by", "Dionysus"), "tune",
                      f"{h['dial']} {h['from']} -> {h['to']}: {h.get('why', '')} [{h.get('status')}]", run)
    con.commit()


def ingest_calls(con, path=CALLS):
    """Move the model-call records trader.py appended into the database."""
    path = Path(path)
    if not path.exists():
        return 0
    n = 0
    for line in path.read_text().splitlines():
        try:
            c = json.loads(line)
        except ValueError:
            continue
        con.execute("INSERT OR IGNORE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            c["id"], c.get("at"), c.get("run", RUN), c.get("task"), c.get("model"), c.get("digest"),
            c.get("prompt_hash"), c.get("temperature"), int(bool(c.get("structured"))),
            c.get("seconds"), c.get("tokens"), c.get("reply")))
        n += 1
    con.commit()
    path.write_text("")   # everything is in the database now
    return n


def import_contest(con):
    ingest_folder(con, CONTEST / "memory", CONTEST / "STRATEGY_LOG.md", "contest")


def ingest(con):
    ingest_folder(con, MEMORY, ROOT / "STRATEGY_LOG.md", RUN)
    return ingest_calls(con)


# ---- recall ------------------------------------------------------------------------
def _jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 1.0


def similarity(book, other, regime=None, other_regime=None):
    """0 to 1: how alike two books are."""
    score = 3 * _jaccard(book["symbols"], other["symbols"]) + 2 * _jaccard(book["clusters"], other["clusters"])
    score += 2 * (1 - abs(book["lean"] - other["lean"]) / 2)
    score += 1 if regime and regime == other_regime else 0
    return round(score / 8, 3)


def _after(con, run, day, n=HORIZON):
    """Whole account and SPY over the n trading days after `day`."""
    rows = [json.loads(r["body"]) for r in con.execute(
        "SELECT body FROM facts WHERE run=? AND kind='daily' AND day>=? ORDER BY day", (run, day))]
    if len(rows) < 2 or rows[0]["day"] != day:
        return None
    end = rows[min(n, len(rows) - 1)]
    a0, a1 = rows[0].get("account"), end.get("account")
    s0, s1 = rows[0].get("spy_total"), end.get("spy_total")
    return {"days": min(n, len(rows) - 1), "to": end["day"],
            "account": round(a1 / a0 - 1, 4) if a0 and a1 else None,
            "spy": round((1 + s1) / (1 + s0) - 1, 4) if s0 is not None and s1 is not None else None}


def recall(con, book=None, day=None, regime=None, k=5, before=None):
    """The k past days whose book was most like `book` (or `day`'s), with what followed."""
    if book is None:
        row = con.execute("SELECT day, run, body FROM facts WHERE kind='book'" + (" AND day=?" if day else "")
                          + " ORDER BY day DESC, run DESC LIMIT 1", (day,) if day else ()).fetchone()
        if not row:
            return []
        book, day = json.loads(row["body"]), row["day"]
        regime = regime or (fact(con, day, "market") or {}).get("regime")
    cutoff = before or day or "9999"
    found = []
    for r in con.execute("SELECT day, run, body FROM facts WHERE kind='book' AND day<?", (cutoff,)):
        other = json.loads(r["body"])
        if not other["symbols"]:
            continue
        other_regime = (fact(con, r["day"], "market", r["run"]) or {}).get("regime")
        found.append({"day": r["day"], "run": r["run"], "book": other, "regime": other_regime,
                      "similarity": similarity(book, other, regime, other_regime)})
    found.sort(key=lambda x: (-x["similarity"], x["day"]))
    for f in found[:k]:
        f["after"] = _after(con, f["run"], f["day"])
        f["flags"] = [dict(x) for x in con.execute(
            "SELECT type, severity, claim, action, status FROM flags WHERE day=? AND run=?", (f["day"], f["run"]))]
        f["notes"] = [x["text"] for x in con.execute(
            "SELECT text FROM notes WHERE day=? AND run=? AND kind IN ('note','lesson') ORDER BY id LIMIT 2",
            (f["day"], f["run"]))]
    return found[:k]


def _signed(x):
    return "n/a" if x is None else f"{x:+.1%}"


def recall_text(items, limit=1500):
    """The recall as a short plain-text block for a prompt, at most `limit` characters."""
    lines = []
    for f in items:
        b = f["book"]
        side = "all calls" if b["lean"] >= 0.99 else "all puts" if b["lean"] <= -0.99 else f"lean {b['lean']:+.2f}"
        line = (f"- {f['day']} ({f['run']}), {f['similarity']:.0%} alike: {len(b['positions'])} positions, {side}, "
                f"in {', '.join(b['clusters'])}; regime {f['regime'] or 'n/a'}.")
        if f.get("after"):
            a = f["after"]
            line += f" Next {a['days']} days: account {_signed(a['account'])}, SPY {_signed(a['spy'])}."
        for fl in f.get("flags") or []:
            line += f" Flag: {fl['type']} -> {fl['action']} ({fl['status']})."
        if f.get("notes"):
            line += f" Note then: \"{re.sub(r'[*_`]', '', f['notes'][0])[:160]}\""
        lines.append(line)
    text, out = "", []
    for line in lines:
        if len(text) + len(line) + 1 > limit:
            break
        out.append(line)
        text = "\n".join(out)
    return text


def search(con, words, k=8):
    """Full-text search of notes, diaries and lessons."""
    terms = " ".join('"' + w.replace('"', "") + '"' for w in str(words).split() if w.strip('"'))
    if not terms:
        return []
    return [dict(r) for r in con.execute(
        "SELECT notes.day, notes.run, notes.author, notes.kind, "
        "snippet(notes_fts, 0, '[', ']', '...', 16) AS snippet FROM notes_fts "
        "JOIN notes ON notes.id = notes_fts.rowid WHERE notes_fts MATCH ? ORDER BY rank LIMIT ?", (terms, k))]


# ---- publishing ----------------------------------------------------------------------
EXPORT_TABLES = {
    "calls": "SELECT substr(at,1,10) AS day, * FROM calls WHERE run=?",
    "picks": "SELECT * FROM picks WHERE run=?",
    "flags": "SELECT * FROM flags WHERE run=?",
    "outcomes": "SELECT * FROM outcomes WHERE run=?",
    "notes": "SELECT day, run, author, kind, text FROM notes WHERE run=?",
    "facts": "SELECT * FROM facts WHERE run=? AND kind IN ('book', 'market')",
}


def export(con, month=None, run=RUN, out_dir=LOG_DIR):
    """Rewrite memory/log/<month>.jsonl from the database: one line per row, sorted."""
    month = month or dt.date.today().strftime("%Y-%m")
    lines = []
    for table, query in EXPORT_TABLES.items():
        for r in con.execute(query, (run,)):
            row = dict(r)
            if (row.get("day") or "")[:7] != month:
                continue
            if table == "facts":
                row["body"] = json.loads(row["body"])
            lines.append(json.dumps({"table": table, **row}, sort_keys=True, ensure_ascii=False))
    lines.sort()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{month}.jsonl"
    if lines:
        path.write_text("\n".join(lines) + "\n")
    return path, len(lines)


def backup(con, out_dir=BACKUP_DIR, keep=KEEP_BACKUPS):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"dionysus-{dt.date.today().isoformat()}.db"
    target = sqlite3.connect(path)
    con.backup(target)
    target.close()
    for old in sorted(out_dir.glob("dionysus-*.db"))[:-keep]:
        old.unlink()
    return path


def _secret(name):
    """A setting from the environment, else from the git-ignored .env file."""
    if os.environ.get(name):
        return os.environ[name]
    env = ROOT / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        if line.strip().startswith(name + "="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def push(kind, payload, url=None, token=None, timeout=20):
    """Post one document to the Fly app's inbox. Returns True on success; never raises."""
    url = (url or os.environ.get("LIVE_URL") or "https://msbc5220-optbot.fly.dev").rstrip("/")
    token = token or _secret("DIONYSUS_TOKEN")
    if not token:
        print("push skipped: no DIONYSUS_TOKEN in the environment or .env")
        return False
    req = urllib.request.Request(f"{url}/api/dionysus/{kind}", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError) as err:
        print(f"push {kind} failed: {getattr(err, 'code', '')} {getattr(err, 'reason', err)}")
        return False


def _local(path, body=None, timeout=3):
    """A call to this Mac's Ollama server, or None. Never raises."""
    url = (os.environ.get("OLLAMA_URL") or "http://localhost:11434").rstrip("/") + path
    try:
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


def machine_info():
    """What he runs on: the chip, its memory and the Ollama version. Best effort."""
    import platform
    import subprocess

    def sysctl(key):
        try:
            return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception:
            return ""
    mem = sysctl("hw.memsize")
    return {"chip": sysctl("machdep.cpu.brand_string") or platform.processor() or platform.machine(),
            "ram_gb": round(int(mem) / 2 ** 30) if mem.isdigit() else None,
            "os": f"macOS {platform.mac_ver()[0]}" if platform.mac_ver()[0] else platform.system(),
            "ollama": (_local("/api/version") or {}).get("version")}


def model_info(model):
    """The model's make-up as Ollama reports it: size, quantization, context, build."""
    out = {"name": model}
    show = _local("/api/show", {"model": model}, timeout=5) or {}
    d = show.get("details") or {}
    out.update(family=d.get("family"), parameters=d.get("parameter_size"), quantization=d.get("quantization_level"),
               format=d.get("format"))
    for k, v in (show.get("model_info") or {}).items():
        if k.endswith(".context_length"):
            out["context"] = v
    for m in (_local("/api/tags") or {}).get("models", []):
        if m.get("name") == model:
            out.update(size_gb=round((m.get("size") or 0) / 1e9, 1), digest=(m.get("digest") or "")[:12])
    loaded = [m for m in (_local("/api/ps") or {}).get("models", []) if m.get("name") == model]
    out["context_used"] = 8192   # trader.NUM_CTX: what each call is given
    out["loaded"] = bool(loaded)
    if loaded:
        out["memory_gb"] = round((loaded[0].get("size_vram") or loaded[0].get("size") or 0) / 1e9, 1)
    return out


def recent_calls(con=None, hours=72, n=80, path=None):
    """His latest model calls, from the database and from calls.jsonl (not yet loaded),
    as small rows: when, what for, how long, how many tokens. Never the prompt or reply."""
    path = Path(path or CALLS)
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = {}
    if con is not None:
        for r in con.execute("SELECT id, at, task, seconds, tokens, temperature FROM calls WHERE at >= ? ORDER BY at",
                             (cutoff,)):
            rows[r["id"]] = dict(r)
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            c = json.loads(line)
        except ValueError:
            continue
        if str(c.get("at", "")) >= cutoff:
            rows[c["id"]] = {k: c.get(k) for k in ("id", "at", "task", "seconds", "tokens", "temperature", "eval_seconds")}
    out = []
    for r in sorted(rows.values(), key=lambda r: r["at"] or "")[-n:]:
        busy = r.get("eval_seconds") or r.get("seconds") or 0
        out.append({"at": r["at"], "task": r["task"], "seconds": r.get("seconds"), "tokens": r.get("tokens"),
                    "temperature": r.get("temperature"),
                    "tps": round(r["tokens"] / busy, 1) if r.get("tokens") and busy else None})
    return out


def heartbeat(con=None):
    """Proof he is alive, plus what the /dionysus page shows about how he runs."""
    beat = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "model": os.environ.get("MODEL", "gpt-oss:20b")}
    try:
        beat["machine"] = machine_info()
        beat["model_info"] = model_info(beat["model"])
        beat["calls"] = recent_calls(con)
        beat["schedule"] = {"desk": "every 30 minutes; a note while the market is open",
                            "nightly": "6:00 pm on weekdays and 6:30 am Tuesday to Saturday (Mac mini time)"}
    except Exception as err:
        beat["error"] = f"details unavailable: {err}"[:200]
    if con is not None:
        beat["memory"] = stats(con)
        last = con.execute("SELECT max(at) AS at FROM calls").fetchone()
        beat["last_model_call"] = last["at"] if last else None
        if beat.get("calls"):
            beat["last_model_call"] = max(beat["last_model_call"] or "", beat["calls"][-1]["at"] or "") or None
    return beat


SNAPSHOT_TABLES = {   # table -> (query for the latest rows, {column: max characters shown})
    "notes": ("SELECT day, run, author, kind, text FROM notes ORDER BY day DESC, id DESC LIMIT ?", {"text": 500}),
    "picks": ("SELECT day, run, name, symbol, direction, conviction, horizon, why FROM picks WHERE symbol != '' "
              "ORDER BY day DESC, name LIMIT ?", {"why": 240}),
    "flags": ("SELECT day, run, type, severity, claim, metric, value, midas_value, action, target, status, reason "
              "FROM flags ORDER BY day DESC LIMIT ?", {"claim": 240, "reason": 240}),
    "outcomes": ("SELECT day, run, ref, horizon, value, note FROM outcomes ORDER BY day DESC, ref LIMIT ?", {"note": 120}),
    "facts": ("SELECT day, run, kind, body FROM facts ORDER BY day DESC, kind LIMIT ?", {"body": 400}),
    "calls": ("SELECT at, run, task, model, substr(digest, 1, 12) AS digest, prompt_hash, temperature, seconds, "
              "tokens, reply FROM calls ORDER BY at DESC LIMIT ?", {"reply": 400}),
}
SNAPSHOT_MAX = 480 * 1024     # the Fly inbox takes up to 512 KB


def memory_snapshot(con, rows=120):
    """A read-only look into his database for the /dionysus/memory page: counts, the
    latest rows of each table (long text cut short) and what recall gives him today.
    Everything in it is already in the public audit log; the database stays here."""
    while True:
        tables, columns = {}, {}
        for table, (query, cut) in SNAPSHOT_TABLES.items():
            cur = con.execute(query, (rows,))
            columns[table] = [d[0] for d in cur.description]
            out = []
            for r in cur.fetchall():
                row = {}
                for k in columns[table]:
                    v = r[k]
                    if isinstance(v, float):
                        v = round(v, 4)
                    elif isinstance(v, str) and k in cut and len(v) > cut[k]:
                        v = v[:cut[k]] + "…"
                    row[k] = v
                out.append(row)
            tables[table] = out
        try:
            recalled = recall_text(recall(con))
        except Exception:
            recalled = ""
        snap = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "stats": stats(con),
                "tables": tables, "columns": columns, "recall": recalled, "rows_per_table": rows}
        if len(json.dumps(snap)) <= SNAPSHOT_MAX or rows <= 10:
            return snap
        rows //= 2


def stats(con):
    out = {}
    for table in ("facts", "calls", "picks", "flags", "outcomes", "notes"):
        for r in con.execute(f"SELECT run, count(*) AS n FROM {table} GROUP BY run"):
            out.setdefault(r["run"], {})[table] = r["n"]
    return out


# ---- self-test ---------------------------------------------------------------------
def selftest():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    con = connect(tmp / "test.db")
    import_contest(con)
    import_contest(con)                                   # repeating it adds nothing
    s = stats(con)["contest"]
    assert s["facts"] > 40 and s["notes"] > 30 and s["picks"] > 20 and s["outcomes"] > 60, s
    n_notes = s["notes"]

    book = fact(con, "2026-11-20", "book", "contest")
    assert book and book["lean"] <= -0.99 and len(book["positions"]) >= 8, "Nov 20: a one-way put book"
    found = recall(con, day="2026-11-20")
    assert found and all(f["day"] < "2026-11-20" for f in found), "recall only looks backwards"
    assert found[0]["similarity"] >= found[-1]["similarity"]
    late = recall(con, day="2026-11-24")
    text = recall_text(late)
    assert "Next" in text and "SPY" in text and len(text) <= 1500, text
    assert any(f["day"] == "2026-11-20" for f in late), "Nov 20's book is recalled from a later day"
    assert recall_text(recall(con, day="2026-11-24"), limit=200).count("\n") < 2, "the limit holds"

    hits = search(con, "one-way")
    assert hits and any("one" in h["snippet"].lower() for h in hits), "full-text search finds his warning"
    assert isinstance(search(con, 'NEAR( "x * OR'), list) and search(con, '""') == [], \
        "search text cannot break the query"

    calls = tmp / "calls.jsonl"
    calls.write_text(json.dumps({"id": "c1", "at": "2026-12-02T23:00:00+00:00", "run": "run2", "task": "risk",
                                 "model": "m", "digest": "d", "prompt_hash": "p", "temperature": 0.2,
                                 "structured": True, "seconds": 1.0, "tokens": 9, "reply": "{}"}) + "\nnot json\n")
    assert ingest_calls(con, calls) == 1 and calls.read_text() == "", "calls move into the database"
    fid = add_flag(con, {"type": "concentration", "severity": 3, "claim": "all puts",
                         "evidence": {"metric": "lean", "value": -1.0}, "action": "block_new_same_direction",
                         "symbol_or_position": "put", "days": 3}, "2026-12-02", run="run2")
    assert add_flag(con, {"type": "concentration", "severity": 3, "claim": "all puts",
                          "evidence": {"metric": "lean", "value": -1.0}, "action": "block_new_same_direction",
                          "symbol_or_position": "put", "days": 3}, "2026-12-02", run="run2") == fid
    add_note(con, "2026-12-02", "Dionysus", "note", "Book is balanced.", run="run2")
    con.commit()

    path, n = export(con, "2026-12", run="run2", out_dir=tmp / "log")
    first = path.read_text()
    export(con, "2026-12", run="run2", out_dir=tmp / "log")
    assert n == 3 and path.read_text() == first, "the export is complete and repeatable"
    assert "contest" not in first, "the contest never shows in Run 2's log"
    assert stats(con)["contest"]["notes"] == n_notes

    b1 = backup(con, tmp / "backup", keep=1)
    assert sqlite3.connect(b1).execute("SELECT count(*) FROM notes").fetchone()[0] == n_notes + 1
    assert push("heartbeat", {}, url="http://127.0.0.1:9", token="") is False, "no token, no push"
    now_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    con.execute("INSERT OR IGNORE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                ("dbcall", now_at, RUN, "diary", "m", "d", "h", 0.4, 0, 20.0, 600, "secret reply"))
    pending = tmp / "pending.jsonl"
    pending.write_text(json.dumps({"id": "new", "at": now_at, "task": "desk", "seconds": 9.0, "tokens": 300,
                                   "eval_seconds": 6.0, "temperature": 0.4, "reply": "secret"}) + "\n")
    rc = recent_calls(con, path=pending)
    assert {r["task"] for r in rc} >= {"diary", "desk"} and all("reply" not in r for r in rc), \
        "recent calls merge the database and the pending file, and never carry his replies"
    assert next(r for r in rc if r["task"] == "desk")["tps"] == 50.0, "speed uses generation time when known"
    os.environ["OLLAMA_URL"], old_url = "http://127.0.0.1:9", os.environ.get("OLLAMA_URL")
    beat = heartbeat(con)
    if old_url is None:
        os.environ.pop("OLLAMA_URL")
    else:
        os.environ["OLLAMA_URL"] = old_url
    assert beat["model_info"]["name"] and "memory" in beat and "machine" in beat, "a heartbeat works even if Ollama is down"
    snap = memory_snapshot(con)
    assert set(snap["tables"]) == set(SNAPSHOT_TABLES) and snap["stats"]["contest"]["notes"], "every table, with counts"
    assert len(json.dumps(snap)) <= SNAPSHOT_MAX, "the snapshot fits the inbox"
    assert all(len(r["reply"] or "") <= 401 for r in snap["tables"]["calls"]), "long replies are cut short"
    assert snap["tables"]["notes"] and snap["tables"]["notes"][0]["day"] >= snap["tables"]["notes"][-1]["day"], "newest first"
    assert push("heartbeat", {}, url="http://127.0.0.1:9", token="x", timeout=2) is False, "an unreachable inbox is not fatal"
    print(f"MEMORY SELFTEST PASSED: contest loaded ({s}), recall looks back and stays short, "
          "search works, calls and flags stored once, export repeatable, backup and push safe")


def main(argv):
    cmd, args = (argv[0] if argv else "stats"), argv[1:]
    if cmd == "selftest":
        return selftest()
    con = connect()
    if cmd == "init":
        print(f"Database ready: {DB_PATH}")
    elif cmd == "import-contest":
        import_contest(con)
        print(json.dumps(stats(con), indent=1))
    elif cmd == "ingest":
        if "contest" not in stats(con) and (CONTEST / "memory").exists():
            import_contest(con)               # the first run on a new database
            print("Loaded the contest archive (run=contest).")
        print(f"Loaded today's files and {ingest(con)} model call(s).")
    elif cmd == "recall":
        print(recall_text(recall(con, day=args[0] if args else None), limit=4000) or "Nothing to recall yet.")
    elif cmd == "search":
        for h in search(con, " ".join(args)):
            print(f"{h['day']} {h['run']} {h['author']} {h['kind']}: {h['snippet']}")
    elif cmd == "export":
        path, n = export(con, args[0] if args else None)
        print(f"{n} row(s) in {path.relative_to(ROOT)}")
    elif cmd == "backup":
        print(f"Backed up to {backup(con).relative_to(ROOT)}")
    elif cmd == "push":
        ok = True
        for kind in args or ["heartbeat"]:
            if kind == "heartbeat":
                ok &= push("heartbeat", heartbeat(con))
            elif kind == "memory":
                ok &= push("memory", memory_snapshot(con))
            else:
                path = MEMORY / f"{kind}.json"
                ok &= path.exists() and push(kind, json.loads(path.read_text()))
        return 0 if ok else 1
    elif cmd == "stats":
        print(json.dumps(stats(con), indent=1))
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
