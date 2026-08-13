# ODC research pack

Recorded NSE market data and the full metric battery run against it, packaged
so the analysis can be reproduced or extended without access to the live box.

**Objective being tested:** capture large, rapid, directional option-premium
moves on Nifty-50 single-stock options in the first minutes after the open.

**Status: the objective is not currently met, and the reasons are measured.**
Start with `METRICS.md` §4 — it states what was found, including the parts that
failed.

---

## What is here

```
METRICS.md          every metric, its exact formula, and how it scored
data/
  features_all.csv        745 x 63 -- the analysis-ready matrix. START HERE.
  chain_open_*.csv.gz     per-strike option tape, 3 sessions
  snap_pre_open_*.csv     08:55 snapshot, all subscribed instruments
  snap_post_settlement_*  09:09 snapshot (post pre-open auction)
scripts/                  every analysis in this pack, runnable
```

### `data/features_all.csv` — the main artifact

One row per **(session, symbol, observation mark)**. Marks are 30/60/90/120/180
seconds after 09:15:00. 63 columns: every stock-side and option-side metric
computed at that mark, plus the forward outcome of **both** option sides.

745 rows = 3 sessions × ~50 symbols × 5 marks.

This exists so questions can be asked without parsing 200 MB of ticks. Rebuild
it with `scripts/build_features.py`.

**Outcome columns** (`ce_fwd_*`, `pe_fwd_*`) are entered at the **ask** and
marked at the **bid**, over a common 540-second forward window. That convention
is not cosmetic — median relative spread is 2.14%, so mid-to-mid inflates every
result by roughly that much.

### `data/chain_open_*.csv.gz`

Raw per-strike option tape: `ts, symbol, side, strike, spot, ltp, bid, bid_qty,
ask, ask_qty, oi, volume, delta, gamma, theta, vega, iv, buy_vol, sell_vol`.
One row per instrument per feed update.

| session | covers | note |
|---|---|---|
| 2026-08-10 | 09:15–09:25 | `volume` is null — see Known gaps |
| 2026-08-11 | 09:15–09:25 | |
| 2026-08-12 | 09:15–09:40 | widest window |

`buy_vol` / `sell_vol` are quote-rule (Lee-Ready) classifications of Δvolume,
not raw volume — see `METRICS.md` §1.

---

## Three traps that have already produced wrong answers here

**1. Direction cannot be scored with raw accuracy.** The sessions lean opposite
ways — CE was the better side for 80% of symbols on 08-10 and 26% on 08-12. An
always-positive metric scores 80% one day and 26% the next while carrying no
information. Use AUC against `ce_better`, or accuracy minus the best constant
rule. Pooling the sessions makes the base rate ~51% and the resulting numbers
look far better than anything achievable on a single day.

**2. Levels that barely move are not signals.** `oi_tilt` scores 0.59–0.73 for
direction on both sessions and is an artefact: per-symbol tilt correlates
r = 0.636 across sessions and holds the same sign on 78% of symbols. The
intraday *change* scores 0.36–0.56. Test any slow-moving level as a change
before believing it.

**3. `spread_avg_pct` is a cost, not a forecast.** Its r = −0.664 against
outcome is largely mechanical: you enter at the ask and mark at the bid, so a
wide spread starts the position down. Useful for sizing and instrument choice;
not evidence of prediction.

---

## The open problem

**Direction.** Across five sessions, no metric beats a constant rule on more
than one session:

| metric | 08-10 | 08-11 | 08-12 | worst EDGE |
|---|---|---|---|---|
| `drive` | 35% / −45 | 72% / +14 | 70% / −2 | −45 |
| `prem_div` | 33% / −50 | 67% / +4 | 72% / −4 | −50 |
| `aggr_tilt` | 53% / −28 | 69% / +10 | 55% / −23 | −28 |

`sign(drive)` at +60s picks the better side for the day on **25 of 50** symbols
(AUC 0.476) — worse than "always buy calls" that session. And the day's biggest
option winners were flat at +60s: SBIN made **+68.9%** off a −0.20% drift.

Magnitude is in better shape: `participation` (total ATM option volume in the
first 60s) scores **AUC 0.724**, with the top movers trading 2.3× the field.
That is the strongest single result in the pack and rests on one full-day
session.

---

## Known gaps

- **`volume` is null throughout the 08-10 tape.** The recorder read option
  volume from a key the feed never populates (`leg["volume"]` instead of
  `vtt`). Fixed 2026-08-11. `vol_tilt` is therefore unavailable for 08-10 and
  its cross-session validation rests on two sessions.
- **Only 2026-08-10 has a full-day chain** (to 15:35). Every horizon
  conclusion — including the finding that +20% moves go from 6% to 20% when
  held to the close — rests on that one session. The others stop at 09:25 and
  09:40.
- **No tape for 2026-08-13.** The trading service was OOM-killed at 09:42 on a
  1.9 GB instance; the recorder restarted afterwards and both snapshots fired
  late, with the tick window already past.
- **08-11 and 08-12 lose ~14 symbols** at the 90s mark in path-shape analyses,
  because premium LTP updates are sparse in the first seconds and `shape()`
  needs 6 points.

---

## Reproducing

```bash
# rebuild the feature matrix from the tapes
python scripts/build_features.py out.csv \
    data/chain_open_2026-08-10.csv 2026-08-10 \
    data/chain_open_2026-08-11.csv 2026-08-11 \
    data/chain_open_2026-08-12.csv 2026-08-12

# direction win-rate table with base rates and EDGE
python scripts/dir_wr.py 60 data/chain_open_2026-08-10.csv 08-10 ...

# precision at thresholds that matter, and gate conjunctions
python scripts/precision.py data/chain_open_2026-08-10.csv 08-10 ...
```

Scripts take gunzipped CSVs. Standard library only — no pandas, no numpy.

| script | question it answers |
|---|---|
| `build_features.py` | builds `features_all.csv` |
| `dir_wr.py` | direction WR / EDGE / AUC per metric per session |
| `precision.py` | of symbols passing a gate, how many make the move |
| `assured.py` | magnitude and direction AUC, three sessions |
| `score2.py` | base-rate-invariant option-metric scoring |
| `clean.py`, `clean_sweep.py` | the CE-rises-cleanly / PE-falls pattern |
| `horizon.py`, `fullday.py` | how long a big option move takes |
| `drive_vs_sigma.py` | why the vol-normalised drive filters nothing |
| `oi_test.py` | OI level vs OI change — the static-bias test |
| `strike_test.py` | ATM vs OTM strike selection |
| `entry_px.py` | limit-price fill rate vs cost |
| `xval.py` | stock metrics across four sessions |
| `replay_v6.py` | drives a candidate strategy module over the tapes |
| `odc_v6_candidate.py` | premium-divergence strategy — **replayed as a loser, not shipped** |
