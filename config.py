"""All strategy dials in one place. Any value can be overridden with an
environment variable of the same name (handy on a cloud host)."""
import os


def _env(name, default, cast=str):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    if cast is bool:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return cast(raw)


# ---- Sleeve -----------------------------------------------------------------
# The money the bot manages. Each step is (first trading day in effect, total).
# Add a step when the sleeve is resized so the daily record stays correct.
# Run 2: Midas trades a new paper account on its own, using all of it. The
# contest's steps ($25k, then $50k of a shared account) are in the git tag
# contest-final; nothing from the contest counts in Run 2's numbers.
SLEEVE_STEPS = [("2026-12-02", 100_000.0)]
SLEEVE_START = _env("SLEEVE_START", SLEEVE_STEPS[-1][1], float)
BOT_TAG = "optbot"              # prefix on every order the bot places
START_DATE = _env("START_DATE", "2026-12-02")  # Run 2's first day; the ledger counts orders from here
END_DATE = _env("END_DATE", "")  # "" = no end date. If set: no new trades that day, flat by 15:00 ET
# Halt and flatten at -25% (Run 2, Phase 0). Phase 1 replaces this with brakes
# measured from the high-water mark.
KILL_FLOOR_PCT = _env("KILL_FLOOR_PCT", 0.75, float)

# ---- Universe ---------------------------------------------------------------
INDEX = ["SPY", "QQQ"]  # these two set the market regime
UNIVERSE = [
    "SPY", "QQQ", "IWM",
    "NVDA", "TSLA", "AMD", "META", "AMZN", "AAPL", "MSFT", "GOOGL",
    "AVGO", "NFLX", "PLTR", "COIN", "MSTR",
]
PENNY_ALL = {"SPY", "QQQ", "IWM"}  # options quoted in $0.01 at every price

# ---- Core: momentum options (Run 2: the control strategy) ---------------------
# Direction comes from 12-1 month momentum (the stock's return from 12 months to
# 1 month ago): calls on names up, puts on names down. In the contest review it
# was the only momentum variant positive in every test, though not yet reliably;
# the contest's 5/20-day blend and the market-mood filter both read backwards on
# five years of data. SIGNAL="contest" restores the old blend and mood filter.
SIGNAL = _env("SIGNAL", "mom12_1")
# Size: a long option can lose its whole premium (a stop cannot sell through a
# gap), so each bet's premium is its maximum loss: 1.5% of capital. The exposure
# caps and stress test in the risk section decide how many fit.
CORE_SLOTS = _env("CORE_SLOTS", 8, int)
CORE_MIN_BET_SHARE = 0.25        # skip a new bet smaller than a quarter of a full-size one
CORE_SLOT_PCT = _env("CORE_SLOT_PCT", 0.015, float)  # premium per bet, of equity (contest: 0.40)
CORE_MIN_STRENGTH = 0.02    # skip names with under 2% momentum
# When SPY and QQQ are both below trend, buy CALLS on the most beaten-down stocks
# instead of puts on them. On real option prices since March 2024, calls on those
# stocks beat puts by a wide margin. It is a bet on a rebound, and it loses badly in
# a long bear market like 2022. BEAR_BUY_DIPS=0 goes back to puts.
BEAR_BUY_DIPS = _env("BEAR_BUY_DIPS", False, bool)   # contest only (in-sample); off in Run 2
# Midas decides for each put it still holds in a falling market. Up less than
# SWITCH_MAX_GAIN: sell it and buy a call on the same stock. Up more: let it run.
# On real prices since 2024, puts under +50% did better switched; bigger winners were mixed.
SWITCH_PUTS = _env("SWITCH_PUTS", False, bool)       # contest only (in-sample); off in Run 2
SWITCH_MAX_GAIN = _env("SWITCH_MAX_GAIN", 0.50, float)
SWITCH_MIN_DAYS_LEFT = 3        # no switch this close to END_DATE: too little time to repay the cost
# About 45 days to expiry, at the money, sold with 21 days left. On real prices
# 2024-26 this cut "the stock moved the right way but the option lost" from 42%
# (14-day, 0.35 delta) to 22%. Phase 2 moves to debit spreads (9%).
CORE_DTE_MIN = 30
CORE_DTE_MAX = 60
CORE_DTE_TARGET = 45
CORE_DELTA = 0.50
CORE_DELTA_TOL = 0.15
CORE_STOP = -0.50           # contest: -0.80
CORE_TP1 = 2.00             # at +200% sell half (let winners run) ...
CORE_TRAIL_FROM = 1.00      # ... and once a bet has been up 100% ...
CORE_TRAIL = 0.40           # ... exit if it falls 40% from its best price
CORE_MIN_DTE_EXIT = 21      # sell with 21 days left
# In a bet's last days (the time stop above, or END_DATE, is this close) the
# trailing stop tightens: a big winner gives back less while the clock runs out.
CORE_LATE_DAYS = 6          # calendar days before the bot must sell
CORE_TRAIL_LATE = _env("CORE_TRAIL_LATE", 0.25, float)
CORE_MAX_SPREAD = 0.15      # skip contracts with spread > 15% of mid
CORE_ENTRY_FROM = "09:45"   # Eastern time
CORE_ENTRY_TO = "15:45"
FLIP_CHECK_FROM = "15:30"   # trend-flip exits are judged near the close

