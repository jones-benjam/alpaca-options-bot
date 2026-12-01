"""Follow-ups: is the reversal stable by year? Does volatility persist? Does the
first half hour predict the rest of the day? Does a slow (200-day) trend help?"""
import datetime as dt
import math
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from alpaca import Alpaca  # noqa: E402

api = Alpaca()
bars = api.daily_bars(["SPY", "QQQ"], "2019-06-01")
c = {s: {b["t"][:10]: b["c"] for b in bars[s]} for s in ("SPY", "QQQ")}
days = sorted(c["SPY"])
spy = [c["SPY"][d] for d in days]


def ema(xs, n):
    out, k, e = [], 2 / (n + 1), None
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


e20 = ema(spy, 20)
sig = [1 if p > e else -1 for p, e in zip(spy, e20)]
fwd5 = [spy[i + 5] / spy[i] - 1 if i + 5 < len(spy) else None for i in range(len(spy))]
print("EMA20 on SPY: 5-day return after bull minus after bear, by year")
for y in range(2021, 2027):
    idx = [i for i, d in enumerate(days) if d.startswith(str(y)) and fwd5[i] is not None]
    bu = [fwd5[i] for i in idx if sig[i] == 1]
    be = [fwd5[i] for i in idx if sig[i] == -1]
    print(f"  {y}: {sum(bu) / len(bu) - sum(be) / len(be):+.2%}  (bull days {len(bu)}, bear days {len(be)})")

# slow trend: 200-day SMA, next 20 days, and next-20-day volatility
sma200 = [sum(spy[i - 199:i + 1]) / 200 if i >= 199 else None for i in range(len(spy))]
r = [0] + [math.log(spy[i] / spy[i - 1]) for i in range(1, len(spy))]
start = days.index(next(d for d in days if d >= "2021-01-04"))
fwd20 = [spy[i + 20] / spy[i] - 1 if i + 20 < len(spy) else None for i in range(len(spy))]
vol_next = [(sum(x * x for x in r[i + 1:i + 21]) / 20) ** 0.5 * math.sqrt(252) if i + 20 < len(spy) else None
            for i in range(len(spy))]
up = [i for i in range(start, len(spy)) if sma200[i] and spy[i] > sma200[i] and fwd20[i] is not None]
dn = [i for i in range(start, len(spy)) if sma200[i] and spy[i] < sma200[i] and fwd20[i] is not None]
avg = lambda xs: sum(xs) / len(xs)
print(f"\n200-day trend: next 20 days after above {avg([fwd20[i] for i in up]):+.2%}, after below "
      f"{avg([fwd20[i] for i in dn]):+.2%}; next-20-day volatility above {avg([vol_next[i] for i in up]):.0%}, "
      f"below {avg([vol_next[i] for i in dn]):.0%}  (days above {len(up)}, below {len(dn)})")

# does today's volatility predict the next week's?
rv5 = [(sum(x * x for x in r[i - 4:i + 1]) / 5) ** 0.5 if i >= 5 else None for i in range(len(spy))]
nv5 = [(sum(x * x for x in r[i + 1:i + 6]) / 5) ** 0.5 if i + 5 < len(spy) else None for i in range(len(spy))]
pairs = [(rv5[i], nv5[i]) for i in range(start, len(spy)) if rv5[i] and nv5[i]]
mx, my = avg([a for a, _ in pairs]), avg([b for _, b in pairs])
cor = sum((a - mx) * (b - my) for a, b in pairs) / math.sqrt(sum((a - mx) ** 2 for a, _ in pairs) * sum((b - my) ** 2 for _, b in pairs))
print(f"Last 5 days' volatility vs next 5 days' volatility: correlation {cor:+.2f}")
dirs = [(r[i - 4:i + 1], fwd5[i]) for i in range(start, len(spy)) if fwd5[i] is not None]
mx2 = avg([sum(a) for a, _ in dirs]); my2 = avg([b for _, b in dirs])
cor2 = sum((sum(a) - mx2) * (b - my2) for a, b in dirs) / math.sqrt(sum((sum(a) - mx2) ** 2 for a, _ in dirs) * sum((b - my2) ** 2 for _, b in dirs))
print(f"Last 5 days' direction vs next 5 days' direction:   correlation {cor2:+.2f}")

# first half hour vs rest of day, SPY, last ~2 years of minute bars
print("\nFirst 30 minutes vs the rest of the day (SPY, minute bars):")
start_d = (dt.date.fromisoformat(days[-1]) - dt.timedelta(days=730)).isoformat()
mins = api.minute_bars(["SPY"], f"{start_d}T13:00:00Z", f"{days[-1]}T21:00:00Z").get("SPY", [])
byday = {}
for b in mins:
    byday.setdefault(b["t"][:10], []).append(b)
same = n = 0
big_same = big_n = 0
for d, bs in byday.items():
    t0 = [b for b in bs if b["t"][11:16] >= "13:30" or b["t"][11:16] >= "14:30"]
    if len(bs) < 300:
        continue  # half days and gaps
    o = bs[0]["o"]
    first = [b for b in bs if b["t"] <= bs[0]["t"][:11] + f"{int(bs[0]['t'][11:13]):02d}:59"]
    k = 30
    p30, end = bs[k - 1]["c"], bs[-1]["c"]
    a, b2 = p30 / o - 1, end / p30 - 1
    n += 1
    same += (a > 0) == (b2 > 0)
    if abs(a) > 0.004:
        big_n += 1
        big_same += (a > 0) == (b2 > 0)
print(f"  {n} days: rest of day went the same way as the first 30 minutes on {same / n:.0%}")
print(f"  first 30 minutes moved more than 0.4%: {big_n} days, same way after on {big_same / big_n:.0%}")
