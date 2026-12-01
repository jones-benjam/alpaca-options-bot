# Investment policy: Run 2

The rules the rules must follow. Midas checks its own settings against the
limits below every time it starts, and refuses to trade if any is broken. A
test (`sim_test.py`) fails if `config.py` breaks them.

## Objective

Find out whether any strategy here has a real, out-of-sample edge, while
running at a size where being wrong is survivable. Paper trading only, on an
account Midas trades alone.

## Benchmark and how results are judged

- Benchmark: SPY, total return, over the same period.
- Judged on risk-adjusted results, not raw return: Sharpe ratio (and the
  deflated Sharpe ratio, which allows for how many variants were tried), the
  largest drop from a high, and the information ratio against SPY.
- Every closed trade is split into market, sector and stock-specific parts,
  so it is clear whether picking adds anything beyond market exposure.

## Hard limits

These are maximums (or minimums where noted). `config.py` may be stricter,
never looser.

```policy
{
  "max": {
    "CORE_SLOT_PCT": 0.015,
    "ODTE_RISK_PCT": 0.005,
    "MAX_NET_BETA_DELTA_PCT": 0.30,
    "MAX_GROSS_BETA_DELTA_PCT": 0.60,
    "MAX_PREMIUM_AT_RISK_PCT": 0.20,
    "STRESS_MARKET_MAX_LOSS": 0.05,
    "STRESS_SINGLE_MAX_LOSS": 0.02,
    "MAX_POSITIONS_PER_CLUSTER": 2,
    "MAX_POSITIONS_SAME_DIRECTION": 5,
    "STREAK_LOSSES": 4
  },
  "min": {
    "KILL_FLOOR_PCT": 0.75,
    "STRESS_MARKET_MOVE": 0.05,
    "STRESS_SINGLE_MOVE": 0.15,
    "CORE_DTE_MIN": 30,
    "CORE_MIN_DTE_EXIT": 21,
    "DD_HALVE": -0.10,
    "DD_STOP_NEW": -0.15,
    "DD_FLATTEN": -0.25
  },
  "equals": {
    "LOCK_ENABLED": false,
    "BEAR_BUY_DIPS": false,
    "SWITCH_PUTS": false,
    "AI_PICKS": false,
    "AI_FREE_UP": false,
    "AI_TUNING": false,
    "FINAL_BET_DATE": "",
    "FINAL_TOPUP_DATE": ""
  }
}
```

What they mean, in plain words:

- **Size:** a bet's premium (its maximum loss) is at most 1.5% of equity; a
  same-day bet at most 0.5%.
- **Exposure:** the book's SPY-equivalent exposure is at most 30% of equity
  net and 60% gross; the options together are worth at most 20% of equity.
- **Stress:** a 5% SPY move may cost at most 5% of equity, and a 15% move in
  any one stock at most 2%. Checked before every entry.
- **Concentration:** at most 2 positions in a group of related stocks and 5
  betting the same way.
- **Brakes, from the account's high-water mark:** -10% halves new bets, -15%
  stops new bets, -25% sells everything (patiently, with limit orders) and
  stops. Only a person can resume, by setting `RISK_RESUME_DATE` and logging why.
- **Losing streak:** 4 losing three-week trades in a row halve new bets until 2
  winners close or the account sets a new high.
- **Bet size is fixed for the month:** a percentage of the account's value at
  the start of the month, not of today's value.
- **Daily trim:** from 3 pm, the book is sold back inside the exposure, premium
  and stress limits before the overnight gap.
- **Floor:** at a 25% loss from the start Midas also sells everything and stops.
- **Expiry:** options at least 30 days out, sold with 21 days left.
- **Off:** the contest's final bet, lead lock, dip calls and put switching, and
  any say for Dionysus over orders, sizes or settings.

## How the rules may change

1. **Only at the monthly review** (the first trading day of the month), except
   safety or bug fixes, which are labelled as such in `STRATEGY_LOG.md`.
2. **With evidence from data the change was not tuned on**: walk-forward,
   out-of-sample results from the lab, recorded in `STRATEGY_LOG.md`.
3. **Raising risk waits 5 trading days** after the change is written down.
   Lowering risk may take effect at once.
4. **Never through Fly secrets.** Fly holds keys and tokens only. Midas will
   not trade if a setting named in the limits above is set in its environment,
   unless `RISK_OVERRIDE_REASON` explains why; the reason is logged.
5. **Raising this policy's limits** follows the same process. The plan allows
   at most +25% a month, and only after a month in which no drawdown brake fired.

## Dionysus

Dionysus (the local LLM) may recommend reducing risk, never increasing it. He
does not choose trades, sizes or settings, and Midas checks every number he
cites before acting on any flag.
