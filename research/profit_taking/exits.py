"""Profit taking, step 2: replay exit rules on the real daily price paths.

Every rule keeps Run 2's -50% stop and its time stop (21 days before expiry), so only
the profit-taking part differs. Rules trigger on a daily close and sell at that close
(the live bot checks every minute, so it would usually sell nearer the trigger; gaps
past a trigger are captured as they happened). One contract per trade, as in Run 2.

The rule list was written before the results were seen, and every rule is reported.
To respect POLICY.md's change control, a rule is chosen on the TRAIN half (expiries
to June 2025) and judged only on the TEST half (July 2025 on).

    python3 research/profit_taking/exits.py
"""
import json
import statistics as st
import sys
from pathlib import Path

PATHS = Path(__file__).with_name("paths.json")
STOP = 0.50                                  # sell at -50%
SPLIT = "2025-06-30"                         # train: expiries up to here; test: after


def run(closes, rule):
    """Return (exit return, peak return) for one path under `rule`."""
    p0, peak = closes[0], closes[0]
    for c in closes[1:]:
        peak = max(peak, c)
        if c <= p0 * (1 - STOP):
            return c / p0 - 1, peak / p0 - 1
        out = rule(p0, peak, c)
        if out:
            return c / p0 - 1, peak / p0 - 1
    return closes[-1] / p0 - 1, peak / p0 - 1


def current(p0, peak, c):        # Run 2 today, one contract (the half-sale cannot happen)
    if peak >= 2.0 * p0 and c <= peak * 0.60:
        return True
    return peak >= 1.5 * p0 and c <= 1.05 * p0


def tp(x):
    return lambda p0, peak, c: c >= p0 * (1 + x) or current(p0, peak, c)


def trail(t, start):
    return lambda p0, peak, c: peak >= p0 * (1 + start) and c <= peak * (1 - t)


def ratchet(p0, peak, c):
    if peak >= 2.0 * p0:
        floor = peak * 0.75
    elif peak >= 1.6 * p0:
        floor = 1.30 * p0
    elif peak >= 1.3 * p0:
        floor = 1.05 * p0
    else:
        return False
    return c <= floor


RULES = {
    "CURRENT (today)": current,
    "HOLD (stop and time only)": lambda p0, peak, c: False,
    "TP50: sell all at +50%": tp(0.50),
    "TP60: sell all at +60%": tp(0.60),
    "TP75: sell all at +75%": tp(0.75),
    "TP100: sell all at +100%": tp(1.00),
    "TRAIL25 from +30%": trail(0.25, 0.30),
    "TRAIL25 from +50%": trail(0.25, 0.50),
    "RATCHET (+5/+30 floors, then 25% trail)": ratchet,
}


def stats(rows):
    rets = [r["ret"] for r in rows]
    by = {}
    for r in rows:
        by.setdefault(r["expiry"], []).append(r["ret"])
    means = [sum(v) / len(v) for v in by.values()]
    se = st.stdev(means) / len(means) ** 0.5 if len(means) > 2 else float("nan")
    ran = [r for r in rows if r["peak"] >= 0.40]
    return {"n": len(rows), "mean": st.mean(rets), "se": se, "median": st.median(rets),
            "win": sum(x > 0 for x in rets) / len(rets), "big_loss": sum(x <= -0.40 for x in rets) / len(rets),
            "round_trip": sum(r["ret"] <= 0 for r in ran) / len(ran) if ran else float("nan"),
            "giveback": st.mean(r["peak"] - r["ret"] for r in ran) if ran else float("nan"), "ran": len(ran)}


def table(title, rows_by_rule):
    print(f"\n{title}")
    print(f"  {'rule':42} {'n':>4} {'avg':>6} {'±':>4} {'median':>7} {'won':>5} {'lost≥40%':>8} "
          f"{'up 40%+ then lost':>17} {'gave back':>9}")
    for name, rows in rows_by_rule.items():
        s = stats(rows)
        print(f"  {name:42} {s['n']:4} {s['mean']:+6.0%} {s['se']:4.0%} {s['median']:+7.0%} {s['win']:5.0%} "
              f"{s['big_loss']:8.0%} {s['round_trip']:13.0%} ({s['ran']:3}) {s['giveback']:9.0%}")


def main():
    paths = [p for p in json.loads(PATHS.read_text()) if len(p["closes"]) >= 5]
    sets = {"momentum side (Run 2's signal)": [p for p in paths if p["mom_agrees"]],
            "both sides (the instrument alone)": paths}
    print(f"{len(paths)} paths, {len({p['expiry'] for p in paths})} expiries, "
          f"{len({p['symbol'] for p in paths})} names; split at {SPLIT}")
    results = {}
    for label, ps in sets.items():
        for half, keep in (("TRAIN", lambda p: p["expiry"] <= SPLIT), ("TEST", lambda p: p["expiry"] > SPLIT)):
            sub = [p for p in ps if keep(p)]
            rows = {}
            for name, rule in RULES.items():
                rows[name] = []
                for p in sub:
                    ret, peak = run(p["closes"], rule)
                    rows[name].append({"ret": ret, "peak": peak, "expiry": p["expiry"]})
            results[(label, half)] = rows
            table(f"{label}, {half}", rows)
    train = results[("momentum side (Run 2's signal)", "TRAIN")]
    best = max(train, key=lambda k: stats(train[k])["mean"])
    test = results[("momentum side (Run 2's signal)", "TEST")]
    print(f"\nChosen on TRAIN (best average, momentum side): {best}")
    for name in (best, "CURRENT (today)", "HOLD (stop and time only)"):
        s = stats(test[name])
        print(f"  TEST {name:42} avg {s['mean']:+.0%} ±{s['se']:.0%}, median {s['median']:+.0%}, "
              f"won {s['win']:.0%}, up 40%+ then lost {s['round_trip']:.0%}")


if __name__ == "__main__":
    sys.exit(main())
