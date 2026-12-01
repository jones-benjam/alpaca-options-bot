import csv
import statistics as st
import sys

from pathlib import Path
rows = list(csv.DictReader(open(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("e4_instruments.csv"))))
for r in rows:
    r["ret"], r["move"] = float(r["ret"]), float(r["move"])
NAMES = {"A": "A contest: 0.35-delta, 14 days, sold at 2 days left",
         "D": "D 0.35-delta, 45 days, sold at 21 days left",
         "B": "B spec: at-the-money, 45 days, sold at 21 days left",
         "C": "C spec: debit spread ATM/0.25, 45 days, sold at 21 days"}


def clustered_se(rs):
    by = {}
    for r in rs:
        by.setdefault(r["expiry"], []).append(r["ret"])
    means = [sum(v) / len(v) for v in by.values()]
    return st.stdev(means) / len(means) ** 0.5 if len(means) > 2 else float("nan")


print(f"{len({r['expiry'] for r in rows})} monthly expiries, {len({r['symbol'] for r in rows})} names\n")
print(f"{'instrument':56} {'n':>4} {'avg':>6} {'±':>5} {'median':>7} {'profit':>6} {'lost >50%':>9} {'right way, still lost':>21}")
for k in "ADBC":
    rs = [r for r in rows if r["struct"] == k]
    right = [r for r in rs if r["move"] > 0]
    print(f"{NAMES[k]:56} {len(rs):4} {st.mean(x['ret'] for x in rs):+6.0%} {clustered_se(rs):5.0%} "
          f"{st.median(x['ret'] for x in rs):+7.0%} {sum(x['ret'] > 0 for x in rs) / len(rs):6.0%} "
          f"{sum(x['ret'] < -0.5 for x in rs) / len(rs):9.0%} {sum(x['ret'] < 0 for x in right) / len(right):21.0%}")

print("\nBy how far the stock moved the right way (average return):")
bands = [(-1, -0.05), (-0.05, 0), (0, 0.02), (0.02, 0.05), (0.05, 0.10), (0.10, 9)]
print(f"{'':10}" + "".join(f"{f'{lo:+.0%}..{hi:+.0%}' if hi < 9 else f'>{lo:+.0%}':>14}" for lo, hi in bands))
for k in "ADBC":
    cells = []
    for lo, hi in bands:
        rs = [r["ret"] for r in rows if r["struct"] == k and lo <= r["move"] < hi]
        cells.append(f"{st.mean(rs):+.0%} ({len(rs)})" if rs else "-")
    print(f"{k:10}" + "".join(f"{c:>14}" for c in cells))

print("\nWith the control signal (12-1 month momentum) choosing call or put:")
for k in "ADBC":
    yes = [r for r in rows if r["struct"] == k and r["mom_agrees"] == "1"]
    no = [r for r in rows if r["struct"] == k and r["mom_agrees"] == "0"]
    print(f"  {k}: with momentum {st.mean(r['ret'] for r in yes):+.0%} (n {len(yes)}), "
          f"against {st.mean(r['ret'] for r in no):+.0%} (n {len(no)})")
