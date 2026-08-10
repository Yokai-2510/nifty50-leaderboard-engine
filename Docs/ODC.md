# ODC — Opening Drive Capture v4

Market-open options strategy for NSE single-stock options. Observes all 50 Nifty
constituents from 09:15 and enters, at most once per symbol, the few names in a
genuine one-directional drive.

Implemented in `Backend/modules/strategy/odc.py`.

| Version | Date | Change |
|---|---|---|
| v1 | — | three-vote direction on `sign(d_ce − d_pe)` |
| v2 | 2026-08-05 | cross-sectional percentile ranking of rate families |
| v3 | 2026-08-06 | ranking deleted; absolute per-symbol gates |
| v4 | 2026-08-11 | G0 data-integrity gate; persistence raised to 2 |

---

## 1. Thesis

The opening auction leaves unfinished business. An unbalanced open leaves
residual demand that must transact in the first minutes of continuous trading,
and ATM option premiums move violently while it does.

The window is a **deadline, not a delay** — a qualifying symbol fires the moment
it locks. If nothing qualifies before the window closes, ODC trades nothing that
session.

Forward *close* over the window is approximately zero at every entry time while
forward *excursion* is +0.3% to +0.6%. The move is a spike, not a trend, so the
exit must take the excursion rather than hold for a level.

---

## 2. Why the ranking was deleted (v2 → v3)

At 09:15 every level-based metric starts from the same place:

| Metric at the open | Value |
|---|---|
| return since open | 0 for every symbol |
| path efficiency | 1.0 for every symbol |
| premium divergence | 0 for every symbol |

A cross-sectional z-score of a metric whose values are identical has **zero
dispersion**. It is not weak — it is undefined. Measured on 2026-08-05 at
09:15:05, the efficiency proxy across 49 symbols had `std = 0.0000`.

v2 handled that with dispersion gating, but the deeper problem is structural:
**a ranking always has a top, even when the field has not separated.** On its
first live open (2026-08-06) v2 filled all five slots between +3s and +5s, on
symbols that finished 21st, 32nd, 41st, 47th and 50th of 50 by end-of-window
move. The three biggest opportunities of the morning — HINDALCO −1.53%,
JIOFIN +1.53%, TITAN +1.47% — were never entered because the slots were gone.

v3 replaced ranking with absolute pass/fail gates on quantities that are
scale-free *per symbol*, so a single cut is fair across all 50 names and the
gate itself decides when the field has separated. No cross-sectional
comparison survives anywhere in the entry path.

---

## 3. Why G0 exists (v3 → v4)

Every quantity in this strategy is built from `(spot − open)`. v3 never checked
whether `open` referred to today.

When a symbol's opening trade has not printed, the feed does not leave `open`
empty — it leaves it sitting at the previous close. The value is present,
plausible, and wrong. Drive is then measured from yesterday's close, so
ordinary overnight drift reads as opening momentum.

Measured on the recorded tapes, counting symbols whose `open` never became
distinct from `prev_close` during the first 300 seconds:

| Session | Symbols on a fabricated baseline |
|---|---|
| 2026-08-07 | 8 of 50 |
| 2026-08-10 | **18 of 50** |

On 2026-08-10 that is 36% of the universe, and those symbols produced the
session's worst entries:

| Symbol | Side | Gap | Forward MFE | Forward MAE |
|---|---|---|---|---|
| TMPV | PE | 0.00% | **+0.00%** | −1.86% |
| ASIANPAINT | PE | 0.00% | **+0.00%** | −0.55% |
| SUNPHARMA | PE | 0.21% | **+0.00%** | −0.57% |
| MAXHEALTH | PE | −0.05% | **+0.00%** | −0.69% |

A forward excursion of *exactly* +0.00% is not a market outcome. It is what a
symbol that is barely ticking looks like.

### 3.1 This also explains the side asymmetry — without encoding it

Pooled across the three recorded sessions, before G0:

