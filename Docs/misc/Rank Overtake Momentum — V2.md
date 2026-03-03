

**Market:** NIFTY 50  
**Instrument:** Intraday Options  
**Style:** Event-driven momentum with adaptive hold periods

---

## CORE PHILOSOPHY

```
Enter on explosive rank overtake events
Hold as long as momentum persists
Exit when structure breaks or targets hit

Not a scalp. Not a swing. A managed momentum trade.
```

---

## 1. ENTRY SYSTEM

### 1.1 Primary Trigger

```python
# Rank Overtake Event
rank[t-1] > 1 AND rank[t] == 1

# Time Gate
09:30 <= current_time <= 13:30  # Skip opening chaos, need runway
time_since_market_open >= 15min

# Position Limits
no_open_position_in_stock
cooldown_elapsed >= 20min  # Per stock
total_open_positions < 3
```

---

### 1.2 Entry Filters (All Must Pass)

#### A. Price Structure Breakout

```python
if gainer_rank_1:
    close > max(high[-5:])  # 5min candles
    AND (close - open) >= 0.6 × (high - low)  # Strong body
    
if loser_rank_1:
    close < min(low[-5:])
    AND (open - close) >= 0.6 × (high - low)
```

#### B. Volume Expansion

```python
volume_5min >= 1.5 × median(volume_5min[-20:])
AND volume_today >= 0.15 × avg_daily_volume
AND volume_rank_in_nifty50 <= 10  # Top 10 by volume today
```

#### C. Volatility Range

```python
0.8% <= ATR(14) / price <= 3.5%
AND India_VIX <= 22
```

#### D. No Gap Extremes

```python
abs(open_today - close_yesterday) / close_yesterday < 1.5%
```

---

### 1.3 Direction Selection

```python
# Multi-timeframe alignment
ema_15min = EMA(close, 20, timeframe="15min")
trend_15min = "bull" if price > ema_15min else "bear"

if gainer_rank_1:
    signal = "bullish"
else:
    signal = "bearish"

# Confidence scoring
if trend_15min == signal:
    confidence = "HIGH"  # 1.0x sizing
    direction = "CE" if signal == "bullish" else "PE"
else:
    confidence = "LOW"   # 0.6x sizing
    direction = "CE" if signal == "bullish" else "PE"
```

---

### 1.4 Strike Selection

**Eligible Range:** ATM to ITM-2

**Hard Filters:**

```python
✓ 0.60 <= delta <= 0.75
✓ open_interest >= 200
✓ bid_ask_spread <= 1.5% × mid_price
✓ abs(strike_IV - median_chain_IV) / median_chain_IV <= 0.10
```

**Scoring:**

```python
score = (
    0.40 × [1 - abs(0.68 - delta) / 0.68] +
    0.35 × [min(1, OI / 500)] +
    0.15 × [max(0, 1 - spread/mid / 0.012)] +
    0.10 × [1 - abs(strike_IV - median_IV) / median_IV]
)

SELECT strike WHERE score = MAX
```

---

### 1.5 Position Sizing

```python
base = account_equity × 0.04

# Confidence multiplier
size = base × confidence_multiplier  # 1.0 or 0.6

# Time-of-day multiplier
if time < 11:00:
    size *= 1.0
elif time < 13:00:
    size *= 0.85
else:
    size *= 0.65

lots = floor(size / premium)
```

---

## 2. HOLD DURATION LOGIC

### Optimal Hold Framework

```python
# Dynamic hold based on performance + structure

MINIMUM_HOLD = 5min   # Don't scalp options
MAXIMUM_HOLD = 90min  # Theta decay + EOD risk

# Actual hold determined by exit conditions (see below)
# NOT arbitrary time targets
```

**Why not 2 hours:**

```
Options lose time value exponentially in final hours
After 90min, theta decay accelerates dramatically
Risk/reward deteriorates post-14:00 IST
Better to exit early and re-enter fresh signal
```

---

## 3. EXIT SYSTEM

### 3.1 Initial Stop Loss (Time-Adjusted)

```python
# Entry stop
initial_SL = -15%

# Progressive tightening
if hold_time >= 20min AND pnl > -5%:
    SL = max(SL, -10%)
    
if hold_time >= 40min AND pnl > 0%:
    SL = max(SL, -5%)
    
if hold_time >= 60min:
    SL = max(SL, -3%)
```

