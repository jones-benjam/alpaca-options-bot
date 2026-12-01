"""Error 4: the same view, four instruments, real option prices (Alpaca, 2024-2026).

For every name in the universe and every monthly expiry, both a call and a put
(so direction is not chosen; the instrument is what is compared):

  A  contest: ~0.35-delta option entered 14 days before expiry, sold 2 days before
  B  spec:    at-the-money option entered 45 days before expiry, sold 21 days before
  C  spec:    debit spread, buy at-the-money / sell ~0.25 delta, same dates as B
  D  control: ~0.35-delta option, same dates as B (separates expiry from strike)

Prices are real daily closes of the exact contracts (the most recent close within
4 days if a contract did not trade on the day). Strikes are chosen by Black-Scholes
delta using the stock's last 20 days of volatility. Exits are by date only (no
stops or profit-taking), so this compares the instruments, not exit rules.
Also records the stock's 12-1 month momentum at entry, to score the control signal.
"""
import csv
import datetime as dt
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name("e4_instruments.csv")
sys.path.insert(0, str(ROOT))
import config as C  # noqa: E402
from alpaca import DATA, Alpaca, ApiError  # noqa: E402
from bot import est_delta  # noqa: E402
from measure_option_cost import monthly_expiries, stock_bars  # noqa: E402

api = Alpaca()
raw = stock_bars(api, "2023-01-01", "raw")
adj = stock_bars(api, "2023-01-01", "all")
sessions = sorted(raw["SPY"])


def on_or_before(d):
    d = d if isinstance(d, str) else d.isoformat()
    xs = [s for s in sessions if s <= d]
    return xs[-1] if xs else None


def rv20(sym, day):
    i = sessions.index(day)
    a = adj[sym]
    r = [math.log(a[sessions[k]] / a[sessions[k - 1]]) for k in range(i - 19, i + 1)
         if sessions[k] in a and sessions[k - 1] in a]
    return statistics.stdev(r) * math.sqrt(252) if len(r) > 10 else None


def mom12_1(sym, day):
    i = sessions.index(day)
    if i < 252:
        return None
    a = adj[sym]
    p0, p1 = a.get(sessions[i - 252]), a.get(sessions[i - 21])
    return p1 / p0 - 1 if p0 and p1 else None


def grid(spot):
    inc = 0.5 if spot < 25 else 1 if spot < 200 else 2.5 if spot < 500 else 5
    return inc


def strike_for(spot, days, sigma, kind, target):
    inc = grid(spot)
    best = None
    for n in range(-60, 61):
        k = round(spot / inc) * inc + n * inc
        if k <= 0:
            continue
        d = abs(est_delta(spot, k, days, sigma, kind))
        if best is None or abs(d - target) < abs(best[1] - target):
            best = (k, d)
    return best[0]


def occ(sym, expiry, kind, k):
    return f"{sym}{dt.date.fromisoformat(expiry).strftime('%y%m%d')}{'C' if kind == 'call' else 'P'}{int(round(k * 1000)):08d}"


def closes(symbols, day):
    """Last close on or within 4 days before `day` for each contract symbol."""
    start = (dt.date.fromisoformat(day) - dt.timedelta(days=4)).isoformat()
    try:
        page = api._req("GET", f"{DATA}/v1beta1/options/bars", {
            "symbols": ",".join(sorted(set(symbols))), "timeframe": "1Day",
            "start": start, "end": day, "limit": 1000})
    except ApiError:
        return {}
    return {s: bs[-1]["c"] for s, bs in (page.get("bars") or {}).items() if bs}


rows = []
for expiry in monthly_expiries(sessions, "2024-03-01"):
    if expiry > sessions[-1]:
        break
    plan = {"A": (14, 2), "B": (45, 21)}
    for sym in C.UNIVERSE:
        r, a = raw.get(sym, {}), adj.get(sym, {})
        dates = {}
        for key, (before, after) in plan.items():
            e = on_or_before(dt.date.fromisoformat(expiry) - dt.timedelta(days=before))
            x = on_or_before(dt.date.fromisoformat(expiry) - dt.timedelta(days=after))
            dates[key] = (e, x)
        e45, x21 = dates["B"]
        e14, x2 = dates["A"]
        if not e45 or e45 < "2024-02-15" or any(d not in r for d in (e45, x21, e14, x2)):
            continue
        if abs(r[e45] / a[e45] / (r[x2] / a[x2]) - 1) > 0.02:
            continue  # a split inside the window
        sig45, sig14 = rv20(sym, e45), rv20(sym, e14)
        if not sig45 or not sig14:
            continue
        legs = {}
        for kind in ("call", "put"):
            d45 = (dt.date.fromisoformat(expiry) - dt.date.fromisoformat(e45)).days
            d14 = (dt.date.fromisoformat(expiry) - dt.date.fromisoformat(e14)).days
            legs[(kind, "A")] = occ(sym, expiry, kind, strike_for(r[e14], d14, sig14, kind, 0.35))
            legs[(kind, "atm")] = occ(sym, expiry, kind, strike_for(r[e45], d45, sig45, kind, 0.50))
            legs[(kind, "d35")] = occ(sym, expiry, kind, strike_for(r[e45], d45, sig45, kind, 0.35))
            legs[(kind, "d25")] = occ(sym, expiry, kind, strike_for(r[e45], d45, sig45, kind, 0.25))
        a_in = closes([v for (k, s), v in legs.items() if s == "A"], e14)
        a_out = closes([v for (k, s), v in legs.items() if s == "A"], x2)
        b_syms = [v for (k, s), v in legs.items() if s != "A"]
        b_in, b_out = closes(b_syms, e45), closes(b_syms, x21)
        mom = mom12_1(sym, e45)
        for kind in ("call", "put"):
            sign = 1 if kind == "call" else -1
            move45 = sign * (a[x21] / a[e45] - 1)
            move14 = sign * (a[x2] / a[e14] - 1)
            base = {"symbol": sym, "expiry": expiry, "kind": kind,
                    "mom_agrees": None if mom is None else int((mom > 0) == (kind == "call"))}

            def add(struct, cost, value, move):
                if cost and cost > 0.05 and value is not None:
                    rows.append({**base, "struct": struct, "cost": round(cost, 3), "value": round(value, 3),
                                 "ret": round(value / cost - 1, 4), "move": round(move, 4)})
            s = legs[(kind, "A")]
            add("A", a_in.get(s), a_out.get(s), move14)
            s = legs[(kind, "atm")]
            add("B", b_in.get(s), b_out.get(s), move45)
            s = legs[(kind, "d35")]
            add("D", b_in.get(s), b_out.get(s), move45)
            lo, hi = legs[(kind, "atm")], legs[(kind, "d25")]
            if lo != hi and all(x in b_in and x in b_out for x in (lo, hi)):
                add("C", b_in[lo] - b_in[hi], b_out[lo] - b_out[hi], move45)
    print(f"{expiry}: {len(rows)} rows", flush=True)

with OUT.open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print("done", len(rows))
