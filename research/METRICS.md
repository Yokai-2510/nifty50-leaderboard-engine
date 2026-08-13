# Metric catalogue — formulas and measured results

Every metric this project has computed, with its exact formula and how it
scored. Measured over five recorded NSE sessions; three of them (2026-08-10,
08-11, 08-12) have per-strike option data, which is what most of this rests on.

**Read §0 first.** Two methodology points invalidate most naive readings of
this data, and both have already produced wrong conclusions in this project.

---

## 0. How anything here must be scored

### 0.1 Outcome convention

All option outcomes are **entered at the ASK and marked at the BID**:

```
mfe = (max(bid) after mark − ask at mark) / ask at mark × 100
```

That is what a taker actually receives. Median relative spread on these names
is **2.14%**, so a mid-to-mid study overstates every result by roughly that
much and several metrics that look strong on mid vanish here.

### 0.2 Direction must be scored base-rate invariantly

The sessions lean opposite ways:

| session | CE was the better side | best constant rule |
|---|---|---|
| 2026-08-10 | 68–80% | 80% |
| 2026-08-11 | 34–42% | 58% |
| 2026-08-12 | 26–41% | 74% |

A metric that is always positive scores **80% on 08-10 and 35% on 08-12**
while carrying no information at all. So:

- **WR** (raw accuracy) is reported but is never the verdict.
- **EDGE** = WR − best constant rule. Only positive EDGE counts.
- **AUC** of the signed metric against `ce_better` is base-rate invariant and
  is the primary number.

Pooling the three sessions produces a ~51% base rate because the biases
cancel. **Pooled direction results are therefore a mirage** — you trade one
session at a time, not the pool.

### 0.3 Common horizon

The tapes are different lengths (08-10 runs to 15:35, 08-11 to 09:25, 08-12 to
09:40). All cross-session comparisons cap the forward window at **540 s** or
08-10 wins everything for a reason unrelated to signal.

---

## 1. Notation

```
tilt(a, b) = (a − b) / (|a| + |b|)          bounded [−1,1], symmetric, scale-free

shape(series):
    net_pct = (last − first) / first × 100
    eff     = |last − first| / Σ|pₜ − pₜ₋₁|      1.0 = straight line, ~0 = chop
    slope   = net_pct / (span_seconds / 60)      % per minute
```

`eff` is **path efficiency**. Applied to spot it is the stock's cleanliness;
applied to a premium series it is the option's. These are different metrics and
the distinction matters — see §3.

Aggressor volume (`buy_vol` / `sell_vol`) is **quote-rule (Lee-Ready)
classification of Δvtt**, not raw volume:

```
trade ≥ ask  →  buy      trade ≤ bid  →  sell
otherwise    →  tick rule vs previous price, then 50/50 split
```

Using Δvtt rather than `ltq` makes it robust to snapshot cadence.

---

## 2. Stock-side metrics

| metric | formula | measured |
|---|---|---|
| `drive_pct` | `(spot − open)/open × 100` | r = **+0.161** vs option MFE; deciles flat above the bottom bucket |
| `abs_drive_pct` | `\|drive_pct\|` | AUC 0.605 for magnitude on the full-day horizon |
| `tick_vol_pct` | `mean(\|pₜ − pₜ₋₁\| / pₜ₋₁) × 100` | denominator of `drive_sigma` |
| `drive_sigma` | `drive_pct / tick_vol_pct` | r = **+0.083**. Passed 134 of 150 symbol-days at ≥8, with the **same hit rate as no gate at all**. Deciles flat. Not a filter. |
| `stock_eff` | `\|spot − open\| / Σ\|Δspot\|` | r = **+0.036**. 11 of the 12 biggest movers on 08-10 scored below 0.45 — the gate **excludes** the winners |
| `range_pos` | `(spot − low)/(high − low)` | direction unstable across sessions |
| `n_spot_ticks` | count of spot updates | **degenerate on polled tapes** — fixed cadence gives every symbol the same count (exactly 0.500 AUC) |
| gap family | `(open − prev_close)/prev_close` | `corr(settlement, open) = 1.000` but sign matched the subsequent move only **36%** of the time |
| velocity / acceleration | half-window deltas | acceleration direction **inverts**: 36% / 34% / 40% |
| `drive × √volume` | — | magnitude 0.63–0.79; the best stock-side metric found |
| `ltt` freshness | exchange last-trade-time ≥ market open | **not a predictor — a precondition.** See §5 |

---

## 3. Option-side metrics

All computed on the **ATM strike of each side**.

### 3.1 Level and tilt

