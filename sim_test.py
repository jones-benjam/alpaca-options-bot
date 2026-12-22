#!/usr/bin/env python3
"""Offline simulation of the bot against a fake broker. No keys, no network.

    python3 sim_test.py

The fake fills marketable orders instantly, which lets us exercise the paths
a dry run never reaches: fills, the ledger, every exit rule, restart recovery
and the kill switch. Prices are made up; this tests the plumbing, not the
strategy's profitability.
"""
import json
import datetime as dt
import itertools
import tempfile
from pathlib import Path

import bot
import config as C

TZ = dt.timezone(dt.timedelta(hours=-5))


class FakeAlpaca:
    trend = 1  # +1 builds a rising market, -1 a falling one
    NBARS = 60  # days of price history (Run 2's 12-1 month signal needs a year)
    track_cash = False  # when True, fills move the account's cash (the free-up test needs it)

    def __init__(self):
        self.now = dt.datetime(2026, 11, 10, 10, 30, tzinfo=TZ)
        self.o, self.pos, self.ids = [], {}, itertools.count(1)
        self.mult = {s: 1.0 for s in C.UNIVERSE}  # option price multiplier per underlying
        self.growth = {s: 0.001 * self.trend for s in C.UNIVERSE}
        self.growth.update(NVDA=0.006 * self.trend, TSLA=0.005 * self.trend, COIN=0.004 * self.trend)
        self.glitch = set()  # underlyings whose option quotes are currently garbage
        self.range = (99.9, 99.0)  # the first 30 minutes' high and low, every symbol
        self.cash = 100_000.0      # the account's real cash
        self.equity = 1e9          # the whole account (very large: the lead lock stays out of the way)
        self.history = {}          # underlying -> past option closes, for peak recovery

    def iso(self):
        return self.now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")

    def clock(self):
        return {"timestamp": self.now.isoformat(), "is_open": True, "next_open": "",
                "next_close": (self.now + dt.timedelta(hours=5)).isoformat()}

    closes = {}  # official end-of-day account values, {YYYY-MM-DD: equity}

    def official_closes(self, period="1M"):
        return dict(self.closes)

    def account(self):
        return {"options_buying_power": "100000", "cash": str(self.cash), "equity": str(self.equity),
                "last_equity": str(self.equity)}

    def option_bars(self, symbol, start, timeframe="15Min", end=None):
        return [{"c": c} for c in self.history.get(bot.parse_occ(symbol)[0], [])]

    def positions(self):
        return [{"symbol": s, "qty": str(q)} for s, q in self.pos.items() if q]

    def orders(self, status="all", after=None, limit=500, direction="asc"):
        return [] if status == "open" else list(self.o)

    def order(self, oid):
        return next(o for o in self.o if o["id"] == oid)

    def cancel(self, oid):
        pass

    def quote(self, sym):
        root, exp, _, _ = bot.parse_occ(sym)
        if root in self.glitch:
            return {"bp": 0.0, "ap": 0.3, "t": self.iso()}
        base = 0.5 if exp == self.now.date() else 5.0
        mid = round(base * self.mult[root], 2)
        return {"bp": round(mid - 0.02, 2), "ap": round(mid + 0.02, 2), "t": self.iso()}

    def submit(self, symbol, qty, side, client_order_id, limit_price=None):
        q = self.quote(symbol)
        px = limit_price if limit_price is not None else q["bp"]
        ok = limit_price is None or (px >= q["ap"] if side == "buy" else px <= q["bp"])
        order = {
            "id": str(next(self.ids)), "client_order_id": client_order_id, "symbol": symbol,
            "side": side, "submitted_at": self.iso(), "updated_at": self.iso(),
            "filled_at": self.iso() if ok else None,
            "filled_qty": str(qty if ok else 0),
            "filled_avg_price": str(px) if ok else None,
            "status": "filled" if ok else "canceled",
            "limit_price": limit_price,
        }
        if ok:
            self.pos[symbol] = self.pos.get(symbol, 0) + (qty if side == "buy" else -qty)
            if self.track_cash:
                self.cash += (-1 if side == "buy" else 1) * px * qty * 100
        self.o.append(order)
        self.now += dt.timedelta(seconds=1)
        return order

    def spot(self, s):
        return 100 * (1 + self.growth.get(s, 0.001 * self.trend)) ** self.NBARS

    def daily_bars(self, symbols, start):
        d0 = dt.date(2026, 9, 1) if self.NBARS == 60 else self.now.date() - dt.timedelta(days=self.NBARS)
        # Run 2's tests (a longer history) add a small daily wiggle, twice as large for
        # stocks as for SPY, so betas come out near 2 instead of as noise.
        wig = (lambda s, i: 1.0) if self.NBARS == 60 else \
            (lambda s, i: 1 + (0.005 if s == "SPY" else 0.01) * (-1) ** i)
        return {
            s: [
                {"c": 100 * (1 + self.growth.get(s, 0.001 * self.trend)) ** i * wig(s, i),
                 "t": f"{d0 + dt.timedelta(days=i)}T04:00:00Z"}
                for i in range(self.NBARS)
            ]
            for s in symbols
        }

    def minute_bars(self, symbols, start, end):
        return {s: [{"h": self.range[0], "l": self.range[1]}] * 30 for s in symbols}

    def stock_snapshots(self, symbols):
        return {s: {"latestTrade": {"p": self.spot(s)}} for s in symbols}

    def option_snapshots(self, symbols):
        return {s: {"latestQuote": self.quote(s), "impliedVolatility": 0.5} for s in symbols}

    def option_chain(self, und, **f):
        spot = self.spot(und)
        if "expiration_date" in f:
            exp = dt.date.fromisoformat(f["expiration_date"])
        else:  # 21 days out (the contest's window), else the middle of the window asked for
            lo = dt.date.fromisoformat(f["expiration_date_gte"])
            hi = dt.date.fromisoformat(f["expiration_date_lte"])
            exp = self.now.date() + dt.timedelta(days=21)
            if not lo <= exp <= hi:
                exp = lo + (hi - lo) / 2
        cp = "C" if f["type"] == "call" else "P"
        out = {}
        for k in range(int(spot * 0.9), int(spot * 1.1)):
            sym = f"{und}{exp:%y%m%d}{cp}{k * 1000:08d}"
            delta = max(0.02, min(0.98, 0.5 - (k - spot) / spot * 5)) * (1 if cp == "C" else -1)
            snap = {"latestQuote": self.quote(sym), "impliedVolatility": 0.5}
            if exp != self.now.date():  # like the real feed: no greeks on expiry day
                snap["greeks"] = {"delta": delta}
            out[sym] = snap
        return out


def harness(trend):
    """A fresh bot wired to a fresh fake broker, plus a helper to advance time."""
    FakeAlpaca.trend = trend
    bot.Alpaca = FakeAlpaca
    bot.STATE_PATH = Path(tempfile.mkdtemp()) / "state.json"
    bot.time.sleep = lambda s: None
    b = bot.Bot(dry=False)
    f = b.api

    def step(label, ticks=1, to_close=None, **mult):
        f.mult.update(mult)
        print(f"\n--- {label} ---")
        b.last_beat = 0
        for _ in range(ticks):
            f.now += dt.timedelta(minutes=1)
            b.last_core_scan = 0
            fast = b.tick(f.now, True, to_close)
        led = b.build_ledger(f.now)
        equity, cash = b.sleeve(led, f.option_snapshots(led.pos))
        book = [(p.tag, p.und, p.kind, p.qty) for p in led.pos.values()]
        print(f"   => equity {equity:,.0f} cash {cash:,.0f} realized {led.realized:+,.0f} fast={fast} {book}")
        return led, fast

    return b, f, step


def unds(led, tag="core"):
    return sorted(p.und for p in led.pos.values() if p.tag == tag)