| Side | n | mean MFE | mean MAE | MFE/MAE |
|---|---|---|---|---|
| CE | 16 | +0.714% | −0.134% | **5.34** |
| PE | 14 | +0.264% | −0.592% | **0.45** |

CE beat PE in all three sessions individually. That is exactly what a signed
rule fitted to three days would look like, so it is **not** encoded as "prefer
calls."

The mechanism above explains it without assuming direction: with `open` pinned
to the previous close, any drift *below* that close reads as a down-drive, so
the artefact lands almost entirely on the put side. G0 removes the cause. If a
PE deficit survives on a larger sample, that is a separate finding needing its
own evidence.

### 3.2 Measured effect

Replay of all three recorded opens through `compute_scan`, at the live
`max_stocks: 8`, measuring forward excursion and drawdown to +15 min:

| Variant | n | mean MFE | mean MAE | MFE/MAE | sum MFE |
|---|---|---|---|---|---|
| v3 as shipped (confirm 1) | 21 | +0.507% | −0.397% | 1.28 | +10.65% |
| + G0 | 19 | +0.554% | −0.334% | 1.66 | +10.52% |
| **+ G0, confirm 2** | 17 | **+0.580%** | **−0.261%** | **2.22** | +9.86% |
| + G0, confirm 3 | 16 | +0.577% | −0.268% | 2.15 | +9.23% |
| + G0, confirm 5 | 13 | +0.472% | −0.315% | 1.50 | +6.14% |
| confirm 2 alone | 19 | +0.527% | −0.337% | 1.57 | +10.02% |

G0 alone cuts n from 21 to 19 while `sum MFE` barely moves — it deletes the two
worst entries and loses no winner. Persistence 2 and 3 sit on a plateau, so the
setting is not knife-edge on one value.

**G0 is not fitted to anything.** It is a data-integrity precondition and would
be correct even if it cost performance. The G1–G3 thresholds below are fitted
in-sample and remain the weakest part of the design.

---

## 4. Gates

Evaluated in order, per symbol, per scan. No gate consults any other symbol.

### G0 — has this symbol actually opened?

```python
lt = _epoch_seconds(sd.get("ltt"))          # exchange last-trade time
if lt is not None and MO_EPOCH > 0:
    if lt < MO_EPOCH:
        reject("no_opening_trade")
elif pc > 0 and abs(opn - pc) < 1e-9:
    reject("open_equals_prev_close")        # weaker fallback
```

`ltt` is the unambiguous test. The `open == prev_close` fallback engages only
when `ltt` is unavailable; it also rejects a genuinely flat open, which costs
one candidate and is the right side to err on.

`_epoch_seconds` returns `None` — never `0` — for anything unparseable. The
state layer holds `ltt` as a string that is empty until the first tick, and a
zero would compare as 1970 and silently pass the check.

A symbol failing G0 has its accumulators left **untouched**: path length and
realised-vol history persist across scans, so letting pre-open drift into them
would poison efficiency after the real open arrives.

### G1 — drive in the symbol's own volatility units

```python
tick_vol = (sum(rr) / len(rr)) * 100.0      # mean absolute tick return
drive_sigma = drive_pct / tick_vol
```

A 0.8% move is unremarkable for one name and extreme for another. Dividing by
the symbol's own realised volatility makes one cut fair across all 50 without
any cross-sectional rank.

`tick_vol` is **not** scaled by `sqrt(n)`. An earlier version multiplied by
`sqrt(len(rr))`, so the denominator grew as the session went on and the gate
silently loosened toward the open — it fired at +13s for that reason alone.

### G2 — participation rising against its own earlier pace

Volume in the last `surge_lookback_scans` versus the block before it. Ratio,
not level, so no cross-symbol normalisation is needed.

### G3 — clean path, not chop

`eff = abs(net) / path`, path accumulated from the open so `eff` is bounded
`[0, 1]`. The open-to-first-tick leg belongs in the denominator; without it
`eff` can exceed 1.0.

### Veto — both premiums richening

