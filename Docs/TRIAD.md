# TRIAD — Flow–Structure Alignment Strategy (S5)

Intraday options strategy for the Nifty-50 constituent universe. Direction is
always taken from **price**; option **flow** and option **structure** act as
independent confirmations or vetoes. Contains **no tunable signal constants** —
every input is a sign (a comparison of two market-generated numbers) or a
cross-sectional rank against the other 49 stocks.

---

## 1. Premise

Three actors leave three different footprints:

| Actor | Footprint | Layer |
|---|---|---|
| Everyone | price vs VWAP, leaderboard rank | **PRICE** — the referee |
| Option buyers (impatient, directional crowd) | aggressor-classified flow: ND, DV, DA | **FLOW** — the fuel |
| Option writers (hedged, informed side) | open-interest change × premium change | **STRUCTURE** — the walls |

Core rules of interpretation:

1. **Price decides direction. Flow and structure only confirm or veto.**
   Flow alone must never pick the side: heavy aggressive call buying at an
   extreme is as often exhaustion (a late crowd chasing) as ignition. Cumulative
   ND is a *map of who is committed*, not a prediction.
2. **Flow is only used as a derivative.** DV (is money arriving now) and DA (is
   that arrival building or dying). A cumulative total crossing a level is a
   late signal by construction.
3. **Structure disambiguates PCR.** OI rising says nothing by itself; the
   premium sign tells you who did it:
   - PE OI ↑ + PE premium ↓ → puts **written** → informed floor below price → bullish
   - PE OI ↑ + PE premium ↑ → puts **bought** → fear → bearish
   - CE OI ↑ + CE premium ↓ → calls **written** → ceiling above price → bearish
   - CE OI ↑ + CE premium ↑ → calls **bought** → chase → bullish (weak)

---

## 2. Signals (all sign-based)

Per stock, per tick:

| # | Signal | Bullish when | Source |
|---|---|---|---|
| S1 | Session control | spot > VWAP | tick feed |
| S2 | Relative strength | rank velocity positive (climbing the leaderboard) | leaderboard |
| S3 | Flow now | DV > 0 | aggressor flow |
| S4 | Flow building | DA > 0 | aggressor flow |
| S5 | Floor forming | PE OI ↑ while PE premium ↓ | chain OI + LTP |
| S6 | No ceiling | NOT (CE OI ↑ while CE premium ↓) | chain OI + LTP |

Bearish = exact mirror of every row.

A sign is **established** from the moment of its last zero-cross / flip — no
time windows. "Strong" is always the **cross-sectional |DV| rank within the 50**,
never an absolute number.

---

## 3. Regimes and entries

Each stock is always in exactly one regime:

### CONFIRM → trade with the move
All six signals agree → enter on the tick the last one flips true.
- All bullish → **CE**. All bearish → **PE**.
- If more stocks qualify than capacity, take the highest cross-sectional |DV|.

### TRAP → trade the forced exit
Flow and price in **persistent disagreement**: cumulative ND strongly one side
(top of the |ND| cross-section) while price is on the other side of VWAP with
rank deteriorating. That crowd of option buyers is losing; premium decay forces
them to exit, and their exit fuels the move against them.
- Trapped call buyers (ND strongly +, price below VWAP, rank falling):
  enter **PE** on the tick **DV crosses to negative** (the crowd starts capitulating).
- Trapped put buyers: mirror → **CE** on DV crossing positive.
- Never enter while the trapped crowd is still pressing (DV still on their side).

### NOISE → do nothing
Mixed signs, or both CE and PE ATM premiums rising together (uncertainty
repricing — direction unknowable). Most stocks are here most of the time.
Zero trades on a flat day is correct behaviour.

---

## 4. Exits (first flip wins)

| Exit | Trigger |
|---|---|
| Flow flip | DV crosses zero against the position |
| Session flip | spot recrosses VWAP against the position |
| Structure flip | the supporting wall stops building (S5 sign flips) |
| Risk | stop-loss / trailing / EOD square-off (capital policy) |

The layer that confirmed the entry is the layer that exits it. No target
needed — the trade is over when the alignment is over.

---

## 5. Parameters

Signal parameters: **none.**

Risk parameters (capital policy, not signal):
- `max_concurrent_positions` (per side and total)
- `stop_loss_pct`, trailing config, EOD square-off time
- instrument selection (strike mode, lots) — same block as other strategies

Measurement machinery (sampling cadence for DV/DA, OI poll interval) is
infrastructure shared with the existing metrics, not strategy tuning.

---

## 6. Why each rule exists (failure it prevents)

| Rule | Failure it makes structurally impossible |
|---|---|
| Direction from price only | Buying CE on a falling stock (2026-07-14: every ND-threshold CE was red) |
| DV/DA not cumulative ND | Entering after the move is over (COALINDIA 09:43: ND 16L *decaying*, DV −1332, DA −6551, slipped rank 1 → 6) |
| DA required | Buying decelerating flow — exhaustion tops |
| Structure veto (S6) | Buying into a ceiling that informed writers are selling |
| Both-premiums-rising skip | Trading direction during an uncertainty repricing |
| Cross-sectional thresholds | A fixed 20L meaning opposite things on quiet vs wild days |
| TRAP entry waits for DV crack | Fading a crowd while it is still pressing |

---

## 7. Expected behaviour

- Trending day: CONFIRM entries in the leaders, typically early; TRAP entries
  where a crowded name rolls over. A handful of trades.
- Flat day: mostly NOISE, few or zero trades — by design.
- Signals are emitted all day (event-driven); there is no privileged time
  window, though alignment naturally forms most often in the first hour.
- Every rejected near-miss should be logged with the failing signal(s), so the
  truth table is auditable per stock per day.
