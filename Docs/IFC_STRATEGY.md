# Index Flow Continuation (IFC)

Intraday options strategy for NSE index options.

---

## 1. Objective

Buy index options when aggressive option flow, price control, and option-chain
structure agree on the same direction, and only when the chain leaves room for a
move of meaningful size. Hold while flow continues to accumulate. Exit when
accumulation stops.

The strategy takes no view on the market. It reacts to measured order flow and
to the positioning visible in the option chain.

---

## 2. Universe and instruments

| Item | Specification |
|---|---|
| Underlyings | NIFTY, BANKNIFTY, FINNIFTY |
| Instrument | Index options, current weekly expiry |
| Strike | ATM, or one strike ITM when ATM spread exceeds 0.5% of premium |
| Side | CE on long signals, PE on short signals. Buying only. |
| Concurrency | One position per index, maximum three open |
| Session | 09:20 to 15:20 IST |

Entries are not taken in the first five minutes after open, when the chain has
not yet established a stable OI profile.

---

## 3. Data required

Per index, per scan (1 second):

- Spot last traded price, session open, session VWAP
- Full option chain, per strike per side: last traded price, open interest,
  aggressive buy volume, aggressive sell volume

Aggressive volume is classified by the quote rule: a trade at or above the ask
is a buy, at or below the bid is a sell, otherwise it is split at the midpoint.

---

## 4. Metrics

| Metric | Definition |
|---|---|
| CE delta | Σ (CE buy volume − CE sell volume) across all strikes |
| PE delta | Σ (PE buy volume − PE sell volume) across all strikes |
| ND | CE delta − PE delta. Net aggressive pressure, in contracts. |
| Participation | ND ÷ Σ (all aggressive volume, both sides). Bounded [−1, +1]. |
| DV | Change in ND per unit time |
| DA | Change in DV per unit time |
| Efficiency | \|spot − open\| ÷ \|ND\|. Price movement per unit of pressure. |
| Call wall | Strike carrying maximum CE open interest |
| Put wall | Strike carrying maximum PE open interest |
| Runway | Distance from spot to the nearest strike whose OI ranks in the top decile of the ladder, measured in the signal direction |
| Relative velocity | Change in the index's return rank among the three indexes since the previous scan |

**Participation** is the primary flow measure. It is a ratio rather than a raw
count, so a large value means one side *dominates* the day's activity rather
than merely that the index is large.

All magnitude comparisons are percentile ranks — either against the same
metric's own distribution since the session open, or across the strike ladder.
The strategy contains no fixed numeric thresholds.

---

## 5. Entry conditions

Long form shown. Short is the exact mirror.

### Alignment — all six required

| # | Condition | Reads |
|---|---|---|
| A1 | Spot > session VWAP | Buyers control the session |
| A2 | Relative velocity ≥ 0 | Index is leading, or holding rank |
| A3 | Participation > 0 | Net aggressive pressure is on the call side |
| A4 | DA > 0 | That pressure is accelerating |
| A5 | PE OI rising while PE premium falls | Puts are being written — a floor is forming |
| A6 | NOT (CE OI rising while CE premium falls) | No ceiling is being written above |

### Conviction — all three required

| # | Condition | Purpose |
|---|---|---|
| C1 | \|Participation\| in the top third of its session-to-date distribution | Flow is large, not merely correctly signed |
| C2 | Runway ≥ the session's realized range to date | A move of comparable size is structurally available |
| C3 | Efficiency not in the bottom third of its session-to-date distribution | Flow is moving price, not being absorbed |

### Confirmation

Conditions A1–A6 and C1–C3 must hold on **two consecutive scans**, and ND must
have increased in the signal direction between them. Entry is placed on the
second scan.

### Veto

If CE and PE premiums are both rising, the chain is repricing volatility rather
than direction. No entry, in either direction.

---

## 6. Direction

Direction is the sign of participation. Condition A1 requires price to agree
with it. There is no separate direction model and no discretionary override.

---

