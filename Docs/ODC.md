# ODC — Opening Drive Capture (S6)

Intraday options strategy on the Nifty-50 constituent universe.

**Premise:** an unbalanced opening auction leaves residual unfilled pressure
that must transact in the first seconds of continuous trading, producing a
short directional burst. ODC ranks all 50 stocks in real time during
09:15:00–09:15:45, enters the top 2 candidates in the direction confirmed by
spot velocity and option-side divergence, and exits within minutes.

Selection is a **ranking, not a filter**: two candidates are produced every
session. Conviction determines entry time and size, not whether to trade.
All signal measures are signs, ratios, or cross-sectional z-scores — no fixed
thresholds on market quantities.

---

## 1. Data Required

| Data | Fields | Source | Used for |
|---|---|---|---|
| Previous close | close | prev EOD snapshot | gap, gap trajectory |
| Pre-open settlement (09:09) | ltp per stock | settlement snapshot | gap trajectory |
| Opening print (09:15) | open per stock | stock feed (auction price) | gap trajectory, baseline |
| Stock ticks | ltp, volume (vtt), ltt | websocket, all 50 stocks | velocity, acceleration, efficiency, VWAP, participation |
| ATM option ticks | CE/PE ltp, bid/ask, depth | option chain feed | premium divergence, instrument selection |
| Aggressor flow | per-side buy/sell volume, DV | option-flow accumulators | flow divergence vote |
| Cross-section | all of the above across 50 | computed | z-scores, ranking |

No new data sources; all fields already stream in the platform.

---

## 2. Computed Metrics

All metrics are computed per stock, per tick, from 09:15:00. `t` = seconds
since open.

**Pre-open (fixed at 09:15:00):**

```
gap        = (open − prev_close) / prev_close
Δ1         = settlement_0909 − prev_close
Δ2         = open − settlement_0909
trajectory = BUILDING  if sign(Δ1) == sign(Δ2) and |Δ2| ≥ 0
             FADING    if sign(Δ2) opposes sign(Δ1)
prior      = z(|gap|) × (+1 BUILDING / −1 FADING), signed by gap direction
```

**Live (per tick):**

```
ret(t)        = ltp(t)/open − 1
velocity      = d(ltp)/dt          (regression slope over the ticks so far)
acceleration  = d(velocity)/dt
path_length   = Σ |ltp_i − ltp_i−1|
efficiency    = |ltp(t) − open| / path_length          ∈ [0,1]
z(t)          = cross-sectional z-score of ret(t) across the 50
z_slope       = d(z)/dt            (is it pulling away from the field)
vol_accel     = d(volume rate)/dt
vwap_side     = fraction of ticks with ltp on the dominant side of running VWAP
prem_div      = d(CE_ltp)/dt − d(PE_ltp)/dt            (ATM strikes)
flow_div      = DV_CE − DV_PE                          (aggressor net-buy velocity)
```

Efficiency separates trend from chop (straight move → 1, oscillation → 0).
z_slope separates "ahead of the field" from "pulling further ahead".

---

## 3. Selection

Composite momentum score per stock, updated every tick:

```
score = w1·z(efficiency) + w2·z(z_slope) + w3·z(acceleration)
      + w4·z(vol_accel) + w5·vwap_side + w6·prior
```

Weights are rank weights (efficiency highest), not tuned constants; all inputs
are cross-sectional z-scores so the day's own distribution defines scale.

- Rank all 50 by score every tick.
- **2 slots.** Each slot binds to the current top-ranked unbound candidate
  when that candidate passes the entry trigger (§5).
- Slots are independent; one does not wait for the other.

---

## 4. Direction

Per candidate, three live votes plus the prior:

| # | Vote | Bullish when | Weight |
|---|---|---|---|
| V1 | Spot velocity | velocity > 0 | high |
| V2 | Premium divergence | prem_div > 0 (CE rising, PE decaying) | high |
| V3 | Flow divergence | flow_div > 0 (CE side aggressively bought) | high |
| V4 | Prior | gap trajectory sign | low |

```
direction  = sign of weighted vote sum
conviction = agreement level × |prem_div| z-score
```

Rules:
- V1–V3 unanimous → full conviction.
- 2-of-3 with the dissenting vote weak → majority stands; flow (V3) breaks
  ties against spot (flow leads price at the open).
- **Veto:** CE and PE premiums both rising (uncertainty repricing) → candidate
  skipped, next-ranked stock considered.

Direction is never taken from the gap sign alone. (Failure case this
prevents: 2026-07-16 bootstrap bought HDFCLIFE CE on a gap-up; spot velocity
was negative and PE was outrunning CE from the first ticks; position never
went positive, −9%.)

---

## 5. Entry

**Trigger (conviction lock)** — all three, evaluated per tick:

