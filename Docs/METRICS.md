# Metric reference — what works, for what

Scored over four recorded sessions (2026-08-06, 08-07, 08-10, 08-11), with
per-strike option data on the last two.

**Read this before adding any signal to any strategy.** Most of what looks
strong on one session inverts on the next, and the two failures below have each
already cost a live session.

---

## 1. The two questions are different

A strategy that buys an option makes two decisions, and a metric can be good at
one and worthless at the other:

| | Question | Scored as |
|---|---|---|
| **MAGNITUDE** | Is this symbol worth trading at all? | AUC of `\|metric\|` separating the day's top option movers from the field |
| **DIRECTION** | Which side, call or put? | AUC of `metric` separating CE-better from PE-better symbols |

Both are AUC, and that is deliberate. **Raw direction accuracy is unusable**
because it is dominated by the session's base rate: 08-10 had CE as the better
side for 76–80% of symbols, 08-11 for 34–42%. An always-positive metric scores
80% on one day and 35% on the other while carrying no information. AUC is
invariant to that balance.

Target throughout is the forward excursion of the ATM option, **ask-in /
bid-out** — what the strategy would actually have been filled at, not the
underlying move times an assumed elasticity.

---

## 2. What survived

### Magnitude: ATM option relative spread, INVERTED

| | 08-10 | 08-11 |
|---|---|---|
| +30s | 0.30 | 0.24 |
| +45s | 0.33 | 0.30 |

A **tight** spread marks the symbol that moves. This is the only metric that
held on both sessions, and it is the only one with a mechanism that does not
depend on the market cooperating: the spread is a cost paid on entry, so a 3%
spread starts the trade 3% down regardless of what happens next.

It was already the cause of 7 of 8 ODC signals being rejected on 2026-08-07
when entries were priced from mid.

Used as ODC v5's **G4**.

### Magnitude: drive × √volume

| 08-06 | 08-07 | 08-10 | 08-11 |
|---|---|---|---|
| 0.68 | 0.79 | 0.63 | 0.51 |

(at +60s; similar at +90s). Holds on three of four. Weakest on 08-11. This is
what ODC's `q_score` and the `volume_surge_min` gate approximate.

---

## 3. What failed, and how

### Everything directional flips

| Metric | 08-10 | 08-11 | |
|---|---|---|---|
| `O_prem_div` @45/60/90s | 0.41 / 0.35 / 0.31 | 0.65 / 0.68 / 0.82 | **inverts** |
| `O_ret_tilt` | 0.47 / 0.40 / 0.32 | 0.72 / 0.65 / 0.78 | **inverts** |
| `O_iv_skew` | 0.54 | 0.32 | inverts |
| `O_gamma_tilt` | 0.34 | 0.57 | inverts |

Premium divergence is the sharpest example: it is the single best directional
metric on 08-11 (0.82) and the single worst on 08-10 (0.31). **ODC v1 keyed
direction on exactly this.**

### Price drive itself is not stable either

Direction accuracy of `S_drive`:

| 08-06 | 08-07 | 08-10 | 08-11 |
|---|---|---|---|
| 52% | 64% | **40%** | 61% |

08-10 was a reverting open — the field gapped down and bounced — and on that
session nearly every metric scored below 50%. This is the residual risk in ODC
and it is **not currently solved**. Four sessions cannot support a regime
detector, and a fitted one would be the most dangerous possible overfit.

### Open-interest tilt is a static bias, not a signal

`O_oi_tilt` looks excellent — direction AUC 0.59–0.73 on both sessions, the
only directional metric to hold. It is an artefact:

| | 08-10 | 08-11 |
|---|---|---|
| OI **level** tilt @45s | 0.73 | 0.59 |
| OI **change** since open @45s | 0.56 | 0.45 |
| OI change @60s | 0.51 | 0.36 |

Per-symbol tilt correlates **r = 0.636** across the two sessions and keeps the
same sign on **78%** of symbols. The level is nearly fixed per name, so its AUC
is a persistent cross-sectional bias — it says "this symbol's calls usually
win" every single day. The actual intraday change carries nothing.

**Any metric built on a slow-moving level must be tested as a change before it
is believed.**

### Degenerate on polled tapes

`S_nticks` and parts of `S_eff` / `S_rangepos` score exactly 0.50 on the
1-second polled tapes, because a fixed sampling cadence gives every symbol the
same tick count. They only became meaningful once the tick recorder captured
per-frame data. **A metric scoring exactly 0.500 across a whole session is
almost always degenerate, not neutral.**

### Previously refuted, still refuted

| Metric | Result |
|---|---|
| `t_nd` | 0.301 on 08-06, 0.768 on 08-07 |
| net-delta inversion | 0.90 at +10s, 0.28 by +20s |
| flow agreement | 0.14, 0.13, 0.17, 0.79, 0.93, 0.56 across marks |
| acceleration | direction 36% / 34% / 40% — inverts |
| VWAP side | rejects nothing at +13s: VWAP ≈ open, so the test is satisfied tautologically by the drive sign |
| retrace from extreme | rejects nothing at +13s: the extreme *is* the current price |
| gap / pre-open settlement | `corr(settlement, open) = 1.000`, but sign matched the subsequent move only 36% of the time |

---

## 4. Rules that follow from this

1. **Score magnitude and direction separately.** A single number hides which
   decision the metric can actually inform.
2. **Use AUC, never raw accuracy**, for anything directional.
3. **A metric must hold on at least two sessions with different character**
   before it gates anything. 08-10 (reverting) and 08-11 (trending) are the
   useful pair currently available.
4. **Test levels as changes.** If only the level scores, it is a fixed bias.
5. **Prefer metrics with a cost mechanism.** Spread works partly because it is
   not a prediction at all — it is a measurable expense.
6. **Unknown is not zero.** A missing quote must not read as a perfect spread;
   an empty `ltt` must not read as 1970.
