# ODC — Opening Drive Capture v2

Market-open options strategy for NSE single-stock options. Observes all 50 Nifty
constituents from 09:15 and enters, at most once per symbol, the few names in a
genuine one-directional drive.

Implemented in `Backend/modules/strategy/odc.py`. Version 2 replaced the
three-vote design on 2026-08-05.

---

## 1. Thesis

The opening auction leaves unfinished business. An unbalanced open leaves
residual demand that must transact in the first minutes of continuous trading,
and ATM option premiums move violently while it does.

The window is a **deadline, not a delay** — a qualifying symbol fires the moment
it locks. If nothing qualifies before the window closes, ODC trades nothing that
session.

---

## 2. Why v2 exists

At 09:15 every level-based metric starts from the same place:

| Metric at the open | Value |
|---|---|
| return since open | 0 for every symbol |
| path efficiency | 1.0 for every symbol |
| premium divergence | 0 for every symbol |

A cross-sectional z-score of a metric whose values are identical has **zero
dispersion**. It is not weak — it is undefined. Measured on 2026-08-05 at
09:15:05, the efficiency proxy across 49 symbols had `std = 0.0000`.

v1 keyed direction on `sign(d_ce − d_pe)` — one metric, reduced to a single bit,
with no magnitude and no requirement that the divergence be growing. v2 keys on
**rates and tilts**, ranks them cross-sectionally, and refuses any family whose
spread has not yet opened up.

### 2.1 What was measured before rebuilding

| Finding | Measurement |
|---|---|
| Pre-open settlement is the same information as the open | `corr(settlement chg, open chg) = 1.000`, same sign 45/50 |
| …and it does not predict the move after the open | sign matched subsequent move **36%** of the time |
| Mid-session price velocity mean-reverts | `ret_vel_30/60/180` all negatively correlated with forward return, ρ ≈ −0.07 to −0.08, n ≈ 98,000 |
| Levels do not rank | side-dominance level score, top quintile was the **worst** at +15 and +30 min |

The first two are why direction never reads a gap or a settlement print. The
last two are why v2 gates on rate-of-change and freshness rather than standing
imbalance — and why this strategy is confined to the opening window, where the
continuation mechanism is structural rather than assumed.

---

## 3. Families

Computed per symbol per scan, then converted to a cross-sectional percentile in
`[-1, +1]` over the symbols that *have* a value.

**Signed — these vote on direction:**

| Family | Definition |
|---|---|
| `drive` | change in return-since-open over `fast_window_scans` |
| `prem` | change in `(Δ CE premium − Δ PE premium)` over the fast window |
| `tilt` | `((CE_buy − CE_sell) − (PE_buy − PE_sell)) / total participation` |
| `tiltv` | change in `tilt` over the fast window |

**Unsigned — these gate quality:**

| Family | Definition |
|---|---|
| `part` | volume rate over the fast window |
| `eff` | `abs(net) / path`, path accumulated from the open |

### 3.1 Dispersion gating

`_pct_rank` returns `(ranks, differentiated)`. When fewer than three symbols have
a value, or every value is identical, **every rank is `None`** and the family
drops out of `mean_of_present`.

A zero would be indistinguishable from a genuine mid-pack reading. This is what
makes the strategy usable in the first seconds, when `drive` and `tilt` have
differentiated but `eff` has not.

### 3.2 Path starts at the open

```python
p = prev_p.get(sym)
if p is None:
    p = opn                      # the open->first-tick leg belongs in the path
path[sym] += abs(spot - p)
```

Net displacement is measured from the open, so the open-to-first-tick leg must
be in the denominator. Without it `eff` can exceed 1.0, and the first scan has no
path at all — which delayed every lock by one scan.

### 3.3 Premium deltas are baselined per leg

`prem_delta` is built by the caller, summing each leg's change against **its own
first post-open tick**. Stale-print-proof and composition-safe: strikes entering
or leaving the subscribed set cannot create phantom divergence.