**Logic:** If trade hasn't failed yet, less likely to fail. Protect as time passes.

---

### 3.2 Trailing Stop (Tiered by Profit)

```python
# Activation
if pnl >= +12%:
    trailing_active = True
    peak_pnl = pnl

# Trail distance adapts to win size
while trailing_active:
    if pnl > peak_pnl:
        peak_pnl = pnl
    
    if peak_pnl < 20%:
        trail = 6%
    elif peak_pnl < 35%:
        trail = 8%
    else:
        trail = 10%
    
    if pnl <= (peak_pnl - trail):
        EXIT → "Trailing stop hit"
```

---

### 3.3 Profit Targets (Partial Exits)

```python
# No hard stop-and-reverse, scale out

if pnl >= +25%:
    close_50_percent()
    activate_trailing_on_remainder()
    
if pnl >= +50%:
    close_remaining_50_percent()
```

---

### 3.4 Structure-Break Exits (Manual Signals)

**These generate ALERTS for discretionary exit:**

```python
# 1. Momentum fade
if stock_rank drops to #5+ within 15min:
    ALERT("Rank momentum lost")

# 2. Trend reversal
if holding_CE AND price < ema_15min:
    ALERT("Bearish reversal — support broken")
    
if holding_PE AND price > ema_15min:
    ALERT("Bullish reversal — resistance broken")

# 3. Volume collapse
if volume_5min < 0.5 × median_volume_5min:
    ALERT("Volume dried up")

# 4. Volatility spike
if current_IV > entry_IV × 1.35:
    ALERT("IV expansion — consider booking")

# 5. Theta acceleration
if hold_time > 70min AND theta_loss > ₹12/min:
    ALERT("Theta erosion critical")
```

**Action:** Review position. Exit if 2+ alerts fire simultaneously.

---

### 3.5 Forced Exits (Non-Negotiable)

```python
# Time limits
if current_time >= 15:00:
    EXIT_ALL → "End of day"
    
if hold_time >= 90min:
    EXIT → "Max hold time"

# Catastrophic loss
if pnl <= -20%:
    EXIT → "Catastrophic stop"

# Market panic
if India_VIX increases > 25% in 30min:
    EXIT_ALL → "Black swan event"
```

---

## 4. POSITION MANAGEMENT

### 4.1 Pyramiding (Optional)

```python
# Add to winners
if hold_time == 12min AND pnl >= +8%:
    if total_positions < 3:
        add_position(size × 0.25)
        new_SL = entry_price  # Breakeven on original
```

### 4.2 No Averaging Down

```
NEVER add to losing positions
One entry per signal
```

---

## 5. REALISTIC PERFORMANCE MODEL

### Slippage & Costs

```python
# Per trade
entry_slippage = 1.8%
exit_slippage = 1.2%
brokerage + taxes = ₹60-80
total_friction = ~3.0% per round trip
```

### Expected Metrics (Conservative)

```python
trades_per_month = 40-50
win_rate = 43-47%
avg_win = +20%  # Scaled exits + runners
avg_loss = -11% # Wider stops + slippage
payoff_ratio = 1.82:1

expectancy = (0.45 × 20%) - (0.55 × 11%) = 2.95%
net_after_friction = 2.95% - 3.0% = -0.05%
```

**Reality Check:**

```
Base expectancy is NEAR ZERO after costs
Edge comes from:
• Letting 20% of trades run to +40-60% (outliers)
• Cutting losers before -15% (manual intervention)
• Trading only highest-probability setups (filtering)

Monthly return target: 4-8% (not 50%)
Max drawdown: 18-22%
Consecutive losers: Expect 5-7 streaks
```

---

## 6. WHAT MAKES THIS WORK (OR NOT)

### Edge Components

**1. Event Selection (Moderate Edge)**

```
Rank #1 overtakes ARE momentum events
But: Crowded signal, latency disadvantage
Edge: Filtering noise via structure + volume
```

**2. Direction Logic (Small Edge)**

```
Multi-timeframe alignment > random
But: Not predictive, just probabilistic
Edge: Avoiding counter-trend entries
```

**3. Hold Management (PRIMARY EDGE)**

```
Most retail: Exit too early OR hold too long
This system: Adaptive based on performance
Edge: Capturing outliers, cutting failures
```

