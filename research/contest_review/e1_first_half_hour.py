import datetime as dt, sys
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[2]))
from alpaca import Alpaca
ET = ZoneInfo("America/New_York")
api = Alpaca()
end = dt.date(2026, 12, 1); start = end - dt.timedelta(days=730)
mins = api.minute_bars(["SPY"], f"{start}T13:00:00Z", f"{end}T21:30:00Z").get("SPY", [])
byday = {}
for b in mins:
    t = dt.datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ET)
    if dt.time(9, 30) <= t.time() < dt.time(16, 0):
        byday.setdefault(t.date(), []).append((t.time(), b))
pre = sum(1 for b in mins if not (dt.time(9,30) <= dt.datetime.fromisoformat(b["t"].replace("Z","+00:00")).astimezone(ET).time() < dt.time(16,0)))
print(f"minute bars {len(mins)}, outside regular hours {pre}")
res = {k: [0, 0] for k in ("all", "big")}
for d, bs in byday.items():
    if len(bs) < 380: continue
    o = bs[0][1]["o"]; p = next(b["c"] for t, b in reversed(bs) if t < dt.time(10, 0)); c = bs[-1][1]["c"]
    a, r = p / o - 1, c / p - 1
    for k in ("all", "big"):
        if k == "all" or abs(a) > 0.004:
            res[k][0] += 1; res[k][1] += (a > 0) == (r > 0)
for k, (n, s) in res.items():
    print(f"{k:4}: {n} days, rest of day followed the first 30 minutes on {s / n:.0%}")