---

## 4. Direction

```python
composite = mean_of_present(rank[f] for f in (drive, prem, tilt, tiltv))
direction = sign(composite)
```

Then three sign tests, none of which uses a magnitude:

| Test | Rejects with |
|---|---|
| ≥ `min_agree_frac` of present signed families share the composite's sign | `families_disagree` |
| price itself does not contradict the composite | `price_disagrees` |
| fast and slow drive point the same way (if `require_multiscale`) | `timescales_disagree` |

**Veto:** both `d_ce` and `d_pe` positive is volatility repricing, not
direction — `vol_repricing`.

Direction never reads the gainer/loser category, the overnight gap, or the
pre-open settlement.

---

## 5. Qualification

All percentile-based, evaluated in order.

| Gate | Rejects with |
|---|---|
| `abs(composite)` ≥ `entry_pctile` of the field | `below_entry_pctile` |
| `part` rank ≥ `participation_pctile` | `participation_low` |
| `eff` rank ≥ `efficiency_pctile` (skipped while undifferentiated) | `path_choppy` |
| `streak` ≥ `min_confirm_scans` | `awaiting_persistence` |

A failed scan resets the streak to zero.

```python
q_score = abs(composite) * coverage * agree
```

`coverage` is the fraction of signed families that produced a value. A symbol
answering two of four does not compete on equal terms with one answering all
four.

Locked candidates are taken in `q_score` order up to `max_stocks`, and the
caller records each symbol so it can never be entered twice in a session.

---

## 6. Configuration

`strategies.odc.entry`

| Key | Default | Effect |
|---|---|---|
| `entry_window_seconds` | 600 | seconds after open during which ODC may enter |
| `min_confirm_scans` | 3 | consecutive qualifying scans before a lock |
| `max_stocks` | 3 | cap on ODC positions for the session |
| `entry_pctile` | 0.80 | composite dominance required, as a percentile |
| `min_agree_frac` | 0.66 | fraction of signed families that must agree |
| `participation_pctile` | 0.50 | minimum volume-rate rank |
| `efficiency_pctile` | 0.40 | minimum path-efficiency rank |
| `fast_window_scans` | 3 | scans for the fast rate |
| `slow_window_scans` | 10 | scans for the confirming rate |
| `require_multiscale` | true | enforce fast/slow sign agreement |
| `exhaustion_pctile` | 0.95 | reserved for the extension guard |

Windows are expressed in **scans, not seconds**, so they self-adjust if feed
cadence changes. Every other key is a percentile — there are no magnitude
thresholds anywhere in the entry path.

`strategies.odc.exit` is unchanged: `exit_on_drive_break`,
`exit_on_premium_divergence`, plus the platform stop, trailing stop and EOD
square-off.

---

## 7. Screener

`GET /screener/odc` returns per symbol: `ret_pct`, `eff`, `prem_div`,
`flow_tilt`, `drive_fast`, `drive_slow`, `prem_vel`, `vol_rate`, the six
`rank_*` values, `composite`, `agree`, `coverage`, `direction`, `uncertainty`,
`streak`, `locked`, `q_score`, `admitted` and `reasons`.

`reasons` is the ranked diagnostic: it names exactly which gate rejected a
symbol on this scan. `admitted` lists the families that had usable dispersion,
which is the first thing to check when nothing is qualifying early in the window.

---

## 8. Validation status

The synthetic acceptance test (`tests/test_odc_v2.py`) separates five
archetypes cleanly: 4/4 up-drivers locked CE, 3/3 down-drivers locked PE, and
all faders, choppy and quiet names rejected with the expected reasons.

**Live predictive power is unmeasured.** No opening session has been recorded at
sufficient resolution to test it. A 1-second wide recorder is scheduled from
09:10 daily; the first validating dataset is the next trading session. Until the
score is shown to be monotonic in forward return across at least two sessions,
this strategy should run in paper only.
