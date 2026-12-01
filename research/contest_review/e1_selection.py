"""Error 1: split each contest three-week trade's stock move into market and selection.

For each closed core trade: the stock's return from the close of the day it opened
to the close of the day it closed, signed by direction (+ for a call, - for a put).
Market part = beta x SPY's return over the same days (beta from 60 trading days
before Nov 9). Selection = the rest: what the stock did beyond what the market
explains. Reads contest_2026/memory/trades.csv; needs only market data.
"""
import csv
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from alpaca import Alpaca  # noqa: E402

trades = list(csv.DictReader(open(ROOT / "contest_2026/memory/trades.csv")))
core = [t for t in trades if t["engine"] == "core" and t["status"] == "closed"]
syms = sorted({t["underlying"] for t in core} | {"SPY"})
api = Alpaca()
bars = api.daily_bars(syms, "2026-07-01")
close = {s: {b["t"][:10]: b["c"] for b in bars.get(s, [])} for s in syms}
days = sorted(close["SPY"])


def ret(s, a, b):
    return close[s][b] / close[s][a] - 1


def beta(s):
    pre = [d for d in days if d < "2026-11-09"][-61:]
    x = [ret("SPY", pre[i - 1], pre[i]) for i in range(1, len(pre))]
    y = [ret(s, pre[i - 1], pre[i]) for i in range(1, len(pre))]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)


def on_or_before(d):
    return max(x for x in days if x <= d)


rows = []
for t in core:
    a, b = on_or_before(t["opened"][:10]), on_or_before(t["closed"][:10])
    if a == b:
        continue
    s, sign = t["underlying"], (1 if t["direction"] == "call" else -1)
    be = beta(s)
    stock, mkt = ret(s, a, b), be * ret("SPY", a, b)
    rows.append({"t": t, "beta": be, "signed_stock": sign * stock, "market": sign * mkt,
                 "selection": sign * (stock - mkt), "profit": float(t["profit"]),
                 "source": t.get("source") or "rules"})

n = len(rows)
print(f"{n} closed three-week trades held across at least one close\n")
print(f"{'trade':28} {'beta':>5} {'stock(signed)':>13} {'market':>8} {'selection':>9} {'profit':>9}")
for r in sorted(rows, key=lambda r: r["t"]["opened"]):
    t = r["t"]
    print(f"{t['opened'][5:10]} {t['underlying']:5} {t['direction']:4} {r['source']:6} "
          f"{r['beta']:5.2f} {r['signed_stock']:+13.1%} {r['market']:+8.1%} {r['selection']:+9.1%} {r['profit']:+9,.0f}")
avg = lambda k, rs=rows: sum(r[k] for r in rs) / len(rs)
print(f"\nAverage signed stock move {avg('signed_stock'):+.2%} = market {avg('market'):+.2%} + selection {avg('selection'):+.2%}")
print(f"Market part pointed the right way in {sum(r['market'] > 0 for r in rows)}/{n} trades; "
      f"selection in {sum(r['selection'] > 0 for r in rows)}/{n}")
for src in ("rules", "ai"):
    rs = [r for r in rows if src in r["source"]]
    if rs:
        print(f"  {src:5}: {len(rs)} trades, market {avg('market', rs):+.2%}, selection {avg('selection', rs):+.2%}, "
              f"profit {sum(r['profit'] for r in rs):+,.0f}")
# which part explains the option profit?
def corr(k):
    xs, ys = [r[k] for r in rows], [r["profit"] for r in rows]
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    return sxy / (sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys)) ** 0.5
print(f"Correlation with the trade's profit: market part {corr('market'):+.2f}, selection part {corr('selection'):+.2f}")
win = [r for r in rows if r["profit"] > 0]
print(f"Winners: market part avg {avg('market', win):+.2%}, selection avg {avg('selection', win):+.2%}")
lose = [r for r in rows if r["profit"] <= 0]
print(f"Losers:  market part avg {avg('market', lose):+.2%}, selection avg {avg('selection', lose):+.2%}")

by = {}
for t in trades:
    if t["status"] == "closed":
        k = t["engine"] + (" (Dionysus)" if "ai" in (t.get("source") or "") else "")
        by.setdefault(k, [0, 0.0]); by[k][0] += 1; by[k][1] += float(t["profit"])
print("\nRealized P&L by engine:", {k: f"{v[0]} trades {v[1]:+,.0f}" for k, v in by.items()})
