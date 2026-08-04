# TRIAD — Confirmed Momentum and Trapped Flow

Intraday options strategy for NSE single-stock options, evaluated on every scan
across all 50 Nifty constituents.

This document describes the strategy **as implemented in
`Backend/modules/strategy/triad.py`**. That file was restored to its
2026-07-24 state on 2026-08-02; a later rebuild ("pullback continuation") is
parked, unreferenced, in `modules/strategy/experimental/triad_v6.py` and is not
what runs.

---

## 1. Thesis

> Price decides direction. Option flow confirms it. Option-chain structure
> vetoes it.

Two entry types run in parallel and are independently switchable:

| Entry | Trades | Config key |
|---|---|---|
| **CONFIRM** | *with* the move, when six independent signs agree | `entry.confirm_enabled` |
| **TRAP** | *against* accumulated flow, when a one-sided crowd is offside | `entry.trap_enabled` |

---

## 2. Per-symbol inputs

Computed each scan in `compute_snapshot()`, in two passes: pass 1 reads raw
per-symbol values and builds the cross-sectional sets, pass 2 derives signs and
regimes from them.

| Input | Source |
|---|---|
| `spot`, `vwap`, `change_pct` | live stock feed |
| `rank`, `rank_vel` | leaderboard by `change_pct`; velocity vs previous scan |
| `nd`, `dv`, `da` | option flow: net aggressive delta and its first/second derivative |
| `ce_oi`, `pe_oi`, `ce_prem`, `pe_prem` | summed across subscribed strikes, `_chain_stats()` |
| `ce_wall`, `pe_wall` | max-OI strike per side |
| `eff_z` | z-score of impact efficiency across the field |
| `z_slope` | change in that z-score since the previous scan |

### 2.1 Chain deltas are measured against a session baseline

`base_chain[sym]` is captured on the first scan where the symbol has any legs.
Everything OI- and premium-derived is a delta against that baseline, not an
absolute:

```
ce_doi = ce_oi_now  − ce_oi_base       pe_doi = pe_oi_now  − pe_oi_base
ce_dpr = ce_prem_now − ce_prem_base    pe_dpr = pe_prem_now − pe_prem_base
```

| Derived | Meaning |
|---|---|
| `floor_w = pe_doi > 0 and pe_dpr < 0` | puts being **written** since open — a floor |
| `ceiling_w = ce_doi > 0 and ce_dpr < 0` | calls being written — a ceiling |
| `uncertainty = ce_dpr > 0 and pe_dpr > 0` | both sides richening: volatility repricing, not direction |

### 2.2 `oi_live` — unknown is not false

Open interest disseminates roughly once per minute. Until the first refresh
moves it, every OI-derived sign is **unknown**, not false.

```python
oi_live = base is not None and (abs(ce_doi) > 0 or abs(pe_doi) > 0)
```

Signs 5 and 6 fall back to permissive defaults while `oi_live` is false.
Requiring them before the first refresh silently disabled every entry for the
opening minute of each session.

---

## 3. CONFIRM

### 3.1 The six core signs

Bullish form; bearish is the mirror.

| # | Sign | Expression |
|---|---|---|
| S1 | above VWAP | `sign(spot − vwap) > 0` |
| S2 | leaderboard advancing | `rank_vel > 0`, or already rank 1 |
| S3 | aggressive call flow | `sign(dv) > 0` |
| S4 | that flow accelerating | `sign(da) > 0` |
| S5 | a floor exists | `floor_w` — or `True` while `oi_live` is false |
| S6 | no ceiling ahead | `not ceiling_active` — or `False` while `oi_live` is false |

`ceiling_active = ceiling_w and not above_ceiling` — a written-call wall only
blocks while price is still beneath it.

**All six must hold.** `bull_signs` / `bear_signs` in the screener report how
many currently do.

### 3.2 Conviction — all four

```python
conviction_bull = dominance_bull and leadership_bull and duty_bull and prem_front_bull
```

| Term | Definition |
|---|---|
| `dominance` | symbol is in the top-N of the universe by `abs(nd)`, with `nd` on the trade's side |
| `leadership` | symbol sits in the displacement quintile on its side (not a fixed leaderboard top-N — rank velocity already lives in S2) |
| `duty` | of the last ≤10 **non-zero** `dv` readings, ≥80% point the trade's way, minimum 3 readings |
| `prem_frontier` | that side's summed premium is at its own session high |

`duty` counts only non-zero readings. A zero `dv` is no observation, not an
observation of "no flow".

### 3.3 Ignition — any one

```python
ignition_bull = wall_hold_bull or cascade_bull or zone_bull
```

| Term | Definition |
|---|---|
| `wall_hold` | price has crossed and now holds beyond a written-option wall — the writers are trapped |
| `cascade` | `da` has held the trade's sign for ≥3 consecutive scans |
| `zone` | `range_pos ≥ 0.9` (bull) or `≤ 0.1` (bear) within the session range |