## 7. Secondary setup — offside crowd

When cumulative ND is strongly one-sided (top decile of \|ND\| for the session to
date) while spot sits on the **opposite** side of VWAP, the aggressive side is
positioned against price control and is losing. Those positions must eventually
be closed, and closing them pushes price further in the direction it is already
moving.

- **Arm** when that condition is observed.
- **Enter** in the price direction on the first scan where DV crosses to the
  price side.
- Conviction gates C1–C3 apply unchanged.

---

## 8. Exit conditions

Evaluated every scan, in this order. The first to trigger closes the position.

| # | Exit | Condition |
|---|---|---|
| X1 | Structural stop | Spot returns through the level that triggered entry (the VWAP cross, or the strike that was breached) |
| X2 | Target | Spot reaches the next top-decile OI strike in the trade direction |
| X3 | Flow exhaustion | Participation falls below one third of its value at entry, or changes sign |
| X4 | Absorption | Efficiency enters the bottom third of its session distribution while the position is open |
| X5 | Session end | Square off at 15:20 |

Exits are driven by the **level** of accumulated flow, never by its rate of
change. A pause in flow is not an exit; a reversal or decay of accumulated flow
is.

---

## 9. Risk

- The stop is structural, not a percentage. It is the price level that produced
  the entry.
- The target is structural. It is the next dense strike.
- Position size is set so that the distance to the structural stop equals a
  fixed fraction of allocated capital.
- Entries are only taken when the runway (potential) exceeds the distance to the
  structural stop (risk). This ratio is a condition of entry, not an outcome.
- One position per index. No averaging. No re-entry on the same level within the
  same session.

---

## 10. Expected behaviour

| Property | Expectation |
|---|---|
| Entries per session | 5 to 15 across three indexes |
| Median hold | Minutes, not seconds |
| Sessions with no entry | Normal. Balanced or rangebound sessions produce no qualifying setup. |
| Win rate | Not optimised for. The structure targets a larger average win than average loss. |

A session with zero trades is the expected result of a session with no
qualifying conditions, and is not a malfunction.

---

## 11. Decision flow

```
  every 1s scan, per index
            |
            v
  +---------------------------+
  |  A1..A6 all aligned?      |--- no --> NOISE, no action
  +---------------------------+
            | yes
            v
  +---------------------------+
  |  C1 flow large?           |
  |  C2 runway available?     |--- no --> WATCH, no entry
  |  C3 not absorbed?         |
  +---------------------------+
            | yes
            v
  +---------------------------+
  |  held 2 scans AND         |--- no --> hold state, re-check next scan
  |  ND still increasing?     |
  +---------------------------+
            | yes
            v
        ENTER  (side = sign of participation)
            |
            v
  +---------------------------+
  |  X1 stop   X2 target      |
  |  X3 flow exhausted        |--- any --> EXIT
  |  X4 absorption  X5 EOD    |
  +---------------------------+
```

---

## 12. Known limitations

**OI dissemination cadence.** The exchange publishes open interest at
approximately one-minute intervals. Conditions A5 and A6 therefore update on
that cadence rather than per scan, and entries can cluster shortly after an OI
refresh. Until the first refresh following the session open, OI-derived
conditions must be treated as *unavailable* rather than as false — otherwise the
strategy is silently disabled for the first minute of the session.

**Zero-volume periods.** Participation is undefined when total aggressive volume
is zero. It must be treated as unavailable, not as zero, or a quiet index will
be read as a neutral one.

**Expiry day.** In the final hours of expiry, premium decay dominates flow and
the relationship between participation and premium movement breaks down. Reduce
size or suspend.

**Liquidity.** The strategy assumes continuously quoted ATM options with tight
spreads. It is not suitable for illiquid strikes or far expiries, where the
spread consumes the edge.

**Correlated indexes.** NIFTY, BANKNIFTY and FINNIFTY share constituents. Three
concurrent positions is not three independent positions; treat concurrent
same-direction exposure as a single larger position for risk purposes.
