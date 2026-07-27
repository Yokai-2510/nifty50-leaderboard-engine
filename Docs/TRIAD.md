# TRIAD — Flow–Structure Alignment

Intraday options strategy for NSE single-stock options, traded across the
Nifty 50 universe.

---

## 1. Objective

Take a directional option position when three independent readings of the same
stock agree: price says which way, option flow confirms that money is behind
it, and the option chain's structure shows nothing blocking the move.

Direction is never inferred from flow alone, and never from price alone. When
the three disagree, the strategy does not trade that stock.

---

## 2. The three layers

Long form shown throughout; short is the exact mirror.

**PRICE decides direction.** Spot trading above session VWAP, and the stock
climbing the day's leaderboard rather than sliding down it. No flow reading may
override this.

**FLOW confirms.** Aggressive option flow signed with the trade (net delta
building on the call side), and that flow accelerating rather than fading.

**STRUCTURE vetoes.** Puts being written below (a floor forming) is permission;
calls being written above with spot still beneath them is a ceiling, and a
ceiling ahead is a veto regardless of how strong price and flow look.

All six readings must agree. Six-of-six is the entry condition, not a score.

---

## 3. Metrics

| Metric | Definition | Reads |
|---|---|---|
| **VWAP side** | spot vs session VWAP | Who controls the session |
| **Rank velocity** | change in leaderboard position since the previous scan | Whether the stock is gaining or losing relative strength |
| **ND** | net aggressive option delta, CE minus PE, summed across strikes | Net pressure, in contracts |
| **DV / DA** | first and second derivative of ND | Flow arriving, and whether it is speeding up |
| **Impact efficiency** | \|return since open\| ÷ \|ND\|, z-scored across the universe | Price progress per unit of flow. High = thin opposition ahead |
| **Walls** | the maximum-OI strike on each side | Where writers are concentrated |
| **OI change since open** | per side, from the session's first complete chain | Fresh commitment vs unwinding |
| **Session extremes** | running high and low since open | Whether the stock is in price discovery |

Every comparison is either a **sign** (two market-generated numbers compared) or
a **cross-sectional rank** against the other 49 stocks. The strategy contains no
fixed numeric thresholds, so it self-scales to the day's volatility.

---

## 4. Entry — CONFIRM

The primary setup. All six must hold on the same scan:

| # | Condition (bullish) |
|---|---|
| 1 | Spot above session VWAP |
| 2 | Rank velocity positive, or already ranked first |
| 3 | Net aggressive flow on the call side |
| 4 | That flow accelerating |
| 5 | Puts being written since open — a floor forming |
| 6 | No active call-writing ceiling ahead of spot |

Plus the qualifiers:

- **Impact efficiency above the field.** The stock is getting more price
  movement per unit of flow than its peers — the sign of thin opposition.
- **Flow carries size.** Absolute flow at or above the universe median. A
  correctly-signed whisper is not a signal; this removes the bottom half of the
  field by flow magnitude.
- **A continuation mechanism is present** — either a **wall breach** (spot has
  just crossed the heaviest call strike, forcing those writers to cover) or the
  combination of a **new session extreme**, **fresh OI commitment** on the
  winning side, and **relative strength still improving**.

**Absorption veto.** Top-decile flow together with bottom-decile price progress
means a large seller is absorbing the move. No entry, either direction.

**Uncertainty veto.** Both call and put premiums rising together is the chain
repricing volatility, not direction. No entry.

The entry fires on the scan the six-of-six agreement **forms**, not while it
persists — a condition that is merely still true is not a fresh event.

---

## 5. Entry — TRAP

The secondary setup: trade the crowd that is offside and must get out.

When cumulative net delta is heavily one-sided (top of the universe by absolute
ND) while spot sits on the **opposite** side of VWAP and relative strength is
deteriorating, that crowd is losing and its positions must eventually be closed.
Closing them pushes price further the way it is already going.

- **Armed** when that condition is observed.
- **Fires** on the scan aggressive flow cracks and crosses to the price side —
  the capitulation itself.
- One fire per episode; it re-arms only after the episode ends.
- The same size and absorption filters apply.

---

## 6. Instrument and sizing

| Item | Specification |
|---|---|
| Instrument | Stock options, current expiry, ITM-biased strike |
| Side | CE on bullish signals, PE on bearish. Buying only. |
| Concurrency | Capped per side; when more stocks qualify than slots remain, the highest continuation-quality score wins |
| Per-symbol budget | A daily cap on entries per stock — a round trip has a fixed real cost, so trade count is bounded |
| Re-entry | Permitted after a position closes, on fresh alignment only |

