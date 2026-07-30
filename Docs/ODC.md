# ODC — Opening Drive Capture

Opening-window options strategy for NSE single-stock options, traded across the
Nifty 50 universe. Window 09:15 → 09:30.

---

## 1. Objective

Buy options on the few stocks whose opening move is a genuine, participated,
one-directional break — captured within the first fifteen minutes of trading.

The opening auction leaves unfinished business. An unbalanced open leaves
residual demand that must transact in the first minutes of continuous trading,
and that transaction is what the strategy trades.

---

## 2. Why this is a separate strategy

Session VWAP, session ATR and per-stock volume baselines are not statistically
meaningful in the first minutes of trading — there are too few observations to
define them. Any strategy anchored to those references is measuring noise
before roughly 09:30.

ODC substitutes references that **are** valid at the open, and hands the
session over at 09:30.

There is also no established directional leg at the open, so a
pullback-continuation structure cannot apply. ODC trades the initial impulse
instead.

---

## 3. Instruments and capacity

| Item | Specification |
|---|---|
| Universe | Nifty 50 constituents |
| Instrument | Stock options, current expiry, strike chosen per §8 |
| Side | CE for long signals, PE for short. Buying only. |
| Window | 09:15 → 09:30 |
| Maximum trades | 6 |
| Concurrent positions | 3 |
| Entries per symbol | 1 |

The window is a **deadline, not a delay**. A stock that qualifies at +20
seconds is entered at +20 seconds. Nothing is held back waiting for the window
to elapse.

---

## 4. Data required

**Per stock, per tick:** last traded price, session open, previous close,
cumulative traded volume.

**Per option strike, per tick:** last traded price, best bid and best ask with
quoted quantities, open interest, traded volume, and the feed's greeks (delta,
gamma, implied volatility).

**Derived:** net aggressive option delta (`ND`), classified by the quote rule.

Missing data is treated as unknown, never as false. Open interest is used as a
level, never as a per-tick difference.

---

## 5. Opening references

Because no session history exists, every reference used elsewhere is replaced.

| Standard reference | Opening substitute |
|---|---|
| Session VWAP | **Opening range** — the high and low of the first `or_seconds` (75). Escape is measured as `(spot − OR midpoint) / OR width`. |
| Per-stock volume baseline | That stock's **own** volume rate during the opening range |
| Session ATR | The **opening-range width**, as a percent of spot |
| Rolling window | **20 scans** — the open moves faster than the rest of the session |

The volume baseline is deliberately **per-stock, not cross-sectional**. The
obvious substitute — the field's median volume rate — is structurally biased: a
habitually heavy name sits above the field median every single day regardless of
whether anything is happening in it, so selection drifts permanently toward the
largest caps. Measured against its own opening-range rate, participation means
what it should: this stock is trading faster **than it just was**.

The range must be **frozen** before a break is defined. While it is still
forming, every new extreme *is* the range, so "breaking out of it" has no
meaning yet.

---

## 6. Metrics

The same four independent families used across the platform, computed on the
20-second window and the opening references above.

**F1 — Tape structure.** Escape from the opening range, rolling directional
efficiency `|Δspot over W| / Σ|tick moves in W|`, and relative strength against
the field median.

Efficiency is rolling by construction. Measured from the open it would decay
mechanically as path length accumulates, becoming unreachable within the very
window it governs.

**F2 — Participation and impact.** Volume rate against the cross-sectional
median, and price movement per unit of volume. A break on little volume is
fragile; a break on rising volume with low price impact indicates real
absorption of opposing supply.

**F3 — Option book intent.** Quoted resting size imbalance,
`Σ(bid_qty − ask_qty) / Σ(bid_qty + ask_qty)` across ATM ±1, differenced
between the trade side and the opposite side. This updates on every quote and
measures intent rather than completed history.

**F4 — Option repricing.** Premium leadership and implied-volatility leadership
between the call and put sides. Present for every stock on every tick, unlike
trade-derived flow.

```
score = mean( F1, F2, F3, F4 )        equal weighting across families
```

All comparison across stocks is by percentile rank, on volatility-normalised
inputs.

---

## 7. Entry

Direction is the sign of the break from the opening range. The option market
may veto it — only when actively contradicting and extreme — but never
overrides it. If CE and PE premiums are both rising materially, the chain is
repricing volatility rather than direction and no entry is taken.

An entry fires when **all** of the following hold:

| # | Condition |
|---|---|
| 1 | Spot has broken the opening range in the signal direction |
| 2 | Participation ≥ 1.2 against the cross-sectional baseline — the break is participated |
| 3 | Rolling efficiency ≥ 65th percentile of the field — the break is clean |
| 4 | `score` ranks in the **top 2** of the field |
| 5 | `score` ≥ 90th percentile — the open is noisy and demands a clearer leader |
| 6 | Direction not vetoed |
| 7 | Cost gate passes (§9) |

### Dip-then-rip

Stocks that open against their eventual direction, reverse, and then run are
among the strongest opening moves. All windows here are rolling, so such a
stock scores highly the moment its reversal establishes.

There is no gap-alignment veto, no requirement to be at a session extreme, and
no requirement that the drive began at 09:15:00 — each of which would exclude
this pattern by construction.

