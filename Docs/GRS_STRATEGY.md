# Gamma Regime Scalper (GRS)

High-frequency intraday scalping strategy for NSE index options.

---

## 1. Objective

Trade index options only when a mechanically forced counterparty exists: option
dealers hedging their gamma exposure. Dealer hedging is not discretionary — once
their position and the spot price are known, the direction of their hedge flow
is computable. The strategy identifies the prevailing hedging regime, waits for
the price locations where hedge flow must appear, confirms that it has actually
appeared, and enters with that flow.

Every entry requires three independent agreements: the structural regime (from
the option chain), the behavioural regime (from the realized price path), and a
live flow trigger (from tick data). Prediction is never a sufficient condition —
the forced flow must be observed before entry.

---

## 2. Universe and instruments

| Item | Specification |
|---|---|
| Underlyings | NIFTY, BANKNIFTY, FINNIFTY |
| Instrument | Index options, current weekly expiry |
| Strike | ATM; one strike ITM when the ATM spread exceeds 0.5% of premium |
| Side | CE for long signals, PE for short signals. Buying only. |
| Concurrency | One position per index |
| Session | 09:20 to 15:15 IST |

---

## 3. Data required

**Per tick:** index spot, session open, session VWAP; per strike per side:
last traded price, best bid/ask, aggressive buy volume, aggressive sell volume,
and the per-instrument Greeks and implied volatility disseminated by the
market-data feed. Aggressive volume is classified by the quote rule (at/above
ask = buy, at/below bid = sell, else split at midpoint).

**Per OI dissemination (~1 minute):** open interest per strike per side.

### Rule governing OI usage

Open interest is used **only as a level, never as a per-tick difference**. A
level is robust to a one-minute cadence; a difference between two stale readings
is zero between refreshes and destroys any signal built on it. Every OI-derived
quantity below is recomputed each tick against **fresh spot** on the most recent
OI map, so decision-relevant values update at tick speed even though the map
refreshes once a minute.

If the OI map has not refreshed within two expected intervals, all structural
quantities are marked **unavailable** (not zero, not stale-but-usable) and no
new entries are taken until the next refresh.

---

## 4. Layer 1 — Structural regime (gamma map)

### Computation

For each strike `k` with open interest `OI_k`:

```
GEX_k = OI_k × Γ_k × M × S²  ×  (+1 for calls, −1 for puts)
```

where `Γ_k` is the strike's gamma **taken directly from the market-data feed**,
`M` is the contract multiplier, and the sign convention assumes dealers are net
short customer-bought options (short calls and short puts). Net dealer gamma is
`GEX = Σ GEX_k`.

No option-pricing model is run inside the strategy. The feed disseminates
per-instrument Greeks and implied volatility alongside each premium tick, so
feed gamma is already consistent with the premiums being traded, reflects the
market's current implied volatility, and updates at tick cadence. Where a
strike's feed Greeks are absent or zero (illiquid wings), that strike's
contribution falls back to a moneyness-kernel weight centred at ATM — gamma
concentrates near the money regardless of the exact volatility surface.

### Derived levels, recomputed every tick

| Level | Definition |
|---|---|
| Flip point | Spot level at which net GEX crosses zero |
| Dominant strike | Strike with maximum \|GEX\| (the pin) |
| Wall ahead / behind | Nearest top-decile \|GEX\| strike in each direction |

### Regime classification

| Regime | Condition | Dealer behaviour | Price behaviour |
|---|---|---|---|
| LONG_GAMMA | spot above flip point | Sell rallies, buy dips | Oscillates, pins to dominant strike |
| SHORT_GAMMA | spot below flip point | Buy rallies, sell dips | Moves extend and accelerate |

---

## 5. Layer 2 — Behavioural regime

The structural regime has an observable signature in the price path itself,
requiring no OI:

```
path efficiency = |spot − open| ÷ Σ |tick-to-tick moves|     ∈ [0, 1]
```