| metric | formula | measured |
|---|---|---|
| `spread_avg_pct` | `mean(relative spread CE, PE)` | magnitude AUC **0.30 / 0.24 / 0.44** (inverted — tight = mover). r = −0.664, but see the warning below |
| `participation` | `ce_buy + ce_sell + pe_buy + pe_sell` | **AUC 0.724** — best magnitude metric found. Top movers traded **2.3×** the field's option volume |
| `prem_div` | `ce_ret_pct − pe_ret_pct` | direction **flips**: 0.31 vs 0.82. This is what ODC v1 keyed direction on |
| `ret_tilt` | `tilt(ce_ret, pe_ret)` | flips |
| `aggr_tilt` | `tilt(ce_buy−ce_sell, pe_buy−pe_sell)` | WR 59% pooled, worst-session EDGE **−28** |
| `part_tilt` | `tilt(ce_buy+ce_sell, pe_buy+pe_sell)` | EDGE +1 |
| `vol_tilt` | `tilt(ce_vol, pe_vol)` | EDGE −4 |
| `oi_tilt` | `tilt(ce_oi, pe_oi)` | best worst-case (−22) but see §3.3 — it is a static bias |
| `iv_skew` | `tilt(ce_iv, pe_iv)` | consistently **inverted**, WR 43%, AUC 0.41 — the only reliably *wrong* metric |
| `gamma_tilt` | `tilt(ce_gamma, pe_gamma)` | EDGE +5 |
| `book_tilt` | `bookimb(CE) − bookimb(PE)` where `bookimb = (bid_qty−ask_qty)/(bid_qty+ask_qty)` | EDGE −2 |
| `prem_cheap` | `tilt(pe_ask, ce_ask)` | EDGE −1 |

> **`spread_avg_pct`'s r = −0.664 is largely mechanical.** You enter at the ask
> and mark at the bid, so a wide spread starts the position down by that much.
> It predicts your *outcome*, not the stock's *move*. It is a cost, not a
> forecast — which is still useful, but it is not a signal.

### 3.2 Premium-path shape (the "clean divergence" family)

Applies `shape()` to the **premium series** rather than the spot. Motivated by
sessions where the stock was flat and the options were not:

```
DRREDDY    spot −0.02%   CE +9.7%   PE −16.0%   →  +12.3%
KOTAKBANK  spot −0.40%   CE −19.0%  PE +24.7%   →  +10.1%
APOLLOHOSP spot −0.47%   CE −17.4%  PE +26.4%   →  +28.5%
```

| metric | formula |
|---|---|
| `ce_path_eff`, `pe_path_eff` | `shape(premium series).eff` |
| `clean_min` | `min(ce_path_eff, pe_path_eff)` — both legs must be clean |
| `ce_slope_pct_min`, `pe_slope_pct_min` | `shape(...).slope` |
| `opposed` | `sign(ce_net) ≠ sign(pe_net)` |
| `divergence_pct` | `ce_net_pct − pe_net_pct` |

**Measured: the pattern is real but not tradeable as tested.** Opposition alone
is worthless — 76% of symbol-days are opposed. Cleanliness looked strong at one
cell and did not survive sweeping:

| window | `clean_min ≥ 0.50` | n | WR | median | ≥10% |
|---|---|---|---|---|---|
| +60s | | 8 | 38% | −0.5% | 25% |
| +90s | | 6 | **83%** | +10.1% | 50% |
| +120s | | 8 | 88% | +5.7% | 0% |
| +180s | | 9 | 67% | +0.9% | 0% |
| +240s | | 7 | 57% | +0.0% | 0% |

WR swinging 38→83→88→67→57 on essentially the same setups is noise. Returns
also **decay with the window**, which says the move is over by the time the
divergence is clean enough to see. A full strategy built on this (10 entries
across three sessions) produced mean MFE +4.8% against mean MAE −6.9% and
**lost money**.

### 3.3 Why `oi_tilt` must not be used for direction

It scores 0.59–0.73 on both sessions, the only directional metric that appears
to hold. It is an artefact:

| | 08-10 | 08-11 |
|---|---|---|
| OI **level** tilt @45s | 0.73 | 0.59 |
| OI **change** since open @45s | 0.56 | 0.45 |
| OI change @60s | 0.51 | 0.36 |

Per-symbol tilt correlates **r = 0.636** across sessions and keeps the same
sign on **78%** of symbols. The level is nearly fixed per name — it says "this
symbol's calls usually win" every day. The intraday change carries nothing.

**Rule: any metric built on a slow-moving level must be tested as a change
before it is believed.**

---

## 4. Headline results

### 4.1 Base rates — what is actually achievable

ATM option, entered at +60s, **9-minute** forward window, 150 symbol-days:

```
reach +20%:  7%
reach +30%:  3%
reach +50%:  0 of 150
mean MFE:   +4.3%
```

Same measurement, **held to the close** (08-10, the only full-day chain):

