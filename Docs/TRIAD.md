# TRIAD — Pullback Continuation

Intraday options strategy for NSE single-stock options, traded across the
Nifty 50 universe. Session 09:30 → 15:15.

---

## 1. Objective

Buy options on a stock that is already in an established directional leg, at
the moment that leg resumes after a healthy pause.

The strategy does not attempt to predict direction or to catch the beginning of
a move. An at-the-money option returns roughly 10% for a 1% move in the
underlying, so a stock that travels 3% offers three or four separate entries,
each sufficient. Entering late with confirmation is therefore preferred to
entering early on prediction.

---

## 2. Instruments and capacity

| Item | Specification |
|---|---|
| Universe | Nifty 50 constituents |
| Instrument | Stock options, current expiry, strike chosen per §8 |
| Side | CE for long signals, PE for short. Buying only. |
| Session | 09:30 → 15:15 |
| Concurrent positions | 4 maximum |
| Same-direction positions | 3 maximum |
| Entries per symbol per day | 2 maximum |

Trading begins at 09:30 because session VWAP, volume baselines and realised
volatility are not statistically meaningful before then. The opening window is
covered by a separate strategy.

---

## 3. Data required

**Per stock, per tick:** last traded price, session open, previous close, day
high and low, cumulative traded volume, session VWAP.

**Per option strike, per tick:** last traded price, best bid and best ask with
their quoted quantities, open interest, traded volume, and the feed's greeks
(delta, gamma, implied volatility).

**Derived:** net aggressive option delta (`ND`), classified by the quote rule
(a trade at or above the ask is a buy, at or below the bid is a sell,
otherwise split at the midpoint).

### Data treatment rules

- **Missing data is unknown, never false.** An absent flow reading, an
  unrefreshed open-interest map or a missing quote reduces confidence. It never
  disqualifies a candidate.
- **Open interest is used as a level, never as a per-tick difference.** The
  exchange disseminates it approximately once per minute, so a per-tick delta is
  zero between refreshes.
- **No signal that is unavailable for part of the universe may be a required
  condition.**

---

## 4. Normalisation

Every quantity is made dimensionless per stock before any comparison across
stocks.

```
ATR_fast = median |1-minute return|   over the session so far
ATR_leg  = median |15-minute return|  over the session so far
```

Price quantities are divided by the appropriate ATR; volume quantities by that
stock's own median rate. Raw prices, returns and volumes are never compared
between stocks — without this, selection is permanently biased toward the
highest-volatility names.

All cross-stock comparison is by **percentile rank across the 50 stocks**,
which is robust to the outliers that dominate this data.

---

## 5. Metrics

Four independent families. Correlated measures are collapsed; only genuinely
separate information sources are scored.

### F1 — Tape structure
| Metric | Definition |
|---|---|
| Leg size | `(leg extreme − leg origin) / σ_stock` — the **extreme**, not spot |
| Rolling efficiency | `|Δspot over W| / Σ|tick moves in W|`, ∈ [0,1] |
| Relative strength | `return_W / ATR_fast` minus the field median of the same |

Efficiency is computed on a **rolling window**, never since the open. A
since-open denominator grows monotonically and the ratio decays mechanically
through the session regardless of what price does.

Relative strength removes index beta, isolating stock-specific movement.

**Leg size must be measured to the leg's extreme, not to spot.** Measured to
spot it falls as the stock retraces, so the leader's rank collapses during the
pullback — at exactly the moment it becomes a candidate — and the resumption can
never clear the rank cap. Measured end-to-end, using spot here cut resumption
entries from 3 to 1 with the breakout path disabled, and to 0 with it enabled.
The leg is stable across the pause, which is the entire point of tracking it.

`σ_stock` is the stock's own volatility: the longer-horizon ATR once at least
five independent samples exist, and the window's realised volatility
(median |tick return| × √n) before that. A "median" over one or two observations
is not a volatility estimate — it *is* the recent return, so dividing a move by
it yields ≈1 for every stock and destroys the ranking it was meant to make
fair.

### F2 — Participation and impact
| Metric | Definition |
|---|---|
| Participation | volume rate over W ÷ that stock's session median rate |
| Impact | `|Δspot over W| / ATR_fast ÷ volume rate` |

Low impact is scored favourably. A move achieved on **little** volume is
fragile and easily reversed; a move achieved on **rising** volume with low
price impact per unit indicates genuine absorption of opposing supply.