def test_lifecycle():
    b, f, step = harness(trend=1)

    led, fast = step("bull market, SPY and QQQ both break out upward: expect 3 core calls + ONE 0DTE call")
    assert unds(led) == ["COIN", "NVDA", "TSLA"], "core picks"
    assert unds(led, "odte") == ["SPY"], "only one 0DTE trade a day, even when both indexes break out"
    assert fast, "loop should speed up while a 0DTE position is open"
    start_qty = {p.und: p.qty for p in led.pos.values() if p.tag == "core"}

    led, _ = step("another pass: expect no second 0DTE trade")
    assert unds(led, "odte") == ["SPY"], "0DTE daily limit"

    led, _ = step("NVDA option -60%, first sighting: expect NO sale yet", NVDA=0.4)
    assert "NVDA" in unds(led), "a stop must be confirmed on a second pass"
    led, _ = step("NVDA still -60% on the next pass: expect stop loss")
    assert "NVDA" not in unds(led), "stop loss"

    led, _ = step("TSLA option +120%: expect half sold", TSLA=2.2)
    assert [p.qty for p in led.pos.values() if p.und == "TSLA"] == [start_qty["TSLA"] - start_qty["TSLA"] // 2], "half"

    led, _ = step("TSLA 35% off its peak for two passes: expect trailing stop", ticks=2, TSLA=1.4)
    assert "TSLA" not in unds(led), "trailing stop"

    step("COIN +60% ...", COIN=1.6)
    led, _ = step("... then back to entry for two passes: expect breakeven stop", ticks=2, COIN=1.0)
    assert "COIN" not in unds(led), "breakeven stop"

    before = {s: p.qty for s, p in led.pos.items()}
    equity_before = b.sleeve(led, f.option_snapshots(led.pos))[0]
    f.glitch = {"SPY"}
    led, _ = step("SPY option quotes glitch to a zero bid for three passes: expect no sale", ticks=3)
    assert {s: p.qty for s, p in led.pos.items()} == before, "garbage quotes must not trigger exits"
    assert abs(b.sleeve(led, f.option_snapshots(led.pos))[0] - equity_before) < 1, "glitch must not move sleeve value"
    f.glitch = set()

    led, fast = step("half day, 50 minutes to the close: expect the 0DTE position closed", to_close=50)
    assert not unds(led, "odte"), "0DTE early-close exit"
    assert not fast, "loop should slow down once no 0DTE position is open"

    victim = next(iter(led.pos))
    f.pos[victim] = 0
    f.now += dt.timedelta(minutes=3)
    led, _ = step("teammate sold a bot position: expect write-off")
    assert victim not in led.pos, "write-off"

    fresh = bot.Bot(dry=False)
    fresh.api = f
    again = fresh.build_ledger(f.now)
    assert abs(again.realized - led.realized) < 1e-6 and set(again.pos) == set(led.pos), "restart"
    print("\n--- restart: a new process rebuilt the same book from order history ---")

    floor = C.KILL_FLOOR_PCT
    C.KILL_FLOOR_PCT = 2.0
    held = set(led.pos)
    led, _ = step("under the kill floor for two passes: expect no sales yet and no new entries", ticks=2)
    assert set(led.pos) == held, "kill switch must be confirmed before selling"
    led, _ = step("third pass under the floor: expect everything closed")
    assert not led.pos, "kill switch"
    C.KILL_FLOOR_PCT = floor


def test_late_trail():
    """In a bet's last days the trailing stop tightens from 40% to 25%."""
    today, exp = dt.date(2026, 11, 19), dt.date(2026, 12, 11)
    end = C.END_DATE
    C.END_DATE = ""
    assert bot.must_sell_by(exp) == dt.date(2026, 12, 9) and bot.core_trail(exp, today) == C.CORE_TRAIL
    assert bot.core_trail(dt.date(2026, 11, 27), today) == C.CORE_TRAIL_LATE, "time stop on Nov 25 is close"
    C.END_DATE = "2026-12-02"
    assert bot.must_sell_by(exp) == dt.date(2026, 12, 2), "the end date comes first"
    assert bot.core_trail(exp, dt.date(2026, 11, 26)) == C.CORE_TRAIL_LATE, "the end date is close"
    C.END_DATE = ""
    for late in (False, True):
        b, f, step = harness(trend=1)
        led, _ = step("bull market: expect core calls")
        if late:  # the end date is now 5 days off, so every core bet is in its last days
            C.END_DATE = (f.now.date() + dt.timedelta(days=5)).isoformat()
        step("TSLA option +150%", TSLA=2.5)
        led, _ = step("TSLA 30% off its best for two passes", ticks=2, TSLA=1.75)
        if late:
            assert "TSLA" not in unds(led), "late in a bet's life a 30% drop from its best sells it"
        else:
            assert "TSLA" in unds(led), "normally a 30% drop from its best is inside the 40% trail"
        C.END_DATE = ""
    C.END_DATE = end
    print("\n--- trailing stop: 40% normally, 25% in a bet's last days ---")


def test_odte_follows_regime():
    b, f, step = harness(trend=-1)  # falling market: the bot should read "bear"

    f.range = (90.0, 89.0)  # price is far above the morning range: an upside breakout
    led, _ = step("bear market, upside breakout: expect core dip calls and NO 0DTE call")
    assert led.pos and all(p.kind == "call" and p.dip for p in led.pos.values()), "a falling market means dip calls"
    assert not unds(led, "odte"), "0DTE must not trade against the regime"

    f.range = (99.9, 99.0)  # now price is below the morning range: a downside breakout
    b.range_cache = {}
    led, _ = step("bear market, downside breakout: expect exactly one 0DTE put")
    odte = [p for p in led.pos.values() if p.tag == "odte"]
    assert len(odte) == 1 and odte[0].kind == "put", "0DTE put with the regime"


def test_default_sizing():
    b, f, step = harness(trend=1)
    led, _ = step(f"default settings (${C.SLEEVE_START:,.0f} sleeve): expect bets until the cash runs out")
    core = [p for p in led.pos.values() if p.tag == "core"]
    least = max(1, int((1 - C.ODTE_RISK_PCT) / C.CORE_SLOT_PCT))  # full-size bets the cash pays for (4 at 20%/6%)
    assert least <= len(core) <= C.CORE_SLOTS, "cash, not a fixed slot count, sets how many bets"
    assert all(p.cost >= C.CORE_MIN_BET_SHARE * C.CORE_SLOT_PCT * C.SLEEVE_START * 0.9 for p in core), "no dribble bets"
    odte = [p for p in led.pos.values() if p.tag == "odte"]
    assert odte and odte[0].cost >= C.ODTE_RISK_PCT * C.SLEEVE_START * 0.9, "cash is kept back for a full same-day bet"
    assert all(p.cost <= C.CORE_SLOT_PCT * C.SLEEVE_START * 1.01 for p in core), "position size cap"
    assert b.sleeve(led, f.option_snapshots(led.pos))[1] >= 0, "the sleeve must never overspend"


def test_earnings_guard():
    saved = dict(C.EARNINGS_EXIT_BY)
    C.EARNINGS_EXIT_BY.clear()
    C.EARNINGS_EXIT_BY.update({"NVDA": "2026-11-13", "COIN": "2026-11-25"})  # the fake "today" is Nov 10
    b, f, step = harness(trend=1)

    led, _ = step("NVDA reports in 3 days, COIN in 15: expect NVDA skipped, COIN allowed")
    assert "NVDA" not in unds(led), "no new bet inside the earnings blackout"
    assert "COIN" in unds(led) and "TSLA" in unds(led), "names outside the blackout still trade"

    C.EARNINGS_EXIT_BY["TSLA"] = "2026-11-10"  # TSLA now reports tonight
    led, _ = step("TSLA reports tonight, mid-morning: expect it is still held")
    assert "TSLA" in unds(led), "the earnings exit waits for the last half hour"
    f.now = f.now.replace(hour=15, minute=34)
    led, _ = step("TSLA reports tonight, 3:35 pm: expect it sold and not re-bought")
    assert "TSLA" not in unds(led), "sold before the report"

    C.EARNINGS_EXIT_BY.clear()
    C.EARNINGS_EXIT_BY.update(saved)


def test_cash_cap():
    b, f, step = harness(trend=1)
    f.cash = 30.0  # teammates have spent the account's cash
    led, _ = step("account has only $30 of real cash: expect the bot to buy nothing")
    assert not led.pos, "the bot must not borrow"
    f.cash = 300.0
    led, _ = step("account has $300: expect it to spend no more than that")
    assert sum(p.cost for p in led.pos.values()) <= 300, "spending stays inside real cash"
    f.cash = 100_000.0
    led, _ = step("cash is back: expect it to buy")
    assert unds(led), "entries resume once real cash is available"


def test_peak_survives_restart():
    b, f, step = harness(trend=1)
    led, _ = step("open positions, then the bot is redeployed and its disk is wiped")
    assert "TSLA" in unds(led)
    bot.STATE_PATH.unlink(missing_ok=True)       # the host does not keep the disk
    f.history = {"TSLA": [5.0, 8.4, 6.0]}        # TSLA's option was up 68% at its best
    fresh = bot.Bot(dry=False)
    fresh.api = f
    for _ in range(2):                            # price exits need two passes
        f.now += dt.timedelta(minutes=1)
        fresh.tick(f.now, True)
    led = fresh.build_ledger(f.now)
    print(f"\n--- after restart: {[(p.und, p.qty) for p in led.pos.values() if p.tag == 'core']} ---")
    assert "TSLA" not in unds(led), "a winner that fell back to entry is sold even after a restart"
    assert "NVDA" in unds(led) and "COIN" in unds(led), "positions with no big past gain are kept"


def test_trade_memory():
    import memory

    b, f, step = harness(trend=1)
    step("open positions")
    led, _ = step("NVDA option -60% for two passes: stop loss", ticks=2, NVDA=0.4)
    rows = memory.build_trades(led, TZ)
    nvda = next(r for r in rows if r["underlying"] == "NVDA" and r["engine"] == "core")
    assert nvda["status"] == "closed" and nvda["exit"] == "stop", "exit reason is remembered"
    assert nvda["regime"] == "bull" and nvda["signal_pct"] > 0, "entry reason is remembered"
    assert nvda["profit"] < 0 and nvda["profit_pct"] < -50, "result is remembered"
    still = [r for r in rows if r["status"] == "open"]
    assert still and all(r["regime"] == "bull" for r in still), "open trades carry their entry reason"
    fresh = bot.Bot(dry=False)   # a restart must not lose any of it
    fresh.api = f
    assert memory.build_trades(fresh.build_ledger(f.now), TZ) == rows, "memory survives a restart"
    print(f"\n--- trade memory: {len(rows)} trades rebuilt from order ids alone ---")


def test_shadow_scoring():
    """The persona's picks and the rules' top picks are scored on later days only."""
    import csv
    import tempfile

    import memory

    b, f, step = harness(trend=1)
    tmp = Path(tempfile.mkdtemp())
    memory.PICKS, memory.CANDIDATES, memory.SCORES = tmp / "p.csv", tmp / "c.csv", tmp / "s.csv"
    memory.PICK_LOG = tmp / "log"
    day, last = "2026-09-10", "2026-10-30"   # dates inside the fake price history
    memory.write_csv(memory.PICKS, ["date", "symbol", "direction", "conviction", "why"], [
        {"date": day, "symbol": "NVDA", "direction": "call", "conviction": 5, "why": "rising"},
        {"date": day, "symbol": "TSLA", "direction": "put", "conviction": 2, "why": "contrarian"},
        {"date": last, "symbol": "NVDA", "direction": "call", "conviction": 3, "why": "too new to score"},
    ])
    memory.write_csv(memory.CANDIDATE_FIELDS and memory.CANDIDATES, memory.CANDIDATE_FIELDS, [
        {"date": day, "rank": r, "symbol": sym, "direction": "call", "strength_pct": 5, "price": 100}
        for r, sym in enumerate(["NVDA", "TSLA", "COIN", "SPY"], 1)
    ])
    rows = memory.score_shadow(b)
    get = lambda who, sym, d=day: next(r for r in rows if (r["who"], r["symbol"], r["date"]) == (who, sym, d))
    assert get("trader", "NVDA")["move_1d_pct"] > 0, "a call on a rising stock scores positive"
    assert get("trader", "TSLA")["move_1d_pct"] < 0, "a put on a rising stock scores negative"
    assert get("trader", "NVDA")["move_5d_pct"] > get("trader", "NVDA")["move_1d_pct"], "longer horizon, bigger move"
    assert get("trader", "NVDA", last)["move_1d_pct"] == "", "a pick with no later day is not scored yet"
    assert {r["symbol"] for r in rows if r["who"] == "rules"} == {"NVDA", "TSLA", "COIN"}, "rules = top three only"
    text = "\n".join(memory.shadow_section(rows))
    assert "| trader (AI persona) | 2 | 1 of 2" in text, "the review counts only scored picks"
    # On GitHub his picks file does not exist (it stays on the Mac mini): they are read from
    # the audit trail he commits. Until Dec 22, 2026 none of his picks were ever scored.
    memory.PICKS.unlink()
    memory.PICK_LOG.mkdir()
    pick = {"table": "picks", "day": day, "name": "Dionysus", "symbol": "NVDA", "direction": "call", "conviction": 3}
    (memory.PICK_LOG / "2026-09.jsonl").write_text("\n".join(json.dumps(r) for r in [
        pick, pick, dict(pick, symbol="", direction=""), {"table": "notes", "day": day}, dict(pick, day="2026-01-05")])
        + "\nnot json\n")
    start = C.START_DATE
    C.START_DATE = "2026-09-01"
    try:
        his = [r for r in memory.score_shadow(b) if r["who"] == "Dionysus"]
    finally:
        C.START_DATE = start
    assert len(his) == 1 and his[0]["move_1d_pct"] > 0, "a committed pick is scored once; passes and old runs are not"

    # A losing streak is counted in the order trades were sold, not bought.
    trade = lambda i, profit, closed: {"id": i, "engine": "core", "underlying": "X", "direction": "call", "exit": "stop",
                                       "regime": "bull", "profit": profit, "profit_pct": -10, "closed": closed, "opened": closed}
    book = [trade(1, 70, "2026-12-09 09:31"), trade(2, -1, "2026-12-08 12:34"), trade(3, -1, "2026-12-11 09:45"),
            trade(4, -1, "2026-12-14 11:34"), trade(5, -1, "2026-12-21 09:41")]
    said = lambda ts: any("Losing streak" in x for x in memory.flags(ts, ts, b.build_ledger(f.now), b, f.now, 100_000))
    assert not said(book), "three losses since the last win is not four"
    assert said(book + [trade(6, -1, "2026-12-22 10:00")]), "a fourth is"
    print("\n--- shadow picks scored: persona 1 of 2 right, rules judged on their top three ---")


def test_ai_picks():
    """The AI trader's picks go first, but only if the rules approve them."""
    import tempfile

    import live
    import memory

    picks_csv = (
        "date,name,symbol,direction,conviction,why\n"
        "2026-11-06,Midas,QQQ,call,5,too old: replaced by the newer day below\n"
        "2026-11-09,Dionysus,SPY,call,4,rule-approved: goes first\n"
        "2026-11-09,Midas,AAPL,put,5,puts are off in a rising market: rejected\n"
        "2026-11-09,Midas,MSFT,call,2,below the minimum conviction: ignored\n"
        "2026-11-09,Midas,IWM,call,2,low, but Quill agrees: lifted to 3\n"
        "2026-11-09,Quill,IWM,call,2,agreement\n"
        "2026-11-10,Midas,AMD,call,5,made today: not used until tomorrow\n"
    )
    bot.fetch_ai_picks = lambda: picks_csv
    b, f, step = harness(trend=1)
    led, _ = step("bull market with AI picks: SPY (4/5) and IWM (2+1) take two of the three slots")
    assert unds(led) == ["IWM", "NVDA", "SPY"], "AI picks first, the rules' strongest fills the rest"
    rows = {r["underlying"]: r for r in memory.build_trades(led, TZ) if r["engine"] == "core"}
    assert (rows["SPY"]["source"], rows["SPY"]["ai_conviction"]) == ("ai", "4"), "AI trades are tagged"
    assert (rows["IWM"]["source"], rows["NVDA"]["source"]) == ("ai", "rules")
    assert rows["SPY"]["regime"] == "bull" and rows["SPY"]["signal_pct"] != "", "the rest of the tag still reads"
    status = {(p["symbol"], p["kind"]): p["status"] for p in live._ai_status(b, led, f.now)["picks"]}
    assert status == {("SPY", "call"): "bought", ("IWM", "call"): "bought",
                      ("AAPL", "put"): "not bought: puts are off in a bull market"}, \
        "the live page and his desk notes get the bot's verdict on each pick"
    said = {(u, k): why for _, u, k, why in b.ai_said}
    assert said.get(("AAPL", "put")) == "puts are off in a bull market", "a rejected pick is explained"
    ev = next(e for e in led.events if e["side"] == "buy" and parse_und(e["symbol"]) == "SPY" and e["tag"] == "core")
    assert live._reason(ev).endswith("Dionysus's pick 4/5"), "the dashboard says Dionysus chose it"
    b.room = 0.0
    assert b.short_of(50_000).startswith("the lead lock"), "a full lead lock is named as the limit"
    b.room = float("inf")
    assert b.short_of(50_000) == "not enough cash for a proper-size bet", "otherwise it is cash"

    tmp = Path(tempfile.mkdtemp())
    memory.PICKS, memory.CANDIDATES = tmp / "p.csv", tmp / "c.csv"
    memory.PICKS.write_text(picks_csv)
    memory.write_csv(memory.CANDIDATES, memory.CANDIDATE_FIELDS, [
        {"date": "2026-11-10", "rank": 1, "symbol": "NVDA", "direction": "call", "strength_pct": 5, "price": 100}])
    text = "\n".join(memory.ai_section(memory.build_trades(led, TZ)))
    assert "| 2026-11-09 | SPY call | 4/5 | Bought, trade #" in text, "the review shows what was bought"
    assert "| 2026-11-09 | AAPL put | 5/5 | Not bought; the rules no longer approved it |" in text
    assert "MSFT" not in text, "picks under the minimum are not listed as suggestions"

    stale = picks_csv.replace("2026-11-09", "2026-11-01").replace("2026-11-06", "2026-11-01")
    for label, fetch in [("stale picks", lambda: stale),
                         ("GitHub unreachable", lambda: (_ for _ in ()).throw(OSError("offline")))]:
        bot.fetch_ai_picks = fetch
        b, f, step = harness(trend=1)
        led, _ = step(f"{label}: the rules trade alone")
        assert unds(led) == ["COIN", "NVDA", "TSLA"], f"{label}: falls back to the rules"
    C.AI_PICKS = False
    bot.fetch_ai_picks = lambda: picks_csv
    b, f, step = harness(trend=1)
    led, _ = step("AI_PICKS off: the rules trade alone")
    assert unds(led) == ["COIN", "NVDA", "TSLA"], "the switch turns it off"
    C.AI_PICKS = True
    bot.fetch_ai_picks = lambda: ""
    print("\n--- AI picks: approved ones first and tagged, rejected ones explained, safe fallbacks ---")


def test_free_up():
    """Short of cash, Midas sells part of a winner Dionysus named, just enough to buy his strong pick."""
    C.CORE_SLOTS = 4
    bot.fetch_ai_picks, bot.fetch_free_up = (lambda: ""), (lambda: "")
    b, f, step = harness(trend=1)
    f.track_cash = True
    led, _ = step("rules fill the slots")
    held = unds(led)
    target = next(s for s in C.UNIVERSE if s not in held and s not in ("SPY", "QQQ"))
    nvda = next(p for p in led.pos.values() if p.und == "NVDA" and p.tag == "core")
    before = nvda.qty
    C.CORE_SLOTS = len(held) + 1   # one slot free, so cash is the only thing in the way
    f.cash = 300.0   # the shared account is out of cash
    bot.fetch_ai_picks = lambda: f"date,name,symbol,direction,conviction,why\n2026-11-09,Dionysus,{target},call,5,strong\n"
    bot.fetch_free_up = lambda: ("date,name,symbol,direction,why\n2026-11-09,Dionysus,TSLA,call,up a little only\n"
                                 "2026-11-09,Dionysus,NVDA,call,biggest winner\n")
    b.ai["for"] = b.fu["for"] = ""
    led, _ = step(f"cash gone, Dionysus rates {target} 5/5 and names TSLA and NVDA: NVDA is up 50%, TSLA only 5%",
                  NVDA=1.5, TSLA=1.05)
    after = next(p for p in led.pos.values() if p.und == "NVDA" and p.tag == "core").qty
    sold = [e for e in led.events if e["side"] == "sell" and e["meta"] == "x_fund"]
    assert target in unds(led), "the strong pick was bought with the freed cash"
    assert sold and parse_und(sold[0]["symbol"]) == "NVDA", "only the named winner in profit was sold"
    assert 0 < before - after < before, "only part of the winner was sold, not all of it"
    assert any(why.startswith("up only") for _, u, _, why in b.fu_said if u == "TSLA"), "TSLA (+5%) was spared"
    status = {p["symbol"]: p["status"] for p in live_status(b, led, f)["picks"]}
    assert status[target].startswith("bought after selling"), "the page says what was sold for it"
    second = next(s for s in C.UNIVERSE if s not in unds(led) and s not in ("SPY", "QQQ"))
    C.CORE_SLOTS += 1
    f.cash = 300.0
    bot.fetch_ai_picks = lambda: f"date,name,symbol,direction,conviction,why\n2026-11-09,Dionysus,{second},call,5,again\n"
    b.ai["for"] = ""
    led, _ = step("cash gone again the same day: no second sale")
    assert len([e for e in led.events if e["meta"] == "x_fund"]) == len(sold), "at most one free-up a day"
    assert second not in unds(led), "so the second pick waits"
    C.AI_FREE_UP = False
    f.cash, b.freed, b.ai["for"], b.fu_said = 300.0, {}, "", set()
    led, _ = step("free-up switched off")
    assert len([e for e in led.events if e["meta"] == "x_fund"]) == len(sold), "AI_FREE_UP=0 stops it"
    C.AI_FREE_UP, C.CORE_SLOTS = True, 3
    bot.fetch_ai_picks = bot.fetch_free_up = lambda: ""
    print(f"\n--- free-up: sold {before - after} of {before} NVDA (+50%) to buy {target}; TSLA (+5%) spared; once a day ---")


def test_dials():
    """Midas applies Dionysus's settings once a day, only inside the hard limits, and can be switched off."""
    import json
    stop0, slots0 = C.CORE_STOP, C.CORE_SLOTS
    hist = [
        {"dial": "CORE_STOP", "from": stop0, "to": round(stop0 * 0.9, 4), "effective": "2026-11-10", "status": "pending"},
        {"dial": "CORE_SLOTS", "from": slots0, "to": slots0 + 9, "effective": "2026-11-09", "status": "active"},
        {"dial": "KILL_FLOOR_PCT", "from": 0.3, "to": 0.0, "effective": "2026-11-09", "status": "active"},
        {"dial": "CORE_TP1", "from": C.CORE_TP1, "to": C.CORE_TP1 * 0.8, "effective": "2026-11-09", "status": "vetoed"},
    ]
    bot.fetch_dials = lambda: json.dumps({"history": hist})
    b, f, step = harness(trend=1)
    step("Dionysus set the stop loss; he also tried 9 more slots, the kill switch, and a vetoed change")
    assert C.CORE_STOP == round(stop0 * 0.9, 4), "a change inside the limits is in force"
    assert C.CORE_SLOTS == slots0 and C.KILL_FLOOR_PCT == 0.30, "too big a step and off-list dials are ignored"
    settings = live_status(b, b.build_ledger(f.now), f)["settings"]
    assert settings == [{"dial": "CORE_STOP", "value": C.CORE_STOP, "was": stop0}], "the page shows what is in force"
    hist[1:] = [{"dial": "CORE_DELTA", "from": C.CORE_DELTA, "to": C.CORE_DELTA * 1.1, "effective": "2026-11-11", "status": "pending"},
                {"dial": "CORE_TRAIL", "from": C.CORE_TRAIL, "to": C.CORE_TRAIL * 1.1, "effective": "2026-11-11", "status": "pending"}]
    delta0, trail0 = C.CORE_DELTA, C.CORE_TRAIL
    step("same day, file changes: nothing moves mid-session")
    assert C.CORE_DELTA == delta0, "settings change only between trading days"
    f.now += bot.dt.timedelta(days=1)
    step("next day: two changes would start at once, so neither does")
    assert (C.CORE_DELTA, C.CORE_TRAIL) == (delta0, trail0) and C.CORE_STOP == round(stop0 * 0.9, 4)
    hist[0]["status"] = "vetoed"
    f.now += bot.dt.timedelta(days=1)
    step("a person vetoed the stop-loss change")
    assert C.CORE_STOP == stop0, "a veto restores Midas's own value"
    hist[0]["status"] = "active"
    C.AI_TUNING = False
    f.now += bot.dt.timedelta(days=1)
    step("AI_TUNING=0")
    assert C.CORE_STOP == stop0, "the switch restores every value"
    C.AI_TUNING = True
    bot.fetch_dials = lambda: ""
    print("\n--- settings: limits enforced by Midas, once a day, one change at a time, veto and switch work ---")


def live_status(b, led, f):
    import live
    return live._ai_status(b, led, f.now)


def parse_und(symbol):
    return bot.parse_occ(symbol)[0]


def test_buy_the_dip():
    """In a falling market Midas buys calls on the weakest stocks and holds them through the trend check."""
    b, f, step = harness(trend=-1)
    f.range = (90.0, 89.0)   # no same-day bet in this test
    led, _ = step("falling market: expect dip calls, not puts")
    core = {s: p for s, p in led.pos.items() if p.tag == "core"}
    assert core and all(p.kind == "call" and p.dip for p in core.values()), "dip calls in a bear market"
    again = bot.Bot(dry=False)
    again.api = f
    assert all(p.dip for s, p in again.build_ledger(f.now).pos.items() if s in core), "a restart still knows they are dip calls"
    f.now = f.now.replace(hour=15, minute=35)
    led, _ = step("3:36pm, stocks still below trend: dip calls must not be sold as a trend flip")
    assert all(s in led.pos for s in core), "the trend-flip exit leaves dip calls alone"
    view, regime = b.market_view(f.now)
    C.BEAR_BUY_DIPS = False
    ranked = b.candidates(view, regime)
    C.BEAR_BUY_DIPS = True
    assert regime == "bear" and ranked and all(k == "put" for _, _, k in ranked), "the switch goes back to puts"
    print("\n--- buy the dip: calls in a falling market, kept through the trend check, restart-safe ---")


def test_switch_puts():
    """Midas sells puts up less than 50% and buys calls on them; bigger winners keep running."""
    sizes, (C.CORE_SLOT_PCT, C.ODTE_RISK_PCT) = (C.CORE_SLOT_PCT, C.ODTE_RISK_PCT), (0.20, 0.06)  # room for several puts
    b, f, step = harness(trend=-1)
    f.range = (90.0, 89.0)
    C.BEAR_BUY_DIPS = False
    led, _ = step("old rule: start with a book of puts")
    C.BEAR_BUY_DIPS = True
    puts = sorted(p.und for p in led.pos.values() if p.kind == "put")
    assert len(puts) >= 3, "the test needs several puts"
    winner = puts[0]
    C.CORE_SLOTS, slots = len(puts), C.CORE_SLOTS   # no extra names: only switches change the book
    led, _ = step(f"{winner} put +100%, the others flat: expect one switch a pass", ticks=len(puts) + 1, **{winner: 2.0})
    C.CORE_SLOTS = slots
    book = {p.und: p for p in led.pos.values() if p.tag == "core"}
    assert book[winner].kind == "put", "a big winner is held"
    for und in puts[1:]:
        assert und in book and book[und].kind == "call" and book[und].dip, f"{und} was switched into a dip call"
    sold = [e for e in led.events if e["side"] == "sell"]
    assert len(sold) == len(puts) - 1 and all(e["meta"] == "x_swap" for e in sold), "each switch is recorded"
    after = len(led.events)
    led, _ = step("next pass: nothing left to switch", ticks=2)
    assert len(led.events) == after, "no churn once the book is settled"
    C.CORE_SLOT_PCT, C.ODTE_RISK_PCT = sizes
    print("\n--- hold or switch: small puts become calls, big winners run, no churn ---")


def test_final_bet():
    """On the final-bet day: one large SPY put, nothing else, no stop, sold only at the end."""
    b, f, step = harness(trend=-1)
    f.range = (99.9, 99.0)                     # a same-day signal exists; it must be ignored that day
    saved = (C.FINAL_BET_DATE, C.END_DATE)
    C.FINAL_BET_DATE = f.now.date().isoformat()
    C.END_DATE = (f.now.date() + dt.timedelta(days=1)).isoformat()
    led, _ = step("final-bet day: expect one big SPY put and nothing else")
    fin = [p for p in led.pos.values() if p.tag == "final"]
    assert len(fin) == 1 and len(led.pos) == 1, "only the final bet is opened that day"
    assert fin[0].und == "SPY" and fin[0].kind == "put", "a SPY put"
    assert fin[0].cost >= 0.8 * C.SLEEVE_START, "it uses most of the cash"
    led, _ = step("the put loses 90%, for several passes: no stop, no kill switch", ticks=4, SPY=0.1)
    assert [p.tag for p in led.pos.values()] == ["final"], "it rides"
    led, _ = step("a second pass the same day: no second bet", ticks=2)
    assert len(led.pos) == 1
    f.now = (f.now + dt.timedelta(days=1)).replace(hour=15, minute=1)
    led, _ = step("last day, 3:01 pm: sold with everything else")
    assert not led.pos, "the end of the contest closes it"
    C.FINAL_BET_DATE, C.END_DATE = saved
    f.mult.pop("SPY", None)
    print("\n--- final bet: one big SPY put, no stop or kill switch, closed at the end ---")


def test_final_topup():
    """The day after the final bet, cash the team frees goes into more of the same put, once."""
    b, f, step = harness(trend=-1)
    f.range = (99.9, 99.0)                     # same-day signals exist; they must be ignored
    saved = (C.FINAL_BET_DATE, C.FINAL_TOPUP_DATE, C.END_DATE)
    f.cash = 30_000.0                          # like the real account: the sleeve's cash is mostly spent
    C.FINAL_BET_DATE = f.now.date().isoformat()
    C.FINAL_TOPUP_DATE = (f.now.date() + dt.timedelta(days=1)).isoformat()
    C.END_DATE = (f.now.date() + dt.timedelta(days=2)).isoformat()
    led, _ = step("final-bet day: the put")
    (sym, p0), = [(s, p) for s, p in led.pos.items() if p.tag == "final"]
    q0, cost0 = p0.qty, p0.cost
    f.cash = 500.0                             # what is left after the bet (the fake broker does not track it)
    f.now = (f.now + dt.timedelta(days=1)).replace(hour=9, minute=40)
    led, _ = step("top-up day, 9:41: too early, and no spare cash yet")
    assert led.pos[sym].qty == q0 and len(led.pos) == 1
    f.now = f.now.replace(hour=9, minute=50)
    led, _ = step("9:51 with no spare cash: nothing to add")
    assert led.pos[sym].qty == q0
    f.cash = 50_500.0                          # the team sold its stocks
    led, _ = step("the team freed $50,000: expect more of the same put, nothing else")
    assert list(led.pos) == [sym], "only the final bet, no dip calls or same-day bets"
    assert led.pos[sym].cost >= cost0 + 40_000, "the freed cash went into the put"
    q1 = led.pos[sym].qty
    f.cash = 20_000.0
    led, _ = step("more cash later the same day: still only one top-up", ticks=2)
    assert led.pos[sym].qty == q1, "one top-up a day"
    f.cash = 100_000.0
    C.FINAL_BET_DATE, C.FINAL_TOPUP_DATE, C.END_DATE = saved
    print("\n--- final bet top-up: the team's freed cash buys more of the put, once, nothing else ---")


def test_lead_lock():
    b, f, step = harness(trend=1)
    f.now += dt.timedelta(minutes=1)
    b.tick(f.now, True)                      # first pass learns SPY's starting close
    led = b.build_ledger(f.now)
    for s, p in list(led.pos.items()):       # start from an empty book
        f.pos[s] = 0
    spy_ret = b.market_view(f.now)[0]["SPY"]["px"] / b.spy_base - 1
    floor = C.LOCK_START_VALUE * (1 + spy_ret + C.LOCK_MARGIN_PCT)

    b2, f2, step2 = harness(trend=1)
    f2.equity = floor + 1_000                # a $1,000 cushion: room for $2,000 of options
    led, _ = step2("lead over SPY nearly gone: expect at most $2,000 of new bets")
    spent = sum(p.cost for p in led.pos.values())
    assert spent <= 2_000 * 1.01, f"the lock caps new bets (spent {spent:,.0f})"

    b3, f3, step3 = harness(trend=1)
    led, _ = step3("plenty of lead: expect a full book")
    assert len([p for p in led.pos.values() if p.tag == "core"]) >= max(1, int((1 - C.ODTE_RISK_PCT) / C.CORE_SLOT_PCT))
    f3.equity = floor - 5_000                # the account has fallen behind the floor
    led, _ = step3("lead gone for three passes: expect everything closed", ticks=3)
    assert not led.pos, "the lock closes everything once the lead is gone"
    print("\n--- lead lock: caps new bets as the lead shrinks, closes everything when it is gone ---")


def test_inbox(port):
    """Dionysus's inbox: only the token may post, only known kinds, only small JSON objects."""
    import datetime as _dt
    import json as _json
    import os as _os
    import urllib.error
    import urllib.request

    import live

    base = f"http://127.0.0.1:{port}/api/dionysus"

    def post(kind, body, token=None, raw=None):
        data = raw if raw is not None else _json.dumps(body).encode()
        req = urllib.request.Request(f"{base}/{kind}", data=data, method="POST",
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as err:
            return err.code

    def get(path):
        try:
            r = urllib.request.urlopen(base + path, timeout=5)
            return r.status, _json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, None

    _os.environ.pop("DIONYSUS_TOKEN", None)
    assert post("desk", {"notes": []}, "x") == 503, "no token set on the bot: the inbox is off"
    _os.environ["DIONYSUS_TOKEN"] = "s3cret-token"
    try:
        st = get("")[1]
        assert st["last_seen"] is None and st["waiting"] is True and st["quiet"] is False, \
            "just after a restart: waiting for his next check-in, not quiet"
        started = live.STARTED
        live.STARTED = started - _dt.timedelta(minutes=40)
        st = get("")[1]
        assert st["quiet"] is True and st["waiting"] is False, "no check-in 40 minutes after a restart: quiet"
        live.STARTED = started
        assert get("/desk")[0] == 404, "nothing yet"
        assert post("desk", {"notes": []}) == 401, "no token"
        assert post("desk", {"notes": []}, "wrong") == 401, "wrong token"
        assert post("orders", {"buy": "SPY"}, "s3cret-token") == 404, "only known kinds"
        assert post("desk", None, "s3cret-token", raw=b"not json") == 400
        assert post("desk", [1, 2], "s3cret-token") == 400, "only JSON objects"
        limit, live.INBOX_MAX_BYTES = live.INBOX_MAX_BYTES, 100
        assert post("desk", None, "s3cret-token", raw=b"{" + b" " * 200 + b"}") == 413, "size is capped"
        live.INBOX_MAX_BYTES = limit
        assert post("desk", {"name": "Dionysus", "notes": [{"text": "Book is balanced."}]}, "s3cret-token") == 200
        code, body = get("/desk")
        assert code == 200 and body["notes"][0]["text"] == "Book is balanced.", "the page gets what he sent"
        status = get("")[1]
        assert status["quiet"] is False and status["waiting"] is False and status["received"]["desk"], \
            "any post counts as a check-in"
        live.STARTED -= _dt.timedelta(hours=3)
        assert get("")[1]["quiet"] is False, "after a check-in, the restart time no longer matters"
        live.STARTED += _dt.timedelta(hours=3)
        assert live.inbox("desk")["body"]["name"] == "Dionysus", "Midas can read it in-process"
        live.inbox("desk")["body"]["name"] = "changed"
        assert live.inbox("desk")["body"]["name"] == "Dionysus", "readers get a copy"
        assert post("heartbeat", {"at": "now"}, "s3cret-token") == 200 and get("/heartbeat")[1] == {"at": "now"}
    finally:
        _os.environ.pop("DIONYSUS_TOKEN", None)


def test_live_dashboard():
    """The bot publishes a snapshot each pass and the page and JSON are served."""
    import json as _json
    import urllib.request

    import live

    b, f, step = harness(trend=1)
    live._last_publish["at"] = 0
    led, _ = step("one pass with the live dashboard on")
    snap = live._state["snapshot"]
    assert snap and snap["positions"], "a snapshot with the open positions is published"
    assert snap["sleeve"]["value"] > 0 and "lock" in snap and snap["log"], "it carries the sleeve, the lock and recent log lines"
    buys = [t for t in snap["trades"] if t["side"] == "buy"]
    assert buys and all(t["reason"] and t["label"] for t in buys), "the blotter lists each buy with why it was made"
    assert snap["stats"]["buys"] == len(buys) and "win_rate" in snap["stats"], "the win/loss record is published"
    assert all("upnl" in p and "dte" in p for p in snap["positions"]), "positions carry dollar P&L and days left"

    # Score a made-up history: a win, a loss and a partial sale.
    when = dt.datetime(2026, 11, 16, 15, 0, tzinfo=dt.timezone.utc)
    sym_a, sym_b = "NVDA261127P00180000", "AMD261211P00505000"
    led2 = bot.Ledger()
    led2.events = [  # in time order, as the ledger keeps them
        {"when": when, "symbol": sym_a, "side": "buy", "qty": 4, "px": 2.00, "tag": "core", "meta": "e_bear_1570"},
        {"when": when, "symbol": sym_b, "side": "buy", "qty": 1, "px": 10.00, "tag": "odte", "meta": "e_bear_9"},
        {"when": when + dt.timedelta(minutes=30), "symbol": sym_b, "side": "sell", "qty": 1, "px": 10.00, "tag": "odte", "meta": "x_flip", "pnl": 0.0},
        {"when": when + dt.timedelta(hours=2), "symbol": sym_a, "side": "sell", "qty": 2, "px": 6.00, "tag": "core", "meta": "x_half", "pnl": 800.0},
        {"when": when + dt.timedelta(days=1), "symbol": sym_a, "side": "sell", "qty": 2, "px": 1.00, "tag": "core", "meta": "x_stop", "pnl": -200.0},
    ]
    trades, stats = live.blotter(led2, when)
    sells = [t for t in trades if t["side"] == "sell"]
    assert [t["result"] for t in sells] == ["loss", "win", "even"], "newest first, each sale scored"
    assert sells[1]["pnl_pct"] == 200.0 and sells[0]["pnl_pct"] == -50.0, "P&L % is against what was paid"
    assert sells[1]["held"] == "2h 00m" and sells[0]["held"] == "1d 0h", "holding time runs from the first buy"
    assert sells[1]["reason"] == "Took profit on half" and trades[-1]["reason"].startswith("Momentum signal 15.7%")
    assert stats["wins"] == 1 and stats["losses"] == 1 and stats["win_rate"] == 50.0 and stats["profit_factor"] == 4.0
    assert stats["streak"] == {"result": "loss", "n": 1} and stats["realized"] == 600.0
    assert stats["trades_closed"] == 2 and stats["trades_won"] == 1, "a half sale and the rest count as one trade"
    assert stats["by_ticker"][0]["name"] == "NVDA" and stats["by_ticker"][0]["pnl"] == 600.0
    server = live.start_server(0)
    port = server.server_address[1]
    page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode()
    desk = urllib.request.urlopen(f"http://127.0.0.1:{port}/dionysus", timeout=5).read().decode()
    old = urllib.request.urlopen(f"http://127.0.0.1:{port}/midas", timeout=5).read().decode()
    assert "<title>Dionysus Desk</title>" in desk and "/api/dionysus/desk" in desk, "Dionysus's page reads the inbox"
    assert old == desk, "the old /midas link still works"
    assert 'href="dionysus"' in page, "the dashboard links to it"
    assert "innerHTML" not in desk, "the AI's words are set as text, never as HTML"
    mem = urllib.request.urlopen(f"http://127.0.0.1:{port}/dionysus/memory", timeout=5).read().decode()
    assert "<title>Dionysus Memory</title>" in mem and "/api/dionysus/memory" in mem and "innerHTML" not in mem, \
        "his memory page reads the inbox and shows his words as text"
    assert 'href="memory"' in page and 'href="memory"' in desk, "both dashboards link to it"
    about = urllib.request.urlopen(f"http://127.0.0.1:{port}/about", timeout=5).read().decode()
    assert "Research Overview" in about and "innerHTML" not in about and 'href="about"' in page and 'href="about"' in desk, \
        "the research overview is served and linked from both dashboards"
    assert "memory" in live.INBOX_KINDS
    state = _json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5).read())
    health = urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5).read()
    cors = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5).headers.get("Access-Control-Allow-Origin")
    assert cors == "*", "the GitHub copy of the page may read the data"
    test_inbox(port)
    server.shutdown()
    assert "<title>Midas Live</title>" in page and health == b"ok"
    assert state["sleeve"]["value"] == snap["sleeve"]["value"], "the JSON is the published snapshot"
    import os as _os
    secrets = [v for k, v in _os.environ.items() if ("KEY" in k or "SECRET" in k) and len(v) >= 8]
    assert not any(v in _json.dumps(state) for v in secrets), "no keys leak into the page"
    print("\n--- live dashboard: snapshot published, page and JSON served ---")


