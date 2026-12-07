"""Live dashboard served by the bot itself.

The trading loop calls `publish(...)` after each pass; a small web server in a
background thread serves the latest snapshot. Pages and data are read-only,
nothing here can place an order, and a request never calls the broker: it only
reads the snapshot the bot already made. If the server fails to start, the bot
keeps trading and logs the reason.

    /             the dashboard page (refreshes itself every 15 seconds)
    /dionysus     Dionysus's desk: the AI trader's live notes, picks and how
                  Midas (this bot) handled them, his record, diary and proposals.
                  /midas is an old link to it.
    /api/state    the snapshot as JSON
    /api/dionysus           when Dionysus last checked in, and what he has sent
    /api/dionysus/<kind>    the latest document of that kind (GET, public), or
                            a new one from the Mac mini (POST, needs DIONYSUS_TOKEN)
    /healthz      "ok"

The inbox: the Mac mini posts Dionysus's outputs here instead of committing
them to git. Only these kinds are accepted, each at most INBOX_MAX_BYTES, and
only with the shared token (a Fly secret). Nothing posted can place an order or
change a setting; Midas treats it as advice it checks itself. The inbox lives
in memory, so a restart empties it until the Mac mini's next post (every 30
minutes), and Midas trades on without it.
"""
import hmac
import datetime as dt
import json
import os
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config as C

LOG_LINES = deque(maxlen=60)        # the bot's recent log lines, newest last
_state = {"snapshot": None}          # replaced whole on each publish, so reads never see a half-built one
_intraday = {"date": None, "points": []}
_daily = {"date": None, "rows": []}
_last_publish = {"at": 0.0}
INBOX_KINDS = {"heartbeat", "desk", "risk_review", "picks", "sentiment", "memory"}
INBOX_MAX_BYTES = 512 * 1024
_inbox = {}                          # kind -> {"received": ISO time, "body": the document}
_inbox_lock = threading.Lock()
_beats = deque(maxlen=200)           # when the Mac mini checked in (any post), newest last; empty after a restart
STARTED = dt.datetime.now(dt.timezone.utc)   # when this process started: the inbox is empty until his next post
CHECKIN_GRACE_S = 35 * 60            # he posts every 30 minutes; after a restart, wait this long before "quiet"
QUIET_AFTER_S = 90 * 60              # no check-in for this long means the Mac mini is quiet
_news = {"at": 0.0, "items": []}     # recent headlines for Midas's stocks, refreshed every 10 minutes
NEWS_EVERY = 600


def remember(line):
    LOG_LINES.append(line)


def inbox(kind):
    """The latest document of `kind` Dionysus sent, as {"received", "body"}, or None."""
    with _inbox_lock:
        item = _inbox.get(kind)
        return json.loads(json.dumps(item)) if item else None   # a copy the caller cannot change


def dionysus_status(now=None):
    """When the Mac mini last checked in, for the dashboard. Never raises."""
    now = now or dt.datetime.now(dt.timezone.utc)
    with _inbox_lock:
        seen = {k: v["received"] for k, v in _inbox.items()}
        beats = [b for b in _beats if (now - dt.datetime.fromisoformat(b)).total_seconds() <= 26 * 3600]
    beat = seen.get("heartbeat")
    age = (now - dt.datetime.fromisoformat(beat)).total_seconds() if beat else None
    up = (now - STARTED).total_seconds()
    # Right after a restart (a deploy, say) nothing has arrived yet. That is not silence:
    # his next post is at most 30 minutes away. Only a real gap counts as quiet.
    waiting = beat is None and up < CHECKIN_GRACE_S
    return {"last_seen": beat, "age_seconds": round(age) if age is not None else None,
            "quiet": not waiting and (age is None or age > QUIET_AFTER_S), "waiting": waiting,
            "restarted_at": STARTED.isoformat(timespec="seconds"), "up_seconds": round(up),
            "received": seen, "beats": beats}