### F3 — Option book intent
```
imbalance = Σ(bid_qty − ask_qty) / Σ(bid_qty + ask_qty)   over ATM ±1
F3 = percentile( imbalance_trade_side − imbalance_opposite_side )
```
Quoted resting size on the option book. This updates on every quote rather than
only on trades, and it measures intent rather than completed history. It is the
only order-book information available anywhere in the system, as the underlying
feed carries no bid or ask.

### F4 — Option repricing
```
premium leadership = %Δ(mean CE premium) − %Δ(mean PE premium)   over W
IV leadership      = %Δ(mean CE IV)      − %Δ(mean PE IV)        over W
```
Aggressive call buying appears as rising call premium and rising call implied
volatility. These are present for every stock on every tick, unlike
trade-derived flow which is frequently absent.

Both changes are measured against the value **exactly W scans back**. Anchoring
them at the first sample of the session instead lets the reference drift further
away all day, so a single early repricing keeps reading as live call leadership
for hours.

### Composite
```
score = mean( F1, F2, F3, F4 )
```
Equal weighting across families. Weights are changed only when ablation
measurement (§14) demonstrates that a family carries independent value.

---

## 6. Direction

**Price decides direction. The option market may veto it, never override it.**

- Direction is the sign of the established leg.
- A trade is vetoed only if F3 or F4 **actively contradicts** that direction
  **and** sits in the bottom decile of the field.
- Neutral, weak or missing option readings are permitted.

**Volatility-repricing veto.** If CE and PE premiums are both rising
materially, the chain is repricing volatility rather than direction. No entry
in either direction.

---

## 7. Entry — the state machine

Each stock occupies one state.

```
        ┌──────────┐   score ≥ 80th pct, sustained ≥ 3W, direction stable
        │ NEUTRAL  │ ────────────────────────────────────────────────►┐
        └──────────┘                                                  │
             ▲                                                        ▼
             │  trend invalidated (GEOMETRY ONLY):            ┌──────────────┐
             │  retrace > 0.6 × leg, OR                       │   TRENDING   │
             │  no new extreme for `trend_stall_scans`        └──────────────┘
             │                                                        │
             │                    retrace between 0.2 and 0.6 × leg   │
             │                    ON DECLINING VOLUME                 ▼
             │                                                ┌──────────────┐
             └────────────────────────────────────────────────│   PULLBACK   │
                                                              └──────────────┘
                                                                      │
                              price resumes in direction AND          │
                              participation returns (part ≥ 1.0)      ▼
                                                              ┌──────────────┐
                                                              │  RESUMPTION  │──► ENTER
                                                              └──────────────┘
```

**The pullback must occur on declining volume.** A retracement on falling
volume is profit-taking into thin opposition. A retracement on rising volume is
genuine opposing supply and frequently marks a reversal rather than a pause.
This single condition separates a healthy pause from a failing trend.

**Retracement bounds are fractions of the leg itself**, not fixed percentages:
shallower than 0.2 is noise, deeper than 0.6 means the leg is broken.

**A leg is never invalidated on its score.** This looks like a reasonable
safeguard and is in fact fatal: a pullback *is* a temporary score drop by
construction — the trailing-window return turns negative on the very first scan
of the retrace, long before the retrace approaches 0.2 of the leg. A score floor
in TRENDING therefore fires on scan one of every pullback, returns the leader to
NEUTRAL, and makes the PULLBACK state — and with it the entire resumption entry
— unreachable. Measured: **zero** resumption entries across a 200-scan run.

Invalidation is geometric instead:

| Condition | Meaning |
|---|---|
| retrace > `retrace_max` | the leg is broken, not pausing |
| no new extreme for `trend_stall_scans` and no qualifying retrace | the leg fizzled |
| `pullback_max_scans` elapsed in PULLBACK | a pause that never resumes is not a pause |

RESUMPTION returns to TRENDING, not NEUTRAL: the leg is still live and may pause
and resume again. Dropping to NEUTRAL would discard the leg one scan after
confirming it — and the score is still recovering from the pullback at that
moment, so any score test there fails for the same reason as above.

### Entry conditions

An entry fires when a stock reaches RESUMPTION and all of the following hold:

1. `score` ranks in the **top 3** of the field
2. direction is not vetoed (§6)
3. the cost gate passes (§9)
4. the symbol is not already in an active episode (§10)
5. concurrent, directional and per-symbol caps allow it (§12)

### Breakout concession

A stock that holds a **top-2** score for `breakout_scans` consecutive scans
without ever pulling back, with rolling efficiency ≥ 0.7, may be entered once.
This captures sustained moves that never offer a pullback.

