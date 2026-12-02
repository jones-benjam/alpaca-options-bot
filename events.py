"""Upcoming events that can move Midas's stocks: earnings reports and the
scheduled US releases (Fed decisions, CPI inflation, jobs reports).

  data/macro_calendar.json   official dates, loaded by hand once a year
  data/earnings.json         earnings dates for Midas's stocks, refreshed weekly
                             by GitHub's "Earnings calendar" job from Alpha Vantage

Midas reads data/earnings.json from GitHub for its earnings guard (and keeps
config.EARNINGS_EXIT_BY as the fallback); Dionysus gets both files as facts.

    python3 events.py upcoming [DAYS]   # what is coming up, from today
    python3 events.py fetch-earnings    # refresh data/earnings.json (needs ALPHAVANTAGE_API_KEY)
    python3 events.py selftest
"""
import csv
import datetime as dt
import io
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import config as C

ROOT = Path(__file__).resolve().parent
MACRO = ROOT / "data" / "macro_calendar.json"
EARNINGS = ROOT / "data" / "earnings.json"
AV_URL = "https://www.alphavantage.co/query"
HORIZON = "3month"
FUNDS = {"SPY", "QQQ", "IWM"}   # index funds do not report earnings


def prev_weekday(day):
    day -= dt.timedelta(days=1)
    while day.weekday() >= 5:
        day -= dt.timedelta(days=1)
    return day


def exit_by(report, when):
    """The last session it is safe to hold through: the report day itself when it
    comes after the close, otherwise the trading day before (the safe guess when
    the time is not known)."""
    return report if when == "post-market" else prev_weekday(report)


def parse_av(text, today, symbols):
    """Alpha Vantage's EARNINGS_CALENDAR CSV -> {symbol: {...}} for our stocks,
    earliest upcoming report each. Bad rows are skipped, never guessed."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        sym = (row.get("symbol") or "").strip().upper()
        if sym not in symbols:
            continue
        try:
            report = dt.date.fromisoformat((row.get("reportDate") or "").strip())
        except ValueError:
            continue
        if report < today or report > today + dt.timedelta(days=120):
            continue
        when = (row.get("timeOfTheDay") or "").strip().lower() or "unknown"
        if sym in out and out[sym]["report"] <= report.isoformat():
            continue
        out[sym] = {"report": report.isoformat(), "time": when, "exit_by": exit_by(report, when).isoformat()}
    return out


def av_key():
    """The Alpha Vantage key from the environment or this Mac's .env (never printed)."""
    key = os.environ.get("ALPHAVANTAGE_API_KEY", "").strip()
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("ALPHAVANTAGE_API_KEY="):
                key = line.split("=", 1)[1].strip().strip("'\"")
    return key


def stale(days=6):
    """True if data/earnings.json is missing or older than `days`."""
    try:
        updated = dt.datetime.fromisoformat(json.loads(EARNINGS.read_text())["updated"])
    except (OSError, ValueError, KeyError):
        return True
    return dt.datetime.now(dt.timezone.utc) - updated > dt.timedelta(days=days)


def fetch_earnings(today=None, key=None, opener=urllib.request.urlopen):
    key = av_key() if key is None else key.strip()
    if not key:
        print("No ALPHAVANTAGE_API_KEY; earnings dates not refreshed.")
        return None
    today = today or dt.date.today()
    url = AV_URL + "?" + urllib.parse.urlencode({"function": "EARNINGS_CALENDAR", "horizon": HORIZON, "apikey": key})
    with opener(url, timeout=60) as resp:
        text = resp.read().decode()
    if not text.startswith("symbol,"):  # an error or rate-limit note comes back as JSON
        raise RuntimeError("Alpha Vantage did not return the calendar: " + text[:200].replace(key, "***"))
    dates = parse_av(text, today, set(C.UNIVERSE) - FUNDS)
    data = {"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "source": "Alpha Vantage EARNINGS_CALENDAR (" + HORIZON + ")",
            "note": "exit_by is the last session safe to hold through the report; Midas uses the "
                    "earlier of this and config.EARNINGS_EXIT_BY",
            "dates": dict(sorted(dates.items()))}
    EARNINGS.parent.mkdir(exist_ok=True)
    EARNINGS.write_text(json.dumps(data, indent=1) + "\n")
    print(f"Earnings dates for {len(dates)} of Midas's stocks -> data/earnings.json: "
          + ", ".join(f"{s} {d['report']}" for s, d in sorted(dates.items(), key=lambda kv: kv[1]["report"])))
    return data