def test_archive():
    """The daily market archive: once a day, near the close, or late if missed."""
    import archive

    class Api:
        def __init__(self):
            self.clock_now = {"is_open": True, "timestamp": "2026-11-19T15:00:00-05:00",
                              "next_close": "2026-11-19T16:00:00-05:00"}

        def clock(self):
            return self.clock_now

        def stock_snapshots(self, symbols):
            return {s: {"latestTrade": {"p": 100.0}, "dailyBar": {"t": "2026-11-19T05:00:00Z", "c": 100.0},
                        "prevDailyBar": {"c": 99.0}} for s in symbols}

        def option_chain(self, und, **f):
            cp = "C" if f["type"] == "call" else "P"
            return {f"{und}261204{cp}00100000": {"latestQuote": {"bp": 2.0, "ap": 2.2}, "impliedVolatility": 0.5,
                                                  "greeks": {"delta": 0.5 if cp == "C" else -0.5}}}

    real = archive.ARCHIVE, archive.midas_view
    archive.ARCHIVE = Path(tempfile.mkdtemp())
    archive.midas_view = lambda: {"regime": "bear"}
    api = Api()
    real_now = archive.dt.datetime
    class Now(real_now):
        @classmethod
        def now(cls, tz=None):
            return real_now(2026, 11, 19, 20, 0, tzinfo=dt.timezone.utc)  # 3:00 pm ET
    archive.dt.datetime = Now
    try:
        assert archive.run("near", api) is None, "an hour before the close: not yet"
        assert archive.run("late", api) is None, "the late run never saves while the market is open"
        Now.now = classmethod(lambda cls, tz=None: real_now(2026, 11, 19, 20, 30, tzinfo=dt.timezone.utc))
        assert archive.run("near", api), "half an hour before the close: saved"
        assert archive.run("near", api) is None, "once a day"
        day = archive.load("2026-11-19")
        assert len(day["chains"]["SPY"]["rows"]) == 2 and day["chains"]["SPY"]["rows"][0]["iv"] == 0.5
        assert day["settings"]["CORE_TRAIL"] == C.CORE_TRAIL and day["midas"]["regime"] == "bear"
        assert not day["late"] and day["minutes_to_close"] == 30
        archive.path_for("2026-11-19").unlink()
        api.clock_now = {"is_open": False, "timestamp": "2026-11-19T20:00:00-05:00",
                         "next_close": "2026-11-20T16:00:00-05:00"}
        assert archive.run("near", api) is None, "the desk run does nothing after the close"
        assert archive.run("backup", api) and archive.load("2026-11-19")["late"], "GitHub saves a day the Mac mini missed"
        assert not archive.path_for("2026-11-19").exists(), "in its own folder, never the Mac mini's file"
        assert archive.run("backup", api) is None, "once"
        assert archive.run("late", api) and archive.load("2026-11-19")["late"], "the nightly run fills a missed day"
        archive.backup_path("2026-11-19").unlink()
        assert archive.run("backup", api) is None, "no backup when the Mac mini saved the day"
    finally:
        archive.ARCHIVE, archive.midas_view = real
        archive.dt.datetime = real_now
    print("\n--- market archive: near the close once a day, or late if missed ---")


