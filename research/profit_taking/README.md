# Profit taking: does Midas give its gains back? (Dec 21, 2026)

Evidence for the **Jan 4, 2027 monthly review**. Nothing here changes trading.

> **Corrected Dec 22, 2026.** The conclusion below overstates the 25% trailing stop. It was
> picked after seeing both halves, a paired test shows no measurable gain (+0.2%, +/-3.1%),
> and on its real path it would have sold MSTR at +65% on Dec 9, not held it to +119%. See
> [the Jan 4 review](../../reviews/2027-01-04.md).

## The problem, live

| Position | Best it reached | How it ended |
|---|---|---|
| COIN put | +101% | Sold Dec 9 by the trailing stop at +6% (an overnight gap) |
| NFLX puts | +40% | Nothing protected it; stopped out Dec 21 at -56% |
| MSTR put | +192% | Still open at +140%; its trailing stop would sell only at about +75% |

The account was +2.8% on Dec 4 and +0.04% on Dec 21.

**Why the rules let it happen:**
1. **The take-profit can't fire.** "Sell half at +200%" needs 2 or more contracts, and at 1.5% sizing almost every Run 2 position is one contract.
2. **The trailing stop arms late and loose.** It starts only at +100%, then allows a 40% drop from the best price.
3. **Nothing protects gains between +40% and +100%.** The other protection arms at +50% and sells at +5%.

The levels were tuned in the contest for 14-day, 0.35-delta options.

## The test

- **Paths:** `fetch_paths.py` collects the real daily closes of Run 2's kind of trade (an at-the-money option, bought 45 days before a monthly expiry and held to 21 days before). It covers the 16 names, both calls and puts, for 33 expiries from 2024 to 2026: 556 paths.
- **Replay:** `exits.py` replays 9 profit-taking rules, all written down before any results were seen. Each keeps the -50% stop and the time stop, and each is reported.
- **Selection:** a rule is chosen on the train half (expiries to June 2025) and judged on the test half (July 2025 on).
- **Output:** the full output is in `results.txt`.

## What it found

- **No rule reliably raises the average return.** The averages are noise-dominated (±9-14% per half).
- **The pre-registered pick failed out of sample.** That pick was the best train average, "sell everything at +75%". It earned +2% on test against today's +8% (average/spread 0.31 on train, 0.03 on test). That's overfitting, so it is rejected.
- **A 25% trailing stop that starts at +30% is the one rule that holds up in both halves** (momentum side, which is Run 2's signal):

| | Train: today | Train: trail 25% from +30% | Test: today | Test: trail 25% from +30% |
|---|---|---|---|---|
| Average | +19% | +22% | +8% | +8% |
| Won | 49% | 56% | 36% | 46% |
| Up 40%+, then finished at a loss | 25% | 16% | 31% | 12% |
| Lost 40% or more | 40% | 33% | 50% | 43% |
| Median | -0% | +4% | -39% | -10% |
| Average / spread | 0.21 | 0.24 | 0.08 | 0.09 |

**On the live trades,** the 25% trailing stop from +30% would have sold COIN at +51% (not +6%) and NFLX at +5% (not -56%). It would hold MSTR to a floor of +119% (not +75%).

**Proposal for the review:**
- Set `CORE_TRAIL_FROM` from 1.00 to 0.30 and `CORE_TRAIL` from 0.40 to 0.25.
- Keep the -50% stop, the time stop and the trend-flip exit as they are.

This lowers risk, so POLICY.md would allow it to take effect at once. The user chose to decide it at the Jan 4 review.

**Caveats:**
- Rules trigger on daily closes; the live bot checks every minute.
- Gaps past a trigger are as they happened, and no rule prevents them.
- About 5 years of stock data and option prices only from 2024.