---

## 7. Exit

Two signal exits, both keyed to price **levels**, plus the standing risk frame.

| # | Exit | Condition |
|---|---|---|
| X1 | **Ignition failed** | The trade has not reached a minimum favourable move within a set number of scans. A real ignition shows progress quickly; one that does not has failed and is closed immediately rather than held to the grace period. |
| X2 | **Thesis break** | Spot falls back through the level that ignited the entry — the breached wall strike, or the price at which the setup formed — by more than a noise buffer. |
| X3 | **Premium divergence** | Spot keeps making new favourable extremes while the option's own premium fails to follow, held for several scans. The options market is fading the move; exit into strength. |
| X4 | Stop loss | Hard percentage floor, active from the moment of fill |
| X5 | Trailing stop | Arms once in profit, then trails the peak |
| X6 | EOD square-off | No position is carried overnight |

**Signal exits are never keyed to the per-tick derivative of flow.** Option flow
updates sparsely; its derivative changes sign constantly, and an exit tied to it
closes trades within seconds regardless of whether the move is intact. The
accumulated *level* is the signal; a pause is not a reversal.

Signal exits respect a minimum hold so a position is not flushed by the first
wobble. The hard stop is never delayed by it.

---

## 8. Decision flow

```
                every scan, per stock
                          |
                          v
        +-----------------------------------+
        | six signs agree? (price/flow/     |-- no --> NOISE
        |  structure, bullish or bearish)   |
        +-----------------------------------+
                          | yes
                          v
        +-----------------------------------+
        | efficiency above field?           |
        | flow at/above median size?        |-- no --> no entry
        | absorption? uncertainty?          |
        +-----------------------------------+
                          | pass
                          v
        +-----------------------------------+
        | continuation mechanism present?   |
        |  wall breach, OR                  |-- no --> no entry
        |  extreme + commitment + RS rising |
        +-----------------------------------+
                          | yes
                          v
        +-----------------------------------+
        | did the agreement just FORM?      |-- no --> hold, re-check
        +-----------------------------------+
                          | yes
                          v
                  ENTER (side = price direction)
                          |
                          v
        +-----------------------------------+
        | X1 ignition failed                |
        | X2 thesis break                   |-- any --> EXIT
        | X3 premium divergence             |
        | X4 SL   X5 trail   X6 EOD         |
        +-----------------------------------+
```

Run in parallel, the TRAP path arms on an offside crowd and fires on its
capitulation, using the same filters and the same exit ladder.

---

## 9. Expected behaviour

| Property | Expectation |
|---|---|
| Entries per session | Roughly 10–25, varying with how much the field is moving |
| Median hold | Minutes; winners run longer |
| Quiet sessions | Fewer entries. A rangebound field with no leadership produces few qualifying setups. |
| Win rate | Not optimised for. The exit ladder is built so the average win exceeds the average loss. |

---

## 10. Known limitations

**Open interest cadence.** The exchange publishes OI roughly once a minute, so
the floor/ceiling and commitment readings update on that cadence rather than per
scan. Until the first refresh after the open they must be treated as
*unavailable* rather than false — otherwise the strategy is silently disabled
for the first minute of the session.

**Flow is zero-inflated.** On thinly traded names the flow derivative reads
exactly zero for long stretches while substantial net delta is accumulated. Any
logic depending on its sign is unreliable on those names; magnitude and level
are the dependable readings.

**Spread cost on single-stock options.** Books can be extremely wide, especially
near the open. A round trip pays the spread twice, and on a wide book that cost
can exceed any realistic scalp before the market moves at all. Trade count must
therefore be bounded, and the smallest-premium options are structurally unable to
pay their own costs no matter how good the signal.

**Single-name risk.** Stock-specific news gaps the position with no warning from
any of the three layers.

---

## 11. Validation gate

Before capital is committed, confirm on logged sessions that:

1. Entries that pass the continuation mechanism reach a larger favourable
   excursion than those that pass only the six signs.
2. The absorption veto is informative — vetoed setups show weaker forward
   continuation than permitted ones at comparable flow.
3. Realised holds are measured in minutes, not seconds. Holds of a few seconds
   indicate an exit keyed to noise rather than to a level.
4. Average win exceeds average loss after full charges and spread, not before.
