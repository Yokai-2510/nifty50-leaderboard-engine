
	
**Market:** NIFTY 50
**Instrument:** Intraday Stock Options (CE/PE)
**Style:** Event-Driven Micro-Momentum
**Execution Model:** Aggressive Limit Orders
**Holding Period:** 60–240 seconds average

---

# 1. Core Thesis

Momentum accelerates when a stock overtakes into **Rank #1** (highest % gainer or highest % loser).
Direction is determined strictly by **real-time option flow direction**, not by whether the stock is rising or falling.

The strategy captures:

* Acceleration breakouts
* Exhaustion reversals
* Institutional positioning shifts

Both **Rank #1 Gainer** and **Rank #1 Loser** are treated equally.

---

# 2. Trigger Event

## 2.1 Overtake Definition

An overtake occurs when:

```
Symbol moves from Rank 2–50 → Rank 1
```

This logic is evaluated independently for:

* Top Gainers
* Top Losers

Each overtake is treated as a unique event.

---

# 3. Verification Architecture

## 3.1 Continuous Verification Model

There is no passive 30-second waiting window.

Verification logic:

* Executes immediately at overtake (T0)
* Re-evaluates continuously each iteration
* Runs without artificial sleep-based delays

Decision latency target: sub-10ms from detection to execution trigger.

---

# 4. Direction Selection (CE vs PE)

Direction is determined solely by **Real-Time Flow Direction**.

Stock price direction alone does not determine trade side.

---

## 4.1 Flow Direction Metric

For the top 3 ITM strikes on both CE and PE:

### Per-Strike Flow Score

```
Flow Score =
    Premium Change Velocity
  × Delta Weight
  × Bid/Ask Imbalance
  × Volume Acceleration
```

Where:

* Premium Change Velocity = short-window dLTP/dt
* Delta Weight = |delta| (favor directional exposure)
* Bid/Ask Imbalance = normalized TBQ / TSQ ratio
* Volume Acceleration = rolling delta of traded volume


---

## 4.2 Flow Direction Decision Rule

```
If CE_Flow > PE_Flow × Threshold → BUY CE
If PE_Flow > CE_Flow × Threshold → BUY PE
Else → Skip
```

Default threshold: 1.08–1.12 (configurable).

---

# 5. Market Open Bootstrap Logic

The first 30 seconds after market open may contain multiple overtakes.

To avoid missing early opportunities:

* Use rolling micro-window (5–10 seconds) instead of strict T-30 baseline.
* Compare against:

  * Previous Close
  * ATP (Average Traded Price)
  * Rolling VWAP surrogate (first-minute build)
* If ring buffer insufficient, use nearest available tick.

No early overtakes are discarded solely due to insufficient historical depth.

---

# 6. Strike Selection

Eligible strikes:

* ITM-3 to ATM
* Target Delta: 0.55–0.75
* Spread < configurable threshold (default 3%)
* Volume above configurable minimum
* Price within min/max bounds

### Strike Ranking Score

```
Score =
  Delta Fitness
+ Liquidity Score
+ Spread Quality Score
+ Flow Alignment Score
```

Highest scoring strike is selected.

---

# 7. Order Execution Model

## 7.1 Entry Orders

* Order Type: LIMIT
* Entry Price: Midpoint + slippage buffer
* Default Slippage Buffer: 0.5%
* Timeout: 2 seconds
* Retry: More aggressive pricing if unfilled

Objective: Achieve market-like fills without using market orders.

---

## 7.2 Exit Orders

Urgency-based execution:

| Condition     | Execution Style       |
| ------------- | --------------------- |
| Stop Loss     | Ultra-aggressive      |
| Profit Target | Controlled aggressive |
| End of Day    | Immediate liquidation |

---

# 8. Exit Rules

Multiple exit systems operate in parallel.

---

## 8.1 Hard Stop Loss

```
PnL ≤ -7% (configurable)
```

Immediate exit.

---

## 8.2 Profit Target

```
PnL ≥ +15% (configurable)
```

Limit with timeout-based retry.

---

## 8.3 Trailing Stop

Activates after configurable activation threshold.

Example:

* Activation: +5%
* Trail Distance: 2–5%
* Dynamic peak tracking

---

## 8.4 Time-Based Exit

```
Holding > 180 sec AND PnL < minimal gain threshold
```

Prevents theta decay stagnation.

---

## 8.5 End-of-Day Exit

All positions are closed before configured square-off time.

---

# 9. Filters Philosophy

Filters are:

* Relaxed by default
* Fully configurable
* Disabled only when explicitly set

Trade is rejected only when:

* Spread is abnormally wide
* Liquidity collapse detected
* Flow direction ambiguous
* Risk thresholds breached

The system assumes trade unless clear invalidation exists.

---

# 10. Risk Management

## 10.1 Per Trade

* Position size configurable
* Max concurrent positions configurable
* Symbol-level cooldown configurable

---

## 10.2 Portfolio Controls

* Daily loss halt
* Max capital heat limit
* Max trades per day
* Consecutive loss guard (optional)

---

# 11. Universal Metric Design

All metrics are designed to be:

* Time-agnostic
* Relative rather than absolute
* Velocity-based instead of static-level based

Core principle:

```
Relative Aggression > Absolute Movement
```

Primary inputs:

* Premium velocity
* Flow direction ratio
* Bid/Ask imbalance
* Delta-weighted strength

---

# 12. Strategy Enhancements (V3)

Improvements include:

1. Removal of passive T+30 dependency
2. Replacement of OI with real-time flow metrics
3. Market-open bootstrap logic
4. Continuous verification model
5. Direction based purely on option flow
6. Configurable filters and thresholds
7. Equal treatment of gainers and losers

---

# 13. Expected Behavioral Profile

* High signal density during volatility expansion
* Early participation in strong momentum
* Occasional reversal capture due to flow shift
* Short holding periods
* Rapid capital turnover

---

# 14. Degradation Conditions

Performance may degrade under:

* Extreme spread expansion
* News-driven whipsaws
* Structural liquidity vacuum
* Exchange feed instability

System halts under configured safety triggers.

---

# 15. Strategy Summary

This system:

* Trades structural rank shifts
* Uses option flow as primary truth
* Executes aggressively
* Exits mechanically
* Minimizes latency overhead
* Enforces strict risk discipline

It is designed for low-latency, event-driven momentum exploitation with continuous verification and flow-based directionality.
