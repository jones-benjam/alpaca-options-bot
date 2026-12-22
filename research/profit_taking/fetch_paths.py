"""Profit taking, step 1: real daily price paths for Run 2's kind of trade.

For every name in the universe and every monthly expiry since 2024, both the call
and the put that Run 2 would buy: at the money (delta about 0.50, by Black-Scholes
on the last 20 days' volatility), entered 45 calendar days before expiry and held
until 21 days before (Run 2's time stop). For each contract it saves the real daily
closes from entry to exit (Alpaca option bars), plus whether 12-1 month momentum
pointed that way (Run 2's signal). No rule is applied here; exits.py does that.

    python3 research/profit_taking/fetch_paths.py      # writes paths.json next to it
"""
import datetime as dt
import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).with_name("paths.json")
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


def strike_for(spot, days, sigma, kind, target=0.50):
    inc = 0.5 if spot < 25 else 1 if spot < 200 else 2.5 if spot < 500 else 5
    best = None
    for n in range(-40, 41):
        k = round(spot / inc) * inc + n * inc
        if k <= 0:
            continue
        d = abs(est_delta(spot, k, days, sigma, kind))
        if best is None or abs(d - target) < abs(best[1] - target):
            best = (k, d)
    return best[0]


def occ(sym, expiry, kind, k):
    return f"{sym}{dt.date.fromisoformat(expiry).strftime('%y%m%d')}{'C' if kind == 'call' else 'P'}{int(round(k * 1000)):08d}"


def bars(symbols, start, end):
    out, token = {}, None
    while True:
        try:
            page = api._req("GET", f"{DATA}/v1beta1/options/bars", {
                "symbols": ",".join(symbols), "timeframe": "1Day", "start": start, "end": end,
                "limit": 10000, "page_token": token})
        except ApiError:
            return out
        for s, bs in (page.get("bars") or {}).items():
            out.setdefault(s, []).extend(bs)
        token = page.get("next_page_token")
        if not token:
            return out


paths = []
for expiry in monthly_expiries(sessions, "2024-03-01"):
    entry = on_or_before(dt.date.fromisoformat(expiry) - dt.timedelta(days=45))
    exit_ = on_or_before(dt.date.fromisoformat(expiry) - dt.timedelta(days=21))
    if not entry or entry < "2024-02-15" or not exit_ or exit_ > sessions[-1]:
        continue
    days = (dt.date.fromisoformat(expiry) - dt.date.fromisoformat(entry)).days
    want = {}
    for sym in C.UNIVERSE:
        r, a = raw.get(sym, {}), adj.get(sym, {})
        if entry not in r or exit_ not in r:
            continue
        if abs(r[entry] / a[entry] / (r[exit_] / a[exit_]) - 1) > 0.02:
            continue  # a split inside the window changes the contract
        sig = rv20(sym, entry)
        if not sig:
            continue
        mom = mom12_1(sym, entry)
        for kind in ("call", "put"):
            s = occ(sym, expiry, kind, strike_for(r[entry], days, sig, kind))
            want[s] = {"symbol": sym, "kind": kind, "expiry": expiry, "entry": entry, "exit": exit_,
                       "mom": mom, "mom_agrees": None if mom is None else (mom > 0) == (kind == "call")}
    got = bars(sorted(want), entry, exit_)
    for s, meta in want.items():
        bs = [b for b in got.get(s, []) if entry <= b["t"][:10] <= exit_]
        if not bs or bs[0]["t"][:10] != entry:
            continue  # must have traded on the entry day, so the price paid is real
        paths.append({**meta, "contract": s, "closes": [round(b["c"], 4) for b in bs],
                      "days": [b["t"][:10] for b in bs]})
    print(f"{expiry}: {len(paths)} paths", flush=True)

OUT.write_text(json.dumps(paths))
print("done", len(paths))