# The contest's settings (tag contest-final). Its code paths still exist, switched
# off by Run 2's defaults, so the tests that cover them run under these values.
CONTEST = dict(
    SIGNAL="contest", START_DATE="2026-11-09", END_DATE="2026-12-02", SLEEVE_START=50_000.0,
    KILL_FLOOR_PCT=0.30, CORE_SLOTS=10, CORE_SLOT_PCT=0.40, ODTE_RISK_PCT=0.30,
    CORE_DTE_MIN=10, CORE_DTE_MAX=35, CORE_DTE_TARGET=14, CORE_DELTA=0.35, CORE_STOP=-0.80,
    CORE_MIN_DTE_EXIT=2, BEAR_BUY_DIPS=True, SWITCH_PUTS=True, AI_PICKS=True, AI_FREE_UP=True,
    AI_TUNING=True, FINAL_BET_DATE="2026-11-30", FINAL_TOPUP_DATE="2026-12-01",
    EARNINGS_EXIT_BY={"NVDA": "2026-11-17"},
    # the contest had no risk engine
    MAX_NET_BETA_DELTA_PCT=1e9, MAX_GROSS_BETA_DELTA_PCT=1e9, MAX_PREMIUM_AT_RISK_PCT=1e9,
    STRESS_MARKET_MAX_LOSS=1e9, STRESS_SINGLE_MAX_LOSS=1e9, MAX_POSITIONS_PER_CLUSTER=99,
    MAX_POSITIONS_SAME_DIRECTION=99,
    # nor brakes, streak halving or a 3 pm trim
    DD_HALVE=-9.0, DD_STOP_NEW=-9.0, DD_FLATTEN=-9.0, STREAK_LOSSES=999, TRIM_AT="99:99", TRIM_MIN_TO_CLOSE=-1,
)