`d_ce > 0 and d_pe > 0` is volatility repricing, not direction —
`vol_repricing`. `prem_delta` is built by the caller, summing each leg's change
against **its own first post-open tick**, so strikes entering or leaving the
subscribed set cannot create phantom divergence.

### Persistence

`streak >= min_confirm_scans`. A failed scan resets the streak to zero.

---

## 5. What is deliberately absent

| Not used | Why |
|---|---|
| net-delta inversion | peaked at 0.90 AUC at +10s, fell to 0.28 by +20s |
| flow agreement | ran 0.14, 0.13, 0.17, 0.79, 0.93, 0.56 across marks |
| `t_nd` | scored 0.301 on 08-06 and 0.768 on 08-07 — a metric that flips sides is worthless |
| acceleration | 51% vs 56% — refuted, removed |
| VWAP side | at +13s VWAP ≈ open, so the test is satisfied by the drive sign tautologically; rejected nothing in replay |
| retrace-from-extreme | at +13s the extreme *is* the current price; rejected nothing |
| `dv` agreement veto | scored well (2.35) but rests on a consistent sign from only two sessions, and adds nothing over persistence |
| gap / pre-open settlement | `corr(settlement chg, open chg) = 1.000`, but the sign matched the subsequent move only **36%** of the time |

Only `|drive|` weighted by participation held across every time mark
(0.52 0.50 0.50 0.40 0.45 0.48 0.42 from +10s to +90s), which is why it is the
one thing the strategy gates on.

---

## 6. Configuration

`strategies.odc.entry`

| Key | Value | Effect |
|---|---|---|
| `entry_window_seconds` | 600 | seconds after open during which ODC may enter |
| `min_confirm_scans` | 2 | consecutive qualifying scans before a lock |
| `max_stocks` | 8 | cap on ODC positions for the session |
| `require_real_open` | true | G0 — reject a symbol with no opening print |
| `drive_sigma_min` | 8 | G1 threshold, in the symbol's own tick-vol units |
| `efficiency_min` | 0.45 | G3 threshold |
| `volume_surge_min` | 1.5 | G2 threshold |
| `surge_lookback_scans` | 10 | scans per volume block |
| `min_samples` | 10 | ticks before `drive_sigma` is computed at all |

`market_open_epoch` is injected by the caller, not configured — the strategy
stays a pure function of what it is handed.

`strategies.odc.instrument_selection.order_placement` uses
`entry_price_source: "ask"` with a 0.5% buffer. A limit priced from
`mid × 1.003` cannot cross an ask when the spread is 1.3–3.0%, which rejected
7 of 8 signals on 2026-08-07. After the change, 2026-08-10 filled 7 of 7.

---

## 7. Screener

`GET /screener/odc` returns per symbol: `ret_pct`, `eff`, `drive_sigma`,
`surge`, `prem_div`, `dv`, `nd`, `vol`, `uncertainty`, `direction`, `streak`,
`locked`, `q_score`, `opened` and `reasons`.

`reasons` names exactly which gate rejected a symbol on this scan.
`opened: false` marks a symbol held out by G0 — check this first when the
screener looks unexpectedly empty at the open.

`q_score` is `abs(drive_sigma)`. It orders locked candidates into the available
slots and **gates nothing**.

---

## 8. Validation status

Synthetic acceptance tests cover G0's six states: clean open, stale `ltt`,
missing `ltt` with and without a real open, empty-string `ltt`, seconds-scale
`ltt`, gate disabled, and the accumulator-poisoning case. 12/12 pass.

Replay across three recorded opens is in §3.2. **That is three sessions, and
the G1–G3 thresholds were selected against the first of them**, so the
excursion figures are optimistic. G0 and the persistence change were selected
against all three and evaluated on the same three — better, still not
out-of-sample.

The first genuine out-of-sample test of v4 is the next session, which the
recorder captures from 08:40 without the strategy having seen it. This
strategy should remain in paper until the entry rate is shown to be stable
across at least five sessions.