# ---- Earnings ----------------------------------------------------------------
# Options get expensive before an earnings report and lose that extra value the
# moment it is out, and the stock can gap either way. For each stock reporting
# before END_DATE: the last trading day it is safe to hold (the report comes
# out after that day's close). Dates must come from the company's own notice.
#   AVGO: reports Wed 2026-12-09 after the close (Broadcom investor relations).
#   The other names report in late January 2027; add their dates once announced,
#   before any 45-day bet could still be open on them (the weekly checklist).
EARNINGS_EXIT_BY = {"AVGO": "2026-12-09"}   # hand-entered; the fallback
# Earnings dates refreshed weekly by the Mac mini from Alpha Vantage (events.py).
# Midas reads them once a day and uses the EARLIER of the two dates for a stock.
EARNINGS_URL = _env(
    "EARNINGS_URL",
    "https://raw.githubusercontent.com/jones-benjam/alpaca-options-bot/main/data/earnings.json",
)
MACRO_URL = _env(   # Fed, CPI and jobs-report dates, shown on the dashboard
    "MACRO_URL",
    "https://raw.githubusercontent.com/jones-benjam/alpaca-options-bot/main/data/macro_calendar.json",
)
EARNINGS_BLACKOUT_DAYS = 5       # no new bet this many calendar days before
HOLD_THROUGH_EARNINGS = _env("HOLD_THROUGH_EARNINGS", False, bool)

# ---- Satellite: 0DTE opening-range breakout ----------------------------------
ODTE_ENABLED = _env("ODTE_ENABLED", True, bool)
ODTE_SYMBOLS = ["SPY", "QQQ"]
ODTE_RISK_PCT = _env("ODTE_RISK_PCT", 0.005, float)  # premium per trade, of equity; under evaluation (contest: 0.30)
ODTE_MAX_PER_DAY = _env("ODTE_MAX_PER_DAY", 1, int)  # SPY and QQQ move together
ODTE_WITH_REGIME = _env("ODTE_WITH_REGIME", True, bool)  # never trade against the trend
ODTE_OTM = 0.0015           # strike about 0.15% out of the money
ODTE_BREAK_BUFFER = 0.0005  # price must clear the range by 0.05%
ODTE_STOP = -0.50
ODTE_TP1 = 1.00
ODTE_TRAIL = 0.35
ODTE_MAX_SPREAD = 0.25
ODTE_ENTRY_FROM = "10:00"
ODTE_ENTRY_TO = "14:00"
ODTE_EXIT_AT = "15:00"      # flat well before expiry