**4. Strike Selection (Moderate Edge)**

```
Delta/liquidity optimization beats random
But: Marginal improvement (~1-2%)
Edge: Avoiding mispriced/illiquid strikes
```

### Where It Fails

```
✗ High VIX environments (costs explode)
✗ Range-bound days (false breakouts)
✗ Post-news volatility (erratic price action)
✗ Low liquidity hours (13:30-15:00)
✗ Overtrading (chasing setups)
```

---

## 7. IMPLEMENTATION PROTOCOL

### Phase 1: Paper Trading (4-6 weeks)

```python
✓ Track 100+ setups
✓ Record ACTUAL slippage (not assumed)
✓ Journal every manual intervention
✓ Measure emotional response to 60min holds
✓ Test during different VIX regimes
```

### Phase 2: Small Live (2 weeks)

```python
✓ 25% of target position size
✓ Max 2 trades per day
✓ Focus on execution, not P&L
✓ Validate slippage assumptions
```

### Phase 3: Full Scale (Conditional)

```python
IF paper_win_rate >= 42%
AND payoff_ratio >= 1.75
AND max_drawdown <= 25%
AND rule_adherence >= 85%
THEN scale to full size
```

---

## 8. DAILY OPERATION

### Pre-Market (09:00-09:15)

```
□ Check India VIX level
□ Note any overnight news on NIFTY 50 stocks
□ Review yesterday's open positions
□ Set max loss for day (3% of account)
```

### Market Hours (09:30-15:00)

```
□ Monitor rank changes (automated alerts)
□ Validate filters on signals
□ Execute entries (market orders)
□ Watch for manual exit alerts
□ Update position tracking sheet
```

### Post-Market (15:15-15:30)

```
□ Journal all trades (entry reason, exit reason)
□ Calculate realized slippage
□ Note emotional state during holds
□ Review any rule violations
```

---

## 9. OPTIMIZATION SCHEDULE

### Weekly Review

```python
# Analyze
win_rate_weekly
avg_hold_time
slippage_actual vs assumed
rule_violations

# Adjust IF needed
if slippage > 3.5%:
    review_strike_selection_liquidity_filter
    
if avg_hold_time > 75min:
    review_exit_timing (theta erosion check)
```

### Monthly Calibration

```python
# Recalibrate filters
median_volume_threshold  # Market regime shift?
ATR_range               # Volatility environment changed?
position_sizing         # Account growth adjustment

# NO OPTIMIZATION of core logic
# Avoid curve-fitting
```

---

## 10. KILL SWITCHES (Stop Trading If...)

```python
# Performance collapse
if monthly_return < -12%:
    PAUSE → review all trades for pattern

# Drawdown breach
if current_drawdown > 25%:
    PAUSE → reduce size to 50% until recovery

# Rule violations
if rule_adherence < 75% over 20 trades:
    PAUSE → psychological issue, not strategy issue

# Market regime shift
if India_VIX > 25 for 3+ consecutive days:
    PAUSE → wait for volatility compression
```


---

## APPENDIX: Quick Reference Card

```
┌─────────────────────────────────────────┐
│ ENTRY CHECKLIST                         │
├─────────────────────────────────────────┤
│ □ Rank overtake to #1                   │
│ □ Time 09:30-13:30, 15min+ after open   │
│ □ No position in stock, 20min cooldown  │
│ □ Max 3 total positions                 │
│ □ Price breaks 5-candle high/low        │
│ □ Volume 1.5x median + top 10 rank      │
│ □ 0.8% < ATR < 3.5%, VIX < 22          │
│ □ Gap < 1.5%                            │
│ □ Direction: Check 15min EMA alignment  │
│ □ Strike: ATM to ITM-2, delta 0.6-0.75  │
│ □ Liquidity: OI>200, spread<1.5%        │
└─────────────────────────────────────────┘

┌─────────────────────────────────────────┐
│ EXIT TRIGGERS                           │
├─────────────────────────────────────────┤
│ Auto: -15% → -10% → -5% → -3% (time)   │
│ Trail: +12% activate, 6-10% trail       │
│ Target: +25% (50% out), +50% (all out)  │
│ Time: 90min hold max, 15:00 EOD         │
│ Manual: Rank fade, trend break, volume  │
│ Panic: -20% catastrophic, VIX spike     │
└─────────────────────────────────────────┘
```

---