Two constraints keep the concession from swallowing the strategy:

1. **A resumption always outranks a breakout** when filling a slot, regardless
   of score. The pullback entry has a tighter structural stop and a better fill;
   the breakout is a fallback for legs that never pause.
2. **`breakout_scans` must mean minutes, not seconds.** At 5 scans (~5s) the
   concession armed while the leg was still running, fired, opened the episode,
   and no resumption ever got a slot — every entry in a 200-scan run was a
   breakout. The shipped default is 120.

Without both, the loosest path into a trade pre-empts the strict one it was only
meant to supplement.

---

## 8. Strike selection

For each candidate strike within ATM ±2 on the trade side:

```
ΔS = max( atr_multiple × ATR_leg,
          leg_fraction × |current leg|,
          target_floor_pct )                     ... × spot

expected return     = (δ·ΔS + ½·γ·ΔS²) / premium
liquid              = spread ≤ strike_max_spread_pct
                      AND quoted ask size ≥ intended lots
IV penalty          = 1.5 if IV is in the top decile of that stock's session
                      range, else 1.0
strike score        = expected return / (round-trip cost × IV penalty)
```

The highest-scoring liquid strike is chosen. This selects delta in the
0.35–0.60 region under most conditions and makes very low-premium strikes —
where a single tick is a large percentage — structurally unselectable.

### ΔS calibration — the arithmetic that decides whether the strategy trades

ΔS must be the **leg the strategy intends to capture**, not the noise floor.
Setting it to one unit of short-horizon ATR looks conservative and silently
disables everything:

| ΔS | Underlying move | ATM option return | 3 × cost gate | Result |
|---|---|---|---|---|
| 1 × 15-min ATR | ~0.4% of spot | ~4% | ~7.4% | **rejected — always** |
| the target leg | ~1.0% of spot | ~10% | ~7.4% | passes |

With a realistic round-trip cost of ~2.5% (spread 1.9% + charges 0.4% + 2 ×
0.1% slippage) the gate demands ~7.4%. A 0.4% underlying move cannot produce
that on any strike, so **every candidate in the universe is rejected on every
scan, all day**, and the failure is silent: no trades is indistinguishable from
no opportunities.

The `leg_fraction` term is what makes this self-correcting — a stock that has
already demonstrated it can travel is sized against its own realised leg rather
than against a short-horizon average.

---

## 9. Cost gate

```
round-trip cost = spread% + 2 × slippage buffer% + charges%

REQUIRE:  expected return  ≥  3 × round-trip cost
```

Expected return is computed at the target-leg scale (§8), not at a one-minute
scale. The gate is fully self-scaling — it responds to the instrument's own
volatility, its live greeks and its live spread, and contains no fixed rupee or
percentage floor. A setup that cannot pay its own transaction cost is not a
setup.

---

## 10. Episode hysteresis

A symbol that enters RESUMPTION opens an **episode** and cannot fire again
until its score has remained below the 50th percentile for three windows,
returning it to NEUTRAL.

Without this, a ranked system re-enters the same move repeatedly, compounding a
single incorrect read into several positions.

---

## 11. Confidence and sizing

Confidence scales position size. It never affects eligibility.

| Condition | Multiplier |
|---|---|
| Default, including absent flow or stale open interest | 1.00 |
| `ND` agrees with direction and is in the top tercile by magnitude | 1.25 |
| `ND` opposes direction and is in the top tercile by magnitude | 0.70 |
| Spot is beyond the maximum-OI strike in the trade direction | 1.15 |
| An unbreached maximum-OI strike lies within 1 ATR_leg ahead | 0.85 |

---

## 12. Risk

| Layer | Rule |
|---|---|
| Per trade | Stop at the pullback extreme ± 0.25 ATR_fast, converted to premium via delta |
| Per symbol | Maximum 2 entries per day |
| Concurrent | Maximum 4 open positions |
| Directional | Maximum 3 positions in the same direction |
| Daily | Halt entries on cumulative loss ≥ 3 × the average winner |

The directional cap matters because 50 correlated large-cap names can reverse
together on a single index move; without it a long-only options book is
effectively one large index position.

---

## 13. Regime

A long-options book requires realised movement to cover spread and time decay.

```
dispersion = cross-sectional standard deviation of volatility-normalised
             15-minute returns across the 50 stocks
activity   = median participation across the field
```

| Regime | Condition | Action |
|---|---|---|
| Active | dispersion ≥ session median | Full size |
| Quiet | dispersion < session median | Reduced size |
| Dead | dispersion in bottom quartile **and** activity < 1.0 | Stand aside |