### 3.4 Qualification and regime

```python
qual_bull = eff_z > 0 and not absorption and conviction_bull and ignition_bull

regime = "CONFIRM_BULL"  if not uncertainty and all(core_bull) and qual_bull
```

`absorption = symbol in top-decile by dv AND in bottom-decile by efficiency` —
heavy flow producing little progress means someone large is supplying the move.

CONFIRM fires on the scan the qualified regime **forms**, not while it persists.

---

## 4. TRAP

Fires when cumulative `nd` is heavily one-sided while price sits on the
*opposite* side of VWAP — the reading being that this crowd is offside and its
eventual unwind pushes price further the way it is already going.

```python
if symbol in trap_pool and not absorption:
    if nd > 0 and s1 < 0 and rank_vel <= 0:      # long crowd, price below VWAP
        regime = "TRAP_PE_FIRE" if (prev_dv >= 0 and dv_s < 0) else "TRAP_PE_ARMED"
    elif nd < 0 and s1 > 0 and rank_vel >= 0:
        regime = "TRAP_CE_FIRE" if (prev_dv <= 0 and dv_s > 0) else "TRAP_CE_ARMED"
```

`trap_pool` is the top `trap_top_n` symbols by `abs(nd)`. It **arms** on the
state and **fires** on the scan `dv` crosses to the price side.

> **Measured performance.** Across all recorded sessions TRAP produced 87 trades
> at a 55% win rate, but its entire lifetime profit came from one session
> (+25,512); excluding that day its other 59 trades total **−17,487**. On the two
> sessions with realistic fills it produced **−21,463**. On one trending session
> it was directionally correct on **3 of 19** trades. It is retained behind
> `entry.trap_enabled` and the operator has previously judged it unsound. The
> 2026-07-24 restore returned `trap_enabled` to `true` — verify this is intended
> before each session.

---

## 5. Selection

```python
q_score = eff_z + abs(z_slope)
        + 2.0 if wall_hold else 0
        + 1.0 if cascade   else 0
        + 1.0 if zone      else 0
```

Efficiency leads; mechanism bonuses stack on top. Candidates are taken in
`q_score` order up to `max_bullish_stocks` / `max_bearish_stocks`.

---

## 6. Known structural limitation

CONFIRM requires **S3 (`dv ≠ 0`) and S4 (`da ≠ 0`) as mandatory signs**. Option
flow on single stocks is sparse and bursty, so a large fraction of the universe
carries `dv = 0` at any moment and is therefore incapable of reaching six signs
regardless of how strongly it is moving.

Measured live on 2026-08-03 at 13:20 IST:

```
of 50 stocks:  nd != 0 → 50    dv != 0 → 3    da != 0 → 4
max bull_signs across the universe: 4   (six required)
stocks at 6/6: 0
```

On that session TRIAD took **3 trades**; the other 24 closed positions belonged
to `leaderboard_overtake`. Candidates are selected by *which symbols happen to
have live flow data*, not by *which are moving*. Any change to CONFIRM's
reachability should start here.

---

## 7. Configuration

`strategies.triad` in `Backend/source/strategy_configs.json`.

### Entry — `strategies.triad.entry`

| Key | Type | Effect |
|---|---|---|
| `confirm_enabled` | bool | enable CONFIRM entries |
| `trap_enabled` | bool | enable TRAP entries |
| `max_bullish_stocks` | int | concurrent CE positions |
| `max_bearish_stocks` | int | concurrent PE positions |
| `allow_reentry` | bool | permit a symbol to be re-entered after an exit |
| `max_entries_per_symbol` | int | cap per symbol per session |

### Exit — `strategies.triad.exit`

| Key | Type | Effect |
|---|---|---|
| `exit_on_thesis_break` | bool | exit when spot returns through the igniting level (+ buffer) |
| `exit_on_premium_divergence` | bool | exit when spot makes new favourable extremes and the option's premium fails to follow |
| `min_hold_seconds` | int | suppress strategy exits before this age; platform stops are unaffected |

Direction is not configurable — price (the VWAP side) decides it. Shared
blocks `entry_filters`, `instrument_selection`, `exit_conditions` and
`positions` follow the platform-wide schema.

---

## 8. Screener

`GET /screener/triad` returns one row per symbol with every field above:
`bull_signs`, `bear_signs`, `dominance`, `leadership`, `duty`,
`prem_frontier_*`, `wall_hold_*`, `cascade_*`, `range_pos`, `absorption`,
`oi_live`, `uncertainty`, `q_score` and `regime`.

`regime` ∈ `NOISE`, `CONFIRM_BULL`, `CONFIRM_BEAR`, `TRAP_PE_ARMED`,
`TRAP_PE_FIRE`, `TRAP_CE_ARMED`, `TRAP_CE_FIRE`.

This is exactly what the engine sees, and it is the first place to look when the
strategy is not trading — `bull_signs`/`bear_signs` show how far from six the
best candidate actually is.