def use(settings):
    """Apply settings to config; return the values they replaced."""
    saved = {k: getattr(C, k) for k in settings}
    for k, v in settings.items():
        setattr(C, k, v)
    return saved


def test_mood_flag_run2():
    """Run 2: a three-week bet against the market's mood is normal (12-1 momentum picks
    the direction); only a same-day bet against it is flagged."""
    import memory
    import types

    now = dt.datetime(2026, 12, 15, 16, 0, tzinfo=dt.timezone.utc)
    trades = [{"id": 7, "engine": "core", "underlying": "IWM", "direction": "call", "regime": "bear", "opened": "2026-12-14 10:00"},
              {"id": 8, "engine": "odte", "underlying": "SPY", "direction": "call", "regime": "bear", "opened": "2026-12-14 11:00"}]
    led = types.SimpleNamespace(pos={})
    fake = types.SimpleNamespace(api=types.SimpleNamespace(account=lambda: {"cash": "100000"}))
    out = " ".join(memory.flags(trades, [], led, fake, now, 100000.0))
    assert "#8 SPY" in out and "#7 IWM" not in out, out
    print("\n--- review: only same-day bets must follow the market's mood in Run 2 ---")


def test_earnings_calendar():
    """Midas uses the earlier of config's and the weekly calendar's earnings date."""
    import json
    import live

    today = dt.date(2026, 12, 2)
    text = json.dumps({"dates": {"AVGO": {"exit_by": "2026-12-08"}, "NVDA": {"exit_by": "2026-12-05"},
                                 "XOM": {"exit_by": "2026-12-05"}, "TSLA": {"exit_by": "soon"},
                                 "AAPL": {"exit_by": "2028-01-01"}}})
    got = bot.parse_earnings_file(text, today)
    assert got == {"AVGO": "2026-12-08", "NVDA": "2026-12-05"}, "only our stocks, real and plausible dates"
    assert bot.parse_earnings_file("not json", today) == {} and bot.parse_earnings_file("", today) == {}
    saved = dict(bot.EARNINGS_LIVE)
    bot.EARNINGS_LIVE.clear(); bot.EARNINGS_LIVE.update(got)
    try:
        assert bot.earnings_exit_by("AVGO") == "2026-12-08", "the earlier date wins (config says Dec 9)"
        assert bot.earnings_days("NVDA", today) == 3, "a stock config doesn't know about is guarded too"
        assert bot.earnings_days("AMD", today) is None
    finally:
        bot.EARNINGS_LIVE.clear(); bot.EARNINGS_LIVE.update(saved)
    # The dashboard's calendar: one refresh loads both files (the closed-market loop calls it too).
    real_fetch, macro_saved, info_saved = bot.fetch_earnings_file, list(bot.MACRO_EVENTS), dict(bot.EARNINGS_INFO)
    bot.fetch_earnings_file = lambda: json.dumps({"dates": {"AVGO": {"report": "2026-12-09", "time": "post-market",
                                                                    "exit_by": "2026-12-09"}}})
    b = bot.Bot.__new__(bot.Bot)
    try:
        b.refresh_earnings(today)
        assert bot.EARNINGS_INFO["AVGO"]["time"] == "post-market" and bot.MACRO_EVENTS, "both calendars load in one refresh"
        shown = [e["what"] for e in live._events(dt.datetime(2026, 12, 2, 15, tzinfo=dt.timezone.utc))]
        assert "AVGO earnings" in shown and any(w.startswith("Fed decision") for w in shown), shown
        assert b.refresh_earnings(today) is None, "at most once a day"
        import types, sys as _sys
        fake = types.ModuleType("__runner__")      # the bot run as a script: its module is not `bot`
        fake.MACRO_EVENTS = [{"date": "2026-12-04", "kind": "jobs", "time": "08:30", "name": "Jobs only here", "tentative": False}]
        fake.EARNINGS_INFO = {}
        _sys.modules["__runner__"] = fake
        Runner = type("Runner", (), {"__module__": "__runner__"})
        try:
            got = [e["what"] for e in live._events(dt.datetime(2026, 12, 2, 15, tzinfo=dt.timezone.utc), bot=Runner())]
            assert "Jobs only here" in got, "the page reads the calendars of the module the bot actually runs in"
        finally:
            del _sys.modules["__runner__"]
    finally:
        bot.fetch_earnings_file = real_fetch
        bot.MACRO_EVENTS[:] = macro_saved
        bot.EARNINGS_INFO.clear(); bot.EARNINGS_INFO.update(info_saved)
    src = Path(bot.__file__).read_text()
    assert "self.refresh_earnings(now.date())   # earnings and Fed/CPI/jobs dates for the page" in src, \
        "the closed-market loop refreshes the calendars, so the page has them overnight"
    print("\n--- earnings calendar: earliest date wins, bad entries dropped, both calendars on the page ---")