Note that dispersion measures how much the 50 stocks differ **from each other**,
not how much they move. It is a proxy for "is there directional opportunity
anywhere", not for "does movement pay for theta". The Dead rule requires low
activity as well, which bounds the consequence of that mismatch. Sizing is
currently taken from configuration; the regime multiplier and the confidence
multiplier in §11 are recorded on each signal for measurement rather than
applied.

The strategy has no counter-trend mode. When conditions do not support
directional continuation it reduces size or stops trading rather than reversing
its logic.

---

## 14. Exits

Evaluated every scan. The first match acts.

Two **signal** exits, both keyed to structure, evaluated every scan:

| # | Exit | Condition |
|---|---|---|
| X1 | **Structure break** | Spot trades back through the level the entry was built on — the pullback extreme for a resumption, the leg origin for a breakout — by more than a noise buffer |
| X2 | **Momentum collapse** | Score **and** participation both below their floors for `collapse_min_scans` consecutive scans |

Both respect `min_hold_seconds`. On top of them, the position monitor runs
**stop-loss, trailing stop, target and end-of-day square-off from the moment of
fill**, and those are never delayed by the grace period.

X2 requires *both* conditions so that a single quiet tick cannot end a live
trade, and several consecutive scans so that a brief lull cannot either.

**Not used, and why:**

- *Time-based failure exits.* An "MFE ≥ 2% within ~46s or leave" rule produced
  36 trades and 0 winners in one session: it demanded a 2% move against a 1.9%
  spread inside 46 seconds, and it was evaluated before the minimum-hold check,
  so it bypassed that too.
- *Exits keyed to the sign of a sparsely-updating derivative.* Thin option flow
  flips sign on nearly every scan; keying an exit to it produced 2–6 second
  holds and cut a +56% MFE trade at +4%.
- *Scale-outs.* Partial exits raise measured win rate by construction while
  reducing expectancy, and the platform has no partial-exit path. If they are
  added later, expectancy per trade must be reported alongside win rate so the
  figure is not self-flattering.
- *Fixed-percentage trail arming levels* that never activate on a fast move.

---

## 15. Expected behaviour

| Property | Expectation |
|---|---|
| Entries per session | 15–25 |
| Median hold | Minutes; winners longer |
| Quiet sessions | Fewer entries; a dead regime produces none |
| Win rate | Elevated by the scale-out; judge on expectancy per trade |

Trade count is a controlled quantity — set by the top-K selection, episode
hysteresis and the daily caps — rather than an accidental consequence of how
many conditions happened to align.

---

## 16. Known limitations

**No underlying order book.** The feed provides no bid or ask for the stocks
themselves, only for options. Underlying order flow must be inferred from price
and volume, which is an approximation.

**Open interest cadence.** Open interest refreshes roughly once per minute, so
all OI-derived confidence adjustments lag by up to that interval. They are
weighted accordingly and never gate an entry.

**Option flow sparsity.** Trade-derived flow is absent for a large fraction of
the universe at any moment. It is used only for confidence, never for
selection.

**Correlation.** The universe is 50 large-cap names that frequently move
together. The directional cap addresses this but does not eliminate it.

**Spread cost.** A round trip pays the spread twice. On wide books this exceeds
any realistic gain, which is why the cost gate is a hard requirement rather than
a preference.

---

## 17. Validation gate

The following must be measured on logged tick data before capital is committed.

1. **Ex-ante identifiability.** For every ≥1% leg that occurred, reconstruct the
   score at the moment the leg began, using only information available then, and
   confirm it ranked in the top 3 in real time. If large moves do not rank
   before the fact, the scoring model is wrong and no exit adjustment corrects
   it. **This test takes priority over all others.**
2. **Conditional continuation.** Measure the probability of a further 1% move
   given RESUMPTION with a top-3 score, against the unconditional base rate.
   The lift must be material.
3. **Family ablation.** Remove F1, F2, F3 and F4 in turn. Any family whose
   removal does not degrade results carries no information and should be removed
   rather than down-weighted.
4. **Pullback versus breakout.** Measure both entry structures on identical
   candidates to confirm the pullback preference on this instrument set.
5. **Regime split.** Report all statistics separately for Active, Quiet and Dead
   regimes. Aggregate figures conceal regime dependence.
6. **Accounting.** Use one consistent mark throughout, apply verified charge
   rates, and report expectancy per trade rather than win rate alone.
