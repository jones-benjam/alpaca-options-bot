"""Error 8: how big do moves get, and is selling into a gap open a good idea?"""
import datetime as dt
import math
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[2]))
from alpaca import Alpaca  # noqa: E402
import config as C  # noqa: E402

api = Alpaca()
ET = ZoneInfo("America/New_York")
names = [s for s in C.UNIVERSE if s not in ("SPY", "QQQ", "IWM")]
bars = api.daily_bars(["SPY"] + names, "2020-12-01")
d = {s: {b["t"][:10]: b for b in bars[s]} for s in ["SPY"] + names}
days = sorted(d["SPY"])
days = [x for x in days if x >= "2021-01-04"]


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


spy = d["SPY"]
prev = {days[i]: days[i - 1] for i in range(1, len(days))}
cc = [spy[x]["c"] / spy[prev[x]]["c"] - 1 for x in days[1:]]
gap = [spy[x]["o"] / spy[prev[x]]["c"] - 1 for x in days[1:]]
print(f"SPY {days[0]}..{days[-1]} ({len(cc)} days)")
for name, xs in (("close-to-close", cc), ("overnight gap", gap)):
    a = [abs(x) for x in xs]
    print(f"  {name:15} 99th pct |move| {pct(a, .99):.1%}, 99.8th {pct(a, .998):.1%}, worst up {max(xs):+.1%}, "
          f"worst down {min(xs):+.1%}, days beyond 4%: {sum(x > .04 for x in a)}")

# single stocks: the part of a day's move beyond beta x SPY
resid = []
for s in names:
    rs = [(d[s][x]["c"] / d[s][prev[x]]["c"] - 1, spy[x]["c"] / spy[prev[x]]["c"] - 1)
          for x in days[1:] if x in d[s] and prev[x] in d[s]]
    mx, my = sum(b for _, b in rs) / len(rs), sum(a for a, _ in rs) / len(rs)
    beta = sum((b - mx) * (a - my) for a, b in rs) / sum((b - mx) ** 2 for _, b in rs)
    resid += [abs(a - beta * b) for a, b in rs]
print(f"  single stocks, move beyond beta x SPY: 99th pct {pct(resid, .99):.1%}, 99.8th {pct(resid, .998):.1%}")

# selling into a gap: SPY, last 2 years of minute bars, days that gapped more than 1%
end = dt.date.fromisoformat(days[-1])
mins = api.minute_bars(["SPY"], f"{end - dt.timedelta(days=730)}T13:00:00Z", f"{end}T21:30:00Z")["SPY"]
byday = {}
for b in mins:
    t = dt.datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ET)
    if dt.time(9, 30) <= t.time() < dt.time(16, 0):
        byday.setdefault(t.date().isoformat(), []).append((t.time(), b["c"]))
rows = []
for x, bs in byday.items():
    if x not in prev or len(bs) < 380:
        continue
    g = spy[x]["o"] / spy[prev[x]]["c"] - 1
    if abs(g) < 0.01:
        continue
    p932 = next(c for t, c in bs if t >= dt.time(9, 32))
    p1000 = next(c for t, c in bs if t >= dt.time(10, 0))
    close = bs[-1][1]
    sign = 1 if g > 0 else -1   # a seller forced out is hurt by moves the same way as the gap
    rows.append((x, g, sign * (p1000 / p932 - 1), sign * (close / p932 - 1)))
for label, sel in (("gap down > 1%", [r for r in rows if r[1] < 0]), ("gap up > 1%", [r for r in rows if r[1] > 0])):
    if not sel:
        continue
    n = len(sel)
    print(f"\n{label}: {n} days. After 9:32, the market moved back against the gap (toward the previous close):")
    print(f"  by 10:00 on {sum(r[2] < 0 for r in sel) / n:.0%} of days (avg {-sum(r[2] for r in sel) / n:+.2%}); "
          f"by the close on {sum(r[3] < 0 for r in sel) / n:.0%} (avg {-sum(r[3] for r in sel) / n:+.2%})")