```
horizon    mean MFE   ≥10%   ≥20%   ≥30%   ≥50%   ≥100%
9 min        +1.2%    18%     6%     4%     0%      0%
30 min       +5.0%    24%    10%     6%     2%      0%
60 min       +6.7%    30%    14%     6%     2%      0%
240 min      +9.4%    40%    18%     8%     2%      0%
375 min     +10.3%    42%    20%    10%     2%      0%
```

**The horizon, not the gates, is the binding constraint.** Large moves exist;
they take hours.

### 4.2 Direction — unsolved

`sign(drive)` at +60s picking the better side for the whole day:

```
correct on 25 of 50 = 50%      AUC 0.476
CE was better on 29 of 50, so "always buy CE" scored 58%
```

By drift size: 50%, 50%, 50%, 60%, **40%** — the largest drifts were the least
accurate. And the day's biggest option winners were flat at +60s:

```
SBIN       +68.9%   drive −0.20%
NTPC       +45.7%   drive −0.07%
TATASTEEL  +42.6%   drive +0.29%
TRENT      +25.5%   drive +0.03%
```

Full direction table, three sessions, at +60s:

| metric | 08-10 | 08-11 | 08-12 | min EDGE |
|---|---|---|---|---|
| `drive` | 35% / −45 | 72% / +14 | 70% / −2 | −45 |
| `prem_div` | 33% / −50 | 67% / +4 | 72% / −4 | −50 |
| `aggr_tilt` | 53% / −28 | 69% / +10 | 55% / −23 | −28 |
| `oi_tilt` | 68% / −12 | 52% / −6 | 51% / −22 | −22 |
| `gamma_tilt` | 45% / −33 | 58% / +2 | 68% / −0 | −33 |
| `iv_skew` | 51% / −29 | 43% / −15 | 33% / −36 | −36 |
| `book_tilt` | 55% / −35 | 59% / +6 | 30% / −53 | −53 |

**No metric has a positive edge on more than one session.**

### 4.3 Conjunctions collapse

Requiring any three gates simultaneously produces **zero signals** across 150
symbol-days. `drive≥0.5 + spread≤2 + eff≥0.45` never co-occurred once.

### 4.4 Strike selection

Pricing every strike at each real entry instant (2026-08-12):

| offset | n | mean MFE | mean MAE | mean end | mean ask |
|---|---|---|---|---|---|
| −2 | 3 | +1.5% | −11.4% | −4.7% | 121.15 |
| −1 | 3 | +2.5% | −12.0% | −4.9% | 85.58 |
| **0 (ATM)** | 4 | **+4.8%** | **−11.3%** | **−4.2%** | 55.42 |
| +1 | 4 | +4.2% | −13.5% | −6.2% | 37.50 |
| +2 | 4 | +4.7% | −13.9% | −6.9% | 24.73 |

ATM wins on all three. Spread ladder on ONGC that day: **1.47% ATM, 3.31% at
+1, 4.51% at +2**.

### 4.5 Entry limit price

| limit | fill @10s | cost vs mid | fill × mean excursion |
|---|---|---|---|
| bid | 14% | −0.79% | +0.52% |
| mid | 26% | 0.00% | +1.04% |
| mid + 25% spread | 32% | +0.50% | +1.07% |
| ask | 100% | +2.28% | **+2.80%** |
| ask × 1.005 | 100% | +2.28% | +2.80% |

**`ask × 1.005` does not cost more than `ask`** — a marketable buy limit fills
at the best offer, not at your limit. The buffer only prevents a miss.

---

## 5. `ltt` — a precondition, not a metric

When a symbol's opening trade has not printed, the feed does **not** leave
`open` empty. It leaves it at the previous close: present, plausible, wrong.

| session | symbols whose `open` never left `prev_close` in the first 300s |
|---|---|
| 2026-08-07 | 8 of 50 |
| 2026-08-10 | **18 of 50** |

Those produced the worst entries of the session, all with a forward excursion
of *exactly* +0.00%. The reliable test is `ltt ≥ market_open_epoch`.

`ltt` arrives as a **string, empty until the first trade**. Parse to `None`,
never `0` — a zero compares as 1970 and passes any staleness check.

---

## 6. Open questions

1. **Direction.** Nothing found in five sessions. This is the binding
   constraint on the whole strategy.
2. **Is `participation` (AUC 0.724) stable?** Measured on one full-day session.
   It is the strongest magnitude candidate and the most worth confirming.
3. **Does the clean-divergence pattern work at a shorter observation window,
   or with monotonicity instead of path efficiency?** It decays with window
   length, so a faster estimator might catch it before the move completes.
4. **Only 08-10 has a full-day chain.** Every horizon conclusion rests on one
   session; the recorder currently stops at 09:40.