Ranked against its own session-to-date distribution: bottom region = PINNING
(much travel, little displacement), top region = TRENDING.

**The two regime reads must agree before any entry:**

| Structural | Behavioural | State |
|---|---|---|
| LONG_GAMMA | PINNING | Reversion mode active |
| SHORT_GAMMA | TRENDING | Breakout mode active |
| any other combination | — | Stand aside |

Disagreement usually means the positioning map is changing faster than it is
being disseminated. Standing aside during disagreement is a condition of the
strategy, not a defensive option.

---

## 6. Layer 3 — Flow state (per tick)

CE and PE aggressive net delta are tracked as **separate** session-to-date
z-scores, never only as their net. Their joint state:

| State | Condition | Meaning |
|---|---|---|
| ONE_SIDED | one z elevated, other near zero | Directional pressure |
| CONTESTED | both z elevated, net small | Both sides committed; unstable |
| QUIET | both z near zero | No information |

Additional per-tick series:

- **DV / DA** — first and second derivative of net aggressive delta
- **Flow efficiency** — spot movement per unit of net aggressive flow, ranked
  against its session distribution. Collapsing = absorption; jumping = release.
- **Participation** — net delta ÷ total aggressive volume, bounded [−1, +1].
  Undefined when total volume is zero — treated as unavailable, never as zero.

---

## 7. Entries

### Mode R — Reversion (LONG_GAMMA + PINNING)

Price extended away from the dominant strike inside a pinning regime is being
sold (or bought) back by dealer hedging. The trade is the return to the pin.

Setup — all required:

| # | Condition |
|---|---|
| R1 | Distance from spot to dominant strike in the top third of its session distribution |
| R2 | Flow into the extension decelerating: DA opposes the extension direction |
| R3 | Flow efficiency of the extension collapsing (bottom third, session distribution) |
| R4 | Flow state not CONTESTED |

Trigger — the observed hedge: the first tick where aggressive flow **appears
against the extension** (toward the pin) with flow efficiency rising. Enter on
the following tick, in the direction of the pin.

Target: the dominant strike. Stop: the extension extreme, or the flip point if
nearer.

### Mode B — Breakout (SHORT_GAMMA + TRENDING)

Spot crossing a high-|GEX| strike in a short-gamma regime forces dealers to
hedge in the direction of the crossing. The trade is the continuation through
the strike.

Setup — all required:

| # | Condition |
|---|---|
| B1 | Spot within the approach zone of a top-decile \|GEX\| strike |
| B2 | Flow state ONE_SIDED, signed toward the strike |
| B3 | Participation in the top third of its session distribution |
| B4 | Runway beyond the strike ≥ distance to the structural stop |

Trigger — the observed hedge: the strike is crossed **and** the next tick shows
flow efficiency jumping with DV accelerating in the crossing direction. Enter on
the following tick.

Target: the next top-decile |GEX| strike. Stop: back through the crossed strike.

### Cost coverage — both modes

The expected premium move to target must exceed the quoted spread plus
round-trip transaction costs by a multiple of at least three. This is a
condition of entry. At scalping frequency, spread is the dominant cost; a setup
that cannot clear it is not a setup.

### Vetoes — both modes

- CE and PE premiums rising together (volatility repricing, not direction)
- Structural data unavailable (stale OI map)
- Regime disagreement (Layer 1 vs Layer 2)
- Expiry day after 13:00 — premium decay dominates hedge flow

---

## 8. Exits

Evaluated every tick, in this order:

| # | Exit | Condition |
|---|---|---|
| X1 | **Regime break** | Spot crosses the flip point against the position. Immediate market exit — this invalidates the entire premise, not just the trade. |
| X2 | Target | Dominant strike (mode R) or next dense strike (mode B) reached |
| X3 | Structural stop | Entry-defining level recrossed |
| X4 | Flow reversal | Participation decays below one third of its entry value, or flips sign |
| X5 | Session end | Square off at 15:15 |

Exits key on the **level** of accumulated flow, never on its rate of change. A
pause is not an exit; decay or reversal of the accumulated position is.