1. **Separation:** candidate's score is clearly top-of-field
   (score z ≥ upper outlier boundary of the live cross-section, MAD-based).
2. **Direction:** V1–V3 agreement per §4, veto not active.
3. **Persistence:** conditions 1–2 have held for N consecutive ticks
   (N = small fixed tick count; guards single-tick flicker).

**Timing:**

```
09:15:00                                    09:15:45
   |----------- evaluate every tick ------------|
   |                                            |
   | slot fires the tick its candidate          | ceiling: any unbound slot
   | locks conviction (can be 09:15:06)         | takes the top-ranked
   |                                            | candidate at REDUCED size
```

Entry time is event-driven; 45s is a deadline, not a wait. Strong opens
confirm in seconds; weak opens fall through to the ceiling entry.

---

## 6. Entry Filters

Applied after the trigger, before the order:

| Filter | Rejects when |
|---|---|
| Uncertainty veto | both ATM premiums rising (§4) |
| Stale-tick guard | no live two-sided book / crossed / spread > guard limit (global platform gate) |
| Spread economics | option relative spread is an outlier vs the candidate set — the drive must exceed round-trip cost |
| One position per symbol | symbol already bound to a slot |
| Capacity | both slots bound |

Every rejection is written to the signals log with the failing condition.

---

## 7. Order & Instrument Criteria

| Item | Rule |
|---|---|
| Instrument | nearest-expiry stock option, side per §4 |
| Strike | ATM or 1 strike ITM — highest \|delta\| among the strikes with tightest relative spread and deepest book (option must track the stock; no OTM lottery) |
| Entry order | LIMIT at ask + slippage buffer, IOC |
| Exit order | LIMIT at bid − slippage buffer, DAY |
| Product | Intraday (I) |
| Size | `lot_size × lots`; ceiling entries at reduced lots |

---

## 8. Exit Conditions

First trigger wins. SL active from fill; alignment exits active immediately
(the trade thesis is seconds-scale, no maturation delay).

| Priority | Exit | Trigger |
|---|---|---|
| 1 | Momentum death | spot acceleration flips against position, OR prem_div stops widening and contracts for N consecutive ticks |
| 2 | VWAP loss | spot recrosses running VWAP against the position |
| 3 | Trailing stop | arm at +8%, trail 4% (validated on platform ND trades: winners trough ~−2% then run ~+17%) |
| 4 | Stop loss | −22% (loose: must survive the initial trough) |
| 5 | Time-out | no resolution within the burst horizon (minutes, not hours) → exit flat |
| 6 | EOD | never carried; square-off per platform |

No profit target. No re-entry on a symbol after its drive exits.

---

## 9. Flow

```
        09:09 settlement        09:15:00 open
              │                       │
   ┌──────────▼───────────┐   ┌───────▼────────────────────────────┐
   │ PRIORS per stock:    │   │ LIVE LOOP (every tick, all 50):    │
   │ gap, Δ1, Δ2,         │──▶│  update metrics (§2)               │
   │ trajectory, prior    │   │  update score + rank (§3)          │
   └──────────────────────┘   │  update votes (§4)                 │
                              └───────┬────────────────────────────┘
                                      │ top-ranked candidate
                                      ▼
                        ┌─────────────────────────────┐
                        │ TRIGGER: separation +       │
                        │ direction + persistence     │──fail──▶ keep scanning
                        └───────┬─────────────────────┘          (45s ceiling:
                                │ pass                            enter top-ranked,
                                ▼                                 reduced size)
                        ┌─────────────────────────────┐
                        │ FILTERS (§6) → ORDER (§7)   │──reject─▶ next-ranked
                        └───────┬─────────────────────┘
                                ▼
                        ┌─────────────────────────────┐
                        │ MANAGE (§8): momentum death │
                        │ / VWAP / TSL / SL / timeout │
                        └─────────────────────────────┘
```

---

## 10. Known limits

- Open has the day's widest spreads and worst fills; IOC entries can miss.
  Expect live results below paper until fill quality is measured.
- Early triggers stand on few ticks; the persistence count is the only noise
  guard. Thin option books degrade V2/V3 — such names lose the vote and drop
  in ranking (self-excluding).
- Ceiling entries (no conviction by 45s) are the weakest class; size is
  reduced for exactly that reason. Track their P&L separately.
- 2 slots/day caps exposure and cost; the strategy does not scale by adding
  slots (slot 3+ is a materially weaker candidate by construction).

## 11. Validation gate (before live capital)

Replay recorded opens. Required results:

1. Top-2 by §3 score must outperform top-2 by |gap| on forward 2–10 min
   option P&L (selection edge exists).
2. §4 three-vote direction must outperform gap-sign direction on the same
   trades (direction edge exists).

Fail (1) → the live read adds nothing; revert to priors-only selection and
re-test. Fail (2) → direction reverts to prem_div alone and re-test.
