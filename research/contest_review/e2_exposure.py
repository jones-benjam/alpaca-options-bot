"""Error 2: what the contest book really was, day by day, from the market archive.

For each archived day (snapshot ~30 min before the close): every position's delta
(from the archived chain, else Black-Scholes on the nearest strike's IV), its
SPY-equivalent exposure (delta x 100 x qty x price x beta), net and gross as a
share of the sleeve, premium at risk, the effective number of independent bets,
and what a +/-5% SPY day would do to the book (delta + gamma, through beta).
Then the spec's caps are applied to see what they would have allowed.
"""
import datetime as dt
import gzip
import json
import math
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from alpaca import Alpaca  # noqa: E402
from bot import est_delta, parse_occ  # noqa: E402

CLUSTERS = {"crypto": {"COIN", "MSTR"}, "semis": {"NVDA", "AMD", "AVGO"},
            "megacap_tech": {"AAPL", "MSFT", "GOOGL", "META", "AMZN", "NFLX"},
            "index": {"SPY", "QQQ", "IWM"}}
cluster = lambda s: next((k for k, v in CLUSTERS.items() if s in v), s)
CAPS = {"net": 0.30, "gross": 0.60, "premium": 0.20, "per_cluster": 2, "same_direction": 5}

api = Alpaca()
syms = ["SPY", "QQQ", "NVDA", "AMD", "AVGO", "MSTR", "COIN", "PLTR", "NFLX", "META", "MSFT", "TSLA", "GOOGL", "AMZN", "AAPL"]
bars = api.daily_bars(syms, "2026-06-01")
close = {s: {b["t"][:10]: b["c"] for b in bars[s]} for s in syms}
days = sorted(close["SPY"])


def rets(s, end, n=60):
    ds = [d for d in days if d < end][-(n + 1):]
    return [close[s][ds[i]] / close[s][ds[i - 1]] - 1 for i in range(1, len(ds))]


def beta(s, end):
    x, y = rets("SPY", end), rets(s, end)
    mx, my = sum(x) / len(x), sum(y) / len(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)


def corr(a, b, end):
    x, y = rets(a, end), rets(b, end)
    mx, my = sum(x) / len(x), sum(y) / len(y)
    return sum((p - mx) * (q - my) for p, q in zip(x, y)) / math.sqrt(
        sum((p - mx) ** 2 for p in x) * sum((q - my) ** 2 for q in y))


def greeks(arch, und, exp, kind, strike, spot):
    ch = arch["chains"].get(und)
    t = "c" if kind == "call" else "p"
    if ch:
        cols = ch["cols"]
        rows = [dict(zip(cols, r)) for r in ch["rows"] if r[0] == exp and r[1] == t]
        exact = [r for r in rows if abs(r["strike"] - strike) < 1e-6 and r["delta"] is not None]
        if exact:
            return exact[0]["delta"], exact[0]["gamma"] or 0, "chain"
        ivs = [r for r in rows if r["iv"]]
        iv = min(ivs, key=lambda r: abs(r["strike"] - strike))["iv"] if ivs else 0.6
    else:
        iv = 0.6
    days_left = (dt.date.fromisoformat(exp) - dt.date.fromisoformat(arch["date"])).days + 0.3
    d = est_delta(spot, strike, days_left, iv, kind)
    sd = iv * math.sqrt(days_left / 365)
    d1 = (math.log(spot / strike) + 0.5 * sd * sd) / sd
    g = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (spot * sd)
    return d, g, "model"


for f in sorted((ROOT / "archive/2026").glob("*.json.gz")):
    arch = json.load(gzip.open(f))
    day = arch["date"]
    m = arch["midas"]
    sleeve = m["sleeve"]["value"]
    pos = m["positions"]
    if not pos:
        print(f"\n{day}: no positions (sleeve ${sleeve:,.0f})")
        continue
    rows = []
    for p in pos:
        und, exp, kind, strike = parse_occ(p["symbol"])
        exp = exp.isoformat() if hasattr(exp, "isoformat") else exp
        spot = arch["stocks"][und]["price"]
        d, g, src = greeks(arch, und, exp, kind, strike, spot)
        b = beta(und, day)
        rows.append({"label": p["label"], "und": und, "kind": kind, "qty": p["qty"], "spot": spot, "beta": b,
                     "delta": d, "gamma": g, "value": p["value"], "src": src,
                     "exp": d * 100 * p["qty"] * spot * b})
    net = sum(r["exp"] for r in rows)
    gross = sum(abs(r["exp"]) for r in rows)
    prem = sum(r["value"] for r in rows)
    num = sum(abs(r["exp"]) for r in rows) ** 2
    den = sum(a["exp"] * b["exp"] * (1 if a["und"] == b["und"] else corr(a["und"], b["und"], day))
              for a in rows for b in rows)
    eff = num / den if den > 0 else float("nan")

    def shock(spy_move):
        tot = 0
        for r in rows:
            ds = r["spot"] * r["beta"] * spy_move
            tot += 100 * r["qty"] * (r["delta"] * ds + 0.5 * r["gamma"] * ds * ds)
        return tot

    puts = sum(r["kind"] == "put" for r in rows)
    print(f"\n{day}: sleeve ${sleeve:,.0f}, {len(rows)} positions ({puts} puts, {len(rows) - puts} calls)")
    for r in sorted(rows, key=lambda r: r["exp"]):
        print(f"   {r['label']:20} beta {r['beta']:4.2f} delta {r['delta']:+.2f} ({r['src']:5}) "
              f"SPY-equivalent {r['exp']:+11,.0f}  worth {r['value']:9,.0f}")
    print(f"   NET SPY-equivalent {net:+,.0f} = {net / sleeve:+.0%} of the sleeve   (cap {CAPS['net']:.0%})")
    print(f"   GROSS              {gross:,.0f} = {gross / sleeve:.0%}   (cap {CAPS['gross']:.0%})")
    print(f"   premium at risk    {prem:,.0f} = {prem / sleeve:.0%}   (cap {CAPS['premium']:.0%})")
    print(f"   effective independent bets: {eff:.1f} of {len(rows)}")
    by_cl = {}
    for r in rows:
        by_cl[cluster(r["und"])] = by_cl.get(cluster(r["und"]), 0) + 1
    print(f"   per cluster: {by_cl}  (cap {CAPS['per_cluster']});  same direction: {max(puts, len(rows) - puts)} (cap {CAPS['same_direction']})")
    print(f"   SPY +5%: {shock(0.05):+,.0f} ({shock(0.05) / sleeve:+.0%});  SPY -5%: {shock(-0.05):+,.0f} ({shock(-0.05) / sleeve:+.0%})")
    # the same book cut down to the net cap, scaled evenly
    scale = min(1, CAPS["net"] * sleeve / abs(net), CAPS["gross"] * sleeve / gross)
    print(f"   under the exposure caps the book is {scale:.0%} of this size: SPY +5% would be "
          f"{shock(0.05) * scale:+,.0f} ({shock(0.05) * scale / sleeve:+.0%})")
