"""Which market-mood signal reads the market best? SPY/QQQ daily closes since 2021.

Each signal says bull (+1), bear (-1) or mixed (0) at a day's close. Scored on
what SPY did next: the 1-day and 5-day return spread between bull and bear days,
how often the call was right, how often it flips, and how it read Nov 2026.
"""
import math
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from alpaca import Alpaca  # noqa: E402
import config as C  # noqa: E402

api = Alpaca()
syms = sorted(set(C.UNIVERSE))
bars = api.daily_bars(syms, "2020-10-01")
close = {s: {b["t"][:10]: b["c"] for b in bars.get(s, [])} for s in syms}
days = sorted(close["SPY"])
spy, qqq = [close["SPY"][d] for d in days], [close["QQQ"].get(d) for d in days]


def ema(xs, n):
    out, k, e = [], 2 / (n + 1), None
    for x in xs:
        e = x if e is None or x is None else (x if e is None else e + k * (x - e))
        out.append(e)
    return out


def both_above(n):
    es, eq = ema(spy, n), ema(qqq, n)
    return [(1 if s > a and q > b else -1 if s < a and q < b else 0) for s, a, q, b in zip(spy, es, qqq, eq)]


def tsmom(xs, horizons=(3, 5, 10, 20), band=0.25):
    """Average of vol-scaled returns over several horizons (a trend z-score)."""
    out = []
    for i in range(len(xs)):
        if i < 21:
            out.append(0)
            continue
        r = [math.log(xs[j] / xs[j - 1]) for j in range(i - 19, i + 1)]
        sd = (sum(x * x for x in r) / len(r) - (sum(r) / len(r)) ** 2) ** 0.5 or 1e-9
        z = sum(math.log(xs[i] / xs[i - h]) / (sd * math.sqrt(h)) for h in horizons) / len(horizons)
        out.append(1 if z > band else -1 if z < -band else 0)
    return out


def breadth(n=10, hi=0.6, lo=0.4):
    names = [s for s in syms if s not in ("SPY", "QQQ", "IWM")]
    above = {s: [c > e if c and e else None for c, e in zip(*(lambda xs: (xs, ema(xs, n)))(
        [close[s].get(d) for d in days]))] for s in names}
    out = []
    for i in range(len(days)):
        v = [above[s][i] for s in names if above[s][i] is not None]
        share = sum(v) / len(v) if v else 0.5
        out.append(1 if share >= hi else -1 if share <= lo else 0)
    return out


def last_day(xs):
    return [0] + [1 if xs[i] > xs[i - 1] else -1 for i in range(1, len(xs))]


signals = {
    "EMA20 both (contest rule)": both_above(20),
    "EMA10 both": both_above(10),
    "EMA5 both": both_above(5),
    "Trend z-score 3/5/10/20d": tsmom(spy),
    "Trend z-score 1/3/5d (fast)": tsmom(spy, (1, 3, 5)),
    "Breadth: share of 13 stocks > EMA10": breadth(),
    "Yesterday's direction": last_day(spy),
}
z, b = signals["Trend z-score 3/5/10/20d"], signals["Breadth: share of 13 stocks > EMA10"]
signals["Trend z + breadth agree"] = [x if x == y else 0 for x, y in zip(z, b)]

start = days.index(next(d for d in days if d >= "2021-01-04"))
fwd = {h: [spy[i + h] / spy[i] - 1 if i + h < len(spy) else None for i in range(len(spy))] for h in (1, 5)}
years = (len(days) - start) / 252
print(f"SPY {days[start]} to {days[-1]}: {len(days) - start} days\n")
print(f"{'signal':38} {'1d spread':>9} {'5d spread':>9} {'5d right':>8} {'flips/yr':>8} {'mixed':>6}")
for name, s in signals.items():
    row = []
    for h in (1, 5):
        bull = [fwd[h][i] for i in range(start, len(days)) if s[i] == 1 and fwd[h][i] is not None]
        bear = [fwd[h][i] for i in range(start, len(days)) if s[i] == -1 and fwd[h][i] is not None]
        row.append(sum(bull) / len(bull) - sum(bear) / len(bear) if bull and bear else float("nan"))
    called = [(s[i], fwd[5][i]) for i in range(start, len(days)) if s[i] and fwd[5][i] is not None]
    right = sum((x > 0) == (r > 0) for x, r in called) / len(called)
    states = [x for x in s[start:] if x]
    flips = sum(states[i] != states[i - 1] for i in range(1, len(states))) / years
    mixed = s[start:].count(0) / (len(days) - start)
    print(f"{name:38} {row[0]:+9.2%} {row[1]:+9.2%} {right:8.0%} {flips:8.1f} {mixed:6.0%}")

print("\nHow each read late Nov 2026 (+ bull, - bear, . mixed); SPY close and day change:")
nov = [i for i, d in enumerate(days) if "2026-11-13" <= d <= "2026-12-01"]
print(f"{'':38} " + " ".join(days[i][8:10] for i in nov))
print(f"{'SPY day %':38} " + " ".join(f"{(spy[i] / spy[i - 1] - 1) * 100:+2.0f}"[-2:] for i in nov))
for name, s in signals.items():
    print(f"{name:38} " + "  ".join({1: "+", -1: "-", 0: "."}[s[i]] for i in nov))
