"""Midas's risk engine (Run 2): the checks every new position must pass.

All of it is plain arithmetic on a list of positions, so it can be tested
without a broker. A position is a dict:

    und     the stock, e.g. "NVDA"          kind   "call" or "put"
    qty     contracts                        strike the option's strike
    days    calendar days to expiry (fractions allowed for same-day options)
    px      the stock's price now            iv     the option's implied volatility
    beta    the stock's beta to SPY          delta  the option's delta (negative for puts)

What it measures, as fractions of equity:

    net / gross   SPY-equivalent exposure: delta x 100 x qty x px x beta, summed
                  with signs (net) and without (gross). The contest's Nov 20
                  book was about -930% net: nine puts that were one bet.
    premium       what the options are worth, which is the most they can lose
    stress        the whole book repriced with Black-Scholes if SPY moves +/-5%
                  (each stock moves beta x 5%), and if any one stock moves
                  +/-15% on its own. Losses are what is counted.
    counts        positions per group of related stocks, and per direction

`check` answers: may this new position be added, and if not, why? A limit the
book already breaks (for example after its options gained value) does not block
a new position that makes that measure no worse.
"""
import json
import math
import os
import re
from pathlib import Path

import config as C

POLICY = Path(__file__).with_name("POLICY.md")


def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(spot, strike, days, sigma, kind):
    """Black-Scholes value of one option share (no rates or dividends)."""
    if days <= 0 or sigma <= 0:
        return max(0.0, spot - strike) if kind == "call" else max(0.0, strike - spot)
    sd = sigma * math.sqrt(days / 365)
    d1 = (math.log(spot / strike) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if kind == "call":
        return spot * ncdf(d1) - strike * ncdf(d2)
    return strike * ncdf(-d2) - spot * ncdf(-d1)


def beta(stock_closes, spy_closes, n=None):
    """Beta of daily returns over the last n days (regression slope). 1.0 if unknown."""
    n = n or C.BETA_DAYS
    k = min(len(stock_closes), len(spy_closes)) - 1
    if k < 20:
        return 1.0
    s, m = stock_closes[-(min(n, k) + 1):], spy_closes[-(min(n, k) + 1):]
    x = [m[i] / m[i - 1] - 1 for i in range(1, len(m))]
    y = [s[i] / s[i - 1] - 1 for i in range(1, len(s))]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    vx = sum((a - mx) ** 2 for a in x)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / vx if vx else 1.0


def cluster(und):
    return next((name for name, members in C.CLUSTERS.items() if und in members), und)


def exposure(p):
    return p["delta"] * 100 * p["qty"] * p["px"] * p["beta"]


def value(p, move=0.0):
    """The position's model value if its stock moves by `move` (0.05 = +5%)."""
    return bs(p["px"] * (1 + move), p["strike"], p["days"], p["iv"], p["kind"]) * 100 * p["qty"]


def measure(book, equity):
    """Every risk number for a book, as fractions of equity (losses as positive numbers)."""
    eq = max(equity, 1e-9)
    net = sum(exposure(p) for p in book)
    gross = sum(abs(exposure(p)) for p in book)
    now = sum(value(p) for p in book)
    up = sum(value(p, p["beta"] * C.STRESS_MARKET_MOVE) for p in book) - now
    down = sum(value(p, -p["beta"] * C.STRESS_MARKET_MOVE) for p in book) - now
    single = 0.0
    for und in {p["und"] for p in book}:
        mine = [p for p in book if p["und"] == und]
        base = sum(value(p) for p in mine)
        for move in (C.STRESS_SINGLE_MOVE, -C.STRESS_SINGLE_MOVE):
            single = max(single, base - sum(value(p, move) for p in mine))
    groups, sides = {}, {}
    for p in book:
        groups[cluster(p["und"])] = groups.get(cluster(p["und"]), 0) + 1
        sides[p["kind"]] = sides.get(p["kind"], 0) + 1
    return {
        "net": net / eq, "gross": gross / eq, "premium": now / eq,
        "stress_up": up / eq, "stress_down": down / eq,
        "stress_market": max(0.0, -up, -down) / eq, "stress_single": single / eq,
        "max_cluster": max(groups.values(), default=0), "max_side": max(sides.values(), default=0),
        "groups": groups, "sides": sides,
    }


def limits():
    return {
        "net": C.MAX_NET_BETA_DELTA_PCT, "gross": C.MAX_GROSS_BETA_DELTA_PCT,
        "premium": C.MAX_PREMIUM_AT_RISK_PCT, "stress_market": C.STRESS_MARKET_MAX_LOSS,
        "stress_single": C.STRESS_SINGLE_MAX_LOSS,
    }


def check(book, new, equity):
    """None if `new` may be added to `book`; otherwise the first limit it breaks,
    as a short tag (net, gross, premium, stress_market, stress_single, cluster, same_direction)."""
    before, after = measure(book, equity), measure(book + [new], equity)
    for key, cap in limits().items():
        a, b = abs(after[key]), abs(before[key])
        if a > cap + 1e-12 and a > b + 1e-12:
            return key
    grp = cluster(new["und"])
    if after["groups"].get(grp, 0) > C.MAX_POSITIONS_PER_CLUSTER:
        return "cluster"
    if after["sides"].get(new["kind"], 0) > C.MAX_POSITIONS_SAME_DIRECTION:
        return "same_direction"
    return None


def largest_fit(book, new, equity):
    """The most contracts of `new` (up to new["qty"]) that pass `check`, and the
    reason the next one up fails (None if all of them fit)."""
    qty = new["qty"]
    reason = check(book, dict(new, qty=qty), equity)
    if reason is None:
        return qty, None
    lo, hi = 0, qty           # lo always fits (zero contracts), hi does not
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if check(book, dict(new, qty=mid), equity) is None:
            lo = mid
        else:
            hi = mid
    return lo, reason


LABELS = {
    "net": "net market exposure", "gross": "gross market exposure", "premium": "premium at risk",
    "stress_market": "a 5% SPY move", "stress_single": "a 15% move in one stock",
    "cluster": "too many related stocks", "same_direction": "too many bets the same way",
}


# ---- the investment policy ---------------------------------------------------------
def policy():
    """The machine-readable limits in POLICY.md (the ```policy block)."""
    m = re.search(r"```policy\n(.*?)```", POLICY.read_text(), re.S)
    return json.loads(m.group(1))


def policy_breaches(cfg=C):
    """Every setting that breaks POLICY.md, as plain sentences."""
    out, pol = [], policy()
    for k, cap in pol.get("max", {}).items():
        if getattr(cfg, k) > cap:
            out.append(f"{k} is {getattr(cfg, k)}, above the policy's maximum of {cap}")
    for k, floor in pol.get("min", {}).items():
        if getattr(cfg, k) < floor:
            out.append(f"{k} is {getattr(cfg, k)}, below the policy's minimum of {floor}")
    for k, want in pol.get("equals", {}).items():
        if getattr(cfg, k) != want:
            out.append(f"{k} is {getattr(cfg, k)!r}, but the policy requires {want!r}")
    return out


def policy_overrides(env=None):
    """Policy settings set in the environment (for example as Fly secrets)."""
    env = os.environ if env is None else env
    pol = policy()
    names = set(pol.get("max", {})) | set(pol.get("min", {})) | set(pol.get("equals", {}))
    return sorted(n for n in names if n in env)
