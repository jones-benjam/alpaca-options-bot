"""Error 3: the same contest trades, the same % return on each, under different bet sizes.

Each trade keeps its real return (profit / cost). Only its size changes. P&L is
booked when the trade closed; the final bet (still open at the halt) is booked
at its halt price (-81%). Sleeve starts at $50,000.
"""
import csv
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
trades = list(csv.DictReader(open(ROOT / "contest_2026/memory/trades.csv")))
for t in trades:
    t["ret"] = float(t["profit"]) / float(t["cost"]) if t["status"] == "closed" else 0.81 / 4.31 - 1
    t["when"] = t["closed"] or "2026-12-01 15:00"
CAP = 50_000

rules = {
    "Actual (profits recycled, 20% then 40% slots)": lambda t: float(t["cost"]),
    "Fixed $ per bet on starting capital (core $10k, 0DTE $3k)":
        lambda t: 10_000 if t["engine"] in ("core", "final") else 3_000,
    "Max loss 5% of risk capital (core $2.5k, 0DTE $1k)":
        lambda t: 2_500 if t["engine"] in ("core", "final") else 1_000,
    "Spec: max loss 1.5% of risk capital (core $750, 0DTE $250)":
        lambda t: 750 if t["engine"] in ("core", "final") else 250,
}

print(f"{'rule':60} {'peak':>9} {'final':>9} {'max drawdown':>13} {'open at Nov 20 close':>20}")
for name, size in rules.items():
    eq, peak, dd, curve = CAP, CAP, 0.0, []
    for t in sorted(trades, key=lambda t: t["when"]):
        eq += size(t) * t["ret"]
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    open_nov20 = sum(size(t) for t in trades
                     if t["opened"][:10] <= "2026-11-20" and (t["when"][:10] > "2026-11-20"))
    print(f"{name:60} {peak:9,.0f} {eq:9,.0f} {dd:13.0%} {open_nov20:12,.0f} ({open_nov20 / CAP:.0%})")

print("\nActual bet size over time (core and final, cost of each new bet):")
for t in trades:
    if t["engine"] in ("core", "final"):
        print(f"  {t['opened'][5:16]} {t['underlying']:5} {t['direction']:4} ${float(t['cost']):>7,.0f}  return {t['ret']:+.0%}")