def main():
    import copy
    defaults = {k: copy.deepcopy(getattr(C, k)) for k in dir(C) if k.isupper()}
    use(CONTEST)
    contest_tests()
    use(defaults)               # every setting back to Run 2's defaults
    run2_tests()
    print("\nALL SIMULATION CHECKS PASSED")


def run2_tests():
    bot.fetch_ai_picks = bot.fetch_free_up = bot.fetch_dials = lambda: ""
    bot.fetch_earnings_file = lambda: ""
    test_earnings_calendar()
    test_mood_flag_run2()
    test_run2_defaults_inert()
    test_policy()
    test_evidence()
    test_page_scripts()
    test_trade_plans()
    test_journal_backfill()
    test_exposure()
    test_risk_engine()
    test_mom12_1_signal()
    test_run2_entries()
    test_phase1_rules()
    test_phase1_brakes()
    test_phase1_trim_and_capital()


def test_run2_defaults_inert():
    """Spec test 12: the contest's features stay off at Run 2's defaults."""
    print("\n--- Run 2 defaults: contest features inert ---")
    assert C.FINAL_BET_DATE == "" and C.FINAL_TOPUP_DATE == "", "no final bet"
    assert not C.LOCK_ENABLED and not C.BEAR_BUY_DIPS and not C.SWITCH_PUTS, "no lead lock, dip calls or put switching"
    assert not (C.AI_PICKS or C.AI_FREE_UP or C.AI_TUNING), "Dionysus cannot order, fund or tune trades"
    assert C.END_DATE == "" and C.SIGNAL == "mom12_1"
    assert C.SLEEVE_START == 100_000.0 and C.START_DATE == "2026-12-02"
    assert C.CORE_SLOT_PCT <= 0.015 and C.ODTE_RISK_PCT <= 0.005, "max loss per bet is small"
    assert C.CORE_DTE_TARGET == 45 and C.CORE_MIN_DTE_EXIT == 21 and C.CORE_STOP == -0.50
    assert bot.must_sell_by(dt.date(2027, 1, 15)) == dt.date(2026, 12, 25), "no end date: the time stop rules"


def test_journal_backfill():
    """A trading day with no row (GitHub skipped its runs) is filled in, in date order,
    from Alpaca's official figures; existing rows are left alone and nothing doubles."""
    print("\n--- journal fills a skipped day ---")
    FakeAlpaca.NBARS = 300
    saved_log = bot.LOG_PATH
    tmp = Path(tempfile.mkdtemp()) / "STRATEGY_LOG.md"
    try:
        b, f, _ = harness(trend=1)
        days = sorted(d for d in {b2["t"][:10] for b2 in f.daily_bars(["SPY"], "")["SPY"]})
        d1, d2, d3 = days[-4], days[-3], days[-2]          # three sessions before "today"
        use({"START_DATE": d1})
        f.closes = {days[-5]: 100_000.0, d1: 100_100.0, d2: 100_250.0, d3: 100_400.0}
        header = ("# Strategy log\n\n## Daily record\n\n| Date | Whole account | Account day | Bot's sleeve | Sleeve day | "
                  "Sleeve profit | SPY day | SPY since start | Holding at close | Trades |\n|---|---|---|---|---|---|---|---|---|---|\n")
        row3 = f"| {d3} | $100,400 | +0.15% | $100,400 | n/a | +$400 | +0.10% | +0.20% | Nothing | No trades |"
        tmp.write_text(header + row3 + "\n")
        bot.LOG_PATH = tmp
        bot.journal(b, d3)                     # an ordinary run for the latest official day...
        bot.journal(b)                          # ...and a normal run, which looks for gaps
        rows = [l[2:12] for l in tmp.read_text().splitlines() if l.startswith("| 20")]
        assert d1 in rows and d2 in rows, f"skipped days filled in: {rows}"
        assert rows == sorted(rows), "rows stay in date order"
        assert len(rows) == len(set(rows)), "no day appears twice"
        bot.journal(b)
        assert [l[2:12] for l in tmp.read_text().splitlines() if l.startswith("| 20")] == rows, "repeating changes nothing"
    finally:
        bot.LOG_PATH = saved_log
        use({"START_DATE": "2026-12-02"})
        FakeAlpaca.NBARS = 60


def test_exposure():
    """Each finished day's exposure is rebuilt from fills and closing prices, once."""
    import exposure
    import risk

    iv = exposure.implied_vol(risk.bs(100, 100, 30, 0.42, "put"), 100, 100, 30, "put")
    assert abs(iv - 0.42) < 1e-6, "the volatility behind a price is recovered"
    assert exposure.implied_vol(0.5, 110, 100, 30, "call") is None, "a stale price below intrinsic value gives none"

    day1, day2, symbol = "2026-12-02", "2026-12-03", "AAA270115P00100000"
    days = [(dt.date(2026, 9, 1) + dt.timedelta(days=i)).isoformat() for i in range(94)]
    spy = {d: 700 * (1.01 if i % 2 else 1.0) for i, d in enumerate(days)}
    bars = lambda px: [{"t": d + "T05:00:00Z", "c": c} for d, c in px.items()]
    calls = []

    class Api:
        official = {"2026-12-01": 100_000.0, day1: 101_000.0}

        def official_closes(self, period):
            return self.official

        def daily_bars(self, symbols, start):
            calls.append(start)
            return {s: bars(spy if s == "SPY" else {d: 100 * (1.02 if i % 2 else 1.0) for i, d in enumerate(days)})
                    for s in symbols}

        def option_bars(self, s, start, tf):
            return bars({day1: 6.0, day2: 6.0})

    class Fake:
        api = Api()

        def build_ledger(self, now, until=None):
            led = bot.Ledger()
            p = led.pos.setdefault(symbol, bot.Pos(symbol, "core"))
            p.qty = 2
            return led

    real, start = exposure.FILE, C.START_DATE
    exposure.FILE, C.START_DATE = Path(tempfile.mkdtemp()) / "exposure.csv", day1
    try:
        rows = exposure.update(Fake(), None)
        assert [r["date"] for r in rows] == [day1] and rows[0]["day_pct"] == 1.0, "only finished days of this run"
        assert rows[0]["premium_pct"] == round(1200 / 101_000 * 100, 1)
        assert rows[0]["net_pct"] < -10 and rows[0]["gross_pct"] == -rows[0]["net_pct"], "puts are negative exposure (beta 2)"
        Api.official = dict(Api.official, **{day2: 102_010.0})
        rows, n = exposure.update(Fake(), None), len(calls)
        assert [r["date"] for r in rows] == [day1, day2], "the next day is added"
        exposure.update(Fake(), None)
        assert len(calls) == n, "recorded days are never recomputed"
        c = exposure.compare([{"day_pct": 1, "spy_day_pct": 2, "net_pct": 50, "gross_pct": 50}])
        assert abs(c["matched"] - 0.6) < 1e-9, "SPY scaled to net exposure, at most 30% (POLICY.md)"
        assert "Risk-matched SPY" in "\n".join(exposure.section(rows)) and exposure.section([]) == []
    finally:
        exposure.FILE, C.START_DATE = real, start
    print("\n--- exposure: rebuilt per finished day, risk-matched SPY capped at 30% ---")


def test_trade_plans():
    """The dashboard's trade plans restate the bot's real rules, with the real prices."""
    import live
    print("\n--- trade plans match the rules ---")
    assert live._next_session(dt.date(2026, 12, 25)) == dt.date(2026, 12, 28), "Christmas Friday: sells Monday"
    assert live._next_session(dt.date(2026, 12, 23)) == dt.date(2026, 12, 23)
    FakeAlpaca.NBARS = 300
    try:
        b, f, step = harness(trend=1)
        f.growth.update(NVDA=0.004, TSLA=0.003, COIN=0.003)
        led, _ = step("Phase 1: positions for the plans")
        view = b.market_view(f.now)[0]
        assert led.pos
        for sym, p in led.pos.items():
            pl = live._plan(b, p, p.avg, f.now, view, led)
            rules = {r["name"]: r for r in pl["rules"]}
            assert abs(rules["Stop loss"]["trigger"] - round(p.avg * (1 + C.CORE_STOP), 2)) < 0.011
            assert rules["Time"]["trigger_date"] == live._next_session(bot.must_sell_by(p.expiry)).isoformat()
            assert "12 months ago" in pl["why"] and ("call" in pl["why"] or "put" in pl["why"]), pl["why"]
            assert f"${p.cost:,.0f}" in pl["goal"], "the most it can lose is what was paid"
            assert rules["Trailing stop"]["state"] in ("armed", "waiting") and rules["Trend turns"]["state"] == "watching"
            if p.qty >= 2:
                assert abs(rules["Take profit"]["trigger"] - round(p.avg * (1 + C.CORE_TP1), 2)) < 0.011
        snap = live._state["snapshot"]
        assert snap and all(x.get("plan") for x in snap["positions"]), "every published position carries its plan"
    finally:
        FakeAlpaca.NBARS = 60


