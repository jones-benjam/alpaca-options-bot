"""Midas's exposure at each day's close, and the risk-matched SPY.

    python3 exposure.py          # print the table (read-only; needs the paper keys)
    python3 bot.py memory        # adds any missing day to memory/exposure.csv (the daily job)

POLICY.md judges Run 2 against SPY and against a *risk-matched* SPY: SPY scaled to
Midas's average net exposure, because a book that is mostly cash cannot fairly be
compared with a fully invested index. That needs his exposure for every day.

Each day is rebuilt from Alpaca's own records rather than from a live snapshot, so a
skipped job loses nothing and any day can be filled in later: the book comes from the
bot's fills, prices are that day's closes, and each option's volatility is the one that
explains its closing price. It is therefore an estimate. An option that did not trade
near the close can be a little stale. On the nine days of Dec 2026 that also have a live
figure (3:30 pm), net exposure was within 3 points of it and gross within 2.

Only finished days are recorded, once Alpaca has published the account's official close.
"""
import csv
import datetime as dt
import math
from pathlib import Path

import config as C
import risk

FILE = Path(__file__).with_name("memory") / "exposure.csv"
FIELDS = ["date", "equity", "day_pct", "spy_day_pct", "net_pct", "gross_pct", "premium_pct"]


def implied_vol(price, spot, strike, days, kind):
    """The volatility at which the model gives this price, or None if none does."""
    lo, hi = 0.01, 5.0
    if not risk.bs(spot, strike, days, lo, kind) < price < risk.bs(spot, strike, days, hi, kind):
        return None
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if risk.bs(spot, strike, days, mid, kind) < price else (lo, mid)
    return (lo + hi) / 2


def realized_vol(closes):
    rets = [math.log(b / a) for a, b in zip(closes[-21:], closes[-20:])]
    if len(rets) < 2:
        return 0.3
    mean = sum(rets) / len(rets)
    return math.sqrt(sum((x - mean) ** 2 for x in rets) / (len(rets) - 1) * 252)


def read():
    if not FILE.exists():
        return []
    with FILE.open() as f:
        return [r for r in csv.DictReader(f) if r.get("date")]


def update(bot, now):
    """Add every finished day that has no row yet. Returns all rows."""
    from bot import est_delta, parse_occ

    rows = {r["date"]: r for r in read() if r["date"] >= C.START_DATE}
    official = bot.api.official_closes("1A")
    todo = sorted(d for d in official if d >= C.START_DATE and d not in rows)
    if todo:
        books = {d: bot.build_ledger(now, until=d).pos for d in todo}
        unders = {parse_occ(s)[0] for book in books.values() for s in book}
        start = (dt.date.fromisoformat(todo[0]) - dt.timedelta(days=200)).isoformat()
        stock = {s: {b["t"][:10]: float(b["c"]) for b in bars}
                 for s, bars in bot.api.daily_bars(sorted(unders | {"SPY"}), start).items()}
        marks = {s: {b["t"][:10]: float(b["c"]) for b in
                     bot.api.option_bars(s, f"{C.START_DATE}T00:00:00Z", "1Day")}
                 for s in {s for book in books.values() for s in book}}
        spy = stock.get("SPY") or {}
        for day in todo:
            if day not in spy:          # not a trading day
                continue
            history = lambda s: [c for d, c in sorted(stock.get(s, {}).items()) if d <= day]
            before = [d for d in sorted(official) if d < day]
            base = official[before[-1]] if before else C.SLEEVE_START
            book, premium = [], 0.0
            for symbol, p in books[day].items():
                und, expiry, kind, strike = parse_occ(symbol)
                days = (expiry - dt.date.fromisoformat(day)).days
                closes, prints = history(und), [c for d, c in sorted(marks[symbol].items()) if d <= day]
                price = prints[-1] if prints else p.avg
                premium += price * 100 * p.qty
                if days <= 0 or not closes:
                    continue
                iv = (implied_vol(price, closes[-1], strike, days, kind) if day in marks[symbol] else None)
                iv = iv or realized_vol(closes) * 1.2      # the live bot's own fallback
                book.append({"und": und, "kind": kind, "qty": p.qty, "strike": strike, "days": days,
                             "px": closes[-1], "iv": iv, "beta": risk.beta(closes[:-1], history("SPY")[:-1]),
                             "delta": est_delta(closes[-1], strike, days, iv, kind)})
            m, s = risk.measure(book, official[day]), history("SPY")
            rows[day] = {"date": day, "equity": round(official[day], 2),
                         "day_pct": round((official[day] / base - 1) * 100, 3),
                         "spy_day_pct": round((s[-1] / s[-2] - 1) * 100, 3) if len(s) > 1 else "",
                         "net_pct": round(m["net"] * 100, 1), "gross_pct": round(m["gross"] * 100, 1),
                         "premium_pct": round(premium / official[day] * 100, 1)}
        FILE.parent.mkdir(exist_ok=True)
        with FILE.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows[d] for d in sorted(rows))
    return [rows[d] for d in sorted(rows)]


def compare(rows):
    """Midas, SPY and the risk-matched SPY over the recorded days, in percent."""
    if not rows:
        return None
    grow = lambda key: (math.prod(1 + float(r[key] or 0) / 100 for r in rows) - 1) * 100
    net = sum(float(r["net_pct"]) for r in rows) / len(rows)
    held = max(-C.MAX_NET_BETA_DELTA_PCT * 100, min(C.MAX_NET_BETA_DELTA_PCT * 100, net))
    spy = grow("spy_day_pct")
    return {"days": len(rows), "midas": grow("day_pct"), "spy": spy, "net": net,
            "gross": sum(float(r["gross_pct"]) for r in rows) / len(rows), "matched": spy * held / 100}


def section(rows):
    """The comparison, for memory/REVIEW.md."""
    c = compare(rows)
    if not c:
        return []
    return ["## Against SPY, allowing for risk", "",
            f"Official closes from {rows[0]['date']} to {rows[-1]['date']} ({c['days']} trading days).", "",
            "| | Return |", "|---|---|", f"| Midas's account | {c['midas']:+.2f}% |", f"| SPY | {c['spy']:+.2f}% |",
            f"| Risk-matched SPY | {c['matched']:+.2f}% |", "",
            f"Risk-matched SPY is SPY scaled to Midas's average net exposure, {c['net']:+.1f}% of the account "
            f"(average gross exposure was {c['gross']:.1f}%). Exposure is an estimate from closing prices; "
            "each day is in `memory/exposure.csv`.", ""]


if __name__ == "__main__":
    import bot as B

    b = B.Bot(dry=True)
    FILE = Path(__import__("tempfile").mkdtemp()) / "exposure.csv"     # look, do not write
    table = update(b, B.parse_ts(b.api.clock()["timestamp"]))
    print("\t".join(FIELDS))
    for row in table:
        print("\t".join(str(row[k]) for k in FIELDS))
    print(compare(table))