# ---- Dionysus, the AI trader (core engine only) -------------------------------
# Two names, so it is always clear who did what: Midas is this bot and its fixed
# rules; Dionysus is the AI trader (a local model on the Mac mini, trader.py).
# Each evening Dionysus suggests up to three trades from the day's signals, with a
# conviction of 1-5. The next trading day Midas tries those first, but only if its
# own rules still approve them; it never buys anything the rules reject, and
# sizing, stops and every guard rail are unchanged. AI_PICKS=0 turns this off.
AI_PICKS = _env("AI_PICKS", False, bool)   # contest only; off in Run 2
AI_TRADER = _env("AI_TRADER", "Dionysus")       # whose picks count (others only add agreement)
AI_TRADER_ALIASES = _env("AI_TRADER_ALIASES", "Midas")  # his earlier name, on picks made before Nov 19
AI_MIN_CONVICTION = _env("AI_MIN_CONVICTION", 3, int)  # weaker picks are ignored
AI_PICKS_URL = _env(
    "AI_PICKS_URL",
    "https://raw.githubusercontent.com/jones-benjam/alpaca-options-bot/main/memory/shadow_picks.csv",
)
AI_MAX_AGE_DAYS = 4             # older picks are stale (covers a long weekend)
AI_REFRESH_SECONDS = 900        # look again this often until the day's picks arrive

# Freeing cash for a strong pick. Dionysus may name up to two of Midas's open
# three-week bets that are in profit, to sell if cash (or lead-lock room) is what
# stops a pick. Midas sells only when ALL of these hold: the pick is rated
# AI_FREE_UP_MIN_CONVICTION or more and its rules approve it; a contract for it
# passed the checks; money is the only thing in the way; the named bet is up at
# least AI_FREE_UP_MIN_GAIN with a believable quote; and the sale would free
# enough for a proper-size bet. It sells only as many contracts as needed, at
# most AI_FREE_UP_MAX_PER_DAY times a day. AI_FREE_UP=0 turns this off.
AI_FREE_UP = _env("AI_FREE_UP", False, bool)   # contest only; off in Run 2
AI_FREE_UP_MIN_CONVICTION = _env("AI_FREE_UP_MIN_CONVICTION", 4, int)
AI_FREE_UP_MIN_GAIN = _env("AI_FREE_UP_MIN_GAIN", 0.10, float)   # +10% or better on what was paid
AI_FREE_UP_MAX_PER_DAY = _env("AI_FREE_UP_MAX_PER_DAY", 1, int)
AI_FREE_UP_URL = _env(
    "AI_FREE_UP_URL",
    "https://raw.githubusercontent.com/jones-benjam/alpaca-options-bot/main/memory/free_up.csv",
)


# Dionysus may change Midas's settings. Each evening he may set ONE of the dials
# below to a new value, taking effect the next trading day; a person can veto it
# before then (mac_mini/veto.sh), and the Mac mini undoes a change automatically
# if the three-week trades opened after it clearly lose. Midas re-checks every
# value itself: it must lie inside the hard limits here and move at most one step
# from the value before it, and at most one change may start on a given day.
# Anything else in the file is ignored. Only these dials: the kill switch, the
# lead lock, the end date, the same-day engine and the safety checks are not on
# the list. AI_TUNING=0 turns this off and restores every value above.
AI_TUNING = _env("AI_TUNING", False, bool)   # contest only; off in Run 2
AI_TUNING_URL = _env(
    "AI_TUNING_URL",
    "https://raw.githubusercontent.com/jones-benjam/alpaca-options-bot/main/memory/dials.json",
)
# dial: (lowest, highest, largest step; None means 25% of the value before it)
TUNING_LIMITS = {
    "CORE_MIN_STRENGTH": (0.01, 0.06, None),
    "CORE_DELTA": (0.20, 0.50, None),
    "CORE_DTE_TARGET": (14, 30, 4),
    "CORE_STOP": (-0.90, -0.65, None),
    "CORE_TP1": (1.00, 3.00, None),
    "CORE_TRAIL_FROM": (0.50, 2.00, None),
    "CORE_TRAIL": (0.25, 0.55, None),
    "CORE_SLOTS": (6, 12, 2),
    "CORE_SLOT_PCT": (0.10, 0.25, None),
    "AI_MIN_CONVICTION": (3, 5, 1),
}
TUNING_MIN_CLOSED_TRADES = 8      # no change until the bot has closed this many trades
TUNING_COOLDOWN_DAYS = 5          # a dial changed or undone is left alone this many days