def test_page_scripts():
    """Bug check for the web pages: every inline script must parse (node --check), and the
    main page's race scene must be present and fenced so bad data cannot stop the page."""
    import re
    import shutil
    import subprocess
    import live
    print("\n--- page scripts parse, race scene in place ---")
    pages = {k: v for k, v in vars(live).items() if isinstance(v, str) and "<script" in v and "</html>" in v.lower()}
    assert {"PAGE", "DESK_PAGE", "ABOUT_PAGE", "MEMORY_PAGE"} <= set(pages), sorted(pages)
    node = shutil.which("node")
    tmp = Path(tempfile.mkdtemp())
    for name, html in pages.items():
        for i, js in enumerate(re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, re.S)):
            if not js.strip():
                continue
            f = tmp / f"{name}_{i}.js"
            f.write_text(js)
            if node:
                r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
                assert r.returncode == 0, f"{name} script {i} does not parse:\n{r.stderr[:600]}"
    if not node:
        import os as _os
        assert not _os.environ.get("REQUIRE_NODE"), "REQUIRE_NODE is set but node is not installed"
        print("   (node not installed here: syntax not checked; the page-scripts CI job checks it)")
    page = live.PAGE
    for piece in ('id="ghost"', 'id="hero-tag"', 'id="cameo"', "function scene(", "function nextSign(",
                  "function watchHurdles(", "scene(s, played.length", "prefers-reduced-motion"):
        assert piece in page, f"race scene piece missing: {piece}"
    body = page[page.index("function scene("):page.index("function spawn(")]
    assert body.count("try {") >= 1 and "catch (e)" in body, "the scene is fenced with try/catch"
    assert "innerHTML" not in page[page.index("// ---- the race"):page.index("// ---- the race") + 6000], \
        "the scene sets text, never HTML"


def test_evidence():
    """The dashboard's evidence numbers: counts at first, ratios from EVIDENCE_MIN_DAYS on."""
    import live
    print("\n--- evidence toward the research question ---")
    rows = [{"date": "start", "account_pct": 0.0, "spy_pct": 0.0}]
    for i in range(C.EVIDENCE_MIN_DAYS + 5):    # the account steadier than SPY, both rising
        rows.append({"date": f"2026-12-{i + 2:02d}", "account_pct": 0.1 * (i + 1) + 0.05 * (-1) ** i,
                     "spy_pct": 0.1 * (i + 1) + 0.6 * (-1) ** i})
    early = live._evidence(rows[:5], {"trades_closed": 3})
    assert early == {"days": 4, "closed_trades": 3, "target": C.EVIDENCE_TARGET, "min_days": C.EVIDENCE_MIN_DAYS}, early
    later = live._evidence(rows, {"trades_closed": 9})
    assert later["days"] == C.EVIDENCE_MIN_DAYS + 5 and later["sharpe"] > later["spy_sharpe"], later
    assert later["info_ratio"] is not None
    flat = [{"date": "start", "account_pct": 0.0, "spy_pct": 0.0}] + [
        {"date": str(i), "account_pct": 0.0, "spy_pct": 0.0} for i in range(30)]
    assert live._evidence(flat, {})["sharpe"] is None, "no movement: no ratio rather than a divide by zero"


def test_policy():
    """Spec test 11: config.py stays inside POLICY.md, and Midas refuses to trade outside it."""
    import types
    import risk
    print("\n--- POLICY.md ---")
    assert risk.policy_breaches() == [], risk.policy_breaches()
    loose = types.SimpleNamespace(**{k: getattr(C, k) for k in dir(C) if k.isupper()})
    loose.CORE_SLOT_PCT, loose.LOCK_ENABLED, loose.KILL_FLOOR_PCT = 0.40, True, 0.30
    found = " ".join(risk.policy_breaches(loose))
    assert "CORE_SLOT_PCT" in found and "LOCK_ENABLED" in found and "KILL_FLOOR_PCT" in found
    root = Path(__file__).parent
    copied = set(next(l for l in (root / "Dockerfile").read_text().splitlines() if l.startswith("COPY")).split()[1:-1])
    local = {f"{m}.py" for m in ("alpaca", "bot", "config", "live", "risk")}
    assert local | {"POLICY.md"} <= copied, f"the image must contain what trading loads: missing {local | {'POLICY.md'} - copied}"
    assert "!POLICY.md" in (root / ".dockerignore").read_text(), "*.md is ignored, so POLICY.md needs an exception"
    assert risk.policy_overrides({"CORE_SLOT_PCT": "0.4", "ALPACA_API_KEY": "x"}) == ["CORE_SLOT_PCT"], \
        "a risk setting in Fly secrets is noticed; keys are not"
    import os as _os
    b, f, _ = harness(trend=1)
    _os.environ["CORE_SLOT_PCT"] = "0.015"
    try:
        try:
            b.run(once=True)
            raise AssertionError("Midas traded with an unexplained risk override")
        except SystemExit as e:
            assert e.code == 2
        _os.environ["RISK_OVERRIDE_REASON"] = "test"
        b.run(once=True)                   # with a reason it runs (and logs the reason)
    finally:
        _os.environ.pop("CORE_SLOT_PCT", None)
        _os.environ.pop("RISK_OVERRIDE_REASON", None)


def _pos(und, kind, qty, px=100.0, beta=1.0, delta=None, days=45, strike=None, iv=0.5):
    strike = strike or px
    if delta is None:
        delta = bot.est_delta(px, strike, days, iv, kind)
    return {"und": und, "kind": kind, "qty": qty, "strike": strike, "days": days,
            "px": px, "iv": iv, "beta": beta, "delta": delta}


def test_risk_engine():
    """Spec tests 2-3 and the stress test, on hand-made books."""
    import risk
    print("\n--- risk engine ---")
    eq = 100_000.0
    # One at-the-money 45-day call on a $100 stock, beta 2: 0.5 x 100 x 100 x 2 = $10k per contract.
    one = _pos("NVDA", "call", 1, beta=2.0, delta=0.5)
    m = risk.measure([one], eq)
    assert abs(m["net"] - 0.10) < 0.01 and abs(m["gross"] - m["net"]) < 1e-9, m
    assert risk.check([], dict(one, qty=3), eq) is None, "30% net fits"
    assert risk.check([], dict(one, qty=4), eq) == "net", "40% net is over the 30% cap"
    assert risk.largest_fit([], dict(one, qty=10), eq) == (3, "net"), "cut to the largest size that fits"
    # A book already over the net cap may still add a position that lowers net exposure...
    over = [dict(_pos("COIN", "put", 5, beta=3.0))]                     # about -0.75 net
    hedge = _pos("SPY", "call", 1, beta=1.0)
    assert risk.measure(over, eq)["net"] < -0.30
    assert risk.check(over, hedge, eq) in (None, "gross"), "a hedge is never refused for net exposure"
    # ...but not one that adds to it.
    assert risk.check(over, _pos("MSTR", "put", 1, beta=3.0), eq) in ("net", "gross")
    # The contest's Nov 20 book: nine puts on high-beta names, sized like the contest.
    nov20 = [_pos(u, "put", q, px=px, beta=b, strike=px * 1.05, days=14) for u, q, px, b in (
        ("PLTR", 4, 160, 2.1), ("COIN", 4, 120, 2.8), ("MSTR", 3, 95, 3.3), ("NFLX", 23, 55, 0.4),
        ("QQQ", 3, 600, 1.5), ("META", 5, 560, 1.3), ("NVDA", 10, 135, 1.6), ("AMD", 3, 400, 4.0), ("SPY", 16, 690, 1.0))]
    m = risk.measure(nov20, 196_000)
    assert m["net"] < -3 and m["stress_up"] < -0.10, f"one big bet on a falling market: {m['net']:+.0%}, {m['stress_up']:+.0%}"
    assert m["max_side"] == 9 and m["max_cluster"] == 2, "the counts alone would not have caught it"
    assert risk.check(nov20[:-1], nov20[-1], 196_000) is not None, "the ninth put would be refused"
    # Stress: one stock moving 15% on its own may cost at most 2% of equity.
    big = _pos("TSLA", "call", 20, px=400, beta=0.1, delta=0.05, strike=440, days=45, iv=0.6)
    assert risk.check([], big, eq) in ("stress_single", "premium"), risk.measure([big], eq)
    # Counts: at most 2 related stocks and 5 bets the same way.
    two = [_pos("NVDA", "call", 1, delta=0.01), _pos("AMD", "call", 1, delta=0.01)]
    assert risk.check(two, _pos("AVGO", "call", 1, delta=0.01), eq) == "cluster"
    five = [_pos(u, "call", 1, delta=0.01) for u in ("AAPL", "TSLA", "PLTR", "COIN", "SPY")]
    assert risk.check(five, _pos("NVDA", "call", 1, delta=0.01), eq) == "same_direction"
    # Beta: a stock that moves twice as much as SPY.
    spy, stock = [100.0], [100.0]
    for i in range(70):
        r = 0.01 * ((-1) ** i) + 0.002 * (i % 3)
        spy.append(spy[-1] * (1 + r))
        stock.append(stock[-1] * (1 + 2 * r))
    assert 1.8 < risk.beta(stock, spy) < 2.2 and risk.beta([1, 2], [1, 2]) == 1.0


