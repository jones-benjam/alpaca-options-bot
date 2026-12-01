"""Does momentum pick winners better when each stock is measured against its sector?

Every 21 trading days (about a month, matching a 45-day option held to 21 days
left), rank names by a momentum signal and see how the ranking lines up with the
next 21 days' returns. Score: rank correlation (IC) per date, averaged, with a
t-statistic across dates; and the top-3 minus bottom-3 spread. Non-overlapping
dates, so each one is an independent test.

Part A: our 13 stocks, raw momentum vs momentum relative to each stock's sector fund.
Part B: the 11 sector funds plus SMH and QQQ, momentum relative to SPY (sector rotation).
"""
import math
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from alpaca import Alpaca  # noqa: E402

SECTOR = {"NVDA": "SMH", "AMD": "SMH", "AVGO": "SMH", "AAPL": "XLK", "MSFT": "XLK", "PLTR": "XLK",
          "GOOGL": "XLC", "META": "XLC", "NFLX": "XLC", "AMZN": "XLY", "TSLA": "XLY",
          "COIN": "BITO", "MSTR": "BITO"}
FUNDS = ["XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB", "XLRE", "XLC", "SMH", "QQQ"]
syms = sorted(set(SECTOR) | set(SECTOR.values()) | set(FUNDS) | {"SPY"})
api = Alpaca()
bars = api.daily_bars(syms, "2015-01-01")
close = {s: {b["t"][:10]: b["c"] for b in bars.get(s, [])} for s in syms}
days = sorted(close["SPY"])
print(f"Data {days[0]} to {days[-1]}; first day per name: " +
      ", ".join(f"{s} {min(close[s])[:4]}" for s in syms if close[s] and min(close[s]) > "2015-02-01"))


def r(s, i, j):
    """Return of s from days[i] to days[j], or None if missing."""
    a, b = close[s].get(days[i]), close[s].get(days[j])
    return b / a - 1 if a and b else None


def resid_mom(s, bench, i, look=252, skip=21):
    """Residual momentum: the stock's daily return net of beta x benchmark, summed over
    the window (skipping the last month), divided by the residual volatility."""
    xs, ys = [], []
    for k in range(i - look + 1, i - skip + 1):
        a, b = r(bench, k - 1, k), r(s, k - 1, k)
        if a is None or b is None:
            return None
        xs.append(a); ys.append(b)
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    beta = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx if vx else 1
    res = [y - beta * x for x, y in zip(xs, ys)]
    sd = (sum((e - sum(res) / len(res)) ** 2 for e in res) / len(res)) ** 0.5
    return sum(res) / (sd * math.sqrt(len(res))) if sd else None


def rank(xs):
    order = sorted(range(len(xs)), key=lambda k: xs[k])
    out = [0] * len(xs)
    for pos, k in enumerate(order):
        out[k] = pos
    return out


def ic(sig, fut):
    a, b = rank(sig), rank(fut)
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0


def evaluate(names, signals, bench_of, label, start_day="2016-01-04", future="raw"):
    H = 21
    first = days.index(next(d for d in days if d >= start_day))
    dates = list(range(max(first, 260), len(days) - H, H))
    print(f"\n{label}: {len(dates)} monthly dates from {days[dates[0]]}, next-21-day returns "
          f"{'net of SPY' if future == 'spy' else 'net of each sector fund' if future == 'sector' else 'raw'}")
    print(f"  {'signal':42} {'avg IC':>7} {'t':>5} {'IC>0':>5} {'top3-bottom3':>12} {'names/date':>10}")
    for name, fn in signals.items():
        ics, spreads, widths = [], [], []
        for i in dates:
            rows = []
            for s in names:
                sv = fn(s, i)
                fr = r(s, i, i + H)
                if sv is None or fr is None:
                    continue
                if future == "spy":
                    m = r("SPY", i, i + H)
                    fr = fr - m
                elif future == "sector":
                    m = r(bench_of(s), i, i + H)
                    if m is None:
                        continue
                    fr = fr - m
                rows.append((sv, fr))
            if len(rows) < 6:
                continue
            ics.append(ic([a for a, _ in rows], [b for _, b in rows]))
            srt = sorted(rows)
            spreads.append(sum(b for _, b in srt[-3:]) / 3 - sum(b for _, b in srt[:3]) / 3)
            widths.append(len(rows))
        n = len(ics)
        m = sum(ics) / n
        sd = (sum((x - m) ** 2 for x in ics) / (n - 1)) ** 0.5
        print(f"  {name:42} {m:+7.3f} {m / (sd / math.sqrt(n)):+5.1f} {sum(x > 0 for x in ics) / n:5.0%} "
              f"{sum(spreads) / n:+12.2%} {sum(widths) / n:10.1f}")


def raw(look, skip=0):
    return lambda s, i: r(s, i - look, i - skip)


def rel(look, skip=0, bench=lambda s: SECTOR[s]):
    def f(s, i):
        a, b = r(s, i - look, i - skip), r(bench(s), i - look, i - skip)
        return a - b if a is not None and b is not None else None
    return f


stocks = list(SECTOR)
contest = lambda s, i: (0.6 * r(s, i - 5, i) + 0.4 * r(s, i - 20, i)) if r(s, i - 20, i) is not None else None
part_a = {
    "Contest blend (60% 5-day, 40% 20-day), raw": contest,
    "1-month raw": raw(21),
    "3-month raw": raw(63),
    "12-1 month raw (classic momentum)": raw(252, 21),
    "1-month vs sector fund": rel(21),
    "3-month vs sector fund": rel(63),
    "12-1 month vs sector fund": rel(252, 21),
    "Residual 12-1 month vs sector fund (vol-scaled)": lambda s, i: resid_mom(s, SECTOR[s], i),
}
evaluate(stocks, part_a, None, "PART A: our 13 stocks", future="spy")
evaluate(stocks, part_a, lambda s: SECTOR[s], "PART A again, judged against each stock's sector fund", future="sector")

part_b = {
    "1-month vs SPY": rel(21, bench=lambda s: "SPY"),
    "3-month vs SPY": rel(63, bench=lambda s: "SPY"),
    "6-1 month vs SPY": rel(126, 21, bench=lambda s: "SPY"),
    "12-1 month vs SPY": rel(252, 21, bench=lambda s: "SPY"),
    "Residual 12-1 month vs SPY (vol-scaled)": lambda s, i: resid_mom(s, "SPY", i),
}
evaluate(FUNDS, part_b, None, "PART B: 11 sector funds + SMH + QQQ", future="spy")