def tuning_step_ok(dial, old, new):
    """Is `new` inside the hard limits and no more than one step from `old`?"""
    lo, hi, step = TUNING_LIMITS[dial]
    if not lo <= new <= hi or new == old:
        return False
    return abs(new - old) <= (step if step is not None else abs(old) * 0.25) + 1e-9


def ai_names():
    """Every name Dionysus's own picks may carry (his current and earlier names)."""
    return {AI_TRADER} | {n.strip() for n in AI_TRADER_ALIASES.replace(",", " ").split() if n.strip()}

# ---- Final bet ------------------------------------------------------------------
# On FINAL_BET_DATE, the last full trading day, Midas puts FINAL_BET_SHARE of the cash it
# can spend into one option on FINAL_BET_SYMBOL that expires on or after END_DATE, strike
# about FINAL_BET_OTM from the price, and holds it with no stop until END_DATE's 3 pm
# sell-off. Nothing else is opened that day. It exists because, 16.5 points behind SPY on
# Nov 30, only a single large bet had a real chance of finishing ahead. A put was chosen:
# a falling SPY also lowers the bar to beat, so it needed a smaller move than a call.
# FINAL_BET_DATE="" turns it off.
# LEGACY (contest only): off unless a date is set.
FINAL_BET_DATE = _env("FINAL_BET_DATE", "")
FINAL_BET_SYMBOL = _env("FINAL_BET_SYMBOL", "SPY")
FINAL_BET_KIND = _env("FINAL_BET_KIND", "put")
FINAL_BET_OTM = _env("FINAL_BET_OTM", 0.0, float)
FINAL_BET_SHARE = _env("FINAL_BET_SHARE", 1.0, float)
FINAL_BET_FROM = "09:45"
# Top-up: on FINAL_TOPUP_DATE, from 9:45 ET, any spendable cash in the ACCOUNT (not just the
# sleeve) above FINAL_TOPUP_MIN buys more of the final bet's contract, once. It is for cash
# the team frees on purpose by selling its own stocks; nothing else opens that day.
FINAL_TOPUP_DATE = _env("FINAL_TOPUP_DATE", "")   # LEGACY (contest only)
FINAL_TOPUP_MIN = _env("FINAL_TOPUP_MIN", 1000.0, float)

# ---- Risk engine (Run 2) ---------------------------------------------------------
# Checked before every new position. An entry is cut to the largest size that
# fits, or skipped, if the book after it would break a limit (and be worse than
# before it). Exposure is "SPY-equivalent dollars": delta x 100 x contracts x
# stock price x the stock's beta to SPY (60 trading days).
MAX_NET_BETA_DELTA_PCT = _env("MAX_NET_BETA_DELTA_PCT", 0.30, float)    # |net| <= 30% of equity
MAX_GROSS_BETA_DELTA_PCT = _env("MAX_GROSS_BETA_DELTA_PCT", 0.60, float)  # sum of |each| <= 60%
MAX_PREMIUM_AT_RISK_PCT = _env("MAX_PREMIUM_AT_RISK_PCT", 0.20, float)    # most the options can lose
# Stress test: the whole book repriced (Black-Scholes at each option's implied
# volatility) if SPY moves 5% (each stock by its beta), and if any one stock
# moves 15% on its own. A 5% SPY day is about 1 in 500 (Nov 23 was +4.6%).
STRESS_MARKET_MOVE = 0.05
STRESS_MARKET_MAX_LOSS = _env("STRESS_MARKET_MAX_LOSS", 0.05, float)    # of equity
STRESS_SINGLE_MOVE = 0.15
STRESS_SINGLE_MAX_LOSS = _env("STRESS_SINGLE_MAX_LOSS", 0.02, float)
MAX_POSITIONS_PER_CLUSTER = 2
MAX_POSITIONS_SAME_DIRECTION = 5
BETA_DAYS = 60
# Drawdown brakes, from the high-water mark (the account's highest value since the
# run started, or since RISK_RESUME_DATE). Phase 1 of Run 2.
DD_HALVE = -0.10        # bets halved
DD_STOP_NEW = -0.15     # no new bets; exits run as usual
DD_FLATTEN = -0.25      # sell everything and stop
# After a brake, normal sizing resumes only when a person sets RISK_RESUME_DATE
# (the high-water mark then counts from that day) and logs why in STRATEGY_LOG.md.
RISK_RESUME_DATE = _env("RISK_RESUME_DATE", "")
# Losing streak: this many losing three-week trades in a row halve the bets, until
# this many winners close or the account sets a new high (the Nov 11 backtest).
STREAK_LOSSES = 4
STREAK_RESET_WINS = 2
# The daily risk read (size only, never direction): bets are multiplied by
# RISK_READ_MULT when SPY is below its 200-day average or its last 5 days were
# more volatile than RISK_READ_VOL (annualised).
RISK_READ_VOL = 0.25
RISK_READ_MULT = 0.5
# Each day from this time the book is trimmed back inside the exposure, premium and
# stress limits (sales tagged x_rebalance), before the overnight gap.
TRIM_AT = "15:00"
TRIM_MIN_TO_CLOSE = 60   # on half days, this many minutes before the close
# Stocks that tend to move together; anything not listed is its own group.
CLUSTERS = {
    "crypto": {"COIN", "MSTR"},
    "semis": {"NVDA", "AMD", "AVGO"},
    "megacap_tech": {"AAPL", "MSFT", "GOOGL", "META", "AMZN", "NFLX"},
    "index": {"SPY", "QQQ", "IWM"},
}

