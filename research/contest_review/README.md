# Contest review: eight errors, measured (Dec 1, 2026)

The evidence behind Run 2's design. Each script reproduces one finding. Run
from the repo root. The ones marked *network* need Alpaca paper keys in `.env`,
and only read market data.

| Script | Question | Answer |
|---|---|---|
| `e1_selection.py` *network* | Did the contest's profit come from picking stocks or from the market? | Mostly market. Favourable move: +1.8% market, +0.7% selection. Selection's link to profit was 0.36 vs 0.57 for the market. The rules' selection edge has t about 1.1. |
| `e1_regime_signals.py` *network* | Is there a faster market-mood signal than the 20-day EMA? | No. Every trend signal on SPY 2021-26 pointed slightly the wrong way over 1 and 5 days, and faster ones were worse and flipped more. |
| `e1_regime_followups.py` *network* | Is that stable? What can be read? | Wrong-way in 5 of 6 years. The last 5 days' direction vs the next 5: -0.10. Volatility: +0.51. Below the 200-day average, next-month volatility is 24% vs 13%. |
| `e1_first_half_hour.py` *network* | Does the first half hour predict the rest of the day? | 53% of days; 59% after a big first move (68 days). Too weak to rely on. |
| `e1_sector_momentum.py` *network* | Does momentum measured against each stock's sector fund pick winners? | No. Over 63 monthly tests, no variant was significant. 12-1 month momentum was the only one positive throughout (IC +0.03, t +0.5). |
| `e2_exposure.py` *network* | How big was the Nov 20 book really? | Nine puts were about -930% of the sleeve in SPY-equivalent exposure: 1.6 independent bets. The model's -39% at SPY +5% matched Nov 23. |
| `e3_sizing.py` | Same trades, different bet sizes? | Fixed-size bets would have ended +53% instead of -71%. 1.5% max-loss sizing: worst drop -7%. |
| `e4_instruments.py` *network*, `e4_instruments_report.py` | Which option converts a right call into a profit? | Real prices, 2,190 trades: none has an edge on its own. "Stock moved the right way, trade still lost": 42% (14-day, 0.35 delta) vs 9% (45-day debit spread). Trades needed to detect a +5% edge: 6,260 vs 990. Results in `e4_instruments.csv`. |
| `e8_gaps.py` *network* | How big are gaps, and does selling into one hurt? | SPY 1-in-500 day: 5.4%. A single stock beyond its beta: 18.7%. Selling at a gap open was not worse on average, so the defence is sizing before the gap. |

Error 5 (rule changes made after P&L) and error 7 (operational failures) come
from `contest_2026/STRATEGY_LOG.md` and the git history; error 6 from
`contest_2026/memory/`. Their findings are in `STRATEGY_LOG.md` at the repo
root.

Caveats: about five years of daily data (Alpaca's IEX bars start in 2020),
option prices from Feb 2024 only, and a small, tech-heavy universe of 16 names.
Nothing here was tuned and then evaluated on the same data. These are
measurements of the contest's design, not strategies.