def _load(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def upcoming(today, days=10, symbols=None):
    """Events from today to today+days, soonest first, as plain dicts."""
    end = today + dt.timedelta(days=days)
    out = []
    for e in _load(MACRO).get("events", []):
        try:
            d = dt.date.fromisoformat(e["date"])
        except (KeyError, ValueError):
            continue
        if today <= d <= end:
            out.append({"date": d.isoformat(), "what": e.get("name", e.get("kind", "?")),
                        "time": e.get("time", ""), "tentative": bool(e.get("tentative"))})
    earnings = dict((_load(EARNINGS).get("dates") or {}))
    for sym, d in getattr(C, "EARNINGS_EXIT_BY", {}).items():  # hand-entered dates count too
        earnings.setdefault(sym, {"report": d, "time": "after the close"})
    for sym, e in earnings.items():
        if symbols is not None and sym not in symbols:
            continue
        try:
            d = dt.date.fromisoformat(e["report"])
        except (KeyError, ValueError):
            continue
        if today <= d <= end:
            when = {"post-market": "after the close", "pre-market": "before the open"}.get(e.get("time"), e.get("time") or "")
            out.append({"date": d.isoformat(), "what": f"{sym} earnings", "time": when, "tentative": False})
    return sorted(out, key=lambda e: (e["date"], e["what"]))


def upcoming_text(today, days=10):
    ev = upcoming(today, days)
    if not ev:
        return f"No scheduled earnings or market-wide releases in the next {days} days."
    return "; ".join(f"{dt.date.fromisoformat(e['date']):%a %b %-d}: {e['what']}"
                     + (f" ({e['time']})" if e["time"] else "") + (" (date tentative)" if e["tentative"] else "")
                     for e in ev)


def selftest():
    global MACRO, EARNINGS
    import tempfile

    today = dt.date(2026, 12, 2)
    sample = ("symbol,name,reportDate,fiscalDateEnding,estimate,currency,timeOfTheDay\n"
              "AVGO,Broadcom,2026-12-10,2026-10-31,1.5,USD,post-market\n"
              "NVDA,NVIDIA,2027-02-24,2027-01-31,1.0,USD,post-market\n"
              "AAPL,Apple,2027-01-28,2026-12-31,2.4,USD,pre-market\n"
              "TSLA,Tesla,2027-01-27,2026-12-31,0.7,USD,\n"
              "TSLA,Tesla,2027-04-21,2027-03-31,0.7,USD,\n"
              "XOM,Exxon,2027-01-30,2026-12-31,1.9,USD,pre-market\n"
              "AMD,AMD,not-a-date,2026-12-31,1.0,USD,\n"
              "META,Meta,2026-11-01,2026-09-30,6.0,USD,post-market\n")
    got = parse_av(sample, today, set(C.UNIVERSE) - FUNDS)
    assert set(got) == {"AVGO", "NVDA", "AAPL", "TSLA"}, "only our stocks, upcoming, with real dates"
    assert got["AVGO"]["exit_by"] == "2026-12-10", "after the close: hold until that day's close"
    assert got["AAPL"]["exit_by"] == "2027-01-27", "before the open: out the day before"
    assert got["TSLA"]["report"] == "2027-01-27" and got["TSLA"]["exit_by"] == "2027-01-26", \
        "earliest report; unknown time is treated as before the open"
    assert exit_by(dt.date(2027, 1, 25), "pre-market") == dt.date(2027, 1, 22), "Monday's report: out by Friday"

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    tmp = Path(tempfile.mkdtemp())
    real = MACRO, EARNINGS
    MACRO, EARNINGS = tmp / "macro.json", tmp / "earnings.json"
    try:
        assert fetch_earnings(today, key="") is None, "no key: nothing changes"
        try:
            fetch_earnings(today, key="SECRETKEY",
                           opener=lambda url, timeout: Resp(b'{"Information": "rate limit for key SECRETKEY"}'))
            raise AssertionError("a rate-limit reply must not be saved")
        except RuntimeError as err:
            assert "SECRETKEY" not in str(err), "the key never appears in an error"
        assert not EARNINGS.exists()
        fetch_earnings(today, key="k", opener=lambda url, timeout: Resp(sample.encode()))
        assert json.loads(EARNINGS.read_text())["dates"]["AVGO"]["report"] == "2026-12-10"
        MACRO.write_text(json.dumps({"events": [{"date": "2026-12-04", "kind": "jobs", "time": "08:30", "name": "Jobs report"},
                                                {"date": "2026-12-09", "kind": "fomc", "time": "14:00", "name": "Fed decision"},
                                                {"date": "2027-01-27", "kind": "fomc", "name": "Fed", "tentative": True}]}))
        ev = upcoming(today, 10)
        assert [e["what"] for e in ev] == ["Jobs report", "Fed decision", "AVGO earnings"], ev
        assert "Fri Dec 4: Jobs report (08:30)" in upcoming_text(today, 10)
        assert "(date tentative)" in upcoming_text(dt.date(2027, 1, 20), 10)
        assert upcoming_text(dt.date(2027, 6, 1), 3).startswith("No scheduled")
    finally:
        MACRO, EARNINGS = real
    real_cal = json.loads(real[0].read_text())["events"]
    assert all(dt.date.fromisoformat(e["date"]).weekday() < 5 for e in real_cal), "every release is on a weekday"
    print("EVENTS SELFTEST PASSED: earnings parsed and dated safely, key never shown, macro calendar read")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "upcoming"
    if cmd == "upcoming":
        print(upcoming_text(dt.date.today(), int(sys.argv[2]) if len(sys.argv) > 2 else 10))
    elif cmd == "fetch-earnings":
        fetch_earnings()
    elif cmd == "weekly":   # the nightly job: refresh only when a week old
        if stale():
            fetch_earnings()
        else:
            print("Earnings dates are less than a week old.")
    elif cmd == "selftest":
        selftest()
    else:
        print(__doc__)