---

## 9. Risk

- Stops and targets are structural (strikes, extremes, the flip point) — no
  percentage stops exist in the strategy.
- Position size is set so the premium loss at the structural stop is a fixed
  fraction of per-index capital.
- Mode R risk note: reversion targets are small; R-mode size must respect the
  cost-coverage gate, not compensate for it.
- The three indexes share constituents. Concurrent same-direction positions are
  one exposure for risk purposes, not three.
- Expected failure mode: pinning regimes end abruptly when a flow arrives that
  is large enough to move the flip point. The loss profile is therefore a high
  win rate punctuated by occasional immediate collapses. X1 exists specifically
  to cap the collapse; it must never be widened or delayed.

---

## 10. Expected behaviour

| Property | Expectation |
|---|---|
| Entries per session per index | Mode R: 5–20 in a sustained pinning regime. Mode B: 0–5. |
| Median hold | Tens of seconds to minutes |
| Zero-trade sessions | Normal when regimes disagree or flow stays contested |
| Win rate | High in mode R by construction; the tail loss is the regime break, capped by X1 |

Frequency is an output of regime conditions, not a target. A quiet or contested
session producing no trades is correct behaviour.

---

## 11. Decision flow

```
                     every tick, per index
                              |
                              v
              +-------------------------------+
              | OI map fresh (< 2 intervals)? |-- no --> no new entries
              +-------------------------------+
                              | yes
                              v
              +-------------------------------+
              | Layer 1 regime  ==  Layer 2 ? |-- no --> stand aside
              +-------------------------------+
                    | LONG_GAMMA          | SHORT_GAMMA
                    | + PINNING           | + TRENDING
                    v                     v
          +------------------+   +------------------+
          | R1..R4 setup?    |   | B1..B4 setup?    |
          +------------------+   +------------------+
                    | yes                 | yes
                    v                     v
          +------------------+   +------------------+
          | hedge flow       |   | strike crossed + |
          | OBSERVED toward  |   | efficiency jump  |
          | pin?             |   | OBSERVED?        |
          +------------------+   +------------------+
                    | yes                 | yes
                    v                     v
          cost coverage ≥ 3x?    cost coverage ≥ 3x?
                    | yes                 | yes
                    v                     v
              ENTER toward pin      ENTER through strike
                    \                     /
                     v                   v
              +-------------------------------+
              | X1 flip-point cross (hard)    |
              | X2 target   X3 stop           |-- any --> EXIT
              | X4 flow reversal   X5 EOD     |
              +-------------------------------+
```

---

## 12. Known limitations

**Dealer positioning is assumed, not observed.** The sign convention (dealers
short customer-bought options) is the standard institutional assumption and is
most reliable on index options. When large players are net long options, the
computed regime inverts. The Layer-2 behavioural confirmation exists precisely
to catch this: if the assumed regime were wrong, the price path would not show
the matching signature, and the disagreement rule keeps the strategy flat.

**Feed Greek quality.** Gamma is consumed from the data feed rather than
computed. On illiquid wings feed Greeks can be absent, stale or zero; those
strikes fall back to the ATM-kernel weight, which blurs the flip point. Treat
the flip point as a zone, not a line.

**OI cadence.** The map refreshes approximately once per minute. Between
refreshes the strategy tracks position-on-map at tick speed but cannot see the
map itself changing. The staleness guardrail and X1 bound the damage; they do
not eliminate it.

**Expiry behaviour.** Gamma concentrates and hedge flows intensify on expiry
day, but premium decay overwhelms directional edge in the afternoon. The 13:00
suspension is load-bearing.

**Validation gate.** Before live deployment: log flip point, dominant strike and
both regime reads per minute for at least five sessions, and verify that (a)
realized volatility above the flip point is measurably lower than below it, and
(b) closing prices sit nearer the dominant strike than a uniform baseline. If
neither holds on the traded venue, the structural premise fails and the strategy
must not be deployed.
