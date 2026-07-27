# ODC — Opening Drive Capture

Opening-window options strategy for NSE single-stock options, traded across the
Nifty 50 universe.

---

## 1. Objective

Find the one or two stocks whose opening move is a genuine one-directional
drive, and buy the option on that side within the first minutes of trading.

The opening auction leaves unfinished business. An unbalanced open means
residual demand that has not yet transacted, and it must transact in the first
minutes of continuous trading. ODC's job is to distinguish that from ordinary
opening noise, then take the two best candidates and nothing else.

---

## 2. What the strategy is actually looking for

A stock that is rising **rapidly, in one direction, with no pullback**, and is
still rising at the moment of entry.

The core measurement is **path efficiency**:

```
efficiency = |spot − open| ÷ total distance travelled
```

At 1.0 every tick since the open moved the same way — not one pullback. That
matters because it says something specific about supply: **no seller stepped in**.
A stock that has travelled 1% without a single retracement has thin opposition
ahead of it, and that is the mechanical reason a drive continues. A stock that
scribbled its way to the same 1% has been trading two-sided the whole time and
implies nothing.

This is the difference between a drive and a wiggle, and it is why ODC does not
simply buy the biggest gainer.

---

## 3. Observation window

| Item | Specification |
|---|---|
| Window | Market open to +5 minutes (09:15 → 09:20), a deadline not a delay |
| Scan cadence | Approximately once per second |
| Universe | All 50 stocks, observed simultaneously |
| Capacity | Maximum 2 positions |

Entries are event-driven inside the window. A candidate that qualifies at +7
seconds fires at +7 seconds; one that qualifies at +2:17 fires then. The window
is only the point after which no new entry is taken.

The window is deliberately longer than the first few seconds because the
strongest opening drives frequently **dip first and then rip** — the real move
starts a minute or two in, often against the initial direction. A short window
misses exactly those.

---

## 4. Direction — three votes, all must agree

| Vote | Reading |
|---|---|
| **V1 Spot drive** | Sign of (spot − open). The stock is actually moving. |
| **V2 Premium divergence** | Sign of (change in CE premium − change in PE premium) since open. This is the **difference in pressure between the two option sides** — are calls being bid up faster than puts, or the reverse. |
| **V3 Aggressor flow** | Sign of net aggressive option flow. |

All three must point the same way. A zero vote is not agreement — unanimity
requires a real sign on each.

**Uncertainty veto.** If **both** call and put premiums are rising together, the
chain is repricing volatility rather than direction: someone is buying protection
both ways. No entry, in either direction.

Premium changes are measured per leg, each from that leg's own first live print
after the open, so a stale pre-open quote or a strike appearing mid-window cannot
masquerade as a premium move.

---

## 5. Qualification — all required

| Gate | Condition | Why |
|---|---|---|
| **Unidirectional** | Path efficiency at or above an absolute floor | The drive must be genuinely one-way, not merely cleaner than a choppy field |
| **Still advancing** | Net progress in the trade direction over the last few scans | Continuation means *currently moving*, not *moved earlier* |
| **Clean vs field** | Path efficiency at or above the universe average | Not moving less cleanly than its peers |
| **Displacement** | Absolute return since open above the field average | An actual leader, not a straggler |
| **Flow intensity** | Absolute aggressive flow above the field average | Real option money behind it |
| **Persistence** | The full qualified state held for several consecutive scans | Removes one-tick flickers |
| **Premium not fading** | The premium divergence is no weaker than when the streak began | The option side has not started rolling over |

The **still advancing** gate exists because path efficiency measures how cleanly
a move *arrived* but does not fall when the move simply stops. If price freezes,
both the net displacement and the distance travelled freeze with it, and
efficiency stays pinned at its old high value. Without this gate a stock that
ripped in the first seconds and then went completely flat scores identically to
one still climbing.

Thresholds are cross-sectional — each stock is ranked against the other 49 —
except the efficiency floor, which is absolute because "one-directional" is an
absolute property, not a relative one.

---

## 6. Selection

When more stocks qualify than there are slots, they are ranked by combined
quality (efficiency, displacement and flow, each measured against the field) and
the best are taken. If nothing qualifies before the window closes, ODC trades
nothing that day. That is the intended behaviour.