# ---- Evidence (POLICY.md, "The research question") ----------------------------
# About 1,000 scored trades are needed to see a +5% edge per trade (t = 2) with
# 45-day debit spreads (contest review, error 4). Live trading gives about 40 in
# six months; the shadow books and the lab must supply the rest.
EVIDENCE_TARGET = 1000
EVIDENCE_MIN_DAYS = 20      # no Sharpe or information ratio on fewer trading days

# ---- Engine -----------------------------------------------------------------
LOOP_SECONDS = _env("LOOP_SECONDS", 60, int)
ODTE_LOOP_SECONDS = _env("ODTE_LOOP_SECONDS", 10, int)  # while a 0DTE position is open
HEARTBEAT_SECONDS = 300     # how often the status line is logged

# ---- Safety ------------------------------------------------------------------
EXIT_CONFIRMATIONS = 2      # passes a stop / trailing exit must persist before selling
KILL_CONFIRMATIONS = 3      # passes under the kill floor before flattening
MAX_TRIGGER_SPREAD = 0.50   # ignore quotes wider than this (of mid) for price exits
# Early-close days (for example the Friday after Thanksgiving): the clock-time
# rules above also fire this many minutes before the actual close.
ODTE_ENTRY_MIN_TO_CLOSE = 120
ODTE_EXIT_MIN_TO_CLOSE = 60
FLIP_MIN_TO_CLOSE = 30
CORE_ENTRY_MIN_TO_CLOSE = 15
MAX_ENTRY_ATTEMPTS = 3      # per symbol per day
QUOTE_MAX_AGE_SEC = 900     # ignore option quotes older than this
MIN_OPTION_ASK = 0.20
STATE_FILE = _env("STATE_FILE", "")

# ---- Lead lock: protects the win over SPY ----------------------------------------
# The class is graded on whether the whole account beats SPY. The lock keeps a
# floor under that: SPY's return since the start, plus a margin. The bot may hold
# options worth up to LOCK_MULTIPLIER times the account's cushion above the floor.
# A shrinking cushion stops new bets; if it is gone, the bot closes everything.
# LEGACY (contest only). Never reuse its cushion-multiplier sizing: it let
# exposure grow with profits. Run 2's risk section replaces it.
LOCK_ENABLED = _env("LOCK_ENABLED", False, bool)
LOCK_START_VALUE = 100_000.0     # the whole account at the start
LOCK_MARGIN_PCT = 0.05           # stay at least 5 points ahead of SPY
LOCK_MULTIPLIER = _env("LOCK_MULTIPLIER", 2.0, float)