def test_phase1_rules():
    """Spec tests 4-7 at the rule level: brakes, streak, risk read, trimming."""
    import math
    import risk
    print("\n--- Phase 1 rules ---")
    hwm = 100_000
    assert [risk.brake_level(e, hwm) for e in (100_000, 90_100, 90_000, 85_000, 80_000, 75_000, 60_000)] == \
        [0, 0, 1, 2, 2, 3, 3], "brakes at -10, -15 and -25% from the high"
    assert risk.brake_level(50_000, None) == 0
    t = lambda i: dt.datetime(2026, 12, 1, 10, tzinfo=TZ) + dt.timedelta(days=i)
    four_losses = [(t(i), -100) for i in range(4)]
    assert not risk.streak_halved(four_losses[:3]) and risk.streak_halved(four_losses), "4 losers in a row halve"
    assert risk.streak_halved([(t(0), -1), (t(1), 5), (t(2), -1), (t(3), -1), (t(4), -1)]) is False, "must be in a row"
    assert risk.streak_halved(four_losses + [(t(5), 50)]), "one winner is not enough"
    assert not risk.streak_halved(four_losses + [(t(5), 50), (t(6), 50)]), "two winners reset it"
    assert not risk.streak_halved(four_losses, new_high_at=t(5)), "a new high resets it"
    assert risk.streak_halved(four_losses, new_high_at=t(1)), "a high from before the streak does not"
    ev = [{"when": t(0), "symbol": "A", "side": "buy", "qty": 2, "tag": "core"},
          {"when": t(1), "symbol": "A", "side": "sell", "qty": 1, "tag": "core", "pnl": 10},
          {"when": t(2), "symbol": "A", "side": "sell", "qty": 1, "tag": "core", "pnl": -30},
          {"when": t(3), "symbol": "B", "side": "buy", "qty": 1, "tag": "odte"},
          {"when": t(3), "symbol": "B", "side": "sell", "qty": 1, "tag": "odte", "pnl": -5}]
    assert risk.finished_trades(ev) == [(t(2), -20)], "a half sale and the rest are one trade; 0DTE excluded"
    calm = [100 * 1.001 ** i for i in range(260)]
    assert risk.risk_read(calm)[0] == 1.0
    falling = [100 * 0.999 ** i for i in range(260)]
    assert risk.risk_read(falling)[0] == C.RISK_READ_MULT and "200-day" in risk.risk_read(falling)[1]
    wild = calm[:-5] + [calm[-6] * (1 + 0.04 * (-1) ** i) for i in range(5)]
    assert risk.risk_read(wild)[0] == C.RISK_READ_MULT and "volatility" in risk.risk_read(wild)[1]
    assert risk.risk_read(calm[:50])[0] == 1.0, "too little history: no change"
    # Trimming: a book grown past the limits comes back inside them; one inside is left alone.
    grown = [_pos("NVDA", "call", 4, beta=2.0, delta=0.9), _pos("TSLA", "call", 2, beta=2.0, delta=0.9),
             _pos("COIN", "put", 1, beta=2.0, delta=-0.5)]
    m = risk.measure(grown, 100_000)
    assert m["net"] > C.MAX_NET_BETA_DELTA_PCT
    sells, still = risk.plan_trim(grown, 100_000)
    after = [dict(p, qty=p["qty"] - sells.get(i, 0)) for i, p in enumerate(grown)]
    m2 = risk.measure(after, 100_000)
    assert not still and all(abs(m2[k]) <= cap + 1e-9 for k, cap in risk.limits().items()), m2
    assert 2 not in sells, "the put lowers net exposure, so it is not the one sold"
    assert risk.plan_trim(after, 100_000) == ({}, []), "inside the limits: nothing to sell"


def test_phase1_brakes():
    """Spec test 4 end to end: halve, stop new bets, then sell everything patiently, with
    three confirmations and no reaction to garbage quotes."""
    FakeAlpaca.NBARS = 300
    try:
        b, f, step = harness(trend=1)
        f.growth.update(NVDA=0.004, TSLA=0.003, COIN=0.003)
        led, _ = step("Phase 1: a normal first pass")
        assert b.brake == 0 and b.size_mult == 1.0 and b.risk_capital == C.SLEEVE_START
        base_cost = max(p.cost for p in led.pos.values())
        # The account's high was $112k: now about 11% below it, so new bets are halved.
        b.hwm_live = (112_000.0, f.now)
        f.growth.update(AMZN=0.004)
        led, _ = step("11% below the high: bets halved")
        assert b.brake == 1 and b.size_mult == 0.5
        assert b.sizing_base(100_000) == 50_000
        # 16% below: no new bets at all.
        b.hwm_live = (119_000.0, f.now)
        n = len(led.events)
        led, _ = step("16% below the high: no new bets", ticks=2)
        assert b.brake == 2 and len([e for e in led.events if e["side"] == "buy"]) == \
            len([e for e in led.events[:n] if e["side"] == "buy"]), "nothing bought"
        assert led.pos, "exits run as usual, but nothing is sold just for the brake"
        # Garbage quotes (zero bids) cannot fake a drawdown: positions keep their last good marks.
        b.hwm_live = (101_000.0, f.now)
        f.glitch = set(p.und for p in led.pos.values())
        led, _ = step("every option quote is garbage for three passes: no brake", ticks=3)
        assert b.brake == 0 and led.pos, "bad quotes never trigger the brake"
        f.glitch = set()
        # 26% below: sell everything, after three passes, at limit prices only.
        b.hwm_live = (135_000.0, f.now)
        led, _ = step("26% below the high, first two passes: not yet", ticks=2)
        assert led.pos and b.brake == 3, "it needs three passes in a row"
        led, _ = step("third pass: sell everything")
        assert not led.pos, "everything sold"
        brake_sales = [o for o in f.o if "x_brake" in o["client_order_id"]]
        assert brake_sales and all(o["limit_price"] is not None for o in brake_sales), "never at market"
        led, _ = step("afterwards: nothing new", ticks=2)
        assert not led.pos
        b.hwm_live = (100_000.0, f.now)
        assert base_cost > 0
    finally:
        FakeAlpaca.NBARS = 60


def test_phase1_trim_and_capital():
    """Spec tests 5 and 7: monthly risk capital; the 3 pm trim, once a day, tagged x_rebalance."""
    FakeAlpaca.NBARS = 300
    saved = use({"MAX_NET_BETA_DELTA_PCT": 0.30})
    try:
        b, f, step = harness(trend=1)
        f.growth.update(NVDA=0.004, TSLA=0.003, COIN=0.003, AMD=0.003, META=0.002)
        led, _ = step("Phase 1: positions on")
        held = sum(p.qty for p in led.pos.values())
        assert held
        # The limit tightens (as if the book had grown past it): nothing happens before 3 pm...
        C.MAX_NET_BETA_DELTA_PCT = 0.05
        led, _ = step("2:50 pm: no trim yet")
        assert sum(p.qty for p in led.pos.values()) == held
        f.now = f.now.replace(hour=15, minute=1)
        b.trimmed_day = None
        led, _ = step("3:02 pm: trimmed back inside the limits")
        assert [o for o in f.o if "x_rebalance" in o["client_order_id"]], "sales are tagged x_rebalance"
        m = risk_measure(b, led, f)
        assert abs(m["net"]) <= C.MAX_NET_BETA_DELTA_PCT + 1e-9, m["net"]
        n = len(f.o)
        led, _ = step("later the same afternoon: once a day only", ticks=2)
        assert not [o for o in f.o[n:] if "x_rebalance" in o["client_order_id"]]
        # Monthly risk capital: the first trading day's starting value, all month.
        C.START_DATE = "2026-11-02"
        f.closes = {"2026-11-27": 90_000.0, "2026-11-30": 120_000.0, "2026-12-01": 150_000.0}
        b.hwm_day = None
        f.now = f.now.replace(year=2026, month=12, day=1, hour=10)
        b.refresh_risk_state(f.now, led, 150_000.0)
        assert b.risk_capital == 120_000.0, "December sizes off Nov 30's close, not today's value"
        assert b.high_water()[0] == 150_000.0
    finally:
        C.START_DATE = "2026-12-02"
        use(saved)
        FakeAlpaca.NBARS = 60


def risk_measure(b, led, f):
    import risk
    return risk.measure(b.risk_book(led, b.market_view(f.now)[0], f.now), C.SLEEVE_START)


def test_mom12_1_signal():
    """12-1 month momentum sets the direction; the market's mood does not."""
    print("\n--- Run 2 signal: 12-1 month momentum ---")
    FakeAlpaca.NBARS = 300
    try:
        b, f, _ = harness(trend=-1)            # SPY and QQQ falling: a "bear" market
        f.growth.update(NVDA=0.004, TSLA=-0.004)
        view, regime = b.market_view(f.now)
        assert regime == "bear"
        ranked = {s: k for _, s, k in b.candidates(view, regime)}
        assert ranked.get("NVDA") == "call", "a stock rising over the year gets a call, even in a bear market"
        assert ranked.get("TSLA") == "put"
        assert view["NVDA"]["mom"] > 0 > view["TSLA"]["mom"]
        held = bot.Pos("NVDA261231C00100000", "core")
        held.kind = "call"
        assert not b.flipped(held, view["NVDA"]) and b.flipped(held, view["TSLA"]), "the flip exit follows the same signal"
    finally:
        FakeAlpaca.NBARS = 60


def test_run2_entries():
    """A full pass at Run 2's defaults: 45-day options, small bets, inside every risk limit."""
    import risk
    FakeAlpaca.NBARS = 300
    said = []
    real_log = bot.log
    bot.log = lambda m: (said.append(m), real_log(m))
    try:
        b, f, step = harness(trend=1)
        f.growth.update(NVDA=0.004, TSLA=0.003, COIN=0.003, AMD=0.003, META=0.002, AVGO=0.003)
        led, _ = step("Run 2: first pass, rising market")
        core = [p for p in led.pos.values() if p.tag == "core"]
        assert core, "it trades"
        for p in core:
            assert 30 <= (p.expiry - f.now.date()).days <= 60, "about 45 days to expiry"
            assert p.cost <= C.CORE_SLOT_PCT * C.SLEEVE_START + 1, f"max loss per bet is 1.5%: {p.cost}"
        m = risk.measure(b.risk_book(led, b.market_view(f.now)[0], f.now), C.SLEEVE_START)
        for key, cap in risk.limits().items():
            assert abs(m[key]) <= cap + 1e-9, f"{key} {m[key]:.3f} over {cap}"
        assert m["max_cluster"] <= C.MAX_POSITIONS_PER_CLUSTER and m["max_side"] <= C.MAX_POSITIONS_SAME_DIRECTION
        assert any(x.startswith("x_risk_") for x in said), "a limit cut or skipped at least one entry, and said so"
        assert b.risk_now.get("gross") is not None, "the dashboard gets the risk numbers"
        led, _ = step("a later pass: nothing new breaks a limit", ticks=3)
        m = risk.measure(b.risk_book(led, b.market_view(f.now)[0], f.now), C.SLEEVE_START)
        assert abs(m["net"]) <= C.MAX_NET_BETA_DELTA_PCT + 1e-9
    finally:
        FakeAlpaca.NBARS = 60
        bot.log = real_log


def contest_tests():
    C.CORE_MIN_STRENGTH = 0.0  # let the slow synthetic names qualify as replacements
    bot.fetch_ai_picks = bot.fetch_free_up = bot.fetch_dials = lambda: ""  # no network: nothing from Dionysus unless a test supplies it
    bot.fetch_earnings_file = lambda: ""   # no network: config's earnings dates only
    test_default_sizing()
    C.LOCK_ENABLED = True   # off in live trading; its logic stays tested
    test_lead_lock()
    C.LOCK_ENABLED = False
    test_buy_the_dip()
    test_switch_puts()
    test_final_bet()
    test_final_topup()
    test_live_dashboard()
    test_late_trail()
    test_archive()
    # The scenarios below use the original, smaller setup and exits to stay short.
    C.SLEEVE_START, C.CORE_SLOTS, C.CORE_SLOT_PCT, C.ODTE_RISK_PCT = 25_000.0, 3, 0.28, 0.06
    C.CORE_TP1, C.CORE_TRAIL, C.CORE_TRAIL_FROM = 1.0, 0.30, 1.0
    stop_now, C.CORE_STOP, C.CORE_MIN_DTE_EXIT = C.CORE_STOP, -0.50, 4
    test_lifecycle()
    test_odte_follows_regime()
    test_earnings_guard()
    test_cash_cap()
    test_peak_survives_restart()
    test_trade_memory()
    test_shadow_scoring()
    test_ai_picks()
    test_free_up()
    C.CORE_STOP = stop_now
    test_dials()


if __name__ == "__main__":
    main()