---

## 8. Strike selection

For each candidate strike within ATM ±2 on the trade side:

```
ΔS = max( or_width_multiple × OR width,
          escape_fraction × distance already travelled out of the range,
          target_floor_pct )                     ... × spot

expected return     = (δ·ΔS + ½·γ·ΔS²) / premium
liquid              = spread ≤ strike_max_spread_pct
                      AND quoted ask size ≥ intended lots
IV penalty          = 1.5 if IV is in the top decile for that stock, else 1.0
strike score        = expected return / (round-trip cost × IV penalty)
```

The highest-scoring liquid strike is chosen.

**ΔS must be the move the trade is trying to capture.** Sized against a single
unit of a short-horizon volatility estimate, an ATM option returns ~4% against a
~7.4% requirement — so every candidate is rejected on every scan and the window
closes having traded nothing, indistinguishably from a genuinely flat open. The
escape term makes it self-correcting: a stock that has already travelled a long
way out of its range is sized against that distance rather than against the
range it left behind.

**The liquidity condition is critical at the open.** Option books in the first
minutes are frequently extremely wide — spreads of 80% or more occur. A round
trip pays the spread twice, so such a book loses a large fraction of the premium
at the instant of entry regardless of how good the signal is.

---

## 9. Cost gate

```
round-trip cost = spread% + 2 × slippage buffer% + charges%

REQUIRE:  expected return ≥ 3 × round-trip cost
```

Self-scaling to the instrument's volatility, live greeks and live spread. No
fixed floor. This is the condition that makes very low-premium and very wide
strikes unselectable at the open.

---

## 10. Confidence and sizing

Confidence scales size and never affects eligibility.

| Condition | Multiplier |
|---|---|
| Default, including absent flow | 1.00 |
| `ND` agrees with direction, top tercile by magnitude | 1.25 |
| `ND` opposes direction, top tercile by magnitude | 0.70 |

---

## 11. Exits

Evaluated every scan. The first match acts.

Two **signal** exits, deliberately looser than TRIAD's — ODC rides violent
opening momentum, and a tight exit clips exactly the burst it exists to capture:

| # | Exit | Condition |
|---|---|---|
| X1 | **Structure break** | Spot returns through the **far** side of the opening range, by more than a noise buffer |
| X2 | **Participation collapse** | Participation below its opening baseline **and** score below the field median, for `collapse_min_scans` consecutive scans |

On top of them the position monitor runs **stop-loss, trailing stop, target and
end-of-day square-off from the moment of fill**.

X1 measures against the **far** edge of the range on purpose. Exiting at the
break level instead would stop out the dip-then-rip pattern at its worst
moment — and that pattern is among the strongest opening moves there is.

Exits are not keyed to time elapsed, nor to the sign of any sparsely-updating
derivative. Scale-outs are not used: partial exits raise measured win rate by
construction while reducing expectancy, and the platform has no partial-exit
path.

Positions are not force-closed at 09:30. The window governs **entries** only;
an open position is managed by the exit ladder for as long as it remains valid.

---

## 12. Risk

| Layer | Rule |
|---|---|
| Per trade | Stop at the opposite side of the opening range, converted to premium via delta |
| Per symbol | One entry |
| Concurrent | Maximum 3 open positions |
| Directional | Maximum 2 in the same direction |
| Daily | Maximum 6 entries |

---

## 13. Expected behaviour

| Property | Expectation |
|---|---|
| Entries per session | 5–6 in an active open; fewer or none in a flat one |
| Time to entry | Typically within the first 30–180 seconds |
| Median hold | Minutes |
| Character | Few positions, each on a stock breaking cleanly with participation |

A flat, rangebound open producing no qualifying break is expected to produce no
trades. That is correct behaviour rather than a failure.

---

## 14. Known limitations

**Opening spreads.** Option books are at their widest in the first minutes.
The liquidity condition and the cost gate reject the worst of them, but this
also means some genuinely strong movers are untradeable because their options
cannot be entered economically.

**Sparse data at the open.** Flow and open-interest readings may be absent or
stale in the first seconds. They contribute confidence only and never gate.

**One window per day.** The window does not reopen. A configuration or data
fault at the open costs the entire session with no opportunity to recover it
later.

**No underlying order book.** The feed carries no bid or ask for the stocks
themselves. Underlying pressure is inferred from price and volume.

---

## 15. Validation gate

To be measured on logged tick data before capital is committed.

1. **Ex-ante identifiability.** For each stock that produced a large opening
   move, reconstruct its score at the moment the break occurred and confirm it
   ranked in the top 2 in real time. Identifying strong movers after the close
   is not evidence that they were identifiable when the decision had to be made.
2. **Break quality.** Confirm that breaks passing the participation and
   efficiency conditions continue further than those that fail them.
3. **Family ablation.** Remove each of F1–F4 in turn; any family whose removal
   does not degrade results should be removed rather than down-weighted.
4. **Execution quality.** Compare realised entry prices against the quoted
   midpoint. A large gap indicates spread cost is consuming the edge and the
   liquidity condition must be tightened.
5. **Accounting.** One consistent mark throughout, verified charge rates, and
   expectancy per trade reported alongside win rate.