def _news_items(bot, now):
    """Recent headlines for Midas's stocks from Alpaca's free news feed, at most every
    10 minutes. Text only: the page shows them with textContent, and links must be https."""
    import time

    if time.time() - _news["at"] < NEWS_EVERY:
        return _news["items"]
    _news["at"] = time.time()
    try:
        start = (now - dt.timedelta(days=2)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        raw = bot.api.news(C.UNIVERSE, start, limit=30)
    except Exception as err:
        LOG_LINES.append(f"(dashboard) news not refreshed: {err}")
        return _news["items"]
    items = []
    for n in raw or []:
        url = str(n.get("url") or "")
        items.append({"time": str(n.get("created_at") or n.get("updated_at") or "")[:25],
                      "symbols": [x for x in (n.get("symbols") or []) if x in C.UNIVERSE][:6],
                      "headline": str(n.get("headline") or "")[:220],
                      "source": str(n.get("source") or n.get("author") or "")[:40],
                      "url": url if url.startswith("https://") else ""})
    _news["items"] = [i for i in items if i["headline"]][:25]
    return _news["items"]


def _bot_module(bot=None):
    """The module the running bot's code lives in. On Fly the bot runs as `python bot.py
    run`, so its module is __main__; `import bot` would load a second, empty copy whose
    calendars were never filled in."""
    import sys

    name = type(bot).__module__ if bot is not None else "__main__"
    mod = sys.modules.get(name)
    if mod is None or not hasattr(mod, "MACRO_EVENTS"):
        import bot as mod   # late import: bot imports this module
    return mod


def _events(now, days=21, bot=None):
    """Scheduled releases and earnings reports in the next few weeks, soonest first."""
    B = _bot_module(bot)

    today, end = now.date().isoformat(), (now.date() + dt.timedelta(days=days)).isoformat()
    out = [{"date": e["date"], "what": e["name"], "time": e["time"], "kind": e["kind"], "tentative": e["tentative"]}
           for e in B.MACRO_EVENTS if today <= e["date"] <= end]
    reports = {s: i.get("report") for s, i in B.EARNINGS_INFO.items()}
    for s, d in C.EARNINGS_EXIT_BY.items():
        reports.setdefault(s, d)
    when = {"post-market": "after the close", "pre-market": "before the open"}
    for s, d in reports.items():
        if d and today <= d <= end:
            out.append({"date": d, "what": f"{s} earnings", "kind": "earnings", "tentative": False,
                        "time": when.get((B.EARNINGS_INFO.get(s) or {}).get("time"), "")})
    return sorted(out, key=lambda e: (e["date"], e["what"]))


def _daily_history(bot, today):
    """Official end-of-day account values with SPY's return since the start, fetched once a day."""
    if _daily["date"] == today:
        return _daily["rows"]
    try:
        official = bot.api.official_closes("1A")   # the whole run, not just the last month
        start = dt.date.fromisoformat(C.START_DATE)
        bars = bot.api.daily_bars(["SPY"], (start - dt.timedelta(days=10)).isoformat()).get("SPY", [])
        spy = {b["t"][:10]: b["c"] for b in bars}
        base = [spy[d] for d in sorted(spy) if d < C.START_DATE]
        rows = []
        if base:
            rows.append({"date": "start", "account": C.LOCK_START_VALUE, "account_pct": 0.0, "spy_pct": 0.0})
            for d in sorted(official):
                if d >= C.START_DATE and d in spy:
                    rows.append({"date": d, "account": round(official[d], 2),
                                 "account_pct": round((official[d] / C.LOCK_START_VALUE - 1) * 100, 2),
                                 "spy_pct": round((spy[d] / base[-1] - 1) * 100, 2)})
        _daily.update(date=today, rows=rows)
    except Exception as err:  # history is a nice-to-have; never let it stop a publish
        LOG_LINES.append(f"(dashboard) daily history unavailable: {err}")
    return _daily["rows"]


MOODS = {"bear": "market falling", "bull": "market rising", "mixed": "market mixed"}
EXIT_TEXT = {
    "rebalance": "3 pm trim: sold to get back inside the risk limits",
    "brake": "Drawdown brake: selling everything",
    "stop": "Stop loss", "trail": "Trailing stop", "be": "Breakeven stop",
    "flip": "Trend flipped", "swap": "Switched to a call", "time": "Time stop", "earn": "Earnings exit",
    "half": "Took profit on half", "exp": "Expiry-day exit", "flat": "Closed out",
    "writeoff": "Written off", "expired": "Expired worthless", "other": "Other exit",
    "fund": "Sold to fund Dionysus's pick",
}
ENGINES = {"odte": "same-day", "core": "three-week", "final": "final bet"}


def _reason(ev):
    """Why the bot placed this order, in plain words, from the tag on the order."""
    meta = ev.get("meta") or ""
    if meta.startswith("e_"):
        parts = meta.split("_")
        mood = MOODS.get(parts[1], parts[1]) if len(parts) > 1 else ""
        try:
            sig = int(parts[2]) / 100
        except (IndexError, ValueError):
            sig = None
        if ev.get("tag") == "final":
            return "Final bet: one large bet held to the end of the contest"
        if ev.get("tag") == "odte":
            what = f"Broke the opening range by {sig:.2f}%" if sig is not None else "Opening-range breakout"
        elif C.SIGNAL == "mom12_1" and sig is not None:
            up = "C" in (ev.get("symbol") or "")[-9:-8]
            return f"12-month trend: the stock {'rose' if up else 'fell'} {sig:.0f}% over the past year"
        else:
            word = "Buying the dip, weakness" if "dip" in parts[3:] else "Momentum signal"
            what = f"{word} {sig:.1f}%" if sig is not None else word
        what = f"{what}, {mood}" if mood else what
        ai = next((p[2:] for p in parts[3:] if p.startswith("ai")), None)
        return f"{what}, Dionysus's pick {ai}/5" if ai else what
    if meta.startswith("x_"):
        return EXIT_TEXT.get(meta[2:], meta[2:].replace("_", " ").capitalize())
    return "Entry" if ev["side"] == "buy" else "Exit"


def _money(x):
    return f"${x:,.2f}"


# NYSE full-day closures in Run 2's window, so a plan can name the real selling day.
MARKET_CLOSED = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-04-02", "2027-05-31", "2027-06-18"}


def _next_session(d):
    while d.weekday() >= 5 or d.isoformat() in MARKET_CLOSED:
        d += dt.timedelta(days=1)
    return d


def _plan(bot, p, mark, now, view, led):
    """Why Midas bought this position, what it is aiming for, and exactly when it will
    sell, in plain words with the prices that trigger each exit. Read-only: it restates
    the rules in config.py and bot.py, it does not decide anything."""
    B = _bot_module(bot)
    today = now.date()
    avg, call = p.avg, p.kind == "call"
    first = next((e for e in led.events if e["symbol"] == p.symbol and e["side"] == "buy"), None)
    meta = (first or {}).get("meta") or ""
    try:
        sig = int(meta.split("_")[2]) / 100
    except (IndexError, ValueError):
        sig = None
    v = view.get(p.und) or {}
    stock = f"{p.und} (now ${v['px']:,.2f})" if v.get("px") else p.und
    if p.tag == "odte":
        why = (f"{p.und} broke out of its first 30 minutes' range"
               + (f" by {sig:.2f}%" if sig is not None else "") + f", so Midas bet on the move continuing today.")
        goal = "A quick move the same day. It is always sold by 3 pm, well before the option expires."
        rules = [{"name": "Stop loss", "state": "armed", "text": f"Sell if the option falls to {_money(avg * (1 + C.ODTE_STOP))} ({C.ODTE_STOP:+.0%})."},
                 {"name": "Take profit", "state": "armed", "text": f"Sell half at {_money(avg * (1 + C.ODTE_TP1))} ({C.ODTE_TP1:+.0%}), then trail the rest {C.ODTE_TRAIL:.0%} below its best."},
                 {"name": "Time", "state": "armed", "text": "Sold by 3:00 pm today whatever happens."}]
        return {"why": why, "goal": goal, "rules": rules, "max_loss": round(p.cost)}
    peaks = (getattr(bot, "state", None) or {}).get("peaks") or {}
    peak = max(peaks.get(p.symbol, avg), mark or avg)
    trail = B.core_trail(p.expiry, today)
    sell_by = B.must_sell_by(p.expiry)
    earn = B.earnings_exit_by(p.und)
    earn = earn if earn and today.isoformat() <= earn <= sell_by.isoformat() else None
    mom = v.get("mom")
    if sig is not None:
        why = (f"{p.und}'s price {'rose' if call else 'fell'} {sig:.0f}% from 12 months ago to 1 month ago. "
               f"Midas's rule bets that a trend like that keeps going, so it bought a "
               f"{'call, which gains if the stock rises' if call else 'put, which gains if the stock falls'}.")
    else:
        why = f"Midas's trend rule picked {p.und} for a {'call' if call else 'put'}."
    sells_on = _next_session(sell_by)
    goal = (f"Ride the trend until {sells_on:%b %-d} at the latest. The most it can lose is the "
            f"${p.cost:,.0f} paid, about {p.cost / C.SLEEVE_START:.1%} of the account, and that is the plan's "
            f"worst case: a stop cannot help if the price gaps overnight.")
    rules = []
    stop = avg * (1 + C.CORE_STOP)
    rules.append({"name": "Stop loss", "state": "armed", "trigger": round(stop, 2),
                  "text": f"Sell if the option falls to {_money(stop)} ({C.CORE_STOP:+.0%} on the {_money(avg)} paid), "
                          f"seen on two checks in a row."})
    if p.qty >= 2 and p.sold == 0:
        tp = avg * (1 + C.CORE_TP1)
        rules.append({"name": "Take profit", "state": "armed", "trigger": round(tp, 2),
                      "text": f"Sell half if it reaches {_money(tp)} ({C.CORE_TP1:+.0%}), and let the rest run."})
    else:
        rules.append({"name": "Take profit", "state": "n/a",
                      "text": "No half-sale: " + ("there is only one contract." if p.qty < 2 else "half was already sold.")})
    on = peak >= avg * (1 + C.CORE_TRAIL_FROM)
    rules.append({"name": "Trailing stop", "state": "armed" if on else "waiting",
                  "trigger": round(peak * (1 - trail), 2) if on else round(avg * (1 + C.CORE_TRAIL_FROM), 2),
                  "text": (f"Armed: its best price so far is {_money(peak)}, so it sells if the option falls {trail:.0%} "
                           f"below that, to {_money(peak * (1 - trail))}." if on else
                           f"Starts once the option reaches {_money(avg * (1 + C.CORE_TRAIL_FROM))} ({C.CORE_TRAIL_FROM:+.0%}); "
                           f"from then it sells if the price falls {trail:.0%} below its best.")})
    be = peak >= avg * 1.5
    rules.append({"name": "Protect a gain", "state": "armed" if be else "waiting",
                  "trigger": round(avg * 1.05, 2) if be else round(avg * 1.5, 2),
                  "text": (f"Armed: it has been up 50% or more, so it sells if the option slides back to {_money(avg * 1.05)}, "
                           f"just above what was paid." if be else
                           f"Once the option has been up 50% ({_money(avg * 1.5)}), it sells if it slides back to {_money(avg * 1.05)}.")})
    flipped = mom is not None and ((call and mom < 0) or (not call and mom > 0))
    rules.append({"name": "Trend turns", "state": "triggered" if flipped else "watching",
                  "text": (f"Checked near each close: sell if {p.und}'s 12-month trend turns "
                           f"{'negative' if call else 'positive'}. "
                           + (f"Now {mom * 100:+.0f}%, so the trend still {'agrees' if not flipped else 'disagrees'}." if mom is not None else ""))})
    rules.append({"name": "Time", "state": "armed", "trigger_date": sells_on.isoformat(),
                  "text": f"Sell by {sells_on:%a %b %-d}" + (f" (the 21-days-left mark, {sell_by:%a %b %-d}, is not a trading day)"
                          if sells_on != sell_by else " (21 days before expiry)")
                          + f". The option expires on {p.expiry:%b %-d}, and options lose value fastest in their last weeks."})
    if earn:
        rules.append({"name": "Earnings", "state": "armed", "trigger_date": earn,
                      "text": f"Sell before {p.und}'s earnings report: the last day to hold it is {earn}."})
    rules.append({"name": "Risk limits", "state": "watching",
                  "text": "At 3 pm each day, if the whole book has grown past a risk limit, part of it is sold "
                          "(\"3 pm trim\"). A drawdown of 25% from the account's high sells everything."})
    return {"why": why, "goal": goal, "rules": rules, "max_loss": round(p.cost), "peak": round(peak, 2),
            "peak_pct": round((peak / avg - 1) * 100, 1), "sell_by": sells_on.isoformat(), "stock": stock,
            "signal_now_pct": round(mom * 100, 1) if mom is not None else None}


def _held(seconds):
    m = int(seconds // 60)
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m" if h < 24 else f"{h // 24}d {h % 24}h"


def blotter(led, now):
    """Every fill the bot made, newest first, plus the win/loss record of its sales."""
    from bot import Pos  # late import: bot imports this module

    held, opened_at, trades, trip, trips = {}, {}, [], {}, []
    for ev in led.events:
        sym, when, qty, px = ev["symbol"], ev["when"], ev["qty"], ev["px"]
        p = Pos(sym, ev.get("tag", ""))
        row = {"at": when.isoformat(), "when": when.astimezone(now.tzinfo).strftime("%b %-d %H:%M"),
               "day": when.astimezone(now.tzinfo).date().isoformat(), "side": ev["side"],
               "symbol": sym, "label": p.label(), "und": p.und, "kind": p.kind,
               "engine": ENGINES.get(ev.get("tag"), ev.get("tag") or ""), "qty": qty, "px": round(px, 2),
               "notional": round(qty * px * 100), "reason": _reason(ev)}
        if ev["side"] == "buy":
            if not held.get(sym):
                opened_at[sym] = when
            held[sym] = held.get(sym, 0) + qty
        else:
            pnl = ev.get("pnl", 0.0)
            basis = qty * px * 100 - pnl
            start = opened_at.get(sym)
            row.update(pnl=round(pnl, 2), pnl_pct=round(pnl / basis * 100, 1) if basis > 0 else None,
                       basis=round(basis), held=_held((when - start).total_seconds()) if start else None,
                       result="win" if pnl >= 0.5 else "loss" if pnl <= -0.5 else "even")
            held[sym] = max(0, held.get(sym, 0) - qty)
            trip[sym] = trip.get(sym, 0.0) + pnl
            if not held[sym]:  # the whole position is gone: one finished trade
                trips.append(trip.pop(sym))
        trades.append(row)

    sales = [t for t in trades if t["side"] == "sell"]
    wins = [t for t in sales if t["result"] == "win"]
    losses = [t for t in sales if t["result"] == "loss"]
    gross_win, gross_loss = sum(t["pnl"] for t in wins), sum(t["pnl"] for t in losses)
    avg = lambda rows, key: round(sum(t[key] or 0 for t in rows) / len(rows), 1) if rows else None
    streak = {"result": None, "n": 0}
    for t in reversed(sales):
        if t["result"] == "even":
            continue
        if streak["result"] in (None, t["result"]):
            streak.update(result=t["result"], n=streak["n"] + 1)
        else:
            break
    brief = lambda t: t and {"label": t["label"], "pnl": t["pnl"], "pnl_pct": t["pnl_pct"], "when": t["when"]}

    def group(key):
        out = {}
        for t in sales:
            g = out.setdefault(t[key], {"name": t[key], "sales": 0, "wins": 0, "losses": 0, "pnl": 0.0})
            g["sales"] += 1
            g["wins"] += t["result"] == "win"
            g["losses"] += t["result"] == "loss"
            g["pnl"] += t["pnl"]
        for g in out.values():
            g["pnl"] = round(g["pnl"], 2)
        return sorted(out.values(), key=lambda g: -g["pnl"])

    stats = {
        "buys": len(trades) - len(sales), "sales": len(sales), "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / (len(wins) + len(losses)) * 100, 1) if wins or losses else None,
        "realized": round(sum(t["pnl"] for t in sales), 2),
        "gross_win": round(gross_win, 2), "gross_loss": round(gross_loss, 2),
        "profit_factor": round(gross_win / -gross_loss, 2) if gross_loss < 0 else None,
        "avg_win": round(gross_win / len(wins), 2) if wins else None,
        "avg_loss": round(gross_loss / len(losses), 2) if losses else None,
        "avg_win_pct": avg(wins, "pnl_pct"), "avg_loss_pct": avg(losses, "pnl_pct"),
        "best": brief(max(sales, key=lambda t: t["pnl"], default=None)),
        "worst": brief(min(sales, key=lambda t: t["pnl"], default=None)),
        "streak": streak,
        "trades_closed": len(trips), "trades_won": sum(1 for p in trips if p >= 0.5),
        "trade_win_rate": round(sum(1 for p in trips if p >= 0.5) / len(trips) * 100, 1) if trips else None,
        "bought": sum(t["notional"] for t in trades if t["side"] == "buy"),
        "sold": sum(t["notional"] for t in sales),
        "by_ticker": group("und"), "by_engine": group("engine"), "by_reason": group("reason"),
    }
    return trades[::-1], stats


def _evidence(rows, stats):
    """How much evidence Run 2 has gathered toward its question (POLICY.md): trading days,
    closed trades, and once there are EVIDENCE_MIN_DAYS days, Sharpe ratios and the
    information ratio against SPY from official daily values."""
    days = [r for r in rows if r.get("date") != "start"]
    out = {"days": len(days), "closed_trades": int((stats or {}).get("trades_closed") or 0),
           "target": C.EVIDENCE_TARGET, "min_days": C.EVIDENCE_MIN_DAYS}
    if len(days) < C.EVIDENCE_MIN_DAYS:
        return out
    acct = [1 + r["account_pct"] / 100 for r in rows]
    spy = [1 + r["spy_pct"] / 100 for r in rows]
    a = [acct[i] / acct[i - 1] - 1 for i in range(1, len(acct))]
    b = [spy[i] / spy[i - 1] - 1 for i in range(1, len(spy))]

    def ratio(xs):
        m = sum(xs) / len(xs)
        sd = (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5
        return round(m / sd * 252 ** 0.5, 2) if sd > 0 else None

    out.update(sharpe=ratio(a), spy_sharpe=ratio(b), info_ratio=ratio([x - y for x, y in zip(a, b)]))
    return out


def _risk_status(bot):
    """The book's risk numbers against Run 2's limits, as percentages of equity, and
    the Phase 1 state: drawdown from the high, brake, streak, risk read, bet size."""
    import risk
    r = getattr(bot, "risk_now", None) or {}
    if "net" not in r:
        return {}
    pct = lambda x: round(x * 100, 1)
    used = {k: abs(r[k]) / cap * 100 for k, cap in risk.limits().items() if cap}
    tight = max(used, key=used.get) if used else None
    read = r.get("read") or (1.0, "")
    return {
        "net_pct": pct(r["net"]), "gross_pct": pct(r["gross"]), "premium_pct": pct(r["premium"]),
        "spy_up5_pct": pct(r["stress_up"]), "spy_down5_pct": pct(r["stress_down"]),
        "worst_single_pct": pct(-r["stress_single"]),
        "closest_limit": risk.LABELS.get(tight, tight), "closest_used_pct": round(used[tight], 1) if tight else 0.0,
        "hwm": round(r["hwm"], 2) if r.get("hwm") else None,
        "drawdown_pct": pct(r.get("drawdown") or 0.0),
        "brake": r.get("brake", 0), "brake_text": risk.BRAKES.get(r.get("brake", 0)),
        "streak_halved": bool(r.get("streak")), "read_mult": read[0], "read_why": read[1],
        "size_mult": r.get("size_mult", 1.0), "risk_capital": r.get("risk_capital"),
        "bet_dollars": round((r.get("risk_capital") or 0) * r.get("size_mult", 1.0) * C.CORE_SLOT_PCT, 2),
        "limits": {"net_pct": pct(C.MAX_NET_BETA_DELTA_PCT), "gross_pct": pct(C.MAX_GROSS_BETA_DELTA_PCT),
                   "premium_pct": pct(C.MAX_PREMIUM_AT_RISK_PCT),
                   "stress_market_pct": pct(C.STRESS_MARKET_MAX_LOSS),
                   "stress_single_pct": pct(C.STRESS_SINGLE_MAX_LOSS)},
    }


def _ai_status(bot, led, now):
    """Today's picks from Dionysus and what Midas did with each: bought, not
    bought (why), or still waiting for the rules; plus any winner sold to fund
    one. Empty until Midas has read the picks today."""
    from bot import parse_occ  # late import: bot imports this module

    today = now.date().isoformat()
    a = getattr(bot, "ai", None) or {}
    freed = [f for f in (getattr(bot, "freed", {}) or {}).get(now.date(), [])]
    out = {"enabled": C.AI_PICKS, "free_up": C.AI_FREE_UP, "day": a.get("day") or None, "picks": [],
           "may_sell": [f"{s} {k}" for s, k in (getattr(bot, "fu", {}) or {}).get("list", [])],
           "freed": [f"sold {what} for {und} {kind}" for und, kind, what in freed],
           "tuning": C.AI_TUNING,
           "settings": [{"dial": d, "value": v, "was": (getattr(bot, "dial_orig", {}) or {}).get(d)}
                        for d, v in (getattr(bot, "dials", {}) or {}).items()]}
    if a.get("for") != today:
        return out
    bought = set()
    for e in led.events:
        if e["side"] == "buy" and "_ai" in (e.get("meta") or "") \
                and e["when"].astimezone(now.tzinfo).date().isoformat() == today:
            und, _, kind, _ = parse_occ(e["symbol"])
            bought.add((und, kind))
    said = {}
    for d, und, kind, why in getattr(bot, "ai_said", ()):
        if str(d) == today:
            said[(und, kind)] = why
    for (und, kind), conv in sorted((a.get("picks") or {}).items(), key=lambda kv: -kv[1]):
        funded = next((what for u, k, what in freed if (u, k) == (und, kind)), None)
        status = (("bought" + (f" after selling {funded} to free cash" if funded else "")) if (und, kind) in bought else
                  f"not bought: {said[(und, kind)]}" if (und, kind) in said else "waiting for the rules")
        out["picks"].append({"symbol": und, "kind": kind, "conviction": conv, "status": status})
    return out


def publish(bot, now, market_open, led, view, regime, quotes=None, min_gap=15):
    """Build and store the snapshot the page shows. Cheap and failure-proof."""
    import time

    if time.time() - _last_publish["at"] < min_gap:
        return
    _last_publish["at"] = time.time()
    try:
        from bot import read_quote  # late import: bot imports this module

        quotes = quotes if quotes is not None else (bot.api.option_snapshots(led.pos) if led.pos else {})
        sleeve_value, sleeve_cash = bot.sleeve(led, quotes)
        acct = bot.api.account()
        account = float(acct.get("equity") or 0)
        last_close = float(acct.get("last_equity") or 0)
        spy_px = (view.get("SPY") or {}).get("px")
        spy_pct = (spy_px / bot.spy_base - 1) * 100 if spy_px and bot.spy_base else None
        account_pct = (account / C.LOCK_START_VALUE - 1) * 100
        floor = C.LOCK_START_VALUE * (1 + (spy_pct or 0) / 100 + C.LOCK_MARGIN_PCT) if spy_pct is not None else None

        trades, stats = blotter(led, now)
        first_buy = {}
        for t in trades:  # newest first, so the last one seen is the oldest buy still in the book
            if t["side"] == "buy" and t["symbol"] in led.pos:
                first_buy[t["symbol"]] = t["when"]
        positions = []
        for symbol, p in sorted(led.pos.items(), key=lambda kv: kv[1].expiry):
            q = read_quote(quotes.get(symbol))
            mark = q[2] if q else None
            value = p.qty * mark * 100 if mark else None
            positions.append({
                "label": p.label(), "symbol": symbol, "und": p.und,
                "engine": ENGINES.get(p.tag, "three-week"),
                "kind": p.kind, "qty": p.qty, "paid": round(p.avg, 2), "cost": round(p.cost),
                "now": round(mark, 2) if mark else None,
                "value": round(value) if value is not None else None,
                "upnl": round(value - p.cost) if value is not None else None,
                "pnl_pct": round((mark / p.avg - 1) * 100, 1) if mark else None,
                "expires": p.expiry.isoformat(), "dte": (p.expiry - now.date()).days,
                "opened": first_buy.get(symbol),
            })
            try:
                positions[-1]["plan"] = _plan(bot, p, mark, now, view, led)
            except Exception as err:   # the plan is an explanation; never let it stop a publish
                positions[-1]["plan"] = None
                LOG_LINES.append(f"(dashboard) plan for {symbol} unavailable: {err}")
        unrealized = sum(p["upnl"] for p in positions if p["upnl"] is not None)
        market = []
        B = _bot_module(bot)
        for s in C.UNIVERSE:
            v, hist = view.get(s), bot.closes.get(s) or []
            if v and hist:
                market.append({"symbol": s, "px": round(v["px"], 2), "chg_pct": round((v["px"] / hist[-1] - 1) * 100, 2),
                               "r5_pct": round(v["r5"] * 100, 1), "above_trend": v["px"] > v["ema20"],
                               "mom_pct": round(v["mom"] * 100, 1) if v.get("mom") is not None else None,
                               "earnings": (B.EARNINGS_INFO.get(s) or {}).get("report") or C.EARNINGS_EXIT_BY.get(s)})
        closed = [{"when": w.astimezone(now.tzinfo).strftime("%b %-d %H:%M"), "symbol": s, "qty": q,
                   "price": round(px, 2), "pnl": round(pnl)} for w, s, q, px, pnl in led.closed[-12:]][::-1]

        today = now.date().isoformat()
        if _intraday["date"] != today:
            _intraday.update(date=today, points=[])
        if market_open and account > 0:
            pts = _intraday["points"]
            stamp = now.strftime("%H:%M")
            if not pts or pts[-1]["t"] != stamp:
                pts.append({"t": stamp, "account": round(account, 2)})

        _state["snapshot"] = {
            "as_of": now.isoformat(), "as_of_text": now.strftime("%a %b %-d, %-I:%M:%S %p ET"),
            "market_open": bool(market_open), "regime": regime,
            "account": {"value": round(account, 2), "start": C.LOCK_START_VALUE,
                        "return_pct": round(account_pct, 2),
                        "today_pct": round((account / last_close - 1) * 100, 2) if last_close else None,
                        "spy_return_pct": round(spy_pct, 2) if spy_pct is not None else None,
                        "lead_pts": round(account_pct - spy_pct, 1) if spy_pct is not None else None},
            "sleeve": {"value": round(sleeve_value, 2), "cash": round(sleeve_cash, 2),
                       "profit": round(sleeve_value - C.SLEEVE_START, 2), "capital": C.SLEEVE_START,
                       "realized": round(led.realized, 2), "unrealized": round(unrealized, 2)},
            "trades": trades, "stats": stats, "market": market,
            "lock": {"enabled": C.LOCK_ENABLED, "floor": round(floor, 2) if floor else None,
                     "room": None if bot.room == float("inf") else round(bot.room, 2),
                     "multiplier": C.LOCK_MULTIPLIER},
            "positions": positions, "closed": closed,
            "signals": [{"symbol": s, "kind": k, "strength_pct": round(x * 100, 1)}
                        for x, s, k in bot.candidates(view, regime)[:6]],
            "daily": _daily_history(bot, today), "intraday": list(_intraday["points"]),
            "evidence": _evidence(_daily["rows"], stats),
            "log": list(LOG_LINES)[-25:], "end_date": C.END_DATE,
            "ai": _ai_status(bot, led, now),
            "dionysus": dionysus_status(),
            "risk": _risk_status(bot),
            "news": _news_items(bot, now),
            "events": _events(now, bot=bot),
        }
    except Exception as err:
        LOG_LINES.append(f"(dashboard) snapshot failed: {err}")


class _Handler(BaseHTTPRequestHandler):
    server_version = "optbot"

    def log_message(self, *args):  # keep request noise out of the trading log
        pass

    def _send(self, code, body, kind, extra=None):
        raw = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/healthz":
            self._send(200, "ok", "text/plain")
        elif path == "/api/state":
            snap = _state["snapshot"]
            # Read-only and public, so any page (the GitHub copy of the dashboard) may read it.
            self._send(200, json.dumps(snap or {"waiting": True}), "application/json",
                       {"Access-Control-Allow-Origin": "*"})
        elif path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path in ("/dionysus", "/dionysus.html", "/midas", "/midas.html"):
            self._send(200, DESK_PAGE, "text/html; charset=utf-8")
        elif path in ("/dionysus/memory", "/memory", "/memory.html"):
            self._send(200, MEMORY_PAGE, "text/html; charset=utf-8")
        elif path in ("/about", "/about.html", "/research"):
            self._send(200, ABOUT_PAGE, "text/html; charset=utf-8")
        elif path == "/api/dionysus":
            self._send(200, json.dumps(dionysus_status()), "application/json", {"Access-Control-Allow-Origin": "*"})
        elif path.startswith("/api/dionysus/") and path.rsplit("/", 1)[1] in INBOX_KINDS:
            item = inbox(path.rsplit("/", 1)[1])
            self._send(200 if item else 404, json.dumps(item["body"] if item else {"empty": True}),
                       "application/json", {"Access-Control-Allow-Origin": "*"})
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        path = self.path.split("?")[0]
        kind = path.rsplit("/", 1)[1] if path.startswith("/api/dionysus/") else ""
        token = os.environ.get("DIONYSUS_TOKEN", "")
        if kind not in INBOX_KINDS:
            return self._send(404, "not found", "text/plain")
        if not token:
            return self._send(503, "inbox off: DIONYSUS_TOKEN is not set", "text/plain")
        given = self.headers.get("Authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
            return self._send(401, "unauthorized", "text/plain")
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 < size <= INBOX_MAX_BYTES:
            return self._send(413, "empty or too large", "text/plain")
        try:
            body = json.loads(self.rfile.read(size))
        except ValueError:
            return self._send(400, "not JSON", "text/plain")
        if not isinstance(body, dict):
            return self._send(400, "expected a JSON object", "text/plain")
        received = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with _inbox_lock:
            _inbox[kind] = {"received": received, "body": body}
            if not _beats or _beats[-1] != received:
                _beats.append(received)
            if kind != "heartbeat":       # any post shows he is alive
                _inbox.setdefault("heartbeat", {"received": received, "body": {}})["received"] = received
        if kind not in ("heartbeat", "desk", "memory"):     # the routine ones would crowd the trading log
            LOG_LINES.append(f"Dionysus sent {kind}")
        self._send(200, json.dumps({"ok": True, "received": received}), "application/json")


def start_server(port=None):
    """Serve the dashboard in a background thread. Returns the server, or None."""
    port = int(port or os.environ.get("PORT", "8080"))
    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    except OSError as err:
        LOG_LINES.append(f"(dashboard) could not start on port {port}: {err}")
        return None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="dashboard", daemon=True).start()
    return server


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Midas Live</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Press+Start+2P&family=VT323&display=swap" rel="stylesheet">
<style>
/* CU Boulder colours (gold, black, dark and light gray) in a vintage pixel style: a side-scrolling
   scene up top, pixel frames, a faint CRT scanline. Green and red still mean only win and loss,
   and every result also carries a WIN / LOSS label and an arrow, so colour is never the only cue.
   Buys are cyan, sells gold. Pixel font for labels, a readable terminal font for numbers. */
:root { color-scheme: dark;
  --bg:#000; --panel:#0e0e0d; --head:#1b1a16; --frame:#565A5C; --line:#24231f;
  --gold:#CFB87C; --gold2:#8f7d4a; --ink:#f3ecd9; --ink2:#d2cdbf; --muted:#A2A4A3; --gray:#565A5C;
  --buy:#7cc8e4; --gain:#5fd068; --loss:#ff5a4e; --warn:#ffcf4a;
  --gain-bg:rgba(95,208,104,.11); --loss-bg:rgba(255,90,78,.12);
  --acc:#CFB87C; --spy:#A2A4A3; --wash:rgba(207,184,124,.12);
  --px:"Press Start 2P", ui-monospace, Menlo, monospace; --tx:"VT323", ui-monospace, Menlo, Consolas, monospace; }
* { box-sizing:border-box; }
html, body { background:var(--bg); }
body { margin:0; color:var(--ink); font:18px/1.25 var(--tx); font-variant-numeric:tabular-nums; -webkit-text-size-adjust:100%; }
body::after { content:""; position:fixed; inset:0; pointer-events:none; z-index:50;
  background:repeating-linear-gradient(to bottom, transparent 0 2px, rgba(0,0,0,.16) 2px 3px); }
a { color:var(--gold); }
button, select { font:inherit; }
.top { position:sticky; top:0; z-index:6; display:flex; flex-wrap:wrap; align-items:center; gap:8px 14px; background:#000;
  border-bottom:3px solid var(--gold); padding:8px max(12px, env(safe-area-inset-right, 0px)) 8px max(12px, env(safe-area-inset-left, 0px)); }
.logo { background:var(--gold); color:#000; font:11px/1 var(--px); padding:6px 8px; box-shadow:3px 3px 0 var(--gray); }
.cmd { color:var(--gold); font:9px/1.4 var(--px); white-space:nowrap; } .cmd b { color:var(--ink); font-weight:400; }
.go { color:#000; background:var(--gain); padding:2px 4px; margin-left:6px; }
.fkeys { display:flex; gap:6px; flex-wrap:wrap; }
.fkeys a { text-decoration:none; color:var(--ink2); font:9px/1 var(--px); border:2px solid var(--frame); padding:4px 7px 4px 0; white-space:nowrap; box-shadow:2px 2px 0 #000; }
.fkeys a b { background:var(--gold); color:#000; padding:4px 5px; margin-right:6px; font-weight:400; }
.fkeys a:hover, .fkeys a:focus-visible { color:#000; background:var(--gold); border-color:var(--gold); }
.status { margin-left:auto; display:flex; align-items:center; gap:8px; color:var(--ink2); white-space:nowrap; font-size:19px; }
.dot { width:10px; height:10px; background:var(--muted); display:inline-block; }
.dot.live { background:var(--gain); animation:blink 1s steps(1) infinite; } .dot.stale { background:var(--warn); }
@keyframes blink { 50% { opacity:.25; } }
#clock { color:var(--gold); }

/* ---- the side-scrolling scene ---- */
.stage { position:relative; height:150px; overflow:hidden; border-bottom:3px solid #000; image-rendering:pixelated;
  background:linear-gradient(to bottom, #040404 0 28%, #0c0b09 28% 46%, #17140e 46% 60%, #241f14 60% 72%, #342c1a 72% 84%, #463a20 84% 100%); }
.stars { position:absolute; top:0; left:0; width:2px; height:2px; background:transparent;
  box-shadow:40px 12px #d9d2bd, 130px 30px #8d8a80, 210px 8px #d9d2bd, 300px 22px #8d8a80, 420px 14px #d9d2bd, 520px 34px #8d8a80,
    610px 10px #d9d2bd, 720px 26px #8d8a80, 830px 12px #d9d2bd, 950px 30px #8d8a80, 1080px 16px #d9d2bd, 1200px 8px #8d8a80,
    1310px 28px #d9d2bd, 1450px 12px #8d8a80, 1580px 24px #d9d2bd; }
.sun { position:absolute; left:62%; bottom:38px; width:88px; height:88px; border-radius:50%;
  background:linear-gradient(to bottom, #efdfae, #CFB87C 55%, #b08e4c); }
.sun::after { content:""; position:absolute; inset:52% 0 0 0; background:repeating-linear-gradient(to bottom, transparent 0 5px, #2b2516 5px 8px); }
.layer { position:absolute; inset:0; background-repeat:repeat-x; background-position:0 100%; }
.far { background-size:400px 150px; animation:pan400 90s linear infinite;
  background-image:url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='400' height='150' shape-rendering='crispEdges'><polygon points='0,126 0,92 48,70 80,84 128,50 176,80 216,64 264,90 312,58 360,82 400,92 400,126' fill='%23272829'/><polygon points='118,57 128,50 138,57 132,55 128,60 124,55' fill='%23A2A4A3'/><polygon points='303,64 312,58 321,64 316,62 312,67 308,62' fill='%23A2A4A3'/></svg>"); }
.mid { background-size:600px 150px; animation:pan600 45s linear infinite;
  background-image:url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='600' height='150' shape-rendering='crispEdges'><polygon points='70,126 130,38 160,44 182,126' fill='%23565A5C'/><polygon points='70,126 130,38 138,40 81,126' fill='%23CFB87C' fill-opacity='.4'/><polygon points='198,126 250,60 274,64 294,126' fill='%23565A5C'/><polygon points='198,126 250,60 257,62 208,126' fill='%23CFB87C' fill-opacity='.35'/><polygon points='308,126 350,80 368,84 384,126' fill='%234a4d4f'/><polygon points='308,126 350,80 356,82 316,126' fill='%23CFB87C' fill-opacity='.3'/><rect x='0' y='114' width='600' height='12' fill='%23121212'/><polygon points='14,116 22,98 30,116' fill='%23161a16'/><polygon points='38,116 46,102 54,116' fill='%23161a16'/><polygon points='186,116 194,100 202,116' fill='%23161a16'/><polygon points='402,116 410,96 418,116' fill='%23161a16'/><polygon points='428,116 436,102 444,116' fill='%23161a16'/><polygon points='470,116 478,98 486,116' fill='%23161a16'/><polygon points='520,116 528,100 536,116' fill='%23161a16'/><polygon points='560,116 568,96 576,116' fill='%23161a16'/></svg>"); }
.coins { background-size:260px 150px; animation:pan260 7s linear infinite;
  background-image:url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='260' height='150' shape-rendering='crispEdges'><rect x='182' y='62' width='6' height='10' fill='%23CFB87C'/><rect x='180' y='64' width='10' height='6' fill='%23CFB87C'/><rect x='184' y='64' width='2' height='6' fill='%238f7d4a'/><rect x='62' y='46' width='6' height='10' fill='%23CFB87C'/><rect x='60' y='48' width='10' height='6' fill='%23CFB87C'/><rect x='64' y='48' width='2' height='6' fill='%238f7d4a'/></svg>"); }
.ground { top:auto; height:24px; background-size:32px 24px; animation:pan32 .9s linear infinite;
  background-image:url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='32' height='24' shape-rendering='crispEdges'><rect width='32' height='4' fill='%23CFB87C'/><rect y='4' width='32' height='3' fill='%238f7d4a'/><rect y='7' width='32' height='17' fill='%23101010'/><rect x='1' y='9' width='14' height='6' fill='%23282828'/><rect x='17' y='9' width='14' height='6' fill='%23282828'/><rect x='0' y='17' width='7' height='6' fill='%23282828'/><rect x='9' y='17' width='14' height='6' fill='%23282828'/><rect x='25' y='17' width='7' height='6' fill='%23282828'/></svg>"); }
@keyframes pan400 { to { background-position:-400px 100%; } }
@keyframes pan600 { to { background-position:-600px 100%; } }
@keyframes pan260 { to { background-position:-260px 100%; } }
@keyframes pan32 { to { background-position:-32px 100%; } }
.hero { position:absolute; left:14%; bottom:24px; width:80px; height:48px; animation:bob .36s steps(1) infinite; }
.hero svg { width:80px; height:48px; overflow:visible; }
.hero .fa { animation:legs .36s steps(1) infinite; } .hero .fb { animation:legs .36s steps(1) infinite reverse; }
@keyframes legs { 0% { opacity:1; } 50% { opacity:0; } }
@keyframes bob { 50% { transform:translateY(-2px); } }
/* ---- the race: the bison is Midas, the grey ghost is SPY; the gap is the live "vs SPY" figure ---- */
.hero { transition:left 1.4s ease; cursor:pointer; z-index:2; }
.ghost { position:absolute; left:30%; bottom:27px; width:64px; height:38px; z-index:3;
  transition:left 1.4s ease; animation:bob .42s steps(1) infinite; }
.ghost svg { width:64px; height:38px; overflow:visible; display:block; opacity:.5; }   /* see-through, so the bison shows behind it */
.ghost .fa { animation:legs .42s steps(1) infinite; } .ghost .fb { animation:legs .42s steps(1) infinite reverse; }
.tag { position:absolute; bottom:100%; left:50%; transform:translateX(-50%); margin-bottom:3px; font:7px/1 var(--px);
  color:var(--ink2); background:rgba(0,0,0,.6); padding:2px 3px; white-space:nowrap; pointer-events:none; }
.hero .tag { color:var(--gold); }
.ghost .tag { bottom:auto; top:100%; margin:1px 0 0; color:#e4e4e4; }   /* under the ghost: readable when neck and neck */
.hero.jump, .ghost.jump { animation:jump .62s cubic-bezier(.3,.7,.4,1); }
@keyframes jump { 0% { transform:translateY(0); } 45% { transform:translateY(-30px); } 100% { transform:translateY(0); } }
.hero.gold svg { filter:brightness(1.35) saturate(1.6) drop-shadow(0 0 4px #ffe08a); }
/* signposts (day, data points, vs SPY) and hurdles (upcoming events) scroll past */
.sign, .hurdle { position:absolute; left:100%; bottom:24px; z-index:3; white-space:nowrap; font:7px/1.4 var(--px);
  pointer-events:none; animation:pass 10s linear forwards; }
.sign { color:#000; background:var(--gold); padding:3px 5px; margin-bottom:14px; box-shadow:2px 2px 0 #000; }
.sign::after { content:""; position:absolute; left:50%; top:100%; width:3px; height:14px; background:#6b5530; }
.sign.gold { background:#ffe08a; }
.hurdle { color:var(--ink); padding:0 2px 16px; text-shadow:1px 1px 0 #000; }
.hurdle::after { content:""; position:absolute; left:0; right:0; bottom:0; height:12px; box-shadow:2px 2px 0 #000;
  background:repeating-linear-gradient(90deg, var(--loss) 0 6px, #f3ecd9 6px 12px); }
@keyframes pass { to { left:-30%; } }
/* Dionysus on a ledge, his orb in the colour of the risk */
.cameo { position:absolute; left:86%; bottom:66px; width:36px; height:28px; z-index:1; }
.cameo svg { width:36px; height:28px; display:block; overflow:visible; }
@media (max-width:600px) { .cameo { display:none; } }
@media (prefers-reduced-motion: reduce) { .hero, .ghost { transition:none; animation:none; } .ghost .fa { animation:none; }
  .ghost .fb { display:none; } .sign, .hurdle { display:none; } }
.hud { position:absolute; top:8px; left:max(12px, env(safe-area-inset-left, 0px)); right:12px; display:flex; flex-wrap:wrap; gap:6px 18px;
  font:9px/1.6 var(--px); color:var(--ink); text-shadow:2px 2px 0 #000; }
.hud b { font-weight:400; } .hud .w b { color:var(--gain); } .hud .l b { color:var(--loss); } .hud .g { color:var(--gold); }

.tape { overflow:hidden; white-space:nowrap; border-bottom:3px solid var(--frame); background:#0a0a09; }
.tape-track { display:inline-flex; padding:5px 0; animation:tape 80s linear infinite; }
.tape:hover .tape-track { animation-play-state:paused; }
.tk { padding-right:28px; color:var(--ink2); font-size:19px; } .tk b { color:var(--gold); margin-right:6px; font-weight:400; }
@keyframes tape { from { transform:translateX(0); } to { transform:translateX(-50%); } }

/* ---- panels with pixel frames ---- */
main { display:grid; gap:16px; padding:14px max(15px, env(safe-area-inset-right, 0px)) 32px max(15px, env(safe-area-inset-left, 0px)); max-width:1600px; margin:0 auto; }
.row { display:grid; gap:16px; grid-template-columns:minmax(0, 1fr); }
@media (min-width: 960px) { .r3 { grid-template-columns:minmax(0, 1.25fr) minmax(0, 1.25fr) minmax(0, 1fr); }
  .r2 { grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); } }
.panel, .kpi { background:var(--panel); min-width:0;
  box-shadow:0 -3px 0 var(--frame), 0 3px 0 var(--frame), -3px 0 0 var(--frame), 3px 0 0 var(--frame), 6px 9px 0 #000; }
.panel { scroll-margin-top:96px; }
.ph { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:4px 10px; background:var(--gold); color:#000;
  padding:7px 9px; font:10px/1.4 var(--px); }
.ph .sub { color:#3a3220; font:17px/1 var(--tx); }
.pb { padding:10px; }
.kpis { display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:16px; }
@media (min-width: 1280px) { .kpis { grid-template-columns:repeat(8, minmax(0, 1fr)); } }
.kpi { padding:9px 10px 8px; }
.kl { color:var(--gold); font:8.5px/1.4 var(--px); }
.kv { font:15px/1.9 var(--px); white-space:nowrap; }
.ks { color:var(--muted); font-size:17px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
@media (max-width: 560px) { .kpis { grid-template-columns:repeat(2, minmax(0, 1fr)); gap:14px; } .kv { font-size:12px; }
  .top { position:static; } .kvlist dd { white-space:normal; } .stage { height:120px; } .sun { width:64px; height:64px; } .hud { font-size:8px; } }
.up { color:var(--gain); } .dn { color:var(--loss); } .warn { color:var(--warn); } .mut { color:var(--muted); }
.legend { display:flex; gap:16px; flex-wrap:wrap; color:var(--ink2); font-size:17px; margin-bottom:4px; }
.key { display:inline-block; width:18px; border-top:3px solid; vertical-align:middle; margin-right:6px; }
svg { width:100%; height:auto; display:block; overflow:visible; }
.gridline { stroke:#1f1e1a; stroke-width:1; } .zero { stroke:#565A5C; stroke-width:1.5; }
.tick { fill:var(--muted); font-size:15px; font-family:var(--tx); }
.lineacc { fill:none; stroke:var(--acc); stroke-width:3; stroke-linejoin:miter; stroke-linecap:square; }
.linespy { fill:none; stroke:var(--spy); stroke-width:2.5; stroke-dasharray:7 5; stroke-linejoin:miter; }
.area { fill:var(--wash); } .enddot { stroke:var(--panel); stroke-width:2; }
.endlabel { fill:var(--ink); font-size:17px; font-family:var(--tx); }
.barw { fill:var(--gain); } .barl { fill:var(--loss); }
.valtext { fill:var(--ink2); font-size:15px; font-family:var(--tx); } .symtext { fill:var(--ink); font-size:16px; font-family:var(--tx); }
ul.feed { list-style:none; margin:0; padding:0; } ul.feed li { padding:6px 0 7px; border-bottom:1px solid var(--line); font-size:19px; line-height:1.2; }
ul.feed li:last-child { border-bottom:0; } ul.feed time { color:var(--gold); font:8.5px/1.8 var(--px); margin-right:8px; white-space:nowrap; }
ul.feed .chip { display:inline-block; font:8px/1 var(--px); color:var(--ink); border:2px solid var(--frame); padding:3px 4px; margin-right:5px; }
ul.feed .src { color:var(--muted); font-size:16px; margin-left:6px; } ul.feed a { color:var(--ink); text-decoration:none; }
ul.feed a:hover, ul.feed a:focus-visible { color:var(--gold); text-decoration:underline; }
ul.feed .tent { color:var(--warn); font-size:16px; margin-left:6px; }
.news-scroll { max-height:520px; overflow:auto; }
#e-facts dd { white-space:normal; } #engine .kpi .ks, #engine .ks { white-space:normal !important; overflow:visible !important; text-overflow:clip !important; }
.kvlist { display:grid; grid-template-columns:auto 1fr; gap:6px 12px; margin:0; align-items:baseline; }
.kvlist dt { color:var(--gold); font:8.5px/1.6 var(--px); }
.kvlist dd { margin:0; text-align:right; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; font-size:19px; }
.meter { height:14px; background:#1a1a17; margin:10px 0 4px; position:relative; box-shadow:0 0 0 2px var(--frame); }
.meter > div { position:absolute; inset:0 auto 0 0; background:repeating-linear-gradient(90deg, var(--gold) 0 6px, var(--gold2) 6px 8px); }
.sigs { display:flex; flex-wrap:wrap; gap:6px; margin-top:6px; }
.sig { border:2px solid var(--frame); padding:0 6px; color:var(--ink2); font-size:18px; }
.sig b { color:var(--ink); font-weight:400; }
.scroll { overflow:auto; -webkit-overflow-scrolling:touch; } .tall { max-height:560px; }
table { border-collapse:collapse; width:100%; font-size:19px; }
th { position:sticky; top:0; z-index:1; background:var(--head); color:var(--gold); text-align:left; font:8.5px/1.4 var(--px);
  padding:8px 9px; border-bottom:2px solid var(--frame); white-space:nowrap; }
td { padding:3px 9px; border-bottom:1px solid var(--line); white-space:nowrap; }
.n { text-align:right; }
tbody tr:hover td { background:#191814; }
tr.win td { background:var(--gain-bg); } tr.loss td { background:var(--loss-bg); }
tr.win td:first-child { box-shadow:inset 4px 0 var(--gain); } tr.loss td:first-child { box-shadow:inset 4px 0 var(--loss); }
tr.win:hover td { background:rgba(95,208,104,.19); } tr.loss:hover td { background:rgba(255,90,78,.2); }
tr.dayrow td { background:#15140f; color:var(--gold); font:8.5px/1.4 var(--px); padding:9px 9px 6px; border-bottom:2px dashed var(--gray); }
tr.total td { border-top:2px solid var(--frame); background:#13120e; color:var(--ink); }
.tag { display:inline-block; min-width:74px; text-align:center; font:8.5px/1 var(--px); padding:5px 6px; }
.tag.win { background:var(--gain); color:#000; box-shadow:2px 2px 0 #0b3d12; } .tag.loss { background:var(--loss); color:#000; box-shadow:2px 2px 0 #4d0f0a; }
.tag.even { border:2px solid var(--muted); color:var(--ink2); } .tag.open { border:2px solid #2d5466; color:var(--buy); }
.side { font:8.5px/1 var(--px); } .side.buy { color:var(--buy); } .side.sell { color:var(--gold); }
.eng { color:var(--muted); }
.why { color:var(--ink2); max-width:340px; overflow:hidden; text-overflow:ellipsis; }
.tools { display:flex; flex-wrap:wrap; gap:10px; align-items:center; padding:10px; border-bottom:2px solid var(--line); }
.seg { display:inline-flex; flex-wrap:wrap; gap:6px; }
.seg button { background:#151512; color:var(--ink2); border:2px solid var(--frame); padding:6px 9px; cursor:pointer; font:8.5px/1 var(--px); box-shadow:2px 2px 0 #000; }
.seg button:active { transform:translate(2px, 2px); box-shadow:none; }
.seg button[aria-pressed="true"] { background:var(--gold); color:#000; border-color:var(--gold); }
.seg button.fw[aria-pressed="true"] { background:var(--gain); border-color:var(--gain); }
.seg button.fl[aria-pressed="true"] { background:var(--loss); border-color:var(--loss); }
.seg button:focus-visible, select:focus-visible, .fkeys a:focus-visible { outline:2px solid var(--gold); outline-offset:2px; }
.tools label { font:8.5px/1 var(--px); }
select { background:#151512; color:var(--ink); border:2px solid var(--frame); padding:3px 6px; font:18px var(--tx); }
.score { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:10px; margin:2px 2px 12px; }
.score > div { background:#141310; padding:10px 6px 8px; text-align:center; box-shadow:0 0 0 2px var(--frame); }
.big { font:26px/1.3 var(--px); } .lbl { font:8px/1.6 var(--px); color:var(--ink2); margin-top:4px; }
.split { display:flex; height:22px; margin:4px 2px; box-shadow:0 0 0 2px var(--frame); font:8px/1 var(--px); color:#000; overflow:hidden; }
.split > div { display:flex; align-items:center; padding:0 6px; white-space:nowrap; min-width:0; overflow:hidden; }
.split .w { background:var(--gain); } .split .l { background:var(--loss); justify-content:flex-end; }
.cap { display:flex; justify-content:space-between; color:var(--muted); font-size:17px; margin-top:4px; }
.drow { display:grid; grid-template-columns:62px minmax(0, 1fr) 92px 64px; align-items:center; gap:8px; padding:3px 0; }
.drow .nm { color:var(--gold); font:9px/1 var(--px); }
.track { display:grid; grid-template-columns:1fr 1fr; height:14px; }
.track > div { position:relative; } .track > div:first-child { border-right:2px solid var(--gray); }
.track .neg { position:absolute; right:0; top:1px; bottom:1px; background:var(--loss); }
.track .pos { position:absolute; left:0; top:1px; bottom:1px; background:var(--gain); }
.rec { color:var(--ink2); font-size:17px; }
h3 { color:var(--gold); font:9px/1.4 var(--px); margin:16px 0 6px; }
/* trade plans: why each position was bought, its goal, and the rules that will sell it */
.plans { display:grid; grid-template-columns:repeat(auto-fill, minmax(min(100%, 340px), 1fr)); gap:12px; }
.plan { border:2px solid var(--frame); background:#0b0b0a; padding:10px 12px; box-shadow:3px 3px 0 #000; }
.plan h4 { margin:0 0 4px; font:10px/1.5 var(--px); color:var(--gold); display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap; }
.plan .k { font:8px/1.4 var(--px); color:var(--muted); margin:10px 0 3px; letter-spacing:.04em; }
.plan p { margin:0; color:var(--ink2); line-height:1.25; }
.plan ul { list-style:none; margin:2px 0 0; padding:0; }
.plan li { display:grid; grid-template-columns:96px 1fr; gap:8px; padding:5px 0; border-top:1px dashed var(--line); color:var(--ink2); line-height:1.2; }
.plan li b { display:block; font:7px/1.4 var(--px); color:var(--ink); font-weight:400; margin-bottom:3px; }
.rst { font:7px/1.5 var(--px); padding:2px 4px; border:1px solid currentColor; justify-self:start; height:fit-content; }
.rst.armed { color:var(--gain); } .rst.waiting, .rst.n\/a { color:var(--muted); } .rst.watching { color:var(--buy); } .rst.triggered { color:var(--warn); }
.sold { list-style:none; margin:0; padding:0; }
.sold li { padding:6px 0; border-top:1px dashed var(--line); color:var(--ink2); }
.sold li .wl { font:7px/1 var(--px); padding:2px 4px; margin-right:6px; }
.log { font:17px/1.3 var(--tx); color:var(--ink2); white-space:pre-wrap; word-break:break-word; max-height:360px; overflow:auto; margin:0; }
.empty { color:var(--muted); padding:8px 0; }
.foot { color:var(--muted); font-size:17px; }
@media (prefers-reduced-motion: reduce) { .layer, .hero, .hero .fa, .dot.live { animation:none; } .hero .fb { display:none; } .tape-track { animation:none; } .tape { overflow-x:auto; } }
</style></head><body>
<header class="top">
  <span class="logo">MIDAS</span>
  <span class="cmd">MSBC 5220 <b>OPTIONS QUEST</b><span class="go">GO</span></span>
  <nav class="fkeys" aria-label="Sections">
    <a href="#mon"><b>1</b>MON</a><a href="#mkt"><b>2</b>MARKET</a><a href="#pos"><b>3</b>POS · PLANS</a><a href="#wl"><b>4</b>W/L</a><a href="#blt"><b>5</b>BLOTTER</a><a href="#log"><b>6</b>LOG</a><a href="dionysus"><b>7</b>DIONYSUS (AI)</a><a href="memory"><b>8</b>HIS MEMORY</a><a href="about"><b>9</b>RESEARCH OVERVIEW</a>
  </nav>
  <span class="status"><span class="dot" id="statusdot"></span><span id="statustext">CONNECTING</span><span id="clock"></span></span>
</header>
<div class="stage" aria-hidden="true">
  <div class="stars"></div><div class="sun"></div>
  <div class="layer far"></div><div class="layer mid"></div><div class="layer coins"></div>
  <div class="cameo"><svg id="cameo" viewBox="0 0 9 7" shape-rendering="crispEdges"></svg></div>
  <div class="ghost" id="ghost" hidden><span class="tag">SPY</span><svg id="ghost-svg" viewBox="0 0 20 12" shape-rendering="crispEdges"></svg></div>
  <div class="hero" title="Click me"><span class="tag" id="hero-tag">MIDAS</span><svg id="hero" viewBox="0 0 20 12" shape-rendering="crispEdges"></svg></div>
  <div class="layer ground"></div>
  <div class="hud"><span class="g" id="hud-day">DAY –</span><span class="w">▲ WINS <b id="hud-w">–</b></span><span class="l">▼ LOSSES <b id="hud-l">–</b></span><span>BOT P&amp;L <b id="hud-p">–</b></span></div>
</div>
<div class="tape" aria-label="Prices of the stocks the bot follows"><div class="tape-track" id="tape"><span class="tk">Waiting for prices</span></div></div>
<main>
<section class="kpis" id="mon" aria-label="Summary">
  <div class="kpi"><div class="kl">ACCOUNT</div><div class="kv" id="k-acct">–</div><div class="ks" id="k-acct-s"></div></div>
  <div class="kpi"><div class="kl">TODAY</div><div class="kv" id="k-today">–</div><div class="ks" id="k-today-s"></div></div>
  <div class="kpi"><div class="kl">VS SPY</div><div class="kv" id="k-lead">–</div><div class="ks" id="k-lead-s"></div></div>
  <div class="kpi"><div class="kl">BOT P&amp;L</div><div class="kv" id="k-pnl">–</div><div class="ks" id="k-pnl-s"></div></div>
  <div class="kpi"><div class="kl">REALIZED</div><div class="kv" id="k-real">–</div><div class="ks" id="k-real-s"></div></div>
  <div class="kpi"><div class="kl">UNREALIZED</div><div class="kv" id="k-unrl">–</div><div class="ks" id="k-unrl-s"></div></div>
  <div class="kpi"><div class="kl">WIN RATE</div><div class="kv" id="k-wr">–</div><div class="ks" id="k-wr-s"></div></div>
  <div class="kpi"><div class="kl">EVIDENCE</div><div class="kv" id="k-mood">–</div><div class="ks" id="k-mood-s"></div></div>
</section>

<div class="row r3">
  <section class="panel"><div class="ph">ACCOUNT VS SPY <span class="sub">since the start, by day</span></div><div class="pb">
    <div class="legend"><span><span class="key" style="border-color:var(--acc)"></span>Account</span><span><span class="key" style="border-color:var(--spy);border-top-style:dashed"></span>SPY</span></div>
    <div id="chart-daily"><p class="empty">No closing values yet.</p></div></div></section>
  <section class="panel"><div class="ph">INTRADAY <span class="sub">whole account, minute by minute</span></div><div class="pb">
    <div class="legend"><span><span class="key" style="border-color:var(--acc)"></span>Account value</span></div>
    <div id="chart-intraday"><p class="empty">Builds up while the market is open.</p></div></div></section>
  <section class="panel"><div class="ph">RISK <span class="sub">limits, brakes and next bets</span></div><div class="pb">
    <dl class="kvlist" id="risk"><dt>STATUS</dt><dd>Waiting for data</dd></dl>
    <div class="meter" aria-hidden="true"><div id="lock-fill" style="width:0"></div></div>
    <div class="cap"><span id="lock-name">closest limit</span><span id="lock-cap">used</span></div>
    <h3>NEXT IN LINE</h3><div class="sigs" id="signals"><span class="mut">None</span></div>
    <p class="foot" style="margin:10px 0 0">Every new bet must fit: market exposure at most 30% of the account net and 60% gross, options worth at most 20%, a 5% SPY move costing at most 5%, a 15% move in one stock at most 2%. At 3 pm the book is trimmed back inside. From the account's high: &minus;10% halves bets, &minus;15% stops new ones, &minus;25% sells everything. Full rules: POLICY.md.</p>
  </div></section>
</div>

<div class="row r2" id="mkt">
  <section class="panel"><div class="ph">MARKET TODAY <span class="sub" id="mkt-sub">Midas's stocks, change since yesterday's close</span></div><div class="pb">
    <div id="chart-moves"><p class="empty">Waiting for prices.</p></div>
    <details style="margin-top:8px"><summary>TABLE: PRICE, MOMENTUM, TREND, EARNINGS</summary>
    <div class="scroll"><table><thead><tr><th>STOCK</th><th class="n">PRICE</th><th class="n">TODAY</th><th class="n">5 DAYS</th><th class="n">12-1 MOM.</th><th>TREND</th><th>NEXT EARNINGS</th></tr></thead>
    <tbody id="mkt-table"><tr><td colspan="7" class="empty">Waiting for prices.</td></tr></tbody></table></div></details>
    <p class="foot" style="margin:8px 0 0">12-1 momentum, Midas's signal, is the return from about a year ago to a month ago: up means a call, down a put. TREND compares today's price with its 20-day average.</p>
  </div></section>
  <section class="panel"><div class="ph">NEWS AND EVENTS <span class="sub">what could move the book</span></div><div class="pb">
    <h3 style="margin-top:0">COMING UP <span class="mut" style="letter-spacing:0">next 3 weeks · Eastern time</span></h3>
    <ul class="feed" id="events"><li class="mut">Waiting for data.</li></ul>
    <h3>HEADLINES <span class="mut" style="letter-spacing:0">Midas's stocks, newest first</span></h3>
    <div class="news-scroll"><ul class="feed" id="news"><li class="mut">Waiting for data.</li></ul></div>
    <p class="foot" style="margin:8px 0 0">Headlines come from Alpaca's free news feed, refreshed every 10 minutes. They are background only: Midas's rules don't read them. Event dates: the Fed, the Bureau of Labor Statistics and a weekly earnings calendar.</p>
  </div></section>
</div>

<section class="panel" id="pos"><div class="ph">OPEN POSITIONS <span class="sub" id="pos-sub"></span></div>
  <div class="scroll"><table><thead><tr><th>CONTRACT</th><th>ENGINE</th><th class="n">QTY</th><th>OPENED</th><th class="n">DAYS LEFT</th><th class="n">PAID</th><th class="n">MARK</th><th class="n">COST</th><th class="n">VALUE</th><th class="n">UNRL P&amp;L</th><th class="n">UNRL %</th></tr></thead>
  <tbody id="positions"><tr><td colspan="11" class="empty">Waiting for data.</td></tr></tbody></table></div>
  <div class="pb foot">P is a put, a bet the price falls; C is a call, a bet it rises. MARK is the middle of the current bid and ask. Each position's plan is just below.</div>
</section>

<section class="panel" id="plans"><div class="ph">TRADE PLANS <span class="sub">why Midas bought, what it aims for, when it sells</span></div><div class="pb">
  <p class="explain" style="margin:0 0 12px">How every trade works: Midas buys an option about 45 days from expiry on a stock with a strong 12-month trend
    (a call if it has been rising, a put if falling), sized so the most it can lose is about 1.5% of the account. It then sells on
    whichever comes first: a loss limit, a gain it locks in, the trend turning, or 21 days before expiry. These rules are fixed in
    advance; nobody decides on the day. Each card shows the exact prices for this position.</p>
  <div class="plans" id="plan-cards"><p class="empty">Waiting for data.</p></div>
  <h3>WHY IT SOLD</h3><ul class="sold" id="sold-list"><li class="empty">No sales yet.</li></ul>
</div></section>

<div class="row r2" id="wl">
  <section class="panel"><div class="ph">WIN / LOSS RECORD <span class="sub">every sale, scored against what was paid</span></div><div class="pb">
    <div class="score">
      <div><div class="big up" id="w-n">–</div><div class="lbl">▲ WINS</div></div>
      <div><div class="big dn" id="l-n">–</div><div class="lbl">▼ LOSSES</div></div>
      <div><div class="big" id="w-rate">–</div><div class="lbl">WIN RATE</div></div>
    </div>
    <div class="cap"><span>BY COUNT</span><span id="cnt-cap"></span></div>
    <div class="split" id="split-n"><div class="w" style="flex:1">–</div></div>
    <div class="cap" style="margin-top:6px"><span>BY DOLLARS</span><span id="usd-cap"></span></div>
    <div class="split" id="split-d"><div class="w" style="flex:1">–</div></div>
    <dl class="kvlist" id="wl-facts" style="margin-top:10px"></dl>
    <h3>P&amp;L OF EACH SALE <span class="mut" style="font-weight:400;letter-spacing:0">oldest on the left</span></h3>
    <div class="legend"><span><span class="key" style="border-color:var(--gain);border-top-width:8px"></span>Win</span><span><span class="key" style="border-color:var(--loss);border-top-width:8px"></span>Loss</span></div>
    <div id="chart-sales"><p class="empty">No sales yet.</p></div>
  </div></section>
  <section class="panel"><div class="ph">P&amp;L BREAKDOWN <span class="sub">realized, from sales</span></div><div class="pb">
    <h3 style="margin-top:0">BY STOCK</h3><div id="by-ticker"><p class="empty">No sales yet.</p></div>
    <h3>BY ENGINE</h3>
    <div class="scroll"><table><thead><tr><th>ENGINE</th><th class="n">SALES</th><th class="n">W</th><th class="n">L</th><th class="n">WIN %</th><th class="n">P&amp;L</th></tr></thead><tbody id="by-engine"></tbody></table></div>
    <h3>BY REASON FOR SELLING</h3>
    <div class="scroll"><table><thead><tr><th>REASON</th><th class="n">SALES</th><th class="n">W</th><th class="n">L</th><th class="n">P&amp;L</th></tr></thead><tbody id="by-reason"></tbody></table></div>
  </div></section>
</div>

<section class="panel" id="blt"><div class="ph">TRADE BLOTTER <span class="sub" id="blt-sub">every buy and sell the bot has made</span></div>
  <div class="tools">
    <div class="seg" role="group" aria-label="Show">
      <button type="button" data-f="all" aria-pressed="true">ALL</button><button type="button" data-f="buy">BUYS</button><button type="button" data-f="sell">SELLS</button><button type="button" data-f="win" class="fw">▲ WINS</button><button type="button" data-f="loss" class="fl">▼ LOSSES</button>
    </div>
    <label class="mut">STOCK <select id="f-und"><option value="">ALL</option></select></label>
  </div>
  <div class="scroll tall"><table><thead><tr><th>TIME (ET)</th><th>SIDE</th><th>CONTRACT</th><th>ENGINE</th><th class="n">QTY</th><th class="n">PRICE</th><th class="n">AMOUNT</th><th>WHY</th><th class="n">HELD</th><th class="n">P&amp;L</th><th class="n">P&amp;L %</th><th>RESULT</th></tr></thead>
  <tbody id="blotter"><tr><td colspan="12" class="empty">Waiting for data.</td></tr></tbody></table></div>
</section>

<section class="panel" id="log"><div class="ph">BOT LOG <span class="sub">newest first</span></div><div class="pb"><pre class="log" id="logtext">Waiting for data.</pre></div></section>
<p class="foot" id="fallback" hidden>The live data can't be reached right now. The <a href="report.html">daily report</a> has the figures as of the last close.</p>
<p class="foot" id="foot">Practice money on Alpaca. Run 2 is research: can a rules-based options bot beat SPY consistently, on a risk-adjusted basis, over months? Every trade is a data point toward the answer. Refreshes every 15 seconds; nothing on this page can place a trade.</p>
</main>
<!--CONFIG-->
<script>
(function () {
  var last = null, filt = "all", und = "";
  var API = window.OPTBOT_API || "", FALLBACK = !!window.OPTBOT_FALLBACK;
  function $(id) { return document.getElementById(id); }
  function money(v) { return (v < 0 ? "−$" : "$") + Math.abs(Math.round(v)).toLocaleString("en-US"); }
  function signed(v) { return (v >= 0 ? "+$" : "−$") + Math.abs(Math.round(v)).toLocaleString("en-US"); }
  function pct(v, d) { if (v === null || v === undefined) return "–"; return (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(d === undefined ? 1 : d) + "%"; }
  function cls(v) { return v === null || v === undefined || v === 0 ? "" : v > 0 ? "up" : "dn"; }
  function arrow(v) { return v > 0 ? "▲ " : v < 0 ? "▼ " : ""; }
  function set(id, text, c) { var e = $(id); e.textContent = text; if (c !== undefined) e.className = e.className.split(" ")[0] + (c ? " " + c : ""); }
  function cell(tr, text, c) { var td = document.createElement("td"); td.textContent = text; if (c) td.className = c; tr.appendChild(td); return td; }
  function renderPlans(s) {
    function h(tag, c, parent, text) { var n = document.createElement(tag); if (c) n.className = c; if (text != null) n.textContent = String(text); if (parent) parent.appendChild(n); return n; }
    var box = $("plan-cards"); box.textContent = "";
    if (!s.positions.length) h("p", "empty", box, "No open positions right now. When Midas buys, the plan for each one appears here.");
    s.positions.forEach(function (p) {
      var pl = p.plan, c = h("article", "plan", box), hd = h("h4", "", c);
      h("span", "", hd, p.qty + " × " + p.label);
      h("span", p.pnl_pct == null ? "" : p.pnl_pct >= 0 ? "up" : "dn", hd, p.pnl_pct == null ? "–" : (p.pnl_pct >= 0 ? "▲ +" : "▼ ") + p.pnl_pct.toFixed(0) + "%");
      if (!pl) { h("p", "", c, "The plan for this position is not available right now."); return; }
      h("div", "k", c, "WHY IT BOUGHT"); h("p", "", c, pl.why);
      h("div", "k", c, "THE GOAL"); h("p", "", c, pl.goal);
      h("div", "k", c, "WHERE IT STANDS");
      h("p", "", c, "Bought " + (p.opened || "") + " at $" + p.paid.toFixed(2) + ", now " + (p.now == null ? "no quote" : "$" + p.now.toFixed(2))
        + (pl.peak_pct != null ? "; best so far " + (pl.peak_pct >= 0 ? "+" : "") + pl.peak_pct.toFixed(0) + "% ($" + pl.peak.toFixed(2) + ")" : "")
        + (pl.signal_now_pct != null ? "; the stock's 12-month trend is now " + (pl.signal_now_pct >= 0 ? "+" : "") + pl.signal_now_pct.toFixed(0) + "%" : "") + ".");
      h("div", "k", c, "WHEN IT SELLS · whichever comes first");
      var ul = h("ul", "", c);
      (pl.rules || []).forEach(function (r) {
        var li = h("li", "", ul), left = h("div", "", li); h("b", "", left, r.name.toUpperCase());
        h("span", "rst " + r.state, left, r.state === "n/a" ? "N/A" : r.state.toUpperCase());
        h("span", "", li, r.text);
      });
    });
    var sold = $("sold-list"); sold.textContent = "";
    var sales = (s.trades || []).filter(function (t) { return t.side === "sell"; }).slice(0, 10);
    if (!sales.length) h("li", "empty", sold, "No sales yet. Each sale will say which rule sold it and what it made or lost.");
    sales.forEach(function (t) {
      var li = h("li", "", sold), win = (t.pnl || 0) >= 0;
      h("span", "wl " + (win ? "up" : "dn"), li, win ? "WIN" : "LOSS");
      h("span", "", li, t.when + " · sold " + t.qty + " × " + t.label + " at $" + (+t.px).toFixed(2) + " · "
        + (win ? "+" : "−") + "$" + Math.abs(Math.round(t.pnl || 0)).toLocaleString("en-US")
        + (t.pnl_pct != null ? " (" + (t.pnl_pct >= 0 ? "+" : "") + t.pnl_pct.toFixed(0) + "%)" : "") + " · why: " + t.reason);
    });
  }
  function span(parent, text, c) { var s = document.createElement("span"); s.textContent = text; if (c) s.className = c; parent.appendChild(s); return s; }
  function empty(tb, text, cols) { var tr = tb.insertRow(); var td = cell(tr, text, "empty"); td.colSpan = cols; }
  function facts(dl, rows) { dl.textContent = ""; rows.forEach(function (r) { var dt = document.createElement("dt"); dt.textContent = r[0]; dl.appendChild(dt);
    var dd = document.createElement("dd"); dd.textContent = r[1]; if (r[2]) dd.className = r[2]; dl.appendChild(dd); }); }
  var NS = "http://www.w3.org/2000/svg";
  function el(name, attrs, parent) { var e = document.createElementNS(NS, name); for (var k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; }
  function ticks(lo, hi, n) { var span = (hi - lo) || 1, raw = span / n, mag = Math.pow(10, Math.floor(Math.log10(raw))), steps = [1, 2, 2.5, 5, 10], step = mag;
    for (var i = 0; i < steps.length; i++) if (steps[i] * mag >= raw) { step = steps[i] * mag; break; }
    var out = [], v = Math.floor(lo / step) * step; while (v <= hi + step * 0.999) { out.push(+v.toFixed(6)); v += step; } return out; }
  function kfmt(v) { var a = Math.abs(v); return (v < 0 ? "−" : "") + "$" + (a >= 1000 ? (a / 1000).toFixed(a % 1000 ? 1 : 0).replace(/\.0$/, "") + "K" : Math.round(a)); }

  function lineChart(box, series, labels, fmt) {
    box.textContent = "";
    var W = 520, H = 220, L = 50, R = 72, T = 10, B = 24, pw = W - L - R, ph = H - T - B;
    var all = []; series.forEach(function (s) { s.values.forEach(function (v) { if (v !== null) all.push(v); }); });
    if (all.length < 2) { var p = document.createElement("p"); p.className = "empty"; p.textContent = "Not enough points yet."; box.appendChild(p); return; }
    var tk = ticks(Math.min.apply(null, all), Math.max.apply(null, all), 4), lo = tk[0], hi = tk[tk.length - 1];
    var n = labels.length, x = function (i) { return L + pw * (n < 2 ? 0 : i / (n - 1)); }, y = function (v) { return T + ph * (1 - (v - lo) / ((hi - lo) || 1)); };
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img" }, box);
    tk.forEach(function (t) { el("line", { "class": t === 0 ? "zero" : "gridline", x1: L, x2: L + pw, y1: y(t), y2: y(t) }, svg);
      el("text", { "class": "tick", x: L - 6, y: y(t) + 4, "text-anchor": "end" }, svg).textContent = fmt(t, true); });
    var every = Math.max(1, Math.ceil(n / 6));
    labels.forEach(function (lab, i) { if (i % every === 0 || i === n - 1) el("text", { "class": "tick", x: x(i), y: H - 5, "text-anchor": "middle" }, svg).textContent = lab; });
    series.forEach(function (s) {
      var d = "", started = false;
      s.values.forEach(function (v, i) { if (v === null) return; d += (started ? "L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1); started = true; });
      if (s.area && started) el("path", { "class": "area", d: d + "L" + x(n - 1).toFixed(1) + "," + y(lo) + "L" + x(0) + "," + y(lo) + "Z" }, svg);
      el("path", { "class": s.cls, d: d }, svg);
      var li = s.values.length - 1; while (li >= 0 && s.values[li] === null) li--;
      if (li >= 0) { el("circle", { "class": "enddot", cx: x(li), cy: y(s.values[li]), r: 4.5, fill: s.color }, svg);
        el("text", { "class": "endlabel", x: x(li) + 9, y: y(s.values[li]) + 4 }, svg).textContent = fmt(s.values[li]); }
    });
  }

  function salesChart(box, sales) {
    box.textContent = "";
    if (!sales.length) { var p = document.createElement("p"); p.className = "empty"; p.textContent = "No sales yet."; box.appendChild(p); return; }
    var W = 520, H = 190, L = 50, R = 8, T = 8, B = 22, pw = W - L - R, ph = H - T - B;
    var vals = sales.map(function (t) { return t.pnl; });
    var tk = ticks(Math.min(0, Math.min.apply(null, vals)), Math.max(0, Math.max.apply(null, vals)), 4), lo = tk[0], hi = tk[tk.length - 1];
    var y = function (v) { return T + ph * (1 - (v - lo) / ((hi - lo) || 1)); };
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Profit or loss of each sale" }, box);
    tk.forEach(function (t) { el("line", { "class": t === 0 ? "zero" : "gridline", x1: L, x2: L + pw, y1: y(t), y2: y(t) }, svg);
      el("text", { "class": "tick", x: L - 6, y: y(t) + 4, "text-anchor": "end" }, svg).textContent = kfmt(t); });
    var slot = pw / sales.length, bw = Math.max(2, Math.min(28, slot * 0.72));
    sales.forEach(function (t, i) {
      var cx = L + slot * (i + 0.5), top = y(Math.max(0, t.pnl)), h = Math.max(1, Math.abs(y(t.pnl) - y(0)));
      var r = el("rect", { "class": t.pnl >= 0 ? "barw" : "barl", x: (cx - bw / 2).toFixed(1), y: top.toFixed(1), width: bw.toFixed(1), height: h.toFixed(1) }, svg);
      el("title", {}, r).textContent = t.when + "  " + t.label + "  " + signed(t.pnl) + " (" + pct(t.pnl_pct, 0) + ")  " + t.reason;
    });
    el("text", { "class": "tick", x: L, y: H - 4 }, svg).textContent = sales[0].when.split(" ").slice(0, 2).join(" ");
    el("text", { "class": "tick", x: L + pw, y: H - 4, "text-anchor": "end" }, svg).textContent = sales[sales.length - 1].when.split(" ").slice(0, 2).join(" ");
  }

  function splitBar(box, a, b, la, lb) {
    box.textContent = "";
    var tot = a + b; if (!tot) { span(box, "No sales yet", "").style.color = "var(--muted)"; return; }
    var w = document.createElement("div"); w.className = "w"; w.style.flex = String(a); w.textContent = a ? la : ""; box.appendChild(w);
    var l = document.createElement("div"); l.className = "l"; l.style.flex = String(b); l.textContent = b ? lb : ""; box.appendChild(l);
  }

  function movesChart(box, m) {
    box.textContent = "";
    if (!m.length) { var p0 = document.createElement("p"); p0.className = "empty"; p0.textContent = "Waiting for prices."; box.appendChild(p0); return; }
    var rows = m.slice().sort(function (a, b) { return b.chg_pct - a.chg_pct; });
    var RH = 20, W = 520, L = 58, R = 58, T = 6, B = 22, H = T + B + RH * rows.length, pw = W - L - R;
    var vals = rows.map(function (r) { return r.chg_pct; });
    var tk = ticks(Math.min(0, Math.min.apply(null, vals)), Math.max(0, Math.max.apply(null, vals)), 4), lo = tk[0], hi = tk[tk.length - 1];
    var x = function (v) { return L + pw * (v - lo) / ((hi - lo) || 1); };
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Each stock's change today, biggest rise first" }, box);
    tk.forEach(function (t) { el("line", { "class": t === 0 ? "zero" : "gridline", x1: x(t), x2: x(t), y1: T, y2: H - B }, svg);
      el("text", { "class": "tick", x: x(t), y: H - 5, "text-anchor": "middle" }, svg).textContent = pct(t, Math.abs(hi - lo) < 4 ? 1 : 0); });
    rows.forEach(function (r, i) {
      var cy = T + RH * i + RH / 2, x0 = x(0), x1 = x(r.chg_pct), bh = RH - 6;
      el("text", { "class": "symtext", x: L - 8, y: cy + 5, "text-anchor": "end" }, svg).textContent = r.symbol;
      var g = el("g", {}, svg);
      el("rect", { x: L, y: cy - RH / 2, width: pw, height: RH, fill: "transparent" }, g);   // hover target: the whole row
      el("rect", { "class": r.chg_pct >= 0 ? "barw" : "barl", x: Math.min(x0, x1).toFixed(1), y: (cy - bh / 2).toFixed(1),
        width: Math.max(1, Math.abs(x1 - x0)).toFixed(1), height: bh, rx: 2 }, g);
      var tx = r.chg_pct >= 0 ? Math.max(x0, x1) + 5 : Math.min(x0, x1) - 5;
      el("text", { "class": "valtext", x: tx.toFixed(1), y: cy + 5, "text-anchor": r.chg_pct >= 0 ? "start" : "end" }, svg).textContent = arrow(r.chg_pct) + pct(r.chg_pct, 2);
      el("title", {}, g).textContent = r.symbol + "  $" + r.px.toFixed(2) + "  today " + pct(r.chg_pct, 2) + "  5 days " + pct(r.r5_pct) +
        (r.mom_pct !== null && r.mom_pct !== undefined ? "  12-1 momentum " + pct(r.mom_pct) : "");
    });
  }

  function renderMarket(m) {
    movesChart($("chart-moves"), m);
    var up = m.filter(function (r) { return r.chg_pct > 0; }).length;
    if (m.length) $("mkt-sub").textContent = up + " of " + m.length + " up today";
    var tb = $("mkt-table"); tb.textContent = "";
    if (!m.length) { var tr0 = document.createElement("tr"); cell(tr0, "Waiting for prices.", "empty").colSpan = 7; tb.appendChild(tr0); return; }
    m.forEach(function (r) {
      var tr = document.createElement("tr");
      cell(tr, r.symbol); cell(tr, "$" + r.px.toFixed(2), "n");
      cell(tr, arrow(r.chg_pct) + pct(r.chg_pct, 2), "n " + cls(r.chg_pct)); cell(tr, pct(r.r5_pct), "n " + cls(r.r5_pct));
      cell(tr, r.mom_pct === null || r.mom_pct === undefined ? "–" : pct(r.mom_pct), "n " + cls(r.mom_pct));
      cell(tr, r.above_trend ? "above 20-day" : "below 20-day", "mut");
      cell(tr, r.earnings ? new Date(r.earnings + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "–", r.earnings ? "" : "mut");
      tb.appendChild(tr);
    });
  }

  function renderNews(news, events) {
    var ev = $("events"); ev.textContent = "";
    if (!events.length) { var e0 = document.createElement("li"); e0.className = "mut"; e0.textContent = "Nothing scheduled in the next 3 weeks."; ev.appendChild(e0); }
    events.forEach(function (e) {
      var li = document.createElement("li"), t = document.createElement("time");
      t.textContent = new Date(e.date + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" }).toUpperCase();
      li.appendChild(t);
      var c = document.createElement("span"); c.className = "chip"; c.textContent = ({ fomc: "FED", cpi: "CPI", jobs: "JOBS", earnings: "EARNINGS" })[e.kind] || "EVENT"; li.appendChild(c);
      li.appendChild(document.createTextNode(e.what + (e.time ? " · " + e.time : "")));
      if (e.tentative) { var tn = document.createElement("span"); tn.className = "tent"; tn.textContent = "(date tentative)"; li.appendChild(tn); }
      ev.appendChild(li);
    });
    var ul = $("news"); ul.textContent = "";
    if (!news.length) { var n0 = document.createElement("li"); n0.className = "mut"; n0.textContent = "No headlines in the last two days."; ul.appendChild(n0); return; }
    news.forEach(function (n) {
      var li = document.createElement("li"), t = document.createElement("time"), d = new Date(n.time);
      t.textContent = isNaN(d) ? "" : d.toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).toUpperCase();
      li.appendChild(t);
      (n.symbols || []).forEach(function (sym) { var c = document.createElement("span"); c.className = "chip"; c.textContent = sym; li.appendChild(c); });
      var h;
      if (n.url && n.url.indexOf("https://") === 0) { h = document.createElement("a"); h.href = n.url; h.target = "_blank"; h.rel = "noopener noreferrer"; }
      else h = document.createElement("span");
      h.textContent = n.headline; li.appendChild(h);
      if (n.source) { var src = document.createElement("span"); src.className = "src"; src.textContent = n.source; li.appendChild(src); }
      ul.appendChild(li);
    });
  }

  function renderTape(m) {
    var tape = $("tape"); tape.textContent = "";
    if (!m || !m.length) { span(tape, "No prices yet", "tk"); return; }
    for (var rep = 0; rep < 2; rep++) m.forEach(function (q) {
      var s = span(tape, "", "tk"); var b = document.createElement("b"); b.textContent = q.symbol; s.appendChild(b);
      span(s, q.px.toFixed(2) + " "); span(s, arrow(q.chg_pct) + pct(q.chg_pct, 2), cls(q.chg_pct));
      span(s, "  5D " + pct(q.r5_pct), "mut");
    });
  }

  function renderBlotter() {
    var s = last; if (!s) return;
    var tb = $("blotter"); tb.textContent = "";
    var rows = (s.trades || []).filter(function (t) {
      if (und && t.und !== und) return false;
      if (filt === "buy" || filt === "sell") return t.side === filt;
      if (filt === "win" || filt === "loss") return t.side === "sell" && t.result === filt;
      return true;
    });
    if (!rows.length) { empty(tb, "Nothing matches this filter.", 12); return; }
    var day = null;
    rows.forEach(function (t) {
      if (t.day !== day) {
        day = t.day;
        var same = (s.trades || []).filter(function (r) { return r.day === day; });  // the whole day, whatever the filter
        var real = same.reduce(function (a, r) { return a + (r.pnl || 0); }, 0), sold = same.filter(function (r) { return r.side === "sell"; }).length;
        var hr = tb.insertRow(); hr.className = "dayrow";
        var td = cell(hr, new Date(day + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" }).toUpperCase() +
          "  ·  " + same.length + (same.length === 1 ? " FILL" : " FILLS") + (sold ? "  ·  REALIZED " + signed(real) : ""));
        td.colSpan = 12;
      }
      var tr = tb.insertRow(); if (t.side === "sell") tr.className = t.result;
      cell(tr, t.when); cell(tr, t.side.toUpperCase(), "side " + t.side); cell(tr, t.label); cell(tr, t.engine, "eng");
      cell(tr, t.qty, "n"); cell(tr, "$" + t.px.toFixed(2), "n"); cell(tr, money(t.notional), "n");
      var why = cell(tr, t.reason, "why"); why.title = t.reason;
      if (t.side === "sell") {
        cell(tr, t.held || "–", "n"); cell(tr, signed(t.pnl), "n " + cls(t.pnl)); cell(tr, pct(t.pnl_pct, 0), "n " + cls(t.pnl_pct));
        var rc = document.createElement("td"); span(rc, t.result === "win" ? "▲ WIN" : t.result === "loss" ? "▼ LOSS" : "EVEN", "tag " + t.result); tr.appendChild(rc);
      } else {
        cell(tr, ""); cell(tr, ""); cell(tr, "");
        var oc = document.createElement("td"); span(oc, "BOUGHT", "tag open"); tr.appendChild(oc);
      }
    });
  }

  function render(s) {
    if (!s || s.waiting) return;
    last = s;
    var a = s.account, sl = s.sleeve, st = s.stats || {};
    set("k-acct", money(a.value)); set("k-acct-s", pct(a.return_pct) + " since the start", "");
    set("k-today", a.today_pct === null ? "–" : arrow(a.today_pct) + pct(a.today_pct, 2), cls(a.today_pct));
    set("k-today-s", "vs the last official close");
    set("k-lead", a.lead_pts === null ? "–" : (a.lead_pts >= 0 ? "+" : "−") + Math.abs(a.lead_pts).toFixed(1) + " PTS", cls(a.lead_pts));
    set("k-lead-s", a.spy_return_pct === null ? "" : "SPY " + pct(a.spy_return_pct, 2) + " since Run 2 began");
    set("k-pnl", signed(sl.profit), cls(sl.profit)); set("k-pnl-s", "account " + money(sl.value) + " on " + money(sl.capital));
    set("k-real", signed(sl.realized || 0), cls(sl.realized)); set("k-real-s", (st.sales || 0) + " sales, " + (st.buys || 0) + " buys");
    set("k-unrl", signed(sl.unrealized || 0), cls(sl.unrealized)); set("k-unrl-s", s.positions.length + " open, " + money(sl.cash) + " cash");
    set("k-wr", st.win_rate === null || st.win_rate === undefined ? "–" : st.win_rate.toFixed(0) + "%");
    set("k-wr-s", "of sales; whole trades " + (st.trade_win_rate === null || st.trade_win_rate === undefined ? "–" : st.trade_win_rate.toFixed(0) + "%"));
    var moods = { bear: "FALLING", bull: "RISING", mixed: "MIXED" };
    var ev = s.evidence || {};
    set("k-mood", (ev.closed_trades || 0) + " / " + (ev.target || 1000).toLocaleString("en-US"));
    set("k-mood-s", (ev.days || 0) + " day" + (ev.days === 1 ? "" : "s") + " · " + (ev.sharpe == null
      ? "Sharpe after " + (ev.min_days || 20) + " days"
      : "Sharpe " + ev.sharpe + " vs SPY " + ev.spy_sharpe + " · IR " + ev.info_ratio));
    var played = (s.daily || []).filter(function (r) { return r.date !== "start"; });
    var lastDay = played.length ? played[played.length - 1].date : "";
    var asDay = s.as_of.slice(0, 10), wd = new Date(asDay + "T12:00:00").getDay();  // as_of is in market time
    var tradedToday = asDay > lastDay && wd > 0 && wd < 6 && (s.market_open || s.as_of.slice(11, 16) >= "09:30");
    set("hud-day", "DAY " + (played.length + (tradedToday ? 1 : 0)));
    scene(s, played.length + (tradedToday ? 1 : 0));
    set("hud-w", st.wins || 0); set("hud-l", st.losses || 0); set("hud-p", signed(sl.profit), cls(sl.profit));
    renderTape(s.market);
    renderMarket(s.market || []); renderNews(s.news || [], s.events || []);

    var lk = s.lock, exposure = s.positions.reduce(function (t, p) { return t + (p.value || 0); }, 0);
    var rk = s.risk || {};
    if (rk.net_pct !== undefined) {
      var lim = rk.limits || {}, pc = function (x) { return (x > 0 ? "+" : "") + x.toFixed(1) + "%"; };
      facts($("risk"), [
        ["BRAKE", rk.brake ? rk.brake_text.toUpperCase() : "none", rk.brake ? "warn" : ""],
        ["HIGH", rk.hwm ? money(rk.hwm) : "-"],
        ["FROM THE HIGH", pc(rk.drawdown_pct), rk.drawdown_pct < 0 ? "dn" : ""],
        ["NET EXPOSURE", pc(rk.net_pct) + " / " + lim.net_pct + "%"],
        ["GROSS EXPOSURE", rk.gross_pct.toFixed(1) + "% / " + lim.gross_pct + "%"],
        ["OPTIONS HELD", rk.premium_pct.toFixed(1) + "% / " + lim.premium_pct + "%"],
        ["SPY +5% / -5%", pc(rk.spy_up5_pct) + " / " + pc(rk.spy_down5_pct)],
        ["ONE STOCK 15%", pc(rk.worst_single_pct) + " / -" + lim.stress_single_pct + "%"],
        ["NEXT BET", money(rk.bet_dollars) + (rk.size_mult < 1 ? " (x" + rk.size_mult + ")" : ""), rk.size_mult < 1 ? "warn" : ""],
        ["RISK READ", rk.read_mult < 1 ? "x" + rk.read_mult + (/200-day/.test(rk.read_why) ? " below 200-day" : " volatile") : "normal", rk.read_mult < 1 ? "warn" : ""],
        ["LOSING STREAK", rk.streak_halved ? "bets halved" : "no"]]);
      var u = Math.min(100, rk.closest_used_pct || 0);
      $("lock-fill").style.width = u.toFixed(1) + "%"; $("lock-fill").style.background = u > 90 ? "var(--warn)" : "";
      set("lock-name", "closest limit: " + (rk.closest_limit || "none"));
      $("lock-cap").textContent = u.toFixed(0) + "% used";
    } else if (lk.enabled && lk.floor) {
      var cushion = a.value - lk.floor, allowed = Math.max(0, lk.multiplier * cushion), used = allowed ? exposure / allowed * 100 : 100;
      facts($("risk"), [["FLOOR", money(lk.floor)], ["ACCOUNT", money(a.value)], ["CUSHION", signed(cushion), cls(cushion)],
        ["OPTIONS HELD", money(exposure)], ["ALLOWED", money(allowed)], ["ROOM FOR NEW", money(lk.room || 0), lk.room > 0 ? "" : "warn"],
        ]);
      $("lock-fill").style.width = Math.min(100, used).toFixed(1) + "%"; $("lock-fill").style.background = used > 90 ? "var(--warn)" : "";
      $("lock-cap").textContent = used.toFixed(0) + "% of allowed";
    } else { facts($("risk"), [["LEAD LOCK", "off"], ["OPTIONS HELD", money(exposure)]]); }
    var sg = $("signals"); sg.textContent = "";
    if (!s.signals.length) span(sg, "None", "mut");
    s.signals.forEach(function (x) { var t = span(sg, "", "sig"); var b = document.createElement("b"); b.textContent = x.symbol; t.appendChild(b);
      span(t, " " + x.kind.toUpperCase() + " ", x.kind === "put" ? "dn" : "up"); span(t, x.strength_pct.toFixed(1) + "%"); });

    var daily = s.daily || [];
    lineChart($("chart-daily"), [
      { cls: "lineacc", color: "var(--acc)", values: daily.map(function (r) { return r.account_pct; }) },
      { cls: "linespy", color: "var(--spy)", values: daily.map(function (r) { return r.spy_pct; }) }
    ], daily.map(function (r) { return r.date === "start" ? "Start" : new Date(r.date + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }); }),
      function (v, axis) { return axis ? v + "%" : pct(v); });
    var intra = s.intraday || [];
    lineChart($("chart-intraday"), [{ cls: "lineacc", color: "var(--acc)", area: true, values: intra.map(function (p) { return p.account; }) }],
      intra.map(function (p) { return p.t; }), function (v, axis) { return axis ? "$" + Math.round(v / 1000) + "K" : money(v); });

    try { renderPlans(s); } catch (e) { /* explanations only: never stop the page */ }
    var tb = $("positions"); tb.textContent = "";
    var tc = 0, tv = 0, tu = 0;
    if (!s.positions.length) empty(tb, "No open positions.", 11);
    s.positions.forEach(function (p) {
      var tr = tb.insertRow(); if (p.upnl !== null && p.upnl !== undefined) tr.className = p.upnl >= 0 ? "win" : "loss";
      cell(tr, p.label); cell(tr, p.engine, "eng"); cell(tr, p.qty, "n"); cell(tr, p.opened || "–");
      cell(tr, p.dte, "n" + (p.dte <= 4 ? " warn" : "")); cell(tr, "$" + p.paid.toFixed(2), "n"); cell(tr, p.now === null ? "–" : "$" + p.now.toFixed(2), "n");
      cell(tr, money(p.cost), "n"); cell(tr, p.value === null ? "–" : money(p.value), "n");
      cell(tr, p.upnl === null || p.upnl === undefined ? "–" : arrow(p.upnl) + signed(p.upnl), "n " + cls(p.upnl));
      cell(tr, pct(p.pnl_pct, 0), "n " + cls(p.pnl_pct));
      tc += p.cost || 0; tv += p.value || 0; tu += p.upnl || 0;
    });
    if (s.positions.length) { var tt = tb.insertRow(); tt.className = "total"; cell(tt, "TOTAL"); cell(tt, ""); cell(tt, ""); cell(tt, ""); cell(tt, ""); cell(tt, ""); cell(tt, "");
      cell(tt, money(tc), "n"); cell(tt, money(tv), "n"); cell(tt, arrow(tu) + signed(tu), "n " + cls(tu)); cell(tt, tc ? pct((tv / tc - 1) * 100, 0) : "–", "n " + cls(tu)); }
    $("pos-sub").textContent = s.positions.length + (s.positions.length === 1 ? " position · " : " positions · ") + money(tv) + " at market";

    set("w-n", st.wins || 0); set("l-n", st.losses || 0);
    set("w-rate", st.win_rate === null || st.win_rate === undefined ? "–" : st.win_rate.toFixed(0) + "%");
    splitBar($("split-n"), st.wins || 0, st.losses || 0, (st.wins || 0) + " W", (st.losses || 0) + " L");
    splitBar($("split-d"), st.gross_win || 0, -(st.gross_loss || 0), signed(st.gross_win || 0), signed(st.gross_loss || 0));
    $("cnt-cap").textContent = (st.sales || 0) + " sales"; $("usd-cap").textContent = "net " + signed(st.realized || 0);
    var bw = st.best, ww = st.worst, sk = st.streak || {};
    facts($("wl-facts"), [
      ["AVERAGE WIN", st.avg_win === null ? "–" : signed(st.avg_win) + "  (" + pct(st.avg_win_pct, 0) + ")", "up"],
      ["AVERAGE LOSS", st.avg_loss === null ? "–" : signed(st.avg_loss) + "  (" + pct(st.avg_loss_pct, 0) + ")", "dn"],
      ["WHOLE TRADES", st.trades_closed ? st.trades_won + " of " + st.trades_closed + " made money (" + st.trade_win_rate.toFixed(0) + "%)" : "–"],
      ["PROFIT FACTOR", st.profit_factor ? st.profit_factor.toFixed(2) + "  ($ won per $1 lost)" : "–"],
      ["BEST SALE", bw ? bw.label + "  " + signed(bw.pnl) + "  " + bw.when : "–", "up"],
      ["WORST SALE", ww ? ww.label + "  " + signed(ww.pnl) + "  " + ww.when : "–", "dn"],
      ["CURRENT STREAK", sk.n ? sk.n + (sk.result === "win" ? " WIN" : " LOSS") + (sk.n > 1 ? (sk.result === "win" ? "S" : "ES") : "") + " IN A ROW" : "–", sk.result === "win" ? "up" : sk.result === "loss" ? "dn" : ""],
      ["TURNOVER", money(st.bought || 0) + " bought, " + money(st.sold || 0) + " sold"]
    ]);
    var sales = (s.trades || []).filter(function (t) { return t.side === "sell"; }).reverse();
    salesChart($("chart-sales"), sales);

    var bt = $("by-ticker"); bt.textContent = "";
    var tick = st.by_ticker || [], mx = tick.reduce(function (m, g) { return Math.max(m, Math.abs(g.pnl)); }, 0) || 1;
    if (!tick.length) { var e0 = document.createElement("p"); e0.className = "empty"; e0.textContent = "No sales yet."; bt.appendChild(e0); }
    tick.forEach(function (g) {
      var r = document.createElement("div"); r.className = "drow"; bt.appendChild(r);
      span(r, g.name, "nm");
      var tr = document.createElement("div"); tr.className = "track"; r.appendChild(tr);
      var left = document.createElement("div"), right = document.createElement("div"); tr.appendChild(left); tr.appendChild(right);
      var bar = document.createElement("div"); bar.className = g.pnl < 0 ? "neg" : "pos"; bar.style.width = (Math.abs(g.pnl) / mx * 100).toFixed(1) + "%";
      (g.pnl < 0 ? left : right).appendChild(bar);
      span(r, signed(g.pnl), "n " + cls(g.pnl)); span(r, g.wins + "W " + g.losses + "L", "rec");
    });
    function groupTable(id, rows, withRate) {
      var t = $(id); t.textContent = "";
      if (!rows.length) { empty(t, "No sales yet.", withRate ? 6 : 5); return; }
      rows.forEach(function (g) { var tr = t.insertRow(); cell(tr, g.name); cell(tr, g.sales, "n"); cell(tr, g.wins, "n up"); cell(tr, g.losses, "n dn");
        if (withRate) cell(tr, (g.wins + g.losses ? Math.round(g.wins / (g.wins + g.losses) * 100) : 0) + "%", "n");
        cell(tr, signed(g.pnl), "n " + cls(g.pnl)); });
    }
    groupTable("by-engine", st.by_engine || [], true); groupTable("by-reason", st.by_reason || [], false);

    var sel = $("f-und"), names = {}; (s.trades || []).forEach(function (t) { names[t.und] = 1; });
    var want = [""].concat(Object.keys(names).sort());
    if (sel.options.length !== want.length) { sel.textContent = ""; want.forEach(function (n) { var o = document.createElement("option"); o.value = n; o.textContent = n || "ALL"; sel.appendChild(o); }); sel.value = und; }
    $("blt-sub").textContent = (st.buys || 0) + " buys · " + (st.sales || 0) + " sells · " + (st.wins || 0) + " wins · " + (st.losses || 0) + " losses";
    renderBlotter();

    $("logtext").textContent = (s.log || []).slice().reverse().join("\n") || "Nothing yet.";
    $("foot").textContent = "Data as of " + s.as_of_text + ". Practice money on Alpaca. Run 2 is research: can a rules-based options bot beat SPY consistently, on a risk-adjusted basis, over months? Every trade is a data point toward the answer. Refreshes every 15 seconds; nothing on this page can place a trade.";
    status();
  }

  Array.prototype.forEach.call(document.querySelectorAll(".seg button"), function (b) {
    b.addEventListener("click", function () { filt = b.getAttribute("data-f");
      Array.prototype.forEach.call(document.querySelectorAll(".seg button"), function (x) { x.setAttribute("aria-pressed", String(x === b)); });
      renderBlotter(); });
  });
  $("f-und").addEventListener("change", function () { und = this.value; renderBlotter(); });

  function status() {
    var dot = $("statusdot"), text = $("statustext");
    if (!last) return;
    var age = (Date.now() - new Date(last.as_of).getTime()) / 1000;
    if (!last.market_open) { dot.className = "dot"; text.textContent = "MARKET CLOSED · " + ago(age); }
    else if (age < 150) { dot.className = "dot live"; text.textContent = "LIVE · " + ago(age); }
    else { dot.className = "dot stale"; text.textContent = "DELAYED · " + ago(age); }
  }
  function ago(s) { s = Math.max(0, Math.round(s)); return s < 60 ? s + "s ago" : s < 3600 ? Math.round(s / 60) + "m ago" : Math.round(s / 3600) + "h ago"; }
  function clock() { try { $("clock").textContent = new Date().toLocaleTimeString("en-US", { timeZone: "America/New_York", hour12: false }) + " ET"; } catch (e) {} }

  function poll() {
    fetch(API + "/api/state", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (s) { $("fallback").hidden = true; render(s); })
      .catch(function () { $("statusdot").className = "dot stale"; $("statustext").textContent = "CANNOT REACH THE BOT · RETRYING";
        if (FALLBACK) $("fallback").hidden = false; });
  }
  // The runner in the scene: a pixel bison, two leg frames. Drawn once, from these maps.
  var BODY = ["........#####.......", ".......#######......", "......#########.h...", ".....##########oh...",
    "..#############ooo..", ".##############oeoo.", "#.#############oooo.", "..############.ooo..", "..###########...o..."];
  var LEGS = [["..##.##...##.##.....", "..##.##...##.##.....", "..#...#...#...#....."],
              ["...##.##.##.##......", "...#..#...#..#......", "..#....#.#....#....."]];
  function drawHero() {
    var svg = $("hero"), paint = { "#": "#CFB87C", o: "#8f7d4a", e: "#000", h: "#f3ecd9" };
    if (!svg) return;
    function frame(rows, top, c) { var g = el("g", c ? { "class": c } : {}, svg);
      rows.forEach(function (r, y) { for (var x = 0; x < r.length; x++) if (paint[r[x]]) el("rect", { x: x, y: y + top, width: 1, height: 1, fill: paint[r[x]] }, g); }); }
    frame(BODY, 0); frame(LEGS[0], 9, "fa"); frame(LEGS[1], 9, "fb");
  }
  drawHero();

  // ---- the race, signposts and easter eggs ------------------------------------------------
  // The bison is Midas; the grey ghost bull is SPY. The gap between them is the live
  // "vs SPY" figure. Signposts count Run 2's days and data points; upcoming events are
  // hurdles the runners jump. Decoration only: every entry point is fenced, so missing or
  // odd data can never stop the rest of the page.
  var STAGE = { el: document.querySelector(".stage"), hero: document.querySelector(".hero"), ghost: $("ghost"),
    reduce: !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches),
    data: null, live: [], turn: 0 };
  function drawSprite(svg, paint) {
    if (!svg) return;
    function frame(rows, top, c) { var g = el("g", c ? { "class": c } : {}, svg);
      rows.forEach(function (r, y) { for (var x = 0; x < r.length; x++) if (paint[r[x]]) el("rect", { x: x, y: y + top, width: 1, height: 1, fill: paint[r[x]] }, g); }); }
    frame(BODY, 0); frame(LEGS[0], 9, "fa"); frame(LEGS[1], 9, "fb");
  }
  var ORB = ["#3f9aa0", "#c8922a", "#c0402e"];
  function drawCameo(level) {
    var svg = $("cameo"); if (!svg) return; svg.textContent = "";
    // a 9 x 7 Dionysus: white hair and beard, green eyeshade, maroon robe, an orb beside him
    var map = ["..www....", ".gggg....", ".wssw....", ".wwww..o.", "rrwwrr.O.", "rrrrrr.b.", "rrrrrr..."],
      paint = { w: "#d9d4c8", g: "#3f6b4a", s: "#b88a66", r: "#5a2433", o: ORB[level] || ORB[0], O: ORB[level] || ORB[0], b: "#8f7d4a" };
    map.forEach(function (row, y) { for (var x = 0; x < row.length; x++) if (paint[row[x]]) el("rect", { x: x, y: y, width: 1, height: 1, fill: paint[row[x]] }, svg); });
  }
  function jump(runner) {
    if (!runner || STAGE.reduce || runner.hidden) return;
    runner.classList.remove("jump"); void runner.offsetWidth; runner.classList.add("jump");
    setTimeout(function () { runner.classList.remove("jump"); }, 700);
  }
  function eventLabel(e) {
    var d = new Date(e.date + "T12:00:00"), when = isNaN(d) ? e.date : d.toLocaleDateString("en-US", { month: "short", day: "numeric" }).toUpperCase();
    var what = e.kind === "fomc" ? "FED" : e.kind === "cpi" ? "CPI" : e.kind === "jobs" ? "JOBS REPORT"
      : String(e.what || "EVENT").replace(/ earnings.*/i, " EARNINGS").toUpperCase();
    return what + " · " + when;
  }
  function scene(s, day) {
    try {
      var a = s.account || {}, ev = s.evidence || {}, rk = s.risk || {}, today = String(s.as_of || "").slice(0, 10);
      var lead = typeof a.lead_pts === "number" && isFinite(a.lead_pts) ? a.lead_pts : null;
      var soon = (s.events || []).filter(function (e) {
        if (!e || !e.date || e.date < today) return false;
        return (new Date(e.date + "T12:00:00") - new Date(today + "T12:00:00")) / 864e5 <= 7; });
      var used = +rk.closest_used_pct || 0, level = rk.brake >= 2 || used > 100.5 ? 2 : rk.brake === 1 || used >= 80 ? 1 : 0;
      STAGE.data = { lead: lead, day: day || 0, points: +ev.closed_trades || 0, target: +ev.target || 1000, events: soon };
      var tag = $("hero-tag");
      if (lead === null) {
        STAGE.ghost.hidden = true; STAGE.hero.style.left = "14%"; tag.textContent = "MIDAS";
      } else {
        STAGE.ghost.hidden = false; STAGE.ghost.style.left = "30%";
        STAGE.hero.style.left = Math.max(6, Math.min(60, 30 + lead * 4)) + "%";
        tag.textContent = "MIDAS " + (lead >= 0 ? "+" : "") + lead.toFixed(1);
      }
      if (STAGE.level !== level) { STAGE.level = level; drawCameo(level); }
    } catch (e) { /* the scene is decoration: never let it stop the page */ }
  }
  function spawn(text, kind) {
    if (!STAGE.el || STAGE.live.length >= 2) return;
    var n = document.createElement("div"); n.className = kind; n.textContent = text;
    n.addEventListener("animationend", function () { n.remove(); STAGE.live = STAGE.live.filter(function (x) { return x !== n; }); });
    STAGE.el.appendChild(n); STAGE.live.push(n);
  }
  function nextSign() {
    try {
      var d = STAGE.data; if (!d || document.hidden || STAGE.reduce) return;
      var msgs = [["RUN 2 · DAY " + d.day, "sign"], ["DATA " + d.points + " / " + d.target.toLocaleString("en-US"), "sign"]];
      if (d.lead !== null) msgs.push(["VS SPY " + (d.lead >= 0 ? "+" : "") + d.lead.toFixed(1) + " PTS", "sign"]);
      d.events.forEach(function (e) { msgs.push([eventLabel(e), "hurdle"]); });
      var m = msgs[STAGE.turn++ % msgs.length]; spawn(m[0], m[1]);
    } catch (e) {}
  }
  function watchHurdles() {   // a runner jumps when a hurdle reaches it
    try {
      STAGE.live.forEach(function (h) {
        if (h.className !== "hurdle") return;
        var r = h.getBoundingClientRect();
        [STAGE.hero, STAGE.ghost].forEach(function (runner, i) {
          if (!runner || runner.hidden || h["j" + i]) return;
          var q = runner.getBoundingClientRect();
          if (r.left < q.right - q.width * 0.35 && r.right > q.left) { h["j" + i] = true; jump(runner); }
        });
      });
    } catch (e) {}
    requestAnimationFrame(watchHurdles);
  }
  // Easter eggs: click the bison to make it jump; the Konami code gives it the Midas touch.
  var KONAMI = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"], typed = 0;
  try {
    drawSprite($("ghost-svg"), { "#": "#A2A4A3", o: "#6e7072", e: "#000", h: "#e4e4e4" });
    STAGE.level = -1; drawCameo(0);
    STAGE.hero.addEventListener("click", function () { jump(STAGE.hero); });
    document.addEventListener("keydown", function (e) {
      typed = e.key === KONAMI[typed] ? typed + 1 : e.key === KONAMI[0] ? 1 : 0;
      if (typed === KONAMI.length) {
        typed = 0; STAGE.hero.classList.add("gold"); spawn("MIDAS TOUCH!", "sign gold"); jump(STAGE.hero);
        setTimeout(function () { STAGE.hero.classList.remove("gold"); }, 15000);
      }
    });
    if (!STAGE.reduce) { setInterval(nextSign, 7000); requestAnimationFrame(watchHurdles); }
  } catch (e) {}
  poll(); clock(); setInterval(poll, 15000); setInterval(function () { status(); clock(); }, 1000);
})();
</script></body></html>
"""


# ---- /dionysus: the AI trader's desk -------------------------------------------------
# The dashboard's look, made for someone who has never seen the project: who is who,
# how a pick becomes a trade, what happened today in plain sentences, and his record.
# Everything the model wrote is set with textContent, never as HTML.
DESK_URL = "/api/dionysus/desk"    # the inbox; the GitHub copy of the page prefixes the bot's address
DESK_PAGE = PAGE.split("</style>", 1)[0].replace("<title>Midas Live</title>", "<title>Dionysus Desk</title>", 1) + r"""
.logo.ai { background:var(--buy); }
.lede { color:var(--ink); font-size:21px; margin:0; max-width:1100px; line-height:1.3; }
.lede b { color:var(--gold); font-weight:400; } .lede i { color:var(--buy); font-style:normal; }
.steps { display:grid; gap:12px; grid-template-columns:repeat(4, minmax(0, 1fr)); counter-reset:step; }
@media (max-width: 900px) { .steps { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
@media (max-width: 520px) { .steps { grid-template-columns:minmax(0, 1fr); } }
.step { background:#11100d; padding:10px 10px 9px; box-shadow:0 0 0 2px var(--frame); }
.step .when { color:var(--gold); font:8.5px/1.6 var(--px); }
.step .what { color:var(--ink); font-size:19px; margin-top:4px; line-height:1.2; }
.step .what i { color:var(--buy); font-style:normal; }
.kpis.k5 { grid-template-columns:repeat(5, minmax(0, 1fr)); }
@media (max-width: 1100px) { .kpis.k5 { grid-template-columns:repeat(3, minmax(0, 1fr)); } }
@media (max-width: 560px) { .kpis.k5 { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
.kv.sm { font-size:12px; line-height:2.2; }
.notes { max-height:760px; overflow:auto; }
.note { border-left:4px solid var(--frame); background:#11100d; padding:7px 10px 8px; margin:0 0 10px; }
.note.latest { border-left-color:var(--buy); background:#0f1618; }
.note time { display:block; color:var(--gold); font:8.5px/1.6 var(--px); margin-bottom:4px; }
.note p { margin:0; font-size:20px; line-height:1.25; white-space:pre-wrap; word-break:break-word; }
.card { background:#11100d; box-shadow:0 0 0 2px var(--frame); padding:10px; margin:0 0 12px; }
.card .top-line { display:flex; flex-wrap:wrap; align-items:baseline; gap:4px 12px; }
.card .sym { font:13px/1.4 var(--px); color:var(--ink); }
.card .dir { color:var(--ink2); font-size:19px; }
.dots { color:var(--gold); letter-spacing:2px; font-size:19px; margin-left:auto; white-space:nowrap; }
.verdict { margin-top:8px; display:flex; gap:10px; align-items:flex-start; }
.verdict .st { flex:none; }
.verdict p { margin:0; color:var(--ink2); font-size:19px; line-height:1.2; }
.why { margin:6px 0 0; color:var(--muted); font-size:18px; white-space:normal; max-width:none; }
.st { font:8px/1 var(--px); padding:5px 6px; border:2px solid var(--frame); white-space:nowrap; display:inline-block; }
.st.bought { color:var(--buy); border-color:#2d5466; } .st.wait { color:var(--warn); border-color:#6b5a1d; }
.st.no { color:var(--muted); }
.vs { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); gap:12px; }
.side-card { background:#11100d; box-shadow:0 0 0 2px var(--frame); padding:10px; }
.side-card h4 { margin:0 0 8px; font:9px/1.5 var(--px); color:var(--gold); } .side-card.ai h4 { color:var(--buy); }
.side-card .big { font-size:18px; } .side-card .lbl { text-align:left; margin:2px 0 10px; }
.explain { color:var(--muted); font-size:17px; margin:10px 0 0; }
.prose { white-space:pre-wrap; word-break:break-word; font-size:19px; color:var(--ink2); margin:0; }
ul.plain { margin:0; padding-left:20px; } ul.plain li { margin:0 0 7px; color:var(--ink2); }
.gloss { display:grid; grid-template-columns:auto 1fr; gap:6px 14px; margin:0; }
.gloss dt { color:var(--gold); font:8.5px/1.8 var(--px); } .gloss dd { margin:0; color:var(--ink2); font-size:19px; }
details summary { cursor:pointer; color:var(--gold); font:9px/1.6 var(--px); }
details[open] summary { margin-bottom:10px; }
/* the booth: Dionysus as an old trader, drawn in code as pixel art */
.booth-row { display:grid; gap:16px; grid-template-columns:minmax(0, 1fr); }
@media (min-width: 960px) { .booth-row { grid-template-columns:minmax(0, 1.35fr) minmax(0, 1fr); } }
.stagebox { position:relative; background:#1d1a16; box-shadow:0 0 0 3px #3b3830; }
.stagebox canvas { display:block; width:100%; height:auto; image-rendering:pixelated; }
.closed-sign { position:absolute; left:50%; top:12%; transform:translateX(-50%) rotate(-3deg); background:#4a3a28; color:#e6dcc3;
  font:16px/1 "Special Elite", ui-monospace, monospace; padding:6px 12px; box-shadow:0 0 0 2px #2a2118; white-space:nowrap; }
.speech { margin-top:12px; background:#14120f; color:#e6dcc3; font-size:21px; line-height:1.2; padding:8px 11px; min-height:56px;
  box-shadow:0 0 0 2px var(--gold2); }
.speech b { color:var(--gold); font-weight:400; }
.slip { position:relative; background:#d8ccb0; color:#2b2620; font:14px/1.55 "Special Elite", ui-monospace, monospace;
  padding:12px 14px; margin:0 0 16px; box-shadow:3px 3px 0 var(--gold2); }
.slip h4 { font:14px/1.3 "Special Elite", ui-monospace, monospace; margin:0 0 6px; padding:0 46% 6px 0; min-height:40px; border-bottom:1px dashed #8f7d4a; color:#2b2620; }
.slip .r { display:flex; gap:10px; } .slip .r span:first-child { min-width:96px; flex:none; color:#5f5442; }
.slip .dots { color:#6b5530; font-size:15px; margin:0; letter-spacing:1px; }
.stamp { position:absolute; right:10px; top:6px; border:3px solid currentColor; padding:3px 9px; font:17px/1.1 "Special Elite", ui-monospace, monospace;
  transform:rotate(-8deg); text-align:center; opacity:.85; max-width:44%; pointer-events:none; }
.stamp small { display:block; font-size:11px; }
.stamp.ok { color:#3f6b34; } .stamp.no { color:#8f2a22; } .stamp.wait { color:#6b6252; } .stamp.ign { color:#7a6a50; }
.stamp.slam { animation:slam .35s ease-out; }
@keyframes slam { 0% { opacity:0; scale:1.8; } 100% { opacity:.85; scale:1; } }
@media (prefers-reduced-motion: reduce) { .stamp.slam { animation:none; } }
@media (max-width: 560px) { .slip h4 { padding-right:0; min-height:0; }
  .stamp { position:static; display:inline-block; margin:8px 0 2px; max-width:none; transform:rotate(-4deg); }
  .closed-sign { font-size:11px; padding:4px 8px; top:9%; } }
</style>
<link href="https://fonts.googleapis.com/css2?family=Special+Elite&display=swap" rel="stylesheet">
</head><body>
<header class="top">
  <span class="logo ai">DIONYSUS</span>
  <span class="cmd">THE RISK DESK <b>· WORKS WITH MIDAS</b></span>
  <nav class="fkeys" aria-label="Pages and sections">
    <a href="./"><b>1</b>MIDAS LIVE</a><a href="#today"><b>2</b>TODAY</a><a href="#notes"><b>3</b>NOTES</a><a href="#record"><b>4</b>RECORD</a><a href="#journal"><b>5</b>JOURNAL</a><a href="#rules"><b>6</b>RULES</a><a href="memory"><b>7</b>MEMORY</a><a href="about"><b>8</b>RESEARCH</a>
  </nav>
  <span class="status"><span class="dot" id="statusdot"></span><span id="statustext">CONNECTING</span><span id="clock"></span></span>
</header>
<main>
  <div class="booth-row">
    <section class="panel" id="booth" aria-labelledby="booth-h"><div class="ph" id="booth-h">AT THE DESK <span class="sub" id="booth-sub"></span></div>
      <div class="pb">
        <div class="stagebox"><canvas id="booth-cv" width="160" height="100" role="img" aria-label="Dionysus, an old trader with a long grey beard, pondering a glowing orb at his risk desk"></canvas>
          <div class="closed-sign" id="booth-sign" hidden>CLOSED · OPENS 9:30 ET</div></div>
        <div class="speech"><b>DIONYSUS:</b> <span id="booth-line">…</span></div>
        <p class="explain">The chalkboard reads N for net market exposure, G for gross (both as % of the account) and H for the distance from the account's high. The orb, the lamp and the stamp turn green, amber or red with the tightest limit; the gauge shows how much of it is used. He raises a red flag when a limit is broken or a brake is on, and dozes when the market is closed or his Mac mini goes quiet. The clock shows Eastern time.</p>
      </div></section>
    <section class="panel" id="today"><div class="ph">HIS PICKS <span class="sub" id="today-sub">scored, never traded</span></div>
      <div class="pb" id="today-body"><p class="empty">Loading…</p></div></section>
  </div>

  <p class="lede"><i>Dionysus</i> is Midas's risk officer: an AI model running on the team's Mac mini. He watches
    <b>Midas</b>'s book and says plainly where the risk is. He never trades: Midas, the bot, places every order under
    fixed limits. This page shows his notes, his practice picks, and how the model itself is running.</p>

  <section class="panel" id="engine" aria-labelledby="engine-h"><div class="ph" id="engine-h">HIS MACHINE AND MODEL <span class="sub" id="engine-sub">from the Mac mini's latest check-in</span></div>
    <div class="pb">
      <div class="kpis k5" aria-label="The model and its machine">
        <div class="kpi"><div class="kl">MODEL</div><div class="kv sm" id="e-model">–</div><div class="ks" id="e-model-s"></div></div>
        <div class="kpi"><div class="kl">SIZE</div><div class="kv sm" id="e-size">–</div><div class="ks" id="e-size-s"></div></div>
        <div class="kpi"><div class="kl">MACHINE</div><div class="kv sm" id="e-mach">–</div><div class="ks" id="e-mach-s"></div></div>
        <div class="kpi"><div class="kl">SPEED</div><div class="kv sm" id="e-speed">–</div><div class="ks" id="e-speed-s"></div></div>
        <div class="kpi"><div class="kl">LAST CHECK-IN</div><div class="kv sm" id="e-beat">–</div><div class="ks" id="e-beat-s"></div></div>
      </div>
      <div class="row r2" style="margin-top:14px">
        <div><h3 style="margin-top:0">SPEED OF EACH MODEL CALL <span class="mut" style="letter-spacing:0">tokens a second, last 3 days</span></h3>
          <div id="chart-speed"><p class="empty">No model calls recorded yet.</p></div></div>
        <div><h3 style="margin-top:0">WHAT HIS CALLS WERE FOR <span class="mut" style="letter-spacing:0">last 3 days</span></h3>
          <div id="chart-tasks"><p class="empty">No model calls recorded yet.</p></div></div>
      </div>
      <h3>CHECK-INS, LAST 24 HOURS <span class="mut" id="beats-sub" style="letter-spacing:0"></span></h3>
      <div id="chart-beats"><p class="empty">No check-ins recorded since Midas last restarted.</p></div>
      <dl class="kvlist" id="e-facts" style="margin-top:12px"></dl>
      <p style="margin:10px 0 0"><a href="memory">Browse his memory database →</a></p>
      <p class="explain">A token is about three-quarters of a word. The model runs entirely on the Mac mini, with no cloud service and no cost.
        Each call's prompt is never sent anywhere; only its timing and size are shown here.</p>
    </div>
  </section>

  <section class="panel" aria-labelledby="how-h"><div class="ph" id="how-h">HOW HE WORKS</div>
    <div class="pb"><div class="steps">
      <div class="step"><div class="when">1 · EVERY 30 MINUTES</div><div class="what"><i>Dionysus</i> reads Midas's live book and its risk numbers and writes a desk note.</div></div>
      <div class="step"><div class="when">2 · EACH EVENING</div><div class="what">He writes his diary as risk officer and picks up to 3 trades. They are scored, never traded.</div></div>
      <div class="step"><div class="when">3 · EACH NIGHT</div><div class="what">Everything goes into his memory. He writes lessons that are read back to him next time.</div></div>
      <div class="step"><div class="when">4 · NEXT (PHASE 4)</div><div class="what">Reduce-only risk flags that <b>Midas</b> checks itself, logged only for the first 2 weeks.</div></div>
    </div></div>
  </section>

  <div class="kpis k5" id="tiles" aria-label="Right now">
    <div class="kpi"><div class="kl">MARKET</div><div class="kv" id="t-mkt">…</div><div class="ks" id="t-mkt-s"></div></div>
    <div class="kpi"><div class="kl">LAST NOTE</div><div class="kv" id="t-note">…</div><div class="ks" id="t-note-s"></div></div>
    <div class="kpi"><div class="kl">TODAY'S PICKS</div><div class="kv" id="t-picks">…</div><div class="ks" id="t-picks-s"></div></div>
    <div class="kpi"><div class="kl">PICKS RIGHT</div><div class="kv" id="t-rec">…</div><div class="ks" id="t-rec-s"></div></div>
    <div class="kpi"><div class="kl">HIS TRADES' PROFIT</div><div class="kv" id="t-pnl">…</div><div class="ks" id="t-pnl-s"></div></div>
  </div>

  <div class="row r2">
    <section class="panel" id="notes"><div class="ph">LIVE NOTES FROM THE DESK <span class="sub">every 30 min while the market is open</span></div>
      <div class="pb notes" id="notes-body"><p class="empty">Loading…</p></div></section>
    <section class="panel" id="record"><div class="ph">HIS RECORD VS MIDAS'S RULES <span class="sub">is he adding anything?</span></div>
      <div class="pb" id="record-body"><p class="empty">Loading…</p></div></section>
  </div>

  <div class="row r2">
    <section class="panel" id="rules"><div class="ph">MIDAS'S SETTINGS HE HAS CHANGED <span class="sub">one at a time, inside hard limits</span></div>
      <div class="pb" id="rules-body"><p class="empty">Loading…</p></div></section>
    <section class="panel" id="journal"><div class="ph">HIS DIARY <span class="sub" id="diary-sub"></span></div>
      <div class="pb" id="diary-body"><p class="empty">Loading…</p></div></section>
  </div>
  <section class="panel"><div class="ph">LESSONS HE HAS WRITTEN FOR HIMSELF <span class="sub">read back before every pick</span></div>
      <div class="pb" id="self-body"><p class="empty">Loading…</p></div></section>

  <section class="panel"><div class="pb"><details><summary>WHAT THE WORDS MEAN</summary><dl class="gloss">
    <dt>CALL / PUT</dt><dd>A call is a bet a stock rises; a put is a bet it falls. The most a bet can lose is what was paid for it.</dd>
    <dt>CONVICTION</dt><dd>How sure Dionysus is about a practice pick, from 1 to 5. In Run 2 his picks are scored only; they never trade.</dd>
    <dt>MAIN BET</dt><dd>Midas's main kind of trade: an option about 45 days from expiry, sold with 21 days left.</dd>
    <dt>THE ACCOUNT</dt><dd>Run 2's $100,000 paper account, which Midas trades on its own.</dd>
    <dt>BRAKE</dt><dd>Measured from the account's high: at -10% new bets are halved, at -15% they stop, at -25% Midas sells everything.</dd>
    <dt>RIGHT AFTER 1 DAY</dt><dd>A pick counts as right if the stock moved its way by the next day's close, whether or not it was traded.</dd>
  </dl></details></div></section>
  <p class="foot" id="foot">The page checks for news every minute; a new note can take up to 5 minutes to appear.</p>
</main>
<!--CONFIG-->
<script>
// Dionysus, the old trader, in his booth. 160x100 pixel canvas. Original pixel art drawn in code.
window.Booth = (function () {
  var W = 160, H = 100;
  function hash(a, b) { var s = Math.sin(a * 127.1 + b * 311.7) * 43758.5453; return s - Math.floor(s); }
  var FONT = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111", "3": "111001111001111",
    "4": "101101111001001", "5": "111100111001111", "6": "111100111101111", "7": "111001001001001",
    "8": "111101111101111", "9": "111101111001111", "+": "000010111010000", "-": "000000111000000",
    ".": "000000000000010", "D": "110101101101110", "I": "111010010010111", "O": "111101101101111",
    "N": "110101101101101", "Y": "101101010010010", "S": "111100111001111", "U": "101101101101111", " ": "000000000000000",
    "G": "111100101101111", "H": "101101111101101", "E": "111100111100111", "T": "111010010010010", "R": "110101110101101",
    "A": "010101111101101", "K": "101101110101101", "L": "100100100100111", "X": "101101010101101"
  };
  function make(cv) {
    var x = cv.getContext("2d");
    function R(c, a, b, w, h) { x.fillStyle = c; x.fillRect(a, b, w || 1, h || 1); }
    function text(s, tx, ty, c) { for (var i = 0; i < s.length; i++) { var f = FONT[s[i]] || FONT[" "]; for (var k = 0; k < 15; k++) if (f[k] === "1") R(c, tx + i * 4 + (k % 3), ty + Math.floor(k / 3)); } }
    // ticker tape glyph columns
    var tape = [], k = 0, grp = 0;
    while (tape.length < 300) {
      var n = 3 + Math.floor(hash(++k, 1) * 3);
      for (var l = 0; l < n; l++) { for (var c = 0; c < 3; c++) tape.push({ m: (Math.floor(hash(++k, 2) * 31) | 17), c: "#CFB87C" }); tape.push(null); }
      tape.push(null); var up = hash(++k, 3) > 0.5; grp++;
      tape.push({ a: up ? 1 : -1, o: 0, i: grp }, { a: up ? 1 : -1, o: 1, i: grp }, { a: up ? 1 : -1, o: 2, i: grp }, null);
      for (var d = 0; d < 4; d++) { for (var c2 = 0; c2 < 2; c2++) tape.push({ m: (Math.floor(hash(++k, 4) * 31) | 10), c: "#A2A4A3" }); tape.push(null); }
      for (var s = 0; s < 6; s++) tape.push(null);
    }
    var books = [];
    [[20, 46, 46], [20, 46, 56], [20, 46, 66], [104, 142, 66]].forEach(function (r, ri) {
      var cols = ["#5a2433", "#3f5a3f", "#43465a", "#8f7d4a", "#6b5a40", "#4a3a28", "#5e4b6b"], bx = r[0];
      while (bx < r[1] - 2) { var w = 2 + Math.floor(hash(bx, ri) * 2), h = 6 + Math.floor(hash(bx, ri + 9) * 3);
        books.push([bx, r[2] + 9 - h, w, h, cols[Math.floor(hash(bx * 3, ri) * cols.length)]]); bx += w + (hash(bx, 77) > 0.85 ? 1 : 0); }
    });
    var motes = []; for (var m = 0; m < 9; m++) motes.push([hash(m, 5) * 50 + 4, hash(m, 6) * 26 + 70, hash(m, 7)]);

    function head(cx, cy, mood, blink, t) {
      var dn = mood === "alarmed" || mood === "watchful", shut = blink || mood === "closed" || mood === "dozing";
      var look = mood === "calm" || mood === "watchful" ? 1 : 0;   // gazing down at the orb
      // long wild hair behind, falling to the shoulders
      for (var y = 28; y < 64; y++) for (var side = -1; side <= 1; side += 2) {
        var w0 = 4 + Math.floor((y - 28) / 8);
        for (var i = 0; i < w0; i++) { var hx = cx + side * (13 + i - 1), v = hash(hx, Math.floor(y / 3));
          if (hash(hx, y) < 0.85) R(v < 0.3 ? "#5c5850" : v < 0.7 ? "#8e897d" : "#bdb6a6", hx, y); }
      }
      // face
      for (var yy = cy - 16; yy <= cy + 16; yy++) {
        var hw = Math.round(13 * Math.sqrt(Math.max(0, 1 - Math.pow((yy - cy) / 16.5, 2))));
        for (var xx = cx - hw; xx <= cx + hw; xx++) {
          var c = "#b88a66";
          if (xx < cx - hw * 0.5) c = "#d2a882"; else if (xx < cx - hw * 0.3 && (xx + yy) % 2) c = "#d2a882";
          if (xx > cx + hw * 0.45) c = "#9a6e50"; if (xx > cx + hw * 0.75) c = "#7c5540";
          R(c, xx, yy);
        }
      }
      // ears
      R("#b88a66", cx - 14, cy - 2, 2, 7); R("#7c5540", cx - 13, cy - 1, 1, 4); R("#9a6e50", cx + 13, cy - 2, 2, 7); R("#6e4a35", cx + 13, cy - 1, 1, 4);
      // forehead wrinkles and age spots
      [[-7, -11, 6], [3, -11, 5], [-5, -9, 4], [2, -9, 6]].forEach(function (w) { R("#9a6e50", cx + w[0], cy + w[1], w[2], 1); });
      R("#8a5e42", cx + 8, cy - 8); R("#8a5e42", cx - 9, cy - 6); R("#8a5e42", cx + 10, cy + 3);
      // eyeshade: band, translucent brim, shadow on the brow
      R("#2a4634", cx - 13, cy - 13, 27, 3); R("#3b5f45", cx - 13, cy - 13, 27, 1);
      for (var bx = -17; bx <= 17; bx++) { R(Math.abs(bx) > 14 ? "#3f6b4a" : "#4f7f58", cx + bx, cy - 10); R("#3a6345", cx + bx, cy - 9); }
      R("#78a882", cx - 15, cy - 10, 12, 1);
      for (var sx = -12; sx <= 12; sx++) { R((sx + cy) % 2 ? "#7c5540" : "#8a6048", cx + sx, cy - 8); R("#9a6e50", cx + sx, cy - 7); }
      // vine wreath around the crown, grapes at the temples
      for (var lw = -14; lw <= 14; lw++) { var ly = cy - 15 - Math.round(Math.cos(lw / 14 * 1.3) * 3);
        R(lw % 3 === 0 ? "#6b8a4a" : "#4c6b3c", cx + lw, ly, 1, 2); if (lw % 4 === 0) { R("#7fa05a", cx + lw - 1, ly - 1, 2, 1); R("#3a5230", cx + lw, ly + 2); } }
      [[-16, -8], [-17, -6], [-15, -5], [-16, -3], [-15, -1], [15, -8], [16, -6], [14, -5], [15, -3]].forEach(function (p, i) {
        R(i % 2 ? "#4b2c5a" : "#6a4280", cx + p[0], cy + p[1], 2, 2); R("#9a78b0", cx + p[0], cy + p[1]); });
      R("#4c6b3c", cx - 17, cy - 10, 3, 2); R("#4c6b3c", cx + 15, cy - 10, 3, 2);
      // wild brows
      var furrow = dn ? 1 : 0;
      for (var b = 0; b < 7; b++) {
        var lyb = cy - 5 + (b > 3 ? furrow : 0), ryb = cy - 5 + (b < 3 ? furrow : 0);
        R(b % 2 ? "#e4dfd3" : "#bdb6a6", cx - 9 + b, lyb); R("#a8a191", cx - 9 + b, lyb + 1);
        R(b % 2 ? "#e4dfd3" : "#bdb6a6", cx + 3 + b, ryb); R("#a8a191", cx + 3 + b, ryb + 1);
      }
      R("#e4dfd3", cx - 10, cy - 7); R("#e4dfd3", cx - 8, cy - 6 ); R("#e4dfd3", cx + 9, cy - 7); R("#e4dfd3", cx + 10, cy - 6);
      // eyes: deep set, looking over the glasses
      if (shut) { R("#4a3226", cx - 8, cy - 2, 4, 1); R("#4a3226", cx + 4, cy - 2, 4, 1); }
      else {
        R("#5a3e2c", cx - 8, cy - 3, 4, 1); R("#5a3e2c", cx + 4, cy - 3, 4, 1);
        R("#e8dec8", cx - 8, cy - 2, 4, 1); R("#e8dec8", cx + 4, cy - 2, 4, 1);
        R("#3a2a1e", cx - 7 + look, cy - 2, 2, 1); R("#3a2a1e", cx + 5 + look, cy - 2, 2, 1); R("#fff", cx - 7 + look, cy - 2); R("#fff", cx + 5 + look, cy - 2);
      }
      R("#8a5e42", cx - 9, cy - 1, 5, 1); R("#9a6e50", cx - 8, cy, 4, 1); R("#7c5540", cx + 3, cy - 1, 5, 1); R("#8a5e42", cx + 4, cy, 4, 1);
      // crow's feet
      R("#8a5e42", cx - 11, cy - 3); R("#8a5e42", cx - 12, cy - 2); R("#8a5e42", cx - 11, cy - 1); R("#8a5e42", cx - 12, cy);
      R("#6e4a35", cx + 9, cy - 3); R("#6e4a35", cx + 10, cy - 2); R("#6e4a35", cx + 9, cy - 1); R("#6e4a35", cx + 10, cy);
      // nose: long bridge, red bulbous tip
      R("#d2a882", cx - 1, cy - 3, 1, 6); R("#b88a66", cx, cy - 3, 1, 6); R("#8a5e42", cx + 1, cy - 2, 1, 6);
      R("#b8705a", cx - 3, cy + 3, 7, 4); R("#d88f75", cx - 2, cy + 3, 2, 1); R("#9a5442", cx + 2, cy + 4, 2, 3); R("#7a3e30", cx - 2, cy + 6); R("#7a3e30", cx + 2, cy + 6);
      // ruddy cheeks and stubble
      [[-11, 3], [-10, 4], [-12, 4], [9, 3], [10, 4], [8, 4]].forEach(function (p) { R("#c27a62", cx + p[0], cy + p[1]); });
      for (var sy = 2; sy < 9; sy++) for (var sxx = -13; sxx <= 13; sxx++) { if (Math.abs(sxx) < 5 && sy < 7) continue; if (hash(cx + sxx, sy) < 0.35) R(hash(sxx, sy * 3) < 0.5 ? "#6f6a60" : "#8e897d", cx + sxx, cy + sy); }
      // half-moon glasses riding low on the nose
      R("#CFB87C", cx - 9, cy + 2, 7, 1); R("#CFB87C", cx + 3, cy + 2, 7, 1); R("#8f7d4a", cx - 9, cy + 3); R("#8f7d4a", cx - 3, cy + 3);
      R("#8f7d4a", cx + 3, cy + 3); R("#8f7d4a", cx + 9, cy + 3); R("#8f7d4a", cx - 8, cy + 4, 5, 1); R("#8f7d4a", cx + 4, cy + 4, 5, 1);
      R("#CFB87C", cx - 2, cy + 1, 5, 1); R("#CFB87C", cx - 13, cy + 1, 4, 1); R("#8f7d4a", cx + 10, cy + 1, 4, 1); R("#f3ead2", cx - 8, cy + 3); R("#f3ead2", cx + 4, cy + 3);
      return dn;
    }

    function beard(cx, top, mood, t) {
      var sway = Math.round(Math.sin(t / 18));
      for (var y = top; y <= top + 44; y++) {
        var d = y - top, hw = d < 6 ? 13 + d * 0.6 : d < 18 ? 16.6 + (d - 6) * 0.2 : 19 - (d - 18) * 0.55;
        var jl = Math.floor(hash(y, 11) * 3) - 1, jr = Math.floor(hash(y, 12) * 3) - 1, off = d > 30 ? sway : 0;
        for (var xx = Math.round(cx - hw) + jl; xx <= Math.round(cx + hw) + jr; xx++) {
          if (d < 6 && Math.abs(xx - cx) < 5) continue; // mouth area
          // long wavy strands: each column keeps its colour for several rows, with a slight drift
          var sxx = xx + Math.round(Math.sin(y / 5 + xx * 0.7) * 0.8);
          var s = hash(sxx, Math.floor((y + hash(sxx, 7) * 9) / 7)), c;
          c = s < 0.1 ? "#46423b" : s < 0.38 ? "#7f796d" : s < 0.84 ? "#b3ac9c" : "#e2ddd0";
          if (xx < cx - hw * 0.55 && s > 0.38) c = s < 0.84 ? "#c6bfae" : "#ece8dd";
          if (xx > cx + hw * 0.5) c = s < 0.38 ? "#46423b" : s < 0.84 ? "#6f6a60" : "#9e988a";
          R(c, xx + off, y);
        }
        // stray whiskers off the edges
        if (hash(y, 21) < 0.35) R("#b3ac9c", Math.round(cx - hw) + jl - 1 - (hash(y, 22) < 0.4 ? 1 : 0), y);
        if (hash(y, 23) < 0.35) R("#8e897d", Math.round(cx + hw) + jr + 1 + (hash(y, 24) < 0.4 ? 1 : 0), y);
      }
      // ragged tips hanging over the counter
      for (var tp = -6; tp <= 6; tp += 2) { var len = 2 + Math.floor(hash(tp, 31) * 5); for (var q = 0; q < len; q++) R(q % 2 ? "#b3ac9c" : "#e2ddd0", cx + tp + sway + (q > 2 ? Math.sign(tp) : 0), top + 45 + q); }
      // chin under the lip
      for (var cy2 = top + 7; cy2 < top + 10; cy2++) for (var cx2 = cx - 4; cx2 <= cx + 4; cx2++) { var s2 = hash(cx2, cy2); R(s2 < 0.3 ? "#5c5850" : s2 < 0.7 ? "#9e988a" : "#d2ccbe", cx2, cy2); }
      // heavy drooping moustache
      for (var mx = -10; mx <= 10; mx++) {
        var my = top + 1 + Math.floor(Math.abs(mx) / 4), hgt = 3 + (Math.abs(mx) > 6 ? 2 : 0);
        for (var mh = 0; mh < hgt; mh++) { var s3 = hash(mx + 50, mh + Math.floor(mx / 2)); R(s3 < 0.25 ? "#77716a" : s3 < 0.7 ? "#d2ccbe" : "#ece8dd", cx + mx, my + mh); }
      }
      R("#3e3a34", cx - 1, top + 1, 2, 2);
      // mouth
      var my2 = top + 6;
      R("#3a2a22", cx - 3, my2, 7, 1);
      if (mood === "calm") { R("#3a2a22", cx - 4, my2 - 1); R("#3a2a22", cx + 4, my2 - 1); R("#8a5a48", cx - 2, my2 + 1, 5, 1); }
      else if (mood === "alarmed") { R("#3a2a22", cx - 4, my2 + 1); R("#3a2a22", cx + 4, my2 + 1); }
      else R("#8a5a48", cx - 2, my2 + 1, 5, 1);
    }

    // the colours of risk: 0 inside every limit, 1 close to one, 2 over one (or a brake on)
    var GLOW = [["#1f5a5e", "#3f9aa0", "#9fe0d8"], ["#6a4a12", "#c8922a", "#ffe08a"], ["#5a1a14", "#c0402e", "#ffb0a0"]];
    function orb(ox, oy, level, t, dim) {
      var g = dim ? ["#26262c", "#3a3a46", "#6a6a80"] : GLOW[level] || GLOW[0], r = 6;
      if (!dim) { x.fillStyle = "rgba(" + (level === 2 ? "255,90,70" : level === 1 ? "255,200,90" : "120,220,210") + ",.13)";
        x.beginPath(); x.arc(ox + 0.5, oy + 0.5, r + 3, 0, Math.PI * 2); x.fill(); }
      for (var yy = -r; yy <= r; yy++) for (var xx = -r; xx <= r; xx++) {
        var d2 = xx * xx + yy * yy; if (d2 > r * r + 2) continue;
        var shade = (xx + yy) / (2 * r);           // lit from the banker's lamp, top left
        R(d2 > (r - 1) * (r - 1) + 1 ? g[0] : shade < -0.35 ? g[2] : shade < 0.25 ? g[1] : g[0], ox + xx, oy + yy);
      }
      // the mist inside, turning slowly while he ponders
      for (var i = 0; i < 4; i++) { var an = t / 9 + i * 1.57, rr = 2 + (i % 2);
        R(dim ? g[1] : g[2], ox + Math.round(Math.cos(an) * rr), oy + Math.round(Math.sin(an) * rr * 0.7)); }
      R("#ffffff", ox - 3, oy - 3); R("rgba(255,255,255,.6)", ox - 2, oy - 4);
      // brass stand
      R("#6b5530", ox - 4, oy + 6, 9, 2); R("#a88a4a", ox - 3, oy + 6, 7, 1); R("#6b5530", ox - 2, oy + 5, 5, 1);
    }
    function flag(fx, fy, t) {
      R("#8f7d4a", fx, fy, 1, 18);
      for (var fyy = 0; fyy < 6; fyy++) for (var fxx = 1; fxx < 11; fxx++) { var wave = Math.round(Math.sin(fxx / 2.5 + t / 3) * 0.8);
        R(fxx > 8 ? "#8f2a22" : "#c0402e", fx + fxx, fy + fyy + wave); }
    }
    function gauge(gx, gy, used, closed) {
      R("#3b2e22", gx - 7, gy - 7, 15, 8); R("#d8ccb0", gx - 6, gy - 6, 13, 6);
      R("#4f7a3a", gx - 6, gy - 1, 4, 1); R("#c8922a", gx - 1, gy - 6, 3, 1); R("#c0402e", gx + 4, gy - 1, 3, 1);
      var a = (-90 + Math.min(1.2, Math.max(0, (used || 0) / 100)) * 150) * Math.PI / 180;
      for (var i = 0; i < 6; i++) R(closed ? "#5f5442" : "#2b2620", gx + Math.round(Math.sin(a) * i), gy - Math.round(Math.cos(a) * i));
      R("#8f2a22", gx, gy);
    }
    function lamp(lx, ly, level, dim) {
      R("#2b2620", lx, ly, 8, 20); R("#3b3830", lx, ly, 8, 1);
      [["#c0402e", "#4a1c16", 2], ["#e0a83a", "#4a3a16", 1], ["#5fd068", "#1c3a20", 0]].forEach(function (c, i) {
        var on = !dim && level === c[2]; R(on ? c[0] : c[1], lx + 2, ly + 2 + i * 6, 4, 4);
        if (on) R("rgba(255,255,255,.7)", lx + 2, ly + 2 + i * 6); });
    }
    function hand(hx, hy, flip) {
      R("#b88a66", hx, hy, 6, 4); R("#d2a882", hx + (flip ? 3 : 0), hy, 3, 1); R("#9a6e50", hx, hy + 3, 6, 1);
      R("#7c5540", hx + 1, hy + 1); R("#7c5540", hx + 3, hy + 1); R("#7c5540", hx + 5, hy + 1); R("#CFB87C", hx + (flip ? 1 : 4), hy + 2);
    }

    function draw(mood, t, now, data) {
      data = data || {};
      var closed = mood === "closed", blink = (t % 52) < 2, breathe = (t >> 4) % 2;
      // back room
      R("#1d1a16", 0, 0, W, H);
      for (var p = 0; p < W; p += 7) { R("#191612", p, 10, 1, 80); for (var gy = 12; gy < 90; gy += 5) if (hash(p, gy) < 0.3) R("#221e19", p + 2 + Math.floor(hash(gy, p) * 3), gy, 2, 1); }
      // chalkboard
      R("#4a3a28", 20, 14, 38, 26); R("#26302a", 22, 16, 34, 22);
      for (var ch = 0; ch < 40; ch++) R("rgba(220,215,200,.06)", 22 + Math.floor(hash(ch, 1) * 34), 16 + Math.floor(hash(ch, 2) * 22), 2, 1);
      // N: net market exposure, G: gross, H: distance from the high (all % of the account)
      (data.chalk || [["N", "--", 0], ["G", "--", 0], ["H", "--", 0]]).slice(0, 3).forEach(function (cl, i) {
        var ink = ["#bfd9b0", "#e6c37a", "#d79a8e"][cl[2]] || "#d9d4c8";
        text(cl[0], 24, 18 + i * 7, "#d9d4c8"); text(String(cl[1]).slice(0, 5), 30, 18 + i * 7, ink); });
      R("#d9d4c8", 50, 37, 4, 1); R("#e8e2d2", 53, 37, 2, 1);
      // clock with the real Eastern time
      var cxk = 134, cyk = 22; for (var a = 0; a < 64; a++) { var an = a / 64 * Math.PI * 2; R("#8f7d4a", cxk + Math.round(Math.cos(an) * 8), cyk + Math.round(Math.sin(an) * 8)); }
      for (var ry = -7; ry <= 7; ry++) { var rw = Math.round(Math.sqrt(49 - ry * ry)); R("#d8ccb0", cxk - rw, cyk + ry, rw * 2 + 1, 1); }
      for (var hr = 0; hr < 12; hr++) { var ha = hr / 12 * Math.PI * 2; R("#5f5442", cxk + Math.round(Math.sin(ha) * 6), cyk - Math.round(Math.cos(ha) * 6)); }
      var hh = now.h % 12 + now.m / 60, mm = now.m;
      function arm(len, ang, col) { for (var i = 1; i <= len; i++) R(col, cxk + Math.round(Math.sin(ang) * i), cyk - Math.round(Math.cos(ang) * i)); }
      arm(4, hh / 12 * Math.PI * 2, "#2b2620"); arm(6, mm / 60 * Math.PI * 2, "#2b2620"); R("#8f2a22", cxk, cyk);
      // the risk lamp: green inside every limit, amber close to one, red over one or braking
      var level = data.level || 0;
      lamp(134, 33, level, closed || mood === "dozing");
      // shelves: ledgers, bottles, a cobweb
      [46, 56, 66].forEach(function (sy) { R("#3b3025", 18, sy + 9, 30, 1); }); R("#3b3025", 102, 75, 42, 1);
      books.forEach(function (b) { R(b[4], b[0], b[1], b[2], b[3]); R("rgba(255,255,255,.07)", b[0], b[1], 1, b[3]); R("rgba(0,0,0,.25)", b[0], b[1] + 2, b[2], 1); });
      // risk binders where the wine used to be
      [[125, "#2f4a5a"], [130, "#5a2433"], [135, "#3f5a3f"], [140, "#8f7d4a"]].forEach(function (bd) { R(bd[1], bd[0], 62, 4, 13); R("rgba(255,255,255,.12)", bd[0], 62, 1, 13); R("#d8ccb0", bd[0] + 1, 66, 2, 3); });
      for (var cw = 0; cw < 7; cw++) { R("rgba(200,200,190,.18)", 19 + cw, 13 + cw); R("rgba(200,200,190,.12)", 19 + cw * 2, 13); R("rgba(200,200,190,.12)", 19, 13 + cw * 2); }
      // ticker tape across the top
      R("#100f0c", 0, 0, W, 10); R("#3b3830", 0, 10, W, 1);
      for (var tc = 0; tc < W - 4; tc++) { var g = tape[(tc + (closed ? 0 : t)) % tape.length]; if (!g) continue;
        if (g.a) { var sg = data.signs && data.signs.length ? data.signs[g.i % data.signs.length] : g.a; var red = sg < 0, col = red ? "#9b3a2e" : "#4f7a3a", hgt = g.o === 1 ? 3 : 1; R(col, 2 + tc, red ? 3 : 7 - hgt, 1, hgt); }
        else for (var r = 0; r < 5; r++) if (g.m & (1 << r)) R(g.c, 2 + tc, 3 + r); }
      // the booth frame
      R("#3b3830", 14, 11, 132, 3); R("#4a463c", 14, 11, 132, 1); R("#3b3830", 14, 11, 3, 70); R("#3b3830", 143, 11, 3, 70);
      // robe, shoulders and folds
      var oy = breathe, cx = 80;
      for (var ry2 = 60; ry2 < 82; ry2++) { var hw3 = Math.round(20 + (ry2 - 60) * 1.5);
        for (var rx = cx - hw3; rx <= cx + hw3; rx++) { var cc = "#5a2433"; if (rx < cx - hw3 * 0.6) cc = "#6e3044"; if (rx > cx + hw3 * 0.5) cc = "#431a26";
          if ((rx - cx + 40) % 9 === 0 && ry2 > 66) cc = "#3f1822"; R(cc, rx, ry2 + oy); } }
      for (var tr = 0; tr < 20; tr++) { R(tr % 2 ? "#CFB87C" : "#8f7d4a", cx - 18 + Math.floor(tr / 3), 60 + tr + oy); R(tr % 2 ? "#8f7d4a" : "#CFB87C", cx + 18 - Math.floor(tr / 3), 60 + tr + oy); }
      R("#4a3a28", 104, 66 + oy, 6, 5); for (var st = 0; st < 6; st += 2) { R("#8f7d4a", 104 + st, 66 + oy); R("#8f7d4a", 104 + st, 70 + oy); }
      // head, beard
      var dn = head(cx, 40 + oy, mood, blink, t);
      beard(cx, 45 + oy, mood, t);
      if (mood === "alarmed") { var drip = (t >> 1) % 12; R("#9fc3d4", cx + 12, 31 + oy + Math.floor(drip / 3), 1, 2); R("#cfe3ea", cx + 12, 31 + oy + Math.floor(drip / 3)); }
      // counter
      R("#5e4a34", 0, 80, W, 11); for (var gx2 = 0; gx2 < W; gx2 += 3) if (hash(gx2, 3) < 0.6) R("#4e3c2a", gx2, 82 + Math.floor(hash(gx2, 4) * 7), 2 + Math.floor(hash(gx2, 5) * 4), 1);
      R("#7a6040", 0, 80, W, 1); R("#7a6040", 0, 90, W, 1); R("#3b2e22", 0, 91, W, 9); R("#33281d", 4, 93, 50, 5); R("#33281d", 106, 93, 50, 5);
      // brass nameplate
      R("#6b5530", 60, 92, 40, 7); R("#a88a4a", 61, 93, 38, 5); R("#c9a96a", 61, 93, 38, 1); text("DIONYSUS", 64, 93, "#4a3a20");
      // the trade slip, pencil hand, ink pad, coins
      R("rgba(0,0,0,.35)", 59, 83, 28, 8); R("#d8ccb0", 58, 82, 28, 8); for (var ln = 0; ln < 3; ln++) R("#a89c80", 60, 84 + ln * 2, 14 - ln * 3, 1);
      var sc = closed ? "#6b6252" : ["#3f6b34", "#a8802a", "#8f2a22"][level]; R(sc, 77, 83, 7, 1); R(sc, 77, 87, 7, 1); R(sc, 77, 83, 1, 5); R(sc, 83, 83, 1, 5); R(sc, 79, 85, 3, 1);
      R("#c9a227", 52, 79, 1, 5); R("#2b2620", 52, 84); hand(48, 80, false);
      // the gauge: how much of the tightest limit is used
      gauge(119, 88, data.used, closed);
      // the orb he ponders; it takes the colour of the risk
      orb(99, 72, level, closed || mood === "dozing" ? 0 : t, closed || mood === "dozing");
      // a red flag goes up when a limit is broken or a brake is on
      if (mood === "alarmed" && ((t >> 3) % 6 < 5)) { R("#5a2433", 106, 62 + oy, 8, 18); hand(106, 57 + oy, true); flag(111, 40 + oy, t); }
      else hand(106, 77, true);
      // banker's lamp
      R("#a88a4a", 6, 87, 16, 3); R("#c9a96a", 6, 87, 16, 1); R("#8f7d4a", 13, 70, 2, 17);
      R("#2f5a3a", 3, 64, 22, 6); R("#4f8a5a", 4, 64, 20, 1); R("#5f9a6a", 6, 65, 6, 1); R("#1f3f28", 3, 69, 22, 1); R(closed ? "#5a5040" : "#f0dca0", 5, 70, 18, 1);
      // ticker machine under a glass dome, tape spilling down the counter
      R("#6b5530", 124, 84, 22, 6); R("#a88a4a", 124, 84, 22, 1); R("#565A5C", 129, 74, 12, 10); R("#8e9092", 131, 76, 3, 3); R("#8e9092", 136, 76, 3, 3); R("#2b2620", 132, 77); R("#2b2620", 137, 77);
      for (var dr = 0; dr < 18; dr++) { var dw = Math.round(Math.sqrt(Math.max(0, 81 - Math.pow(dr - 9, 2) * (dr < 9 ? 1 : 0)))); R("rgba(200,220,230,.14)", 135 - dw, 66 + dr, 1, 1); R("rgba(200,220,230,.14)", 135 + dw, 66 + dr, 1, 1); }
      R("rgba(230,240,245,.35)", 130, 68, 1, 5);
      for (var tp2 = 0; tp2 < 16; tp2++) { var tyy = 84 + tp2, txx = 146 + Math.round(Math.sin((tp2 + t / 3) / 3) * 1.5); R("#e6dcc3", txx, tyy, 3, 1); if (((tp2 + (closed ? 0 : t)) % 4) === 0) R("#5f5442", txx + 1, tyy); }
      // lamp light and dust in it
      if (!closed) {
        x.fillStyle = "rgba(255,226,160," + (0.08 + (t % 41 === 0 ? 0.03 : 0)) + ")"; x.beginPath(); x.moveTo(4, 70); x.lineTo(24, 70); x.lineTo(70, 92); x.lineTo(0, 92); x.closePath(); x.fill();
        motes.forEach(function (mt, i) { var my = 72 + ((mt[1] - 70 + t * 0.15 * (0.5 + mt[2])) % 18), mx = mt[0] + Math.sin(t / 15 + i) * 2; R("rgba(255,240,200,.5)", Math.round(mx), Math.round(my)); });
      }
      if (closed) { x.fillStyle = "rgba(0,0,0,.42)"; x.fillRect(0, 0, W, H); }
      if (closed || mood === "dozing") {
        var z = (t >> 3) % 4; [[96, 28], [101, 22], [106, 16]].forEach(function (pz, i) { if (i < z) { R("#e6dcc3", pz[0], pz[1], 3, 1); R("#e6dcc3", pz[0] + 1, pz[1] + 1); R("#e6dcc3", pz[0], pz[1] + 2, 3, 1); } });
      }
    }
    return { draw: draw };
  }
  return { make: make };
})();
</script>
<script>
(function () {
  "use strict";
  var API = window.OPTBOT_API || "", DESK = window.MIDAS_DESK || API + """ + json.dumps(DESK_URL) + r""";
  var desk = null, snap = null, beat = null;
  function $(id) { return document.getElementById(id); }
  var SVG = "http://www.w3.org/2000/svg";
  function sv(name, attrs, parent) { var e = document.createElementNS(SVG, name); for (var k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; }
  var TASKS = { desk: "desk notes", diary: "diary", picks: "picks", reflect: "lessons", propose: "proposals",
    tune: "settings changes", second_look: "second looks", risk: "risk reviews", chat: "chat" };
  function hm(d) { return d.toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" }); }

  function speedChart(box, calls) {
    clear(box);
    var pts = calls.filter(function (c) { return c.tps; });
    if (pts.length < 2) { el("p", "empty", box, pts.length ? "One call so far; the chart starts at two." : "No model calls recorded yet."); return; }
    var W = 520, H = 200, L = 44, R = 74, T = 10, B = 24, pw = W - L - R, ph = H - T - B;
    var vals = pts.map(function (c) { return c.tps; }), top = Math.max.apply(null, vals);
    var step = top > 80 ? 20 : top > 40 ? 10 : 5, hi = Math.ceil(top / step) * step || step;
    var x = function (i) { return L + pw * (pts.length < 2 ? 0.5 : i / (pts.length - 1)); }, y = function (v) { return T + ph * (1 - v / hi); };
    var svg = sv("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Tokens a second for each of his recent model calls" }, box);
    for (var t = 0; t <= hi; t += step) { sv("line", { "class": t === 0 ? "zero" : "gridline", x1: L, x2: L + pw, y1: y(t), y2: y(t) }, svg);
      sv("text", { "class": "tick", x: L - 6, y: y(t) + 4, "text-anchor": "end" }, svg).textContent = t; }
    var sorted = vals.slice().sort(function (a, b) { return a - b; }), med = sorted[Math.floor(sorted.length / 2)];
    sv("line", { x1: L, x2: L + pw, y1: y(med), y2: y(med), stroke: "var(--gold)", "stroke-width": 1.5, "stroke-dasharray": "5 4" }, svg);
    sv("text", { "class": "valtext", x: L + pw + 6, y: y(med) + 5 }, svg).textContent = "median " + med.toFixed(0);
    var d = ""; pts.forEach(function (c, i) { d += (i ? "L" : "M") + x(i).toFixed(1) + "," + y(c.tps).toFixed(1); });
    sv("path", { d: d, fill: "none", stroke: "var(--buy)", "stroke-width": 1.5, "stroke-opacity": 0.45 }, svg);
    pts.forEach(function (c, i) {
      var g = sv("g", {}, svg);
      sv("circle", { cx: x(i), cy: y(c.tps), r: 10, fill: "transparent" }, g);   // a bigger hover target than the dot
      sv("circle", { cx: x(i), cy: y(c.tps), r: 4, fill: "var(--buy)", stroke: "var(--panel)", "stroke-width": 2 }, g);
      sv("title", {}, g).textContent = new Date(c.at).toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) +
        " ET  " + (TASKS[c.task] || c.task) + "  " + c.tps + " tokens/s, " + (c.tokens || "?") + " tokens in " + (c.seconds || "?") + "s";
    });
    var f = new Date(pts[0].at), l = new Date(pts[pts.length - 1].at);
    sv("text", { "class": "tick", x: L, y: H - 5 }, svg).textContent = f.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + " " + hm(f);
    sv("text", { "class": "tick", x: L + pw, y: H - 5, "text-anchor": "end" }, svg).textContent = l.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + " " + hm(l);
  }

  function tasksChart(box, calls) {
    clear(box);
    if (!calls.length) { el("p", "empty", box, "No model calls recorded yet."); return; }
    var by = {}; calls.forEach(function (c) { var k = TASKS[c.task] || c.task || "other"; by[k] = by[k] || { n: 0, s: 0 }; by[k].n++; by[k].s += c.seconds || 0; });
    var rows = Object.keys(by).map(function (k) { return { k: k, n: by[k].n, s: by[k].s }; }).sort(function (a, b) { return b.n - a.n; });
    var RH = 24, W = 520, L = 120, R = 120, T = 4, H = T + RH * rows.length + 4, pw = W - L - R, top = rows[0].n;
    var svg = sv("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "How many model calls went to each task" }, box);
    rows.forEach(function (r, i) {
      var cy = T + RH * i + RH / 2, w = Math.max(2, pw * r.n / top);
      sv("text", { "class": "symtext", x: L - 8, y: cy + 5, "text-anchor": "end" }, svg).textContent = r.k;
      var g = sv("g", {}, svg);
      sv("rect", { x: L, y: cy - RH / 2, width: pw + R, height: RH, fill: "transparent" }, g);
      sv("rect", { x: L, y: cy - 8, width: w.toFixed(1), height: 16, rx: 2, fill: "var(--buy)" }, g);
      sv("text", { "class": "valtext", x: L + w + 6, y: cy + 5 }, svg).textContent = r.n + (r.n === 1 ? " call" : " calls") + " · " + Math.round(r.s / 60) + " min";
      sv("title", {}, g).textContent = r.k + ": " + r.n + " calls, " + Math.round(r.s) + " seconds of model time";
    });
  }

  function beatsChart(box, beats) {
    clear(box);
    var now = Date.now(), slot = 30 * 60000, n = 48, filled = 0, times = (beats || []).map(function (b) { return new Date(b).getTime(); });
    if (!times.length) { el("p", "empty", box, "No check-ins recorded since Midas last restarted."); $("beats-sub").textContent = ""; return; }
    var W = 520, H = 46, L = 4, R = 4, cw = (W - L - R) / n;
    var svg = sv("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Half-hours in the last day when the Mac mini checked in" }, box);
    for (var i = 0; i < n; i++) {
      var end = now - (n - 1 - i) * slot, start = end - slot;
      var hit = times.some(function (t) { return t > start && t <= end; }); if (hit) filled++;
      var g = sv("g", {}, svg);
      sv("rect", { x: (L + i * cw + 1).toFixed(1), y: 4, width: (cw - 2).toFixed(1), height: 24, rx: 2,
        fill: hit ? "var(--buy)" : "transparent", stroke: hit ? "none" : "var(--frame)", "stroke-width": 1.5 }, g);
      sv("title", {}, g).textContent = hm(new Date(start)) + "–" + hm(new Date(end)) + " ET: " + (hit ? "checked in" : "no check-in");
    }
    sv("text", { "class": "tick", x: L, y: H - 2 }, svg).textContent = "24h ago";
    sv("text", { "class": "tick", x: W - R, y: H - 2, "text-anchor": "end" }, svg).textContent = "now";
    $("beats-sub").textContent = filled + " of 48 half-hours · last " + hm(new Date(Math.max.apply(null, times))) + " ET";
  }

  function renderEngine() {
    var b = beat || {}, m = b.model_info || {}, mc = b.machine || {}, calls = b.calls || [], st = (snap && snap.dionysus) || {};
    set("e-model", m.name || b.model || "–"); set("e-model-s", [m.family, m.format].filter(Boolean).join(" · ") + (m.digest ? " · build " + m.digest : ""));
    set("e-size", m.parameters || "–");
    set("e-size-s", ["parameters", m.quantization, m.size_gb ? m.size_gb + " GB on disk" : ""].filter(Boolean).join(" · "));
    set("e-mach", mc.chip || "–"); set("e-mach-s", [mc.ram_gb ? mc.ram_gb + " GB memory" : "", mc.os].filter(Boolean).join(" · "));
    var tps = calls.map(function (c) { return c.tps; }).filter(Boolean).sort(function (a, b) { return a - b; });
    set("e-speed", tps.length ? Math.round(tps[Math.floor(tps.length / 2)]) + " tokens/s" : "–");
    set("e-speed-s", tps.length ? "median of his last " + tps.length + " calls" + (m.loaded ? " · model in memory" + (m.memory_gb ? " (" + m.memory_gb + " GB)" : "") : " · model asleep, loads on the next call") : "no calls yet");
    set("e-beat", st.last_seen ? ago(st.age_seconds || 0) : st.waiting ? "waiting" : "never", st.quiet ? "kv sm dn" : "kv sm");
    set("e-beat-s", st.quiet ? "quiet: the Mac mini may be off or asleep" : st.waiting
      ? "the bot restarted " + ago(st.up_seconds || 0) + "; he checks in every 30 minutes" : "checks in every 30 minutes");
    speedChart($("chart-speed"), calls); tasksChart($("chart-tasks"), calls); beatsChart($("chart-beats"), st.beats);
    var f = clear($("e-facts")), mem = b.memory || {}, r2 = mem.run2 || {}, ct = mem.contest || {};
    function kv(k, v) { el("dt", "", f, k); el("dd", "", f, v); }
    kv("MEMORY", "Run 2: " + (r2.facts || 0) + " days of facts, " + (r2.picks || 0) + " picks, " + (r2.notes || 0) + " notes, " + (r2.calls || 0) + " model calls. Contest (kept, never counted): " +
      (ct.facts || 0) + " days, " + (ct.picks || 0) + " picks, " + (ct.notes || 0) + " notes.");
    if (m.context) kv("CONTEXT", "He is given " + Number(m.context_used || 8192).toLocaleString("en-US") + " tokens per call (about 6,000 words); the model can take up to " +
      Number(m.context).toLocaleString("en-US") + ".");
    if (mc.ollama) kv("RUNS ON", "Ollama " + mc.ollama + ", on the Mac mini itself: no cloud service, no cost.");
    if (b.schedule) kv("SCHEDULE", "Desk " + b.schedule.desk + ". Nightly run " + b.schedule.nightly + ".");
    if (b.last_model_call) kv("LAST MODEL CALL", ago((Date.now() - new Date(b.last_model_call).getTime()) / 1000));
  }
  function el(tag, cls, parent, text) {
    var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = String(text); if (parent) parent.appendChild(e); return e; }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }
  function empty(n, text) { el("p", "empty", clear(n), text); }
  function set(id, text, cls) { var n = $(id); n.textContent = text; if (cls !== undefined) n.className = cls; }
  function ago(s) { s = Math.max(0, Math.round(s)); return s < 60 ? s + "s ago" : s < 3600 ? Math.round(s / 60) + "m ago" : s < 172800 ? Math.round(s / 3600) + "h ago" : Math.round(s / 86400) + "d ago"; }
  function money(x) { return (x < 0 ? "-$" : "+$") + Math.abs(Math.round(x)).toLocaleString("en-US"); }
  function cap(t) { t = String(t || ""); return t.charAt(0).toUpperCase() + t.slice(1); }
  function dots(n) { n = Math.max(0, Math.min(5, +n || 0)); return "●●●●●".slice(0, n) + "○○○○○".slice(0, 5 - n); }
  function dir(k) { return k === "call" ? "call · bets it rises" : k === "put" ? "put · bets it falls" : k; }
  var PLAIN = [
    [/^already held/, "Midas already holds this bet, so there was nothing new to buy."],
    [/^every slot is full/, "All of Midas's three-week slots were in use."],
    [/^the lead lock/, "Buying would have put the lead over SPY at risk, so Midas held back."],
    [/^not enough cash/, "There was not enough cash for a full-size bet."],
    [/are off in a/, "The market's mood rules this direction out today."],
    [/^the trend no longer/, "By the morning the stock's trend no longer backed it."],
    [/^momentum is below/, "The move was too small for Midas's rules by the morning."],
    [/^too close to its earnings/, "The company reports earnings soon; Midas avoids that risk."],
    [/^no option contract/, "No option on it was cheap and liquid enough to buy."],
    [/^not in the bot/, "It is not on Midas's list of stocks."]];
  function verdict(status) {
    status = String(status || "");
    if (status.indexOf("bought") === 0)
      return { cls: "bought", word: "BOUGHT", text: status.length > 6 ? cap(status.slice(7)) + "." : "Midas's rules approved it and it was bought.",
        stamp: "ok", big: "APPROVED", small: "bought" };
    if (status.indexOf("not bought: ") === 0) {
      var why = status.slice(12), plain = PLAIN.filter(function (p) { return p[0].test(why); })[0];
      return { cls: "no", word: "SKIPPED", text: plain ? plain[1] : cap(why) + ".", stamp: "no", big: "DENIED",
        small: why.split(/[:;,(]| or /)[0].slice(0, 24) };
    }
    return { cls: "wait", word: "WAITING", text: "Midas checks it after 9:45 ET.", stamp: "wait", big: "PENDING", small: "checked 9:45 ET" };
  }
  var IGNORED = { cls: "no", word: "IGNORED", text: "Rated under 3, so Midas will not consider it.", stamp: "ign", big: "IGNORED", small: "rated under 3" };
  function mine(r) { return r.name === ((desk && desk.who && desk.who.ai) || "Dionysus") || r.name === "Midas"; }
  // What Midas did with his latest picks: the bot's own copy first, else the copy in his desk feed
  // (the bot forgets its copy when it restarts, the feed does not).
  function effectivePicks() {
    var live = snap && snap.ai, ps = desk && desk.pick_status, latest = (desk && desk.picks) || {};
    if (live && live.picks && live.picks.length) return { day: live.day, picks: live.picks, freed: live.freed || [] };
    if (ps && ps.picks && ps.picks.length && ps.day && ps.day === latest.date) return { day: ps.day, picks: ps.picks, freed: ps.freed || [] };
    return null;
  }
  function etNow() { var p = new Date().toLocaleString("en-US", { timeZone: "America/New_York", hour12: false, hour: "2-digit", minute: "2-digit" }).split(":");
    return { h: +p[0] % 24, m: +p[1] }; }
  function nextNote() { var t = etNow(), m = t.m < 1 ? 1 : t.m < 31 ? 31 : 61, h = t.h + (m === 61 ? 1 : 0); m = m === 61 ? 1 : m;
    return (h > 12 ? h - 12 : h) + ":" + (m < 10 ? "0" : "") + m + (h >= 12 ? " PM" : " AM") + " ET"; }

  function renderTiles() {
    var open = snap && snap.market_open, notes = (desk && desk.notes) || [], last = notes[notes.length - 1];
    set("t-mkt", open ? "OPEN" : snap ? "CLOSED" : "?"); set("t-mkt-s", open ? "Midas is trading" : "opens 9:30 AM ET on weekdays");
    set("t-note", last ? ago((Date.now() - new Date(last.at).getTime()) / 1000) : "NONE YET", last ? "kv" : "kv sm");
    set("t-note-s", open ? "next about " + nextNote() : "next after the open");
    var ep = effectivePicks(), live = ep ? ep.picks : [], latest = (desk && desk.picks && desk.picks.rows) || [];
    var newer = latest.filter(mine).length && (!ep || (desk.picks.date || "") > (ep.day || ""));
    if (live.length && !newer) {
      var b = live.filter(function (p) { return verdict(p.status).cls === "bought"; }).length,
          sk = live.filter(function (p) { return verdict(p.status).cls === "no"; }).length;
      set("t-picks", live.length + " TRIED"); set("t-picks-s", b + " bought · " + sk + " skipped · " + (live.length - b - sk) + " waiting");
    } else {
      var his = latest.filter(mine);
      set("t-picks", his.length ? his.length + " READY" : "NONE", his.length ? "kv" : "kv sm");
      set("t-picks-s", his.length ? "Midas checks them after 9:45 ET" : "he suggests some each evening");
    }
    var st = (desk && desk.stats) || {}, pa = (st.picks || {}).ai || {}, pr = (st.picks || {}).rules || {};
    if (pa.scored) { set("t-rec", pa.right + " OF " + pa.scored); set("t-rec-s", "rules alone: " + (pr.right || 0) + " of " + (pr.scored || 0)); }
    else { set("t-rec", "NOT YET", "kv sm"); set("t-rec-s", "a pick is judged a day later"); }
    var ta = (st.trades || {}).ai || {};
    if (ta.closed) { set("t-pnl", money(ta.profit), "kv " + (ta.profit >= 0 ? "up" : "dn")); set("t-pnl-s", ta.won + " of " + ta.closed + " closed trades won"); }
    else { set("t-pnl", ta.open ? ta.open + " OPEN" : "NONE YET", "kv sm"); set("t-pnl-s", ta.open ? "none closed yet" : "no trade from his picks yet"); }
  }

  var stamped = {};
  function slipNo(day, i) { return String(day || "").slice(5).replace("-", "") + "-" + (i < 9 ? "0" : "") + (i + 1); }
  function slip(box, no, sym, kind, conv, why, v, key) {
    var s = el("article", "slip", box);
    el("h4", "", s, "Trade request No. " + no);
    function row(k, val, cls) { var r = el("div", "r", s); el("span", "", r, k); el("span", cls || "", r, val); }
    row("Filed by", "Dionysus, AI desk"); row("Stock", sym); row("Bet", dir(kind));
    row("Conviction", dots(conv) + " " + conv + " of 5", "dots");
    if (why) row("His reason", why);
    if (v) row("Midas", v.text);
    if (v && v.stamp) {
      var st = el("div", "stamp " + v.stamp, s); st.appendChild(document.createTextNode(v.big)); el("small", "", st, v.small);
      if (!stamped[key]) { stamped[key] = 1; st.className += " slam"; }
    }
  }
  function renderToday() {
    var box = clear($("today-body")), live = snap && snap.ai, latest = (desk && desk.picks) || {}, rows = latest.rows || [];
    var ep = effectivePicks(), whyOf = {}, his = rows.filter(mine);
    rows.forEach(function (r) { if (mine(r)) whyOf[r.symbol + " " + r.direction] = r.why; });
    if (live && live.enabled === false) el("p", "empty", box, "Midas is not using his picks right now (switched off).");
    var newer = his.length && (!ep || (latest.date || "") > (ep.day || ""));
    if (newer) {
      $("today-sub").textContent = "filed " + latest.date + " · checked at 9:45 ET";
      his.forEach(function (r, i) { slip(box, slipNo(latest.date, i), r.symbol, r.direction, r.conviction, r.why,
        +r.conviction >= 3 ? verdict("") : IGNORED, latest.date + r.symbol + r.direction + "wait"); });
    }
    if (ep) {
      if (newer) el("h3", "", box, "LAST VERDICTS · FILED " + ep.day); else $("today-sub").textContent = "filed " + ep.day;
      ep.picks.forEach(function (p, i) { slip(box, slipNo(ep.day, i), p.symbol, p.kind, p.conviction, whyOf[p.symbol + " " + p.kind],
        verdict(p.status), ep.day + p.symbol + p.kind + p.status); });
      ep.freed.forEach(function (f) { el("p", "explain", box, "To pay for his pick, Midas " + f + "."); });
    }
    if (!newer && !ep) { $("today-sub").textContent = ""; if (!box.firstChild) empty(box, "No requests yet. He files some each evening after the close."); }
    var fu = (desk && desk.free_up) || [];
    if (fu.length) {
      el("h3", "", box, "WINNERS HE WOULD SELL TO PAY FOR A 4 OR 5");
      var ul = el("ul", "plain", box);
      fu.forEach(function (f) { el("li", "", ul, f.symbol + " " + f.direction + ": " + f.why); });
      el("p", "explain", box, "Midas sells part of one only if cash or the lead lock is the one thing stopping an approved pick, the bet is in profit, and only as much as needed. At most once a day.");
    }
    var rivals = rows.filter(function (r) { return !mine(r); });
    if (rivals.length) el("p", "explain", box, "Also picking, for comparison only (never traded): " +
      rivals.map(function (r) { return r.name + " " + r.symbol + " " + r.direction + " " + r.conviction + "/5"; }).join(", ") + ".");
  }

  var WISE = {
    closed: ["The bell has rung. The orb rests, and so do I.", "Markets close. Risks don't. Tonight I read the calendar.", "Tomorrow's gaps are made tonight. Size for them now."],
    dozing: ["Zzz.", "Zzz. (His Mac mini has gone quiet. Midas trades on its own limits.)"],
    calm: ["The orb is clear. Every limit has room.", "A quiet book is a good book.", "I look for the risk nobody is pricing. Today I see none worth a flag."],
    watchful: ["The orb clouds. One limit is close.", "Close to a line is not over it. I am watching.", "When the book leans, I lean the other way, in my notes."],
    alarmed: ["Red in the orb. A limit is broken; the rules will trim it.", "Size first, opinions later.", "This is how November started. We do not repeat November."] };
  var booth = null, frame = 0, bMood = "neutral", bLine = "", typed = 0, bData = {};
  function firstSentence(t) { t = String(t || "").replace(/\s+/g, " ").trim(); var m = t.match(/^.*?[.!?](\s|$)/), s = (m ? m[0] : t).trim();
    return s.length > 170 ? s.slice(0, 167).replace(/\s+\S*$/, "") + "…" : s; }
  function f1(v) { return v == null ? "" : (v >= 0 ? "+" : "-") + Math.abs(v).toFixed(1); }
  // How close a number is to its limit: 0 comfortable, 1 close (80% of it), 2 over.
  function near(v, cap) { if (v == null || !cap) return 0; var u = Math.abs(v) / cap; return u > 1.005 ? 2 : u >= 0.8 ? 1 : 0; }
  function riskLevel(rk) {
    var used = rk.closest_used_pct || 0;
    if (rk.brake >= 2 || used > 100.5) return 2;
    if (rk.brake === 1 || used >= 80 || rk.size_mult < 1 || rk.streak_halved) return 1;
    return 0;
  }
  function renderBooth() {
    var open = !!(snap && snap.market_open), rk = (snap && snap.risk) || {}, lim = rk.limits || {}, t = etNow();
    var quiet = !!(snap && snap.dionysus && snap.dionysus.quiet), has = rk.net_pct !== undefined, level = has ? riskLevel(rk) : 0;
    var mood = !snap ? "calm" : !open ? "closed" : quiet ? "dozing" : ["calm", "watchful", "alarmed"][level];
    var dd = rk.drawdown_pct;
    bData = { level: level, used: rk.closest_used_pct || 0,
      chalk: [["N", has ? f1(rk.net_pct) : "--", near(rk.net_pct, lim.net_pct)],
              ["G", has ? rk.gross_pct.toFixed(1) : "--", near(rk.gross_pct, lim.gross_pct)],
              ["H", has ? f1(dd) : "--", dd == null ? 0 : dd <= -10 ? 2 : dd <= -5 ? 1 : 0]],
      signs: ((snap && snap.market) || []).map(function (m) { return m.chg_pct >= 0 ? 1 : -1; }) };
    var notes = (desk && desk.notes) || [], last = notes[notes.length - 1], line;
    if (open && !quiet && last && Date.now() - new Date(last.at).getTime() < 45 * 60000) line = firstSentence(last.text);
    else { var pool = WISE[mood] || WISE.calm; line = pool[(new Date().getDate() + t.h) % pool.length]; }
    if (line !== bLine) { bLine = line; typed = REDUCE ? line.length : 0; if (REDUCE) $("booth-line").textContent = line; }
    bMood = mood;
    $("booth-sign").hidden = mood !== "closed" && mood !== "dozing";
    $("booth-sign").textContent = mood === "dozing" ? "DOZING · MAC MINI QUIET" : "CLOSED · OPENS 9:30 ET";
    $("booth-sub").textContent = { closed: "the market is closed", dozing: "his Mac mini has gone quiet",
      calm: "pondering the orb · inside every limit", watchful: "pondering the orb · " + (rk.brake === 1 ? "bets halved"
        : rk.size_mult < 1 ? "bets cut by the risk read" : "a limit is close: " + (rk.closest_limit || "")),
      alarmed: rk.brake >= 2 ? "flag up · brake: " + rk.brake_text : "flag up · over the limit on " + (rk.closest_limit || "") }[mood];
    if (booth && REDUCE) booth.draw(bMood, 0, etNow(), bData);
  }
  var REDUCE = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  function boothTick() {
    if (!booth || document.hidden) return;
    booth.draw(bMood, frame++, etNow(), bData);
    if (typed < bLine.length) { typed = Math.min(bLine.length, typed + 2); $("booth-line").textContent = bLine.slice(0, typed); }
  }
  try { if (window.Booth && $("booth-cv").getContext) booth = window.Booth.make($("booth-cv")); } catch (e) { booth = null; }

  function renderNotes() {
    var box = $("notes-body"), notes = (desk && desk.notes) || [];
    if (!notes.length) { empty(box, "No notes yet. While the market is open he writes one every 30 minutes, about what is moving and how his picks are doing."); return; }
    clear(box);
    notes.slice().reverse().forEach(function (n, i) {
      var d = el("article", "note" + (i === 0 ? " latest" : ""), box);
      el("time", "", d, (n.at_text || n.at || "") + (n.at ? " · " + ago((Date.now() - new Date(n.at).getTime()) / 1000) : ""));
      el("p", "", d, n.text);
    });
  }

  function sideCard(vs, cls, title, p, t) {
    var c = el("div", "side-card " + cls, vs); el("h4", "", c, title);
    el("div", "big", c, p && p.scored ? p.right + " of " + p.scored : "—");
    el("div", "lbl", c, p && p.scored ? "picks right after 1 day" + (p.avg_move_pct != null ? " (avg " + (p.avg_move_pct >= 0 ? "+" : "") + p.avg_move_pct + "%)" : "") : "no picks judged yet");
    var big = el("div", "big", c, t && t.closed ? money(t.profit) : "—"); if (t && t.closed) big.className = "big " + (t.profit >= 0 ? "up" : "dn");
    el("div", "lbl", c, t && t.closed ? t.won + " of " + t.closed + " closed three-week trades won" + (t.open ? ", " + t.open + " open" : "") : (t && t.open ? t.open + " open, none closed yet" : "no trades yet"));
  }
  function renderRecord() {
    var box = clear($("record-body")), st = (desk && desk.stats) || {}, vs = el("div", "vs", box);
    sideCard(vs, "ai", "DIONYSUS'S PICKS", (st.picks || {}).ai, (st.trades || {}).ai);
    sideCard(vs, "", "MIDAS'S RULES ALONE", (st.picks || {}).rules, (st.trades || {}).rules);
    el("p", "explain", box, "Top line: every pick is judged on whether the stock moved its way by the next close, traded or not (the rules' side counts their top three signals each day). " +
      "Bottom line: real three-week trades, split by who chose them. Midas's side includes everything since Nov 9; Dionysus's picks started counting on Nov 19, so give it a couple of weeks before reading much into it.");
  }

  var DIAL_WORDS = { CORE_MIN_STRENGTH: "lowest momentum for a new bet", CORE_DELTA: "how far out of the money it buys",
    CORE_DTE_TARGET: "days to expiry for new bets", CORE_STOP: "stop loss", CORE_TP1: "sell half once up this much",
    CORE_TRAIL_FROM: "start the trailing stop once up this much", CORE_TRAIL: "trailing stop distance",
    CORE_SLOTS: "most three-week bets at once", CORE_SLOT_PCT: "size of each bet (share of the sleeve)",
    AI_MIN_CONVICTION: "lowest rating of his that Midas acts on" };
  function renderRules() {
    var box = clear($("rules-body")), hist = ((desk && desk.tuning) || {}).history || [], live = snap && snap.ai;
    if (live && live.tuning === false) el("p", "empty", box, "Switched off: Midas is using its own settings (AI_TUNING=0).");
    var now = (live && live.settings) || [];
    if (now.length) {
      el("h3", "", box, "IN FORCE TODAY");
      var ul0 = el("ul", "plain", box);
      now.forEach(function (x) { el("li", "", ul0, (DIAL_WORDS[x.dial] || x.dial) + ": " + x.value + " (Midas's own setting: " + x.was + ")"); });
    }
    if (!hist.length) {
      el("p", "empty", box, "No changes yet. Each evening he may change one of Midas's settings for the next trading day, " +
        "inside hard limits that Midas checks itself. Each change must quote figures from Midas's closed trades and pass a " +
        "separate skeptical review. The kill switch, the lead lock and the end date are off limits to him.");
      return;
    }
    el("h3", "", box, "HIS CHANGES, NEWEST FIRST");
    var ul = el("ul", "plain", box);
    hist.slice().reverse().forEach(function (h) {
      var li = el("li", "", ul), st = h.status, word = { pending: "STARTS " + h.effective, active: "IN FORCE",
        undone: "UNDONE", vetoed: "VETOED", rejected: "TURNED DOWN" }[st] || String(st).toUpperCase();
      el("span", "st " + (st === "active" ? "bought" : st === "pending" ? "wait" : "no"), li, word);
      li.appendChild(document.createTextNode(" " + (DIAL_WORDS[h.dial] || h.dial) + ": " + h.from + " → " + h.to + ". " + (h.why || "") +
        (h.evidence ? " His evidence: " + h.evidence : "") +
        (h.check_why ? (st === "rejected" ? " Turned down on a second look: " : " Second look: ") + h.check_why : "") +
        (st === "undone" && h.undone_why ? " Undone automatically: " + h.undone_why + "." : "") +
        (st === "pending" ? " To veto before it starts: mac_mini/veto.sh " + h.dial : "")));
    });
  }

  function renderJournal() {
    var box = $("diary-body"), d = desk && desk.diary;
    if (!d || !d.text) empty(box, "No diary entry yet."); else { clear(box); el("p", "prose", box, d.text); $("diary-sub").textContent = d.heading || ""; }
    var self = $("self-body"), notes = (desk && desk.self_notes) || [];
    if (!notes.length) { empty(self, "None yet."); return; }
    var ul = el("ul", "plain", clear(self)); notes.slice().reverse().forEach(function (n) { el("li", "", ul, n); });
    el("p", "explain", self, "These are his own opinions, written by the model. They can be wrong; they shape his picks, never Midas's rules.");
  }

  function status() {
    var dot = $("statusdot"), text = $("statustext"), notes = (desk && desk.notes) || [];
    var lastAt = notes.length ? new Date(notes[notes.length - 1].at).getTime() : 0;
    if (snap && snap.dionysus && snap.dionysus.waiting) { dot.className = "dot";
      text.textContent = "WAITING FOR HIS NEXT CHECK-IN · BOT RESTARTED " + ago(snap.dionysus.up_seconds || 0).toUpperCase(); return; }
    if (snap && snap.dionysus && snap.dionysus.quiet) { dot.className = "dot stale";
      text.textContent = snap.dionysus.last_seen ? "MAC MINI QUIET · LAST SEEN " + ago(snap.dionysus.age_seconds).toUpperCase()
        : "WAITING FOR THE MAC MINI"; return; }
    if (!desk) { dot.className = "dot stale"; text.textContent = "CANNOT REACH HIS DESK · RETRYING"; return; }
    if (snap && snap.market_open) { var fresh = lastAt && Date.now() - lastAt < 50 * 60000;
      dot.className = fresh ? "dot live" : "dot stale"; text.textContent = fresh ? "AT THE DESK" : "DESK QUIET"; }
    else { dot.className = "dot"; text.textContent = "MARKET CLOSED"; }
  }
  function render() { renderTiles(); renderToday(); renderBooth(); renderEngine(); renderNotes(); renderRecord(); renderRules(); renderJournal(); status();
    if (desk && desk.updated) $("foot").textContent = "Dionysus runs on " + (desk.model || "a local model") +
      " on the team's Mac mini; every figure in his notes is checked against Midas's records. Updated " +
      ago((Date.now() - new Date(desk.updated).getTime()) / 1000) + "; this page checks every minute."; }
  function poll() {
    var a = fetch(DESK + "?t=" + Date.now(), { cache: "no-store" }).then(function (r) { if (!r.ok) throw r; return r.json(); })
      .then(function (d) { desk = d; }).catch(function () {});
    var b = fetch(API + "/api/state", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (s) { snap = s; }).catch(function () {});
    var c = fetch(API + "/api/dionysus/heartbeat", { cache: "no-store" }).then(function (r) { if (!r.ok) throw r; return r.json(); })
      .then(function (h) { beat = h; }).catch(function () {});
    Promise.all([a, b, c]).then(render);
  }
  function clock() { try { $("clock").textContent = new Date().toLocaleTimeString("en-US", { timeZone: "America/New_York", hour12: false }) + " ET"; } catch (e) {} }
  poll(); clock(); setInterval(poll, 60000); setInterval(boothTick, REDUCE ? 30000 : 120); boothTick(); setInterval(function () { clock(); if (desk) status(); }, 1000);
})();
</script></body></html>
"""
MIDAS_PAGE = DESK_PAGE   # the page's earlier name

MEMORY_URL = "/api/dionysus/memory"
AUDIT_LOG = "https://github.com/jones-benjam/alpaca-options-bot/tree/main/memory/log"
MEMORY_PAGE = PAGE.split("</style>", 1)[0].replace("<title>Midas Live</title>", "<title>Dionysus Memory</title>", 1) + r"""
.logo.ai { background:var(--buy); }
.lede { color:var(--ink); font-size:20px; margin:0; max-width:1100px; line-height:1.3; }
.tabs { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 10px; }
.tabs button { background:#11100d; color:var(--ink2); border:2px solid var(--frame); font:9px/1 var(--px); padding:7px 9px; cursor:pointer; }
.tabs button[aria-pressed="true"] { background:var(--buy); color:#000; border-color:var(--buy); }
.tabs button b { font-weight:400; color:var(--gold); margin-left:6px; } .tabs button[aria-pressed="true"] b { color:#000; }
.tools2 { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:0 0 10px; }
.tools2 input, .tools2 select { background:#000; color:var(--ink); border:2px solid var(--frame); font:inherit; font-size:19px; padding:4px 8px; }
.tools2 input { flex:1 1 260px; min-width:0; }
td.wrap { white-space:normal; min-width:260px; max-width:640px; word-break:break-word; }
pre.recall { white-space:pre-wrap; word-break:break-word; color:var(--ink2); font:19px/1.25 var(--tx); margin:0; }
.kpis.k6 { grid-template-columns:repeat(6, minmax(0, 1fr)); }
@media (max-width: 1100px) { .kpis.k6 { grid-template-columns:repeat(3, minmax(0, 1fr)); } }
@media (max-width: 560px) { .kpis.k6 { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
</style></head><body>
<header class="top">
  <span class="logo ai">DIONYSUS</span>
  <span class="cmd">HIS MEMORY <b>· READ ONLY</b></span>
  <nav class="fkeys" aria-label="Pages">
    <a href="./"><b>1</b>MIDAS LIVE</a><a href="dionysus"><b>2</b>DIONYSUS</a><a href="#browse"><b>3</b>BROWSE</a><a href="#recall"><b>4</b>RECALL</a><a href="about"><b>5</b>RESEARCH</a>
  </nav>
  <span class="status"><span class="dot" id="statusdot"></span><span id="statustext">CONNECTING</span></span>
</header>
<main>
  <p class="lede">Dionysus keeps one SQLite database on the Mac mini: the facts he was given each day, every model call, his picks,
    risk flags, how each turned out, and his notes. This page shows a read-only copy of the newest rows, sent with each check-in.
    The database itself never leaves the Mac mini. The complete record, one file a month, is the
    <a id="audit" href="#" target="_blank" rel="noopener noreferrer">public audit log on GitHub</a>.</p>

  <section class="kpis k6" id="counts" aria-label="Rows in each table"></section>

  <section class="panel" id="browse"><div class="ph">BROWSE <span class="sub" id="browse-sub"></span></div><div class="pb">
    <div class="tabs" role="group" aria-label="Table" id="tabs"></div>
    <div class="tools2">
      <input id="q" type="search" placeholder="Search these rows (any word, symbol or date)" aria-label="Search">
      <label class="mut">RUN <select id="run"><option value="">BOTH</option><option value="run2">RUN 2</option><option value="contest">CONTEST</option></select></label>
    </div>
    <p class="explain" id="about"></p>
    <div class="scroll tall"><table><thead id="thead"></thead><tbody id="tbody"><tr><td class="empty">Waiting for the Mac mini.</td></tr></tbody></table></div>
    <p class="foot" id="shown"></p>
  </div></section>

  <section class="panel" id="recall"><div class="ph">WHAT HIS MEMORY RECALLS TODAY <span class="sub">the past days most like today's book, and what followed</span></div>
    <div class="pb"><pre class="recall" id="recall-text">Nothing yet.</pre>
    <p class="explain">This is the block his prompts receive (at most 1,500 characters), found by matching today's book to past ones: the same stocks, groups, call/put lean and market mood.</p></div></section>

  <p class="foot" id="foot">Long text is cut short here; the audit log and the database keep it whole. On the Mac mini:
    <code>python3 dionysus_memory.py search WORDS</code> and <code>python3 dionysus_memory.py recall</code>.</p>
</main>
<!--CONFIG-->
<script>
(function () {
  "use strict";
  var API = window.OPTBOT_API || "", MEM = API + """ + json.dumps(MEMORY_URL) + r""";
  var data = null, table = "notes";
  var ABOUT = {
    notes: "His notes: diary entries, lessons he wrote for himself, desk notes and the team's lessons.",
    picks: "His practice picks (and the contest's rivals'). In Run 2 they are scored, never traded.",
    flags: "Risk flags he raises and whether Midas's own numbers backed them. Empty until the risk officer starts (Phase 4).",
    outcomes: "How each pick or flag turned out, 1, 3 and 5 days later.",
    facts: "The facts he was given each day: Midas's book, the market, the news. Shown cut short.",
    calls: "Every model call: what it was for, the exact model build, a fingerprint of the prompt, the temperature, time and tokens, and the start of his reply."
  };
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, parent, text) { var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = String(text); if (parent) parent.appendChild(e); return e; }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }
  function ago(s) { s = Math.max(0, Math.round(s)); return s < 60 ? s + "s ago" : s < 3600 ? Math.round(s / 60) + "m ago" : s < 172800 ? Math.round(s / 3600) + "h ago" : Math.round(s / 86400) + "d ago"; }
  $("audit").href = """ + json.dumps(AUDIT_LOG) + r""";

  function counts() {
    var box = clear($("counts")), st = (data && data.stats) || {}, r2 = st.run2 || {}, ct = st.contest || {};
    ["facts", "calls", "picks", "flags", "outcomes", "notes"].forEach(function (t) {
      var k = el("div", "kpi", box); el("div", "kl", k, t.toUpperCase());
      el("div", "kv", k, String(r2[t] || 0)); el("div", "ks", k, "Run 2 · contest " + (ct[t] || 0));
    });
  }
  function tabs() {
    var box = clear($("tabs")), rows = (data && data.tables) || {};
    Object.keys(ABOUT).forEach(function (t) {
      var b = el("button", "", box, t.toUpperCase()); b.type = "button"; b.setAttribute("aria-pressed", t === table ? "true" : "false");
      el("b", "", b, String((rows[t] || []).length));
      b.addEventListener("click", function () { table = t; tabs(); show(); });
    });
  }
  function show() {
    var rows = ((data && data.tables) || {})[table] || [], cols = ((data && data.columns) || {})[table] || [];
    var q = $("q").value.trim().toLowerCase(), run = $("run").value;
    $("about").textContent = ABOUT[table] || "";
    var hit = rows.filter(function (r) {
      if (run && r.run !== run) return false;
      if (!q) return true;
      return cols.some(function (c) { return r[c] != null && String(r[c]).toLowerCase().indexOf(q) >= 0; });
    });
    var th = clear($("thead")), tr = el("tr", "", th);
    cols.forEach(function (c) { el("th", "", tr, c.toUpperCase().replace(/_/g, " ")); });
    var tb = clear($("tbody"));
    if (!hit.length) { var e = el("tr", "", tb); var td = el("td", "empty", e, rows.length ? "No rows match." : "No rows yet."); td.colSpan = Math.max(1, cols.length); }
    hit.forEach(function (r) { var row = el("tr", "", tb);
      cols.forEach(function (c) { var v = r[c]; el("td", (typeof v === "string" && v.length > 60) ? "wrap" : "", row, v == null ? "–" : v); }); });
    $("shown").textContent = "Showing " + hit.length + " of the " + rows.length + " newest rows sent (up to " + ((data && data.rows_per_table) || "?") + " a table).";
  }
  function render() {
    var dot = $("statusdot"), text = $("statustext");
    if (!data) { dot.className = "dot stale"; text.textContent = "NO COPY YET · WAITING FOR THE MAC MINI"; return; }
    var age = (Date.now() - new Date(data.at).getTime()) / 1000;
    dot.className = age < 5400 ? "dot live" : "dot stale"; text.textContent = "COPY FROM " + ago(age).toUpperCase();
    $("browse-sub").textContent = "newest rows first";
    $("recall-text").textContent = data.recall || "No past day looks like today's book yet.";
    counts(); tabs(); show();
  }
  $("q").addEventListener("input", show); $("run").addEventListener("change", show);
  function poll() { fetch(MEM + "?t=" + Date.now(), { cache: "no-store" }).then(function (r) { if (!r.ok) throw r; return r.json(); })
    .then(function (d) { data = d; }).catch(function () {}).then(render); }
  poll(); setInterval(poll, 120000);
})();
</script></body></html>
"""

ABOUT_PAGE = PAGE.split("</style>", 1)[0].replace("<title>Midas Live</title>", "<title>Midas &amp; Dionysus: Research Overview</title>", 1) + r""".logo.ai { background:var(--buy); }
.paper { max-width:980px; margin:0 auto; }
.paper p, .paper li, .paper td, .paper dd { font:17px/1.6 Georgia, "Iowan Old Style", "Times New Roman", serif; color:var(--ink2); }
.paper p { margin:0 0 12px; } .paper ul, .paper ol { margin:0 0 12px; padding-left:22px; } .paper li { margin:0 0 6px; }
.paper strong { color:var(--ink); font-weight:600; } .paper em { color:var(--ink); }
.paper h2 { color:var(--gold); font:11px/1.5 var(--px); margin:26px 0 10px; letter-spacing:.5px; }
.paper h2 .n { color:var(--muted); margin-right:8px; }
.paper h3 { font:9px/1.5 var(--px); color:var(--gold); margin:18px 0 8px; }
.paper .abstract { border-left:4px solid var(--gold); background:#11100d; padding:12px 16px; margin:12px 0 18px; }
.paper .abstract p { color:var(--ink); }
.paper table { width:100%; border-collapse:collapse; margin:4px 0 14px; }
.paper th { text-align:left; font:8.5px/1.6 var(--px); color:var(--gold); border-bottom:2px solid var(--frame); padding:6px 8px; vertical-align:bottom; }
.paper td { border-bottom:1px solid var(--line); padding:6px 8px; vertical-align:top; font-size:16px; white-space:normal; overflow-wrap:anywhere; }
.paper th { position:static; white-space:normal; background:transparent; }
.paper td.n { text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }
.paper code { font:15px/1.4 ui-monospace, Menlo, Consolas, monospace; color:var(--ink); background:#1a1916; padding:1px 4px; }
.paper .cite { color:var(--muted); font-size:15px; }
.paper figure { margin:8px 0 16px; } .paper figcaption { color:var(--muted); font:15px/1.4 Georgia, serif; margin-top:6px; }
.paper .toc { columns:2 260px; margin:0 0 8px; } .paper .toc li { break-inside:avoid; }
.livebar { display:grid; grid-template-columns:repeat(5, minmax(0, 1fr)); gap:12px; margin:10px 0 4px; }
@media (max-width: 900px) { .livebar { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
.arch text { font-family:var(--tx); } .arch .bx { fill:#11100d; stroke:var(--frame); stroke-width:2; }
.arch .bx.m { stroke:var(--gold); } .arch .bx.d { stroke:var(--buy); }
.arch .t1 { fill:var(--ink); font-size:19px; } .arch .t2 { fill:var(--muted); font-size:15px; }
.arch .ln { stroke:var(--muted); stroke-width:1.6; fill:none; marker-end:url(#arrow); }
.arch .lb { fill:var(--ink2); font-size:14px; }
</style></head><body>
<header class="top">
  <span class="logo">MIDAS</span><span class="logo ai">DIONYSUS</span>
  <span class="cmd">RESEARCH OVERVIEW <b>· FOR REVIEWERS</b></span>
  <nav class="fkeys" aria-label="Pages">
    <a href="./"><b>1</b>MIDAS LIVE</a><a href="dionysus"><b>2</b>DIONYSUS</a><a href="memory"><b>3</b>HIS MEMORY</a><a href="#code"><b>4</b>CODE</a>
  </nav>
</header>
<main><div class="paper">
<h1 style="font:14px/1.5 var(--px);color:var(--ink);margin:6px 0 4px">An LLM as risk officer for a rules-based options strategy</h1>
<p class="cite">Midas (rules) and Dionysus (a local language model) on an Alpaca paper account · MSBC 5220 project, continued as a six-month evaluation from Dec 2, 2026 · <a href="https://github.com/jones-benjam/alpaca-options-bot" target="_blank" rel="noopener">source code on GitHub</a></p>

<div class="abstract">
<p><strong>Abstract.</strong> We run a systematic options strategy (Midas) on a paper brokerage account, with a locally hosted language model (Dionysus, gpt-oss:20b) working beside it. A three-week class contest ended with the account down 38.5% while SPY rose 0.5%. A post-mortem traced the loss to eight measurable design errors: no stock-selection edge, nine positions that were really one bet, bet sizes that grew with profits, and rule changes made after seeing profit and loss, among others. Run 2 treats the original momentum rule as a <em>control</em> with no expected edge. It bounds risk with hard, pre-registered limits, and asks a narrower question of the model: can an LLM that may only <em>reduce</em> risk improve risk-adjusted results, and can its untraded picks show selection skill out of sample? Every model call is logged with the model build and a fingerprint of its prompt. Daily option chains are archived for testing, and all code changes are reviewed and tested before they ship.</p>
</div>

<h3>LIVE STATUS</h3>
<div class="livebar" id="live">
  <div class="kpi"><div class="kl">RUN 2 DAY</div><div class="kv sm" id="l-day">–</div><div class="ks">since Dec 2, 2026</div></div>
  <div class="kpi"><div class="kl">ACCOUNT</div><div class="kv sm" id="l-acct">–</div><div class="ks" id="l-acct-s"></div></div>
  <div class="kpi"><div class="kl">SPY, SAME PERIOD</div><div class="kv sm" id="l-spy">–</div><div class="ks">the benchmark</div></div>
  <div class="kpi"><div class="kl">FROM THE HIGH</div><div class="kv sm" id="l-dd">–</div><div class="ks" id="l-dd-s">drawdown brake</div></div>
  <div class="kpi"><div class="kl">DIONYSUS</div><div class="kv sm" id="l-ai">–</div><div class="ks" id="l-ai-s">last check-in</div></div>
</div>

<h2>CONTENTS</h2>
<ol class="toc">
  <li><a href="#q">Research questions</a></li><li><a href="#arch">System design</a></li>
  <li><a href="#design">Experimental design</a></li><li><a href="#risk">Risk controls</a></li>
  <li><a href="#llm">The language model's role and safeguards</a></li><li><a href="#contest">The contest run and its post-mortem</a></li>
  <li><a href="#repro">Reproducibility and governance</a></li><li><a href="#limits">Limitations and threats to validity</a></li>
  <li><a href="#code">Guide to the code</a></li>
</ol>

<h2 id="q"><span class="n">1</span>RESEARCH QUESTIONS</h2>
<p><strong>The overall question.</strong> Run 2 is research, not a contest: can a rules-based options bot, with an AI risk desk, beat the market (SPY) <em>consistently</em>? That means on a risk-adjusted basis, out of sample, over months rather than weeks. Every trade, shadow trade and risk flag is a data point toward the answer, and success is a trustworthy answer, whether yes or no. The criteria were written down before any results (POLICY.md, "How the answer will be judged"). The verdict at the final review (about June 1, 2027) is <em>yes</em>, <em>no</em> or <em>inconclusive</em>. It rests on three sources that must agree: walk-forward lab tests on real option prices, shadow books on live prices, and live trading. Live trading alone gives too few trades, about 40 of the roughly 1,000 needed. Results are judged against SPY and against a risk-matched SPY scaled to the bot's actual exposure.</p>
<p>Three narrower questions sit under it:</p>
<ol>
  <li><strong>Control.</strong> Does 12-1 month momentum, traded through 45-day at-the-money options with fixed 1.5% maximum-loss sizing, earn a risk-adjusted return above SPY after costs? The prior is <em>no</em>: in a five-year test the signal's information coefficient was about +0.03 (t ≈ 0.5). It serves as the baseline every other idea must beat.</li>
  <li><strong>The LLM as risk officer.</strong> Do reduce-only risk flags from a language model (holding off new bets in one direction or one stock, or trimming a position) lower drawdowns and tail losses without giving up return? Each flag is scored by what the blocked or trimmed positions went on to do.</li>
  <li><strong>The LLM as stock picker.</strong> Do the model's picks, recorded and scored but never traded, beat the rules' own top picks and random picks out of sample?</li>
</ol>

<h2 id="arch"><span class="n">2</span>SYSTEM DESIGN</h2>
<figure>
<svg class="arch" viewBox="0 0 900 410" role="img" aria-label="Architecture: Midas on Fly.io trades the Alpaca paper account and serves the dashboard; Dionysus on a Mac mini reads Midas's live data and posts notes to its inbox; GitHub holds the code, runs tests, the daily journal and the watchdog.">
  <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--muted)"/></marker></defs>
  <rect class="bx" x="20" y="20" width="230" height="88" rx="4"/><text class="t1" x="36" y="52">Alpaca paper account</text><text class="t2" x="36" y="76">orders, prices, option chains, news</text><text class="t2" x="36" y="96">paper endpoint hard-coded</text>
  <rect class="bx m" x="330" y="20" width="250" height="118" rx="4"/><text class="t1" x="346" y="52">Midas · Fly.io</text><text class="t2" x="346" y="76">bot.py: signals, entries, exits</text><text class="t2" x="346" y="96">risk.py + POLICY.md: hard limits</text><text class="t2" x="346" y="116">live.py: dashboard, inbox</text>
  <rect class="bx" x="660" y="20" width="220" height="88" rx="4"/><text class="t1" x="676" y="52">Public dashboard</text><text class="t2" x="676" y="76">live state, risk, market,</text><text class="t2" x="676" y="96">Dionysus, this page</text>
  <rect class="bx d" x="330" y="230" width="250" height="130" rx="4"/><text class="t1" x="346" y="262">Dionysus · Mac mini</text><text class="t2" x="346" y="286">trader.py · gpt-oss:20b (Ollama)</text><text class="t2" x="346" y="306">dionysus_memory.py · SQLite</text><text class="t2" x="346" y="326">archive.py · events.py</text><text class="t2" x="346" y="346">no broker access, no keys to trade</text>
  <rect class="bx" x="20" y="230" width="230" height="130" rx="4"/><text class="t1" x="36" y="262">GitHub</text><text class="t2" x="36" y="286">code, reviewed pull requests</text><text class="t2" x="36" y="306">tests on every change</text><text class="t2" x="36" y="326">daily journal · watchdog</text><text class="t2" x="36" y="346">audit log · option archive</text>
  <rect class="bx" x="660" y="230" width="220" height="88" rx="4"/><text class="t1" x="676" y="262">A person</text><text class="t2" x="676" y="286">merges code, resumes after</text><text class="t2" x="676" y="306">a −25% brake, gets alerts</text>
  <path class="ln" d="M330,64 L250,64"/><path class="ln" d="M250,84 L330,84"/><text class="lb" x="262" y="58">orders</text><text class="lb" x="262" y="102">data</text>
  <path class="ln" d="M580,64 L660,64"/><text class="lb" x="592" y="58">live state</text>
  <path class="ln" d="M420,138 L420,230"/><text class="lb" x="412" y="190" text-anchor="end">live facts (read-only)</text>
  <path class="ln" d="M500,230 L500,138"/><text class="lb" x="508" y="166">notes, heartbeat,</text><text class="lb" x="508" y="182">memory copy (token)</text>
  <path class="ln" d="M330,300 L250,300"/><text class="lb" x="256" y="292">audit log</text>
  <path class="ln" d="M180,230 L380,138"/><text class="lb" x="214" y="174">code, calendars</text>
  <path class="ln" d="M135,360 L135,382 L770,382 L770,318"/><text class="lb" x="452" y="402" text-anchor="middle">watchdog issues (email)</text>
</svg>
<figcaption>Figure 1. Only Midas can place orders. Dionysus reads Midas's public data and posts to a token-protected inbox; nothing he sends can place an order.</figcaption>
</figure>
<p>Midas runs on Fly.io as a single process. On each pass it rebuilds its book from the broker's order history, so it keeps no state that can drift. Dionysus runs on a Mac mini with a 20.9-billion-parameter open-weight model (gpt-oss:20b, MXFP4) served by Ollama, with no cloud AI service. GitHub holds the code; scheduled jobs there write the daily journal and watch both machines.</p>

<h2 id="design"><span class="n">3</span>EXPERIMENTAL DESIGN</h2>
<ul>
  <li><strong>Benchmark and metrics</strong> (from <code>POLICY.md</code>): SPY total return over the same period. Results are judged risk-adjusted: the Sharpe ratio and the <em>deflated</em> Sharpe ratio (which allows for how many variants were tried), the maximum drawdown, and the information ratio against SPY. Each closed trade is split into market, sector and stock-specific parts.</li>
  <li><strong>Pre-registration.</strong> Limits, gates and thresholds were written down before Run 2 traded. Rules change only at a monthly review, with out-of-sample evidence; a change that raises risk waits 5 trading days.</li>
  <li><strong>Treatment arms for the model.</strong> (a) Risk flags (Phase 4, in development): log-only for the first 2 weeks, then applied automatically within the reduce-only menu, with a person able to veto. (b) Picks: scored over 1, 3 and 5 days against the rules' top picks and random picks, and planned as a "shadow book" that prices each pick as the exact option trade Midas would have made.</li>
  <li><strong>Evidence gates before any idea gains capital.</strong> A strategy, including one built from the model's picks, gets capital only if it beats SPY out of sample, has a deflated Sharpe ratio above zero, and holds up in at least 3 months of shadow trading with the same risk engine. The model's picks influence the main book only after 400+ scored picks beat the rules at p &lt; 0.05. Live trades alone (about 40 in six months) cannot establish an edge, so out-of-sample shadow and walk-forward tests carry the weight.</li>
</ul>

<h2 id="risk"><span class="n">4</span>RISK CONTROLS</h2>
<p>Enforced in code (<code>risk.py</code>) and checked against <code>POLICY.md</code> at every start; Midas refuses to trade if its settings break the policy.</p>
<table>
  <thead><tr><th>Control</th><th>Limit</th></tr></thead>
  <tbody>
    <tr><td>Bet size (maximum loss)</td><td>1.5% of the month's opening equity; same-day options 0.5%</td></tr>
    <tr><td>Market exposure (SPY-equivalent, beta-weighted delta)</td><td>≤ 30% of equity net, ≤ 60% gross</td></tr>
    <tr><td>Options held</td><td>≤ 20% of equity</td></tr>
    <tr><td>Stress tests (Black-Scholes repricing)</td><td>SPY ±5% costs ≤ 5%; one stock ±15% costs ≤ 2%</td></tr>
    <tr><td>Concentration</td><td>≤ 2 positions per group of related stocks, ≤ 5 in one direction</td></tr>
    <tr><td>Drawdown brakes (from the high-water mark)</td><td>−10% halves new bets; −15% stops them; −25% sells everything with limit orders and stops until a person resumes</td></tr>
    <tr><td>Losing streak; daily risk read</td><td>4 losses in a row halve bets; SPY below its 200-day average or 5-day volatility above 25% halves bets</td></tr>
    <tr><td>Daily trim; earnings</td><td>At 3 pm the book is sold back inside every limit; no new bet within 5 days of a report, and positions sold before it</td></tr>
  </tbody>
</table>

<h2 id="llm"><span class="n">5</span>THE LANGUAGE MODEL'S ROLE AND SAFEGUARDS</h2>
<ul>
  <li><strong>Asymmetric authority.</strong> The model may recommend reducing risk, never increasing it, choosing sizes or changing rules. In the contest it warned on Nov 18–20 that the book was one-way, but had no authority, and its own picks added to the same bet (its traded picks lost $13.7k, 1 of 5).</li>
  <li><strong>Grounding.</strong> Every prompt is built from numbers Midas computed. Any dollar or percentage figure in the model's text that does not appear in those facts triggers a rewrite or is flagged (<code>unsupported_numbers</code> in <code>trader.py</code>). Structured outputs use a JSON schema, and when risk flags go live Midas will re-check every figure a flag cites before acting on it.</li>
  <li><strong>Memory.</strong> One SQLite database (facts, every call, picks, flags, outcomes, notes). Prompts receive the 5 past days whose book most resembled today's, and what followed, capped at 1,500 characters, so prompts don't grow over time. A read-only copy is browsable on the <a href="memory">memory page</a>.</li>
  <li><strong>Settings.</strong> Temperature 0.2 for picks and 0.4 for writing; context of 8,192 tokens per call.</li>
</ul>

<h2 id="contest"><span class="n">6</span>THE CONTEST RUN AND ITS POST-MORTEM</h2>
<table>
  <thead><tr><th>Nov 9 – Dec 1, 2026</th><th class="n">Value</th></tr></thead>
  <tbody>
    <tr><td>Whole account at the halt (from $100,000)</td><td class="n">$61,464 (−38.5%)</td></tr>
    <tr><td>SPY over the same period</td><td class="n">+0.5%</td></tr>
    <tr><td>Peak, Nov 20</td><td class="n">$238,173 (+138%)</td></tr>
    <tr><td>Closed trades; winners</td><td class="n">37; 15 (40.5%)</td></tr>
  </tbody>
</table>
<p>Each error below is measured by a script in <code>research/contest_review/</code>; none of the fixes was tuned and then evaluated on the same data.</p>
<table>
  <thead><tr><th>Error</th><th>Measurement</th><th>Run 2 response</th></tr></thead>
  <tbody>
    <tr><td>1. No selection edge</td><td>Favourable moves: +1.8% from the market, +0.7% from selection; selection edge t ≈ 1.1. Faster market-mood signals pointed the wrong way in 5 of 6 years.</td><td>Momentum demoted to control; mood no longer picks direction</td></tr>
    <tr><td>2. One bet, nine positions</td><td>The Nov 20 book was about −930% of the sleeve in SPY-equivalent exposure: 1.6 independent bets</td><td>Exposure caps and stress tests before every entry</td></tr>
    <tr><td>3. Sizing grew with profits</td><td>The same trades at fixed size: +53% instead of −71%</td><td>1.5% maximum loss on monthly capital</td></tr>
    <tr><td>4. The option punished being right</td><td>On 2,190 real-price trades, "stock moved the right way, trade lost": 42% (14-day options) vs 9% (45-day debit spreads)</td><td>45-day options now; spreads next</td></tr>
    <tr><td>5. Rules changed after P&amp;L</td><td>13 changes in 15 days</td><td>POLICY.md: monthly changes, out-of-sample evidence, 5-day wait to raise risk</td></tr>
    <tr><td>6. A right warning with no authority</td><td>The model flagged the one-way book before the reversal</td><td>Reduce-only risk officer</td></tr>
    <tr><td>7. Silent failures</td><td>The Mac mini was off about 4.5 days; failing tests reached a pull request</td><td>Heartbeat, watchdog alerts, tests on every change</td></tr>
    <tr><td>8. Gaps</td><td>A 1-in-500 SPY day is 5.4%; one stock can gap 18.7% beyond its beta</td><td>Stress tests before entries and at 3 pm</td></tr>
  </tbody>
</table>

<h2 id="repro"><span class="n">7</span>REPRODUCIBILITY AND GOVERNANCE</h2>
<ul>
  <li><strong>Exact code.</strong> The contest's trading code is the git tag <code>contest-final</code>; its records are frozen in <code>contest_2026/</code>. Run 2's changes land through reviewed pull requests, each with a written reason in <code>STRATEGY_LOG.md</code>.</li>
  <li><strong>Tests.</strong> An offline simulation with a fake broker (<code>sim_test.py</code>) and self-tests for the model, memory, calendars and watchdog run on every pull request, on Python 3.9 and 3.12.</li>
  <li><strong>Model provenance.</strong> Every model call is logged with its task, model build (digest), a SHA-256 fingerprint of the prompt, temperature, time and tokens. The rows are published monthly in <code>memory/log/</code>.</li>
  <li><strong>Data.</strong> Each trading day's option chains (quotes, implied volatility and greeks) for all 16 stocks are saved to <code>archive/</code>, because these cannot be downloaded again later. Event dates come from the Federal Reserve, the Bureau of Labor Statistics and a weekly earnings calendar.</li>
  <li><strong>Security.</strong> Paper trading only; keys live in environment secrets and were never committed. The model's machine holds no trading keys.</li>
</ul>

<h2 id="limits"><span class="n">8</span>LIMITATIONS AND THREATS TO VALIDITY</h2>
<ul>
  <li><strong>Paper fills.</strong> Free "indicative" option quotes make simulated fills somewhat optimistic; real slippage would be larger.</li>
  <li><strong>Sample size and universe.</strong> Sixteen mostly large technology names, about five years of daily data, and option prices only from Feb 2024. Six months of live trading yields few independent trades.</li>
  <li><strong>Model contamination.</strong> A language model may have seen historical market data and commentary in training, so it is never evaluated on periods before its use. Only forward, out-of-sample scoring counts.</li>
  <li><strong>Model risk.</strong> Black-Scholes repricing at quoted implied volatility, and 60-day betas, are estimates. A gap beyond the stress scenarios can cost more than its limit.</li>
  <li><strong>Multiple testing.</strong> Every variant is logged so the deflated Sharpe ratio can account for the number of trials.</li>
  <li><strong>Single model, single regime.</strong> Results apply to one open-weight model and one market period.</li>
</ul>

<h2 id="code"><span class="n">9</span>GUIDE TO THE CODE</h2>
<p>All standard-library Python 3.9+, with no third-party packages beyond time-zone data. Start with <code>README.md</code>, then <code>POLICY.md</code> and <code>STRATEGY_LOG.md</code>.</p>
<table>
  <thead><tr><th>File</th><th>What it does</th></tr></thead>
  <tbody id="codemap"></tbody>
</table>
<p class="cite">This page reads live data from the bot every minute; nothing on it can place a trade.</p>
</div></main>
<!--CONFIG-->
<script>
(function () {
  "use strict";
  var API = window.OPTBOT_API || "", REPO = "https://github.com/jones-benjam/alpaca-options-bot/blob/main/";
  var FILES = [
    ["bot.py", "Midas: signals, entries, exits, the ledger rebuilt from the broker, the main loop"],
    ["risk.py", "The risk engine: beta-weighted exposure, premium, Black-Scholes stress tests, concentration, brakes"],
    ["POLICY.md", "The hard limits and the rules for changing rules (enforced at startup)"],
    ["config.py", "Every setting, with its reason"],
    ["live.py", "The dashboard, this page, and Dionysus's token-protected inbox"],
    ["trader.py", "Dionysus: prompts, number checks, picks, diary, desk notes, call logging"],
    ["dionysus_memory.py", "His SQLite memory: recall by situation, search, audit log, heartbeat"],
    ["events.py", "Earnings (weekly) and Fed/CPI/jobs calendars"],
    ["archive.py", "Daily option-chain archive for research"],
    ["watchdog.py", "Health checks that open and close a GitHub issue"],
    ["sim_test.py", "Offline simulation with a fake broker"],
    ["research/contest_review/README.md", "The eight contest errors, one script each"],
    ["STRATEGY_LOG.md", "Every change with its reason, and the daily record"],
    ["ROADMAP.md", "What comes next, and the evidence gates"]
  ];
  var tb = document.getElementById("codemap");
  FILES.forEach(function (f) {
    var tr = document.createElement("tr"), a = document.createElement("a"), td = document.createElement("td");
    a.href = REPO + f[0]; a.target = "_blank"; a.rel = "noopener"; a.textContent = f[0]; td.appendChild(a); tr.appendChild(td);
    var d = document.createElement("td"); d.textContent = f[1]; tr.appendChild(d); tb.appendChild(tr);
  });
  function set(id, t) { var e = document.getElementById(id); if (e) e.textContent = t; }
  function pct(v) { return v == null ? "–" : (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(1) + "%"; }
  function ago(s) { s = Math.max(0, Math.round(s)); return s < 3600 ? Math.round(s / 60) + "m ago" : s < 172800 ? Math.round(s / 3600) + "h ago" : Math.round(s / 86400) + "d ago"; }
  function poll() {
    fetch(API + "/api/state", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (s) {
      var a = s.account || {}, r = s.risk || {}, d = s.dionysus || {};
      var start = new Date("2026-12-02T09:30:00-05:00"), days = Math.floor((Date.now() - start.getTime()) / 86400000) + 1;
      set("l-day", days > 0 ? String(days) : "starts Dec 2");
      set("l-acct", a.value ? "$" + Math.round(a.value).toLocaleString("en-US") : "–"); set("l-acct-s", pct(a.return_pct) + " since the start");
      set("l-spy", pct(a.spy_return_pct));
      set("l-dd", r.drawdown_pct != null ? pct(r.drawdown_pct) : "–"); set("l-dd-s", r.brake_text || "no brake");
      set("l-ai", d.last_seen ? ago(d.age_seconds || 0) : d.waiting ? "waiting" : "–");
      set("l-ai-s", d.quiet ? "quiet: may be offline" : d.waiting ? "the bot just restarted" : "last check-in");
    }).catch(function () {});
  }
  poll(); setInterval(poll, 60000);
})();
</script></body></html>
"""