---

## 7. Instrument

| Item | Specification |
|---|---|
| Instrument | Stock options, current expiry, ITM-biased strike |
| Side | CE when the three votes are bullish, PE when bearish |
| Order | Marketable limit, priced to cross the spread — at the open, fill certainty matters more than a marginally better price |

---

## 8. Exit

ODC exits are deliberately **loose**. It is riding the most violent part of the
session, and a tight exit clips exactly the burst it exists to capture.

| # | Exit | Condition |
|---|---|---|
| X1 | **Drive break** | Spot returns through its session open, minus a buffer that scales with the stock's own opening range. A full reversal of the drive is the thesis dying. |
| X2 | **Premium divergence** | Spot keeps making new favourable extremes while the option premium gives back a meaningful amount from its high, held several scans. Exit into strength. |
| X3 | Stop loss | Hard percentage floor, active from fill |
| X4 | Trailing stop | Arms once well in profit, then trails the peak |
| X5 | EOD square-off | No overnight position |

The drive-break buffer scales with the opening range rather than being a fixed
percentage, because the open is the most volatile period of the day and the
dip-then-rip pattern ODC targets would otherwise be stopped out on the dip — the
exact trades it is designed to hold.

Exits are never keyed to the per-tick derivative of option flow. That series
updates sparsely and flips sign constantly; an exit tied to it closes the trade
within seconds of entry regardless of whether the drive is intact.

---

## 9. Decision flow

```
              09:15 → 09:20, every ~1s, all 50 stocks
                              |
                              v
              +-------------------------------+
              | three votes unanimous?        |-- no --> no direction
              | (spot / premium diff / flow)  |
              +-------------------------------+
                              | yes
                              v
              +-------------------------------+
              | both premiums rising?         |-- yes -> VETO (volatility)
              +-------------------------------+
                              | no
                              v
              +-------------------------------+
              | efficiency >= floor?          |
              | still advancing?              |-- no --> not a drive
              | displacement & flow > field?  |
              +-------------------------------+
                              | yes
                              v
              +-------------------------------+
              | held N consecutive scans, and |-- no --> keep observing
              | premium divergence not fading |
              +-------------------------------+
                              | yes
                              v
                     LOCK -> enter (best 2 by quality)
                              |
                              v
              +-------------------------------+
              | X1 drive break                |
              | X2 premium divergence         |-- any --> EXIT
              | X3 SL   X4 trail   X5 EOD     |
              +-------------------------------+
```

---

## 10. Expected behaviour

| Property | Expectation |
|---|---|
| Entries per session | 0–2 |
| Time to entry | Typically within the first 30–150 seconds |
| Zero-trade sessions | Normal. A flat or choppy open produces no genuine drive. |
| Character | Few trades, each on a stock moving hard in one direction |

---

## 11. Known limitations

**Opening spreads.** In the first minutes, single-stock option books can be
extremely wide — a bid of 12 against an ask of 30 is not unusual. Buying the ask
on such a book loses a large fraction of the premium instantly, independent of
signal quality. This is the dominant execution risk for this strategy, and it is
worst on precisely the fast-moving names ODC selects.

**Flow data is sparse at the open.** Aggressive flow may be zero or absent for
many stocks in the first seconds. A stock with no flow reading cannot satisfy the
third vote and is skipped — correct, but it does narrow the field early.

**One chance per day.** The window does not reopen. A configuration or data
fault at the open costs the entire session, with no opportunity to recover it
later.

**No absorption check.** Unlike the continuation logic used elsewhere on this
platform, ODC does not test whether heavy flow is failing to move price. Path
efficiency covers most of this — absorption normally produces chop, which the
efficiency floor rejects — but a slow, steady grind against a large seller could
still pass.

---

## 12. Validation gate

Before capital is committed, confirm on logged sessions that:

1. Locked stocks show larger subsequent moves in the locked direction than the
   universe average over the same interval.
2. The efficiency floor discriminates — stocks passing it continue further than
   those that fail it at comparable displacement.
3. The still-advancing gate rejects stalled drives without rejecting live ones.
4. Realised entry prices are close to the quoted mid. A large gap indicates the
   spread cost is consuming the edge, in which case the widest books must be
   excluded regardless of signal quality.
