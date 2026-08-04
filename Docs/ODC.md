# ODC — Opening Drive Capture

Opening-window options strategy for NSE single-stock options, observing all 50
Nifty constituents from the open.

This document describes the strategy **as implemented in
`Backend/modules/strategy/odc.py`**, restored to its 2026-07-24 state on
2026-08-02. A later rebuild is parked, unreferenced, in
`modules/strategy/experimental/odc_v4.py` and is not what runs.

---

## 1. Thesis

The opening auction leaves unfinished business. An unbalanced open leaves
residual demand that must transact in the first minutes of continuous trading.
Observe the whole universe from 09:15 and enter only the few names showing a
genuine one-directional drive.

The window is a **deadline, not a delay** — a qualifying symbol fires the moment
it locks, often within the first 15–30 seconds. If nothing qualifies before the
window closes, ODC trades nothing that session.

---

## 2. Per-symbol inputs

Computed each scan in `compute_scan()`.

| Input | Definition |
|---|---|
| `spot` | live LTP |
| `open` | session open (falls back to `spot` if absent) |
| `net` | `spot − open` |
| `ret` | `net / open` |
| `path` | cumulative absolute tick-to-tick movement |
| `eff` | `abs(net) / path` — path efficiency, ∈ [0, 1] |
| `dv` | aggressive option flow |
| `d_ce`, `d_pe` | premium change per side, summed over **fresh legs only** |
| `vol` | cumulative traded volume |

### 2.1 Path starts at the open, not at the first observed tick

```python
p = prev_p.get(sym)
if p is None:
    p = opn                      # the open->first-tick leg belongs in the path
path[sym] = path.get(sym, 0.0) + abs(spot - p)
```

Net displacement is measured from the open, so the open-to-first-tick leg must
be in the denominator. Without it, `eff` can exceed 1.0, and the first scan has
no path at all — which delayed every lock by one scan.

With it, `path ≥ abs(net)` always and `eff` is bounded to `[0, 1]`.

### 2.2 Premium deltas are baselined per leg

`prem_delta` is built by the processor, summing each leg's change against **its
own first post-open tick**. This makes it stale-print-proof and
composition-safe: strikes entering or leaving the subscribed set do not create
phantom divergence. It reports `(0, 0)` until a side has at least one leg.

---

## 3. Direction — three votes, unanimous

```python
v1 = sign(net)                 # the drive itself
v2 = sign(d_ce − d_pe)         # which option side is being bid
v3 = sign(dv)                  # aggressive flow

direction = v1 if (v1 != 0 and v1 == v2 == v3) else 0
```

Any disagreement, or any zero, yields **no direction** and therefore no entry.

### 3.1 Uncertainty veto

```python
uncertainty = d_ce > 0 and d_pe > 0
```

Both sides richening together is volatility repricing, not direction.

### 3.2 Gap alignment is informational, never a veto

```python
gap = open − prev_close
gap_fade = direction != 0 and gap != 0 and sign(gap) == −direction
```

`gap_fade` is **reported and never gates**. Dip-then-rip openings — a drive
against the overnight gap — are among the strongest moves of the session, and
the three live votes already require the reversal to be real. An earlier version
vetoed on this and was blocking the best setups. Unknown `prev_close` reports as
no gap.

---

## 4. Qualification

### 4.1 Leadership sets, not thresholds

A lock must be the **field leader**, not merely above average. Sets are
undefined below 3 symbols, so no locks occur without a cross-section.

```python
top_k    = max(n // 10, 1)
elig_ret = top_k symbols by abs(ret)
elig_dv  = top_k symbols by abs(dv)
elig_vol = top third by volume        # only when the feed carries volume
```

`vol_gate_on` is false when no symbol reports volume, and the volume gate is
then skipped rather than failing everything — the strategy degrades gracefully
when the feed is partial.

### 4.2 Momentum gate

```python
momentum_ok = (eff_z >= 0
               and sym in elig_ret
               and sym in elig_dv
               and (not vol_gate_on or sym in elig_vol))
```

Efficiency uses `>= 0`, not `> 0`, deliberately. In the first scans almost every
symbol is still monotonic, so `eff` ties near 1.0 across the field and its
z-score collapses to 0 for everyone. A strict `> 0` there blocks every early
lock — which is precisely the window ODC exists to trade.

Displacement, flow and volume use **leadership sets** rather than z-signs,
because the point of the gate is that only the field's leaders qualify.

### 4.3 Persistence and premium slope

```python
qualified = direction != 0 and momentum_ok and not uncertainty
streak[sym] = streak[sym] + 1 if qualified else 0

prem_ok = direction == 0 or (prem_div − prem_div_at_streak_start) * direction >= 0

locked = qualified and prem_ok and streak >= max(min_confirm_scans, 1)
```

`prem_div` is captured when the streak begins. It must not have **decayed** in
the trade direction over the streak — ties are allowed, because options print
sparsely and a flat reading is not deterioration.

A failed scan resets the streak to zero.

---

## 5. Selection

```python
q_score = eff_z + ret_z + dv_z
```

Locked candidates are taken in `q_score` order up to `entry.max_stocks`.

---

## 6. Configuration

`strategies.odc` in `Backend/source/strategy_configs.json`.

### Entry — `strategies.odc.entry`

| Key | Type | Effect |
|---|---|---|
| `entry_window_seconds` | int | seconds after open during which ODC may enter. A deadline: entries fire the moment a candidate locks. `300` = entries permitted until 09:20:00 |
| `min_confirm_scans` | int | consecutive qualified scans required before a lock |
| `max_stocks` | int | cap on ODC positions for the session |

### Exit — `strategies.odc.exit`

| Key | Type | Effect |
|---|---|---|
| `exit_on_drive_break` | bool | exit when spot returns through the session open, less a volatility-scaled buffer |
| `exit_on_premium_divergence` | bool | exit when the drive continues but the option's premium stops following |

Direction is not configurable — it comes from three-vote unanimity and there is
no selectable mode.

---

## 7. Screener

`GET /screener/odc` returns one row per symbol: `ret_pct`, `eff`, `eff_z`,
`ret_z`, `dv_z`, `dv`, `prem_div`, `gap`, `gap_fade`, `vol`, `leader_ret`,
`leader_dv`, `leader_vol`, `votes`, `direction`, `uncertainty`, `streak`,
`locked`, `q_score`.

`votes` is the `(v1, v2, v3)` tuple, so a symbol that failed on unanimity shows
exactly which vote dissented.

---

## 8. Operational note

`eff` is measured from the session open and its denominator only grows, so it
decays mechanically as the session progresses. This is correct for ODC, whose
window closes minutes after the open, but it means the ODC screener is **not
meaningful mid-session** — by 11:00 the whole field reads near zero. Observed
`eff = 0.028` at 11:23 on 2026-08-03.

Do not reuse this metric outside the opening window without a rolling
denominator.
