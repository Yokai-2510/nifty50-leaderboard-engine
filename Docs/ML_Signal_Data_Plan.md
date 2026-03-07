
## Rank Momentum v2 — Signal Analysis for Strategy Optimization

**Purpose:** Collect per-signal snapshots during live trading for post-session ML analysis.
This is NOT backtesting. Every signal is recorded regardless of whether a trade was taken,
and both CE and PE outcomes are recorded symmetrically — no directional assumption in the data.

**For the ML Engineer:** You receive ~550 input features and 20 targets per signal row.
You do not need to know trading mechanics. The targets define what "good" looks like.
Your job is to find which feature combinations predict each target with highest confidence.

---

## 1. Signal Categories

Three distinct signal types exist. Each has different data availability and market context.
Train separate models per category first, then look for cross-category patterns.

| Category | Trigger Time | Ring Buffer Available | Description |
|----------|--------------|-----------------------|-------------|
| **BOOTSTRAP** | ~09:09 IST (post-settlement) | 0 min (pre-open) | Direction pre-determined from post-settlement bias. Executed at exactly 09:15:00 market open. |
| **FIRST_5** | 09:15:00 – 09:20:00 | 0–5 min (partial) | Overtake during opening auction. Partial ring buffer. Highest volatility window. |
| **MAIN_SESSION** | 09:20:00 – 15:20:00 | Full 5 min | Standard overtake during normal market hours. Full data available. |

---

## 2. Raw Data to Store (Pre-Computation)

Before feature engineering, store these raw series per signal. Everything else is derived.

### 2.1 Tick Series — Signal Stock (last 5 min or available)
Every WebSocket tick for the signal stock from (signal_time - 5min) to signal_time:
```
[timestamp_ms, ltp, ltq, volume, bid_1, bid_qty_1, ask_1, ask_qty_1, ... bid_5, ask_5]
```

### 2.2 Tick Series — ATM CE and ATM PE (last 5 min or available)
Every tick for both ATM options:
```
[timestamp_ms, ltp, ltq, volume, oi, delta, gamma, theta, vega, iv,
 bid_1, bid_qty_1, ask_1, ask_qty_1, ... bid_5, ask_5]
```

### 2.3 Option Chain Snapshot — Full ±10 Strikes (at signal instant)
One row per strike per side (CE/PE):
```
[strike, side, ltp, ltq, volume, oi, oi_change_today,
 delta, gamma, theta, vega, iv, theoretical_value,
 bid_1..5 prices, bid_1..5 qtys, ask_1..5 prices, ask_1..5 qtys]
```

### 2.4 Post-Entry Outcome Ticks (label generation source)
For the signal-direction option AND the opposite option, record ticks for 60 minutes post-entry:
```
[timestamp_ms, ltp, ltq, volume, oi, delta, gamma, theta, vega, iv]
```

### 2.5 Nifty Index Ticks (last 5 min + 60 min post-entry)
```
[timestamp_ms, ltp, ltq, volume]
```

### 2.6 Pre-Settlement Snapshot (BOOTSTRAP and FIRST_5 only)
Full option chain at ~09:00 and ~09:08 IST separately (two timestamps):
```
[timestamp, strike, side, ltp, oi, volume, iv, delta]
```

---

## 3. Complete Feature List

### GROUP A — Signal Identity (metadata, not ML features, used for joins)
```
signal_id                       UUID, unique per signal
signal_timestamp_ms             epoch milliseconds at signal fire
signal_timestamp_ist            human-readable IST string
signal_category                 BOOTSTRAP | FIRST_5 | MAIN_SESSION
signal_stock                    NSE symbol e.g. RELIANCE
signal_direction_observed       UP | DOWN (what the leaderboard/overtake indicated)
session_date                    YYYY-MM-DD
ring_buffer_seconds_available   actual seconds of history available (0–300)
```

---

### GROUP B — Time & Calendar Context
```
day_of_week                     0=Mon 1=Tue 2=Wed 3=Thu 4=Fri
minutes_since_market_open       float, 0.0 at 09:15:00
hours_to_market_close           float
time_bucket                     OPEN_AUCTION|FIRST_5|MORNING|MIDDAY|AFTERNOON|PRE_CLOSE
is_expiry_day                   bool (current week's expiry)
is_monthly_expiry_day           bool
days_to_nearest_expiry          integer calendar days
days_to_monthly_expiry          integer calendar days
week_of_month                   1–5
is_first_trading_day_of_month   bool
is_last_trading_day_of_month    bool
is_budget_or_event_day          bool (manually tagged for known macro events)
```

---

### GROUP C — Previous Day Stock Data
```
prev_close                      stock previous close price
prev_day_open                   stock previous day open
prev_day_high                   stock previous day high
prev_day_low                    stock previous day low
prev_day_volume                 total shares traded yesterday
prev_day_atr_14                 14-day Average True Range
prev_day_atr_pct                ATR as % of close price
prev_day_return_pct             (prev_close - prev_prev_close) / prev_prev_close * 100
prev_5day_return_pct            5-day cumulative return
prev_day_gap_pct                (today_open - prev_close) / prev_close * 100
prev_day_gap_direction          UP | DOWN | FLAT (>0.3% threshold)
prev_day_rank_eod               leaderboard rank at market close yesterday
prev_day_rank_score_eod         leaderboard score at market close yesterday
prev_day_was_rank1              bool
prev_day_rank1_duration_min     minutes spent at rank 1 yesterday
prev_day_options_total_ce_oi    sum of all CE OI at EOD yesterday
prev_day_options_total_pe_oi    sum of all PE OI at EOD yesterday
prev_day_options_pcr            prev_pe_oi / prev_ce_oi
prev_5day_avg_volume            5-day avg daily volume
prev_5day_rank_avg              average leaderboard rank over last 5 days
prev_consecutive_up_days        number of consecutive positive close days
prev_consecutive_rank1_days     number of consecutive days at rank 1
```

---

### GROUP D — Stock Beta & Sector Context
```
stock_beta_nifty_30d            30-day rolling beta vs Nifty 50
stock_beta_nifty_5d             5-day rolling beta
stock_sector                    BANKING|IT|AUTO|PHARMA|FMCG|ENERGY|METAL|INFRA|OTHER
stock_market_cap_bucket         LARGE|MID (all Nifty 50 are large but relative size matters)
stock_fo_ban_status             bool (in F&O ban period = lower liquidity)
sector_return_today_pct         % return of the sector index today up to signal time
sector_rank_in_nifty_today      sector's relative strength rank among all sectors today
stock_rank_within_sector        rank of this stock within its sector today
```

---

### GROUP E — Pre-Settlement Snapshot (~09:00–09:08) [BOOTSTRAP, FIRST_5; null for MAIN_SESSION]
```
presettlement_timestamp_ms      when snapshot was taken
presettlement_stock_ltp         stock LTP in pre-open session
presettlement_stock_bid1        best bid
presettlement_stock_ask1        best ask
presettlement_stock_oi          stock futures OI if available
presettlement_atm_strike        ATM strike determined from pre-open LTP
presettlement_atm_ce_ltp
presettlement_atm_pe_ltp
presettlement_atm_ce_iv
presettlement_atm_pe_iv
presettlement_atm_ce_delta
presettlement_atm_pe_delta
presettlement_atm_ce_oi
presettlement_atm_pe_oi
presettlement_atm_ce_volume
presettlement_atm_pe_volume
presettlement_atm_ce_bid1
presettlement_atm_pe_bid1
presettlement_atm_ce_ask1
presettlement_atm_pe_ask1
presettlement_ce_pe_ltp_ratio   atm_ce_ltp / atm_pe_ltp
presettlement_total_ce_oi_5strikes   sum of CE OI for ATM ±2 strikes
presettlement_total_pe_oi_5strikes   sum of PE OI for ATM ±2 strikes
presettlement_pcr_5strikes      PE OI / CE OI for ±2 strikes
presettlement_total_ce_oi_10strikes  sum of CE OI for ATM ±5 strikes
presettlement_total_pe_oi_10strikes
presettlement_pcr_10strikes
presettlement_iv_skew_ce        ATM IV - 2-OTM CE IV (steepness of smile on CE side)
presettlement_iv_skew_pe        ATM IV - 2-OTM PE IV
presettlement_oi_skew           (ce_oi - pe_oi) / (ce_oi + pe_oi), range -1 to +1
presettlement_max_oi_ce_strike  strike with highest CE OI
presettlement_max_oi_pe_strike  strike with highest PE OI
presettlement_max_pain_strike   strike minimizing total option payout (max pain)
```

---

### GROUP F — Post-Settlement Bias Calculation [BOOTSTRAP, FIRST_5; null for MAIN_SESSION]
```
bias_snapshot_timestamp_ms      when post-settlement snapshot was taken
bias_bucket                     STRONG_BULL|BULL|NEUTRAL|BEAR|STRONG_BEAR
bias_confidence_score           float 0.0–1.0 (system's internal score)
bias_itm_ce_score               raw ITM CE bucket component score
bias_itm_pe_score               raw ITM PE bucket component score
bias_ce_itm_ltp_change_pct      % LTP change of ITM CE vs pre-settlement
bias_pe_itm_ltp_change_pct      % LTP change of ITM PE vs pre-settlement
bias_ce_oi_change_pct           % OI change in CE since pre-settlement
bias_pe_oi_change_pct           % OI change in PE since pre-settlement
bias_direction_matches_observed bool (does bias direction match signal_direction_observed)
bias_strength_rank              1–5 (1=weakest signal, 5=strongest)
```

---

### GROUP G — Leaderboard State at Signal
```
leaderboard_rank1_stock         symbol of current rank-1
leaderboard_rank1_score
leaderboard_rank2_score
leaderboard_rank3_score
leaderboard_rank4_score
leaderboard_rank5_score
leaderboard_rank10_score
leaderboard_rank_spread_1_2     rank1_score - rank2_score
leaderboard_rank_spread_1_3
leaderboard_rank_spread_1_5
leaderboard_rank_spread_1_10
leaderboard_top5_stability_5min number of rank changes in top 5 in past 5 min
leaderboard_total_changes_5min  total rank changes across all 50 in past 5 min

signal_stock_rank_before        stock rank just before overtake event
signal_stock_rank_after         stock rank at signal fire
signal_stock_score_before
signal_stock_score_after
signal_stock_score_delta        score_after - score_before
signal_stock_rank_delta         rank_before - rank_after (positive = moved up)
signal_overtake_ticks           number of WS ticks the overtake took to complete
signal_overtake_ms              milliseconds from first score movement to rank change
signal_overtake_velocity        score_delta / overtake_ms (score change per ms)
signal_failed_attempts_today    how many prior failed overtake attempts by this stock today
signal_time_since_last_rank_change_ms  ms since any rank change in top 5
signal_consecutive_rank_holds   how long this stock held its pre-signal rank continuously (ms)
signal_competing_stock_symbol   the stock that was displaced from the rank
signal_competing_stock_score    score of the displaced stock
signal_competing_stock_score_gap  signal_score - competing_score (margin of overtake)
```

---

### GROUP H — Underlying Stock at Signal Instant
```
stock_ltp
stock_ltp_vs_prev_close_pct     (ltp - prev_close) / prev_close * 100
stock_ltp_vs_open_pct           (ltp - day_open) / day_open * 100
stock_ltp_vs_atp_pct            (ltp - atp) / atp * 100
stock_ltp_vs_prev_high_pct      distance from yesterday's high
stock_ltp_vs_prev_low_pct       distance from yesterday's low
stock_ltq                       last traded quantity
stock_atp                       average traded price (VWAP equivalent)
stock_volume_cumulative         total shares traded today up to signal
stock_volume_rate_1min          shares per minute in last 1 min
stock_volume_rate_5min          shares per minute in last 5 min
stock_volume_vs_prev_day_pct    current_cumulative_volume / prev_day_volume * 100
stock_day_open
stock_day_high
stock_day_low
stock_day_high_low_range_pct    (high - low) / open * 100
stock_distance_from_high_pct    (high - ltp) / high * 100 (how far below day high)
stock_distance_from_low_pct     (ltp - low) / low * 100 (how far above day low)
stock_bid_1 … stock_bid_5       5 bid price levels
stock_ask_1 … stock_ask_5       5 ask price levels
stock_bid_qty_1 … _5            5 bid size levels
stock_ask_qty_1 … _5            5 ask size levels
stock_total_bid_qty             sum of all 5 bid levels
stock_total_ask_qty             sum of all 5 ask levels
stock_depth_imbalance           (total_bid - total_ask) / (total_bid + total_ask)
stock_spread_abs                ask_1 - bid_1
stock_spread_pct                spread / ltp * 100
stock_bid_ask_mid               (bid_1 + ask_1) / 2
stock_last_tick_direction       UP|DOWN|SAME (direction of last single tick)
```

---

### GROUP I — Stock Ring Buffer Summary (pre-signal, all available history up to 5 min)

For each interval in [10s, 30s, 1min, 2min, 3min, 5min]:
```
stock_rb_{N}_open
stock_rb_{N}_high
stock_rb_{N}_low
stock_rb_{N}_close
stock_rb_{N}_volume
stock_rb_{N}_tick_count         number of WS ticks in window
stock_rb_{N}_velocity_pct       (close - open) / open * 100 / interval_seconds * 60
stock_rb_{N}_volatility         std dev of tick-by-tick log returns
stock_rb_{N}_high_low_pct       (high - low) / open * 100
stock_rb_{N}_vwap               volume-weighted avg price
stock_rb_{N}_ltp_vs_vwap_pct    (close - vwap) / vwap * 100
stock_rb_{N}_bullish_ticks_pct  % of ticks that were up-ticks
stock_rb_{N}_volume_acceleration last_quarter_volume / first_quarter_volume
```
*(6 intervals × 13 metrics = 78 stock ring buffer features)*

Additional computed across full available buffer:
```
stock_rb_momentum_score         weighted avg velocity (10s: 0.4, 30s: 0.3, 1min: 0.2, 5min: 0.1)
stock_rb_direction_consistency  % of sub-intervals moving same direction as latest
stock_rb_acceleration           velocity_1min / velocity_5min (is it speeding up or slowing)
stock_rb_volume_surge_ratio     last_1min_volume / avg_prior_4min_1min_volumes
stock_rb_mean_reversion_score   how far current price is from 5min VWAP (z-score)
```

---

### GROUP J — ATM Option at Signal Instant (both CE and PE)

For `{side}` in [ce, pe]:
```
atm_{side}_strike
atm_{side}_ltp
atm_{side}_ltp_vs_prev_close_pct
atm_{side}_ltq
atm_{side}_volume
atm_{side}_volume_rate_1min
atm_{side}_oi
atm_{side}_oi_change_today_pct  (oi - prev_oi) / prev_oi * 100
atm_{side}_oi_change_1min       OI change in last 1 minute
atm_{side}_bid_1 … _5
atm_{side}_ask_1 … _5
atm_{side}_bid_qty_1 … _5
atm_{side}_ask_qty_1 … _5
atm_{side}_total_bid_qty
atm_{side}_total_ask_qty
atm_{side}_depth_imbalance
atm_{side}_spread_pct
atm_{side}_delta
atm_{side}_gamma
atm_{side}_theta
atm_{side}_vega
atm_{side}_iv
atm_{side}_iv_change_today_pct  (iv - prev_close_iv) / prev_close_iv * 100
atm_{side}_iv_rank              where today's IV sits in 30-day IV range (0–1)
atm_{side}_theoretical_value    Black-Scholes theoretical fair value
atm_{side}_premium_discount_pct (ltp - theoretical) / theoretical * 100
atm_{side}_intrinsic_value      max(stock_ltp - strike, 0) for CE; max(strike - stock_ltp, 0) for PE
atm_{side}_time_value           ltp - intrinsic_value
atm_{side}_moneyness            stock_ltp / strike (CE) or strike / stock_ltp (PE)
```
*(~32 features × 2 sides = 64 ATM features)*

ATM cross-features:
```
atm_ce_pe_ltp_ratio             atm_ce_ltp / atm_pe_ltp
atm_ce_pe_iv_spread             atm_ce_iv - atm_pe_iv
atm_ce_pe_oi_ratio              atm_ce_oi / atm_pe_oi
atm_ce_pe_volume_ratio          atm_ce_volume / atm_pe_volume
atm_ce_pe_depth_ratio           atm_ce_total_bid_qty / atm_pe_total_ask_qty
atm_total_premium               atm_ce_ltp + atm_pe_ltp (straddle price)
atm_straddle_iv                 implied move from straddle: straddle / stock_ltp * 100
```

---

### GROUP K — ATM Option Ring Buffer (pre-signal)

For `{side}` in [ce, pe], for each interval in [10s, 30s, 1min, 3min, 5min]:
```
atm_{side}_rb_{N}_open
atm_{side}_rb_{N}_high
atm_{side}_rb_{N}_low
atm_{side}_rb_{N}_close
atm_{side}_rb_{N}_volume
atm_{side}_rb_{N}_oi_change     net OI change over the interval
atm_{side}_rb_{N}_iv_change_pct % change in IV over interval
atm_{side}_rb_{N}_delta_change  delta change over interval
atm_{side}_rb_{N}_velocity_pct  (close - open) / open * 100 / interval_seconds * 60
atm_{side}_rb_{N}_tick_count
atm_{side}_rb_{N}_spread_avg    avg spread (ask-bid) over interval
```
*(5 intervals × 11 metrics × 2 sides = 110 option ring buffer features)*

Additional:
```
atm_ce_rb_momentum_score
atm_pe_rb_momentum_score
atm_ce_rb_oi_buildup_direction  was OI being added or unwound in last 5 min?
atm_pe_rb_oi_buildup_direction
atm_straddle_rb_5min_change_pct % change in (ce + pe ltp) over last 5 min
atm_iv_rb_5min_trend            was IV rising or falling in last 5 min? RISING|FALLING|FLAT
```

---

### GROUP L — Full Option Chain Snapshot (±10 strikes, at signal instant)

For each strike offset in [-10, -9, -8, -7, -6, -5, -4, -3, -2, -1, 0, +1, +2, +3, +4, +5, +6, +7, +8, +9, +10]:
For each side in [ce, pe]:
```
chain_{offset}_{side}_ltp
chain_{offset}_{side}_iv
chain_{offset}_{side}_delta
chain_{offset}_{side}_gamma
chain_{offset}_{side}_theta
chain_{offset}_{side}_vega
chain_{offset}_{side}_oi
chain_{offset}_{side}_oi_change_today
chain_{offset}_{side}_volume
chain_{offset}_{side}_depth_imbalance
chain_{offset}_{side}_spread_pct
chain_{offset}_{side}_premium_discount_pct
```
*(21 strikes × 2 sides × 12 metrics = 504 chain features)*

Chain aggregate metrics:
```
chain_total_ce_oi               sum of all CE OI in chain
chain_total_pe_oi               sum of all PE OI in chain
chain_pcr                       total_pe_oi / total_ce_oi
chain_max_pain_strike           strike minimizing aggregate option payout
chain_max_ce_oi_strike          strike with peak CE OI (resistance level)
chain_max_pe_oi_strike          strike with peak PE OI (support level)
chain_ce_oi_concentration       OI in ATM ±2 / total CE OI (skewness toward ATM)
chain_pe_oi_concentration       OI in ATM ±2 / total PE OI
chain_iv_smile_slope_ce         linear regression slope of IV vs strike on CE side
chain_iv_smile_slope_pe         linear regression slope of IV vs strike on PE side
chain_iv_skew_25delta           IV at 25-delta CE minus IV at 25-delta PE
chain_iv_atm_vs_otm2_spread     ATM IV - 2-strike OTM IV (smile steepness)
chain_gamma_concentration_atm   gamma of ATM / sum of gamma across all strikes
chain_vega_weighted_iv          vega-weighted average IV across all strikes
chain_total_ce_volume           sum of all CE volume
chain_total_pe_volume           sum of all PE volume
chain_volume_pcr                pe_volume / ce_volume
chain_ce_volume_vs_oi           ce_volume / ce_oi (turnover ratio — activity vs positioning)
chain_pe_volume_vs_oi           pe_volume / pe_oi
chain_otm_ce_oi_buildup         sum of OI for +2 to +5 strikes CE (aggressive call buying)
chain_otm_pe_oi_buildup         sum of OI for -2 to -5 strikes PE
chain_put_call_skew_score       composite: pcr + iv_skew + oi_concentration weighted
```

---

### GROUP M — Nifty Index at Signal
```
nifty_ltp
nifty_ltp_vs_prev_close_pct
nifty_ltp_vs_open_pct
nifty_day_high
nifty_day_low
nifty_day_high_low_range_pct
nifty_volume_cumulative
nifty_volume_rate_1min
nifty_rb_10s_velocity
nifty_rb_30s_velocity
nifty_rb_1min_velocity
nifty_rb_5min_velocity
nifty_rb_5min_volatility
nifty_rb_5min_direction         UP|DOWN|FLAT
nifty_rb_1min_vs_5min_velocity  is Nifty accelerating or decelerating?
nifty_vs_signal_stock_correlation_5min  rolling correlation of returns over last 5 min
nifty_signal_stock_beta_live    live 5-min rolling beta: stock_return / nifty_return
nifty_advance_decline_ratio     advancing stocks / declining stocks in Nifty 50 at signal time
nifty_breadth_pct_above_open    % of Nifty 50 stocks trading above their day open
india_vix                       India VIX value at signal time (if available via feed)
india_vix_change_today_pct      % change in India VIX from previous close
india_vix_vs_30d_avg            india_vix / 30-day avg VIX
```

---

### GROUP N — Session-Level Accumulators (running totals up to signal)
```
session_signals_fired_total     total signals fired today so far
session_signals_bootstrap       bootstrap signals today
session_signals_first5          first-5 signals today
session_signals_main            main-session signals today
session_signals_ce_total        CE direction signals today
session_signals_pe_total        PE direction signals today
session_win_rate_so_far         % of prior completed trades today that hit TP (null if no prior)
session_avg_max_favorable       avg peak favorable move of prior signals today
session_avg_max_adverse         avg peak adverse move of prior signals today
session_avg_risk_reward         avg (max_favorable / max_adverse) of prior signals
session_this_stock_signals      how many times this stock has signaled today
session_this_stock_win_rate     this stock's win rate today (null if first)
session_this_stock_last_outcome WIN|LOSS|NEUTRAL|null
session_largest_move_seen       largest option LTP move seen today (any signal)
session_consecutive_wins        consecutive wins immediately preceding this signal
session_consecutive_losses      consecutive losses immediately preceding this signal
session_market_regime_today     TRENDING_UP|TRENDING_DOWN|RANGE_BOUND|VOLATILE
  (computed from Nifty's overall character so far today)
session_nifty_drawdown_from_high  (nifty_day_high - nifty_ltp) / nifty_day_high * 100
session_nifty_rally_from_low    (nifty_ltp - nifty_day_low) / nifty_day_low * 100
```

---

### GROUP O — Computed Derived Features (pre-computed before ML, not raw data)
```
signal_entry_urgency_score      composite: overtake_velocity × depth_imbalance × bias_confidence
  (how "urgent" the signal is — fast overtake + strong depth + confirmed bias)

option_repricing_gap_pct        |atm_ltp - theoretical_value| / theoretical_value * 100
  (how mispriced the option is at entry — larger gap = more repricing room)

stock_option_velocity_divergence  stock_rb_1min_velocity - atm_rb_1min_velocity_normalized
  (when stock is moving faster than option has repriced — catch-up potential)

gamma_exposure_score            atm_gamma × stock_rb_1min_velocity × position_size_proxy
  (estimated gamma PnL potential if move continues)

iv_regime_score                 (atm_iv - atm_iv_30d_avg) / atm_iv_30d_std
  (how elevated IV is — high IV = option already priced in move)

depth_pressure_score            stock_depth_imbalance × atm_ce_depth_imbalance (for UP signal)
  (alignment between stock and option market depth)

chain_conviction_score          chain_pcr skew toward signal direction × oi_concentration
  (is option positioning aligned with signal direction)

rank_overtake_quality_score     score_delta / overtake_ms × (1 / failed_attempts_today + 1)
  (clean fast first-attempt overtake = high score)

time_of_day_quality             bell curve score peaking at 09:30–11:00 and 13:30–14:30
  (historically better signal quality windows)

expiry_adjusted_theta_risk      theta × sqrt(days_to_expiry) normalized
  (time decay risk adjusted for expiry proximity)

overall_entry_score             weighted combination of all score columns above (0–100)
```

---

## 4. Post-Entry Outcome Recording (Label Source)

For each signal, record the **signal-direction option** LTP at the following timestamps after entry:

```
outcome_ltp_entry               LTP at exact signal fire time
outcome_ltp_10s                 LTP 10 seconds after
outcome_ltp_30s
outcome_ltp_1min
outcome_ltp_2min
outcome_ltp_3min
outcome_ltp_5min
outcome_ltp_10min
outcome_ltp_15min
outcome_ltp_30min
outcome_ltp_60min

outcome_max_favorable_1min_pct  peak favorable % from entry within 1 min
outcome_max_favorable_3min_pct  peak favorable % from entry within 3 min
outcome_max_favorable_10min_pct
outcome_max_favorable_30min_pct
outcome_max_favorable_60min_pct

outcome_max_adverse_1min_pct    peak adverse % from entry within 1 min
outcome_max_adverse_3min_pct
outcome_max_adverse_10min_pct

outcome_first_hit_3pct_seconds  seconds to first hit +3% (null if never)
outcome_first_hit_5pct_seconds
outcome_first_hit_8pct_seconds
outcome_first_hit_10pct_seconds
outcome_first_hit_20pct_seconds
outcome_first_hit_40pct_seconds

outcome_max_peak_time_seconds   seconds from entry to absolute peak
outcome_sustained_above_5pct_s  cumulative seconds option was ≥+5% above entry
outcome_reversal_depth_post_peak  % pullback from peak (0 = no reversal)

outcome_opposite_ltp_entry      LTP of the opposite-side ATM option at entry (for direction check)
outcome_opposite_max_favorable_3min_pct  peak of opposite option (signal direction analysis)
```

Also record **Nifty direction post-entry** for context:
```
nifty_return_1min_post
nifty_return_3min_post
nifty_return_10min_post
nifty_return_30min_post
```

---

## 5. ML Targets (20 Targets)

These are computed from the outcome recording above. The ML engineer optimizes these.

### Direction & Magnitude

| # | Target Name | Type | Definition |
|---|-------------|------|------------|
| T1 | `direction_confirmed_30s` | Binary | outcome_ltp_30s > entry by ≥3%? |
| T2 | `direction_confirmed_3min` | Binary | outcome_max_favorable_3min_pct ≥ 8%? |
| T3 | `direction_correct_side` | Binary | Did signal direction match actual move? (CE = stock went up, PE = stock went down) |
| T4 | `max_favorable_3min` | Regression | outcome_max_favorable_3min_pct (continuous, no threshold) |
| T5 | `max_adverse_3min` | Regression | outcome_max_adverse_3min_pct (absolute value) |
| T6 | `magnitude_bucket_3min` | Multi-class | 0:<5%, 1:5–10%, 2:10–20%, 3:20–40%, 4:>40% |
| T7 | `risk_reward_3min` | Regression | max_favorable_3min / max_adverse_3min (higher is better) |

### Timing

| # | Target Name | Type | Definition |
|---|-------------|------|------------|
| T8 | `time_to_5pct` | Regression | outcome_first_hit_5pct_seconds (null → encode as 9999) |
| T9 | `time_to_peak_seconds` | Regression | outcome_max_peak_time_seconds |
| T10 | `reversal_probability` | Binary | outcome_reversal_depth_post_peak > 60% of peak? |
| T11 | `continuation_30min` | Binary | outcome_ltp_30min still above +5% from entry? |

### Scalp Strategy (Strategy 2)

| # | Target Name | Type | Definition |
|---|-------------|------|------------|
| T12 | `scalp_4pct_60s` | Binary | max_favorable_1min ≥ 4% AND max_adverse_1min ≤ 2%? |
| T13 | `scalp_4pct_30s` | Binary | first_hit_3pct ≤ 30s AND max_adverse_1min ≤ 2%? |
| T14 | `scalp_risk_reward_60s` | Regression | max_favorable_1min / max_adverse_1min |

### Instrument Selection

| #   | Target Name          | Type        | Definition                                                                 |
| --- | -------------------- | ----------- | -------------------------------------------------------------------------- |
| T15 | `best_strike_offset` | Multi-class | Which strike offset [-2, -1, 0, +1, +2] from ATM gave highest 3min return? |
| T16 | `atm_vs_1otm_winner` | Binary      | Did ATM option outperform 1-strike OTM? (in signal direction)              |
| T17 | `iv_expansion_3min`  | Binary      | Did ATM IV increase within 3 min post-entry?                               |
|     |                      |             |                                                                            |

### Overall Signal Quality

| # | Target Name | Type | Definition |
|---|-------------|------|------------|
| T18 | `would_profit_4tp_3sl` | Binary | Did a 4% TP / 3% SL trade close at TP? |
| T19 | `would_profit_8tp_5sl` | Binary | Did an 8% TP / 5% SL trade close at TP? |
| T20 | `signal_quality_composite` | Regression | (max_favorable_3min - max_adverse_3min) / (max_favorable_3min + max_adverse_3min + 0.01) — range -1 to +1 |

---

## 6. Dataset Structure

Each signal = 1 row. Approximate column count:

| Group | Feature Count |
|-------|--------------|
| A — Identity | 8 (metadata) |
| B — Time/Calendar | 12 |
| C — Previous Day Stock | 18 |
| D — Beta/Sector | 9 |
| E — Pre-Settlement | 30 |
| F — Post-Settlement Bias | 12 |
| G — Leaderboard State | 24 |
| H — Stock at Signal | 32 |
| I — Stock Ring Buffer | 83 |
| J — ATM Options | 71 |
| K — ATM Option Ring Buffer | 116 |
| L — Full Option Chain | 504 + 23 aggregates |
| M — Nifty Context | 22 |
| N — Session Accumulators | 22 |
| O — Derived Scores | 11 |
| **TOTAL INPUT FEATURES** | **~997** |
| T1–T20 — Targets | 20 |

**Total columns per row: ~1017**

---

## 7. Dataset Splits (3 Separate Datasets)

Train models separately per category, then test cross-category generalization.

### Dataset 1: BOOTSTRAP
- Rows: one per day (1 bootstrap signal per trading day)
- Has Groups E and F populated
- Ring buffer = 0 (pre-open, no tick history)
- Best targets: T3, T4, T6, T15 (direction and instrument selection from pre-market data only)

### Dataset 2: FIRST_5
- Rows: overtake signals from 09:15:00–09:20:00
- Has Groups E and F partially (depends on timing)
- Ring buffer = 0–300s (partial)
- Key note: flag `ring_buffer_seconds_available` — ML must handle variable-length history

### Dataset 3: MAIN_SESSION
- Rows: overtake signals from 09:20:00–15:20:00
- Groups E and F = null/0 (post-settlement already settled hours ago)
- Ring buffer = full 300s always
- Largest dataset, most signals per day

---

## 8. Notes for ML Engineer

### What you're predicting
Each row is one trading signal. You predict whether that signal is worth trading (and how).
You are NOT predicting stock price direction in general — you're predicting the quality of
a specific microstructure event (a rank overtake in a live momentum leaderboard) that
	already happened.

### No directional assumption
`signal_direction_observed` tells you which direction the system saw. But `direction_correct_side` (T3)
is a target — the ML should discover independently which features predict whether that
direction was correct. Train with both CE and PE outcome columns always available.

### Nulls and partial data
- Bootstrap rows: Groups E, F populated; ring buffer groups = null/0
- First_5 rows: ring buffer groups partially populated; use `ring_buffer_seconds_available` as a feature
- Chain group (L): if a deep-OTM strike has zero volume, null those entries — do not impute

### Primary targets to start with
1. T20 `signal_quality_composite` — overall signal quality, single best regression target
2. T18 `would_profit_4tp_3sl` — most actionable binary target
3. T4 `max_favorable_3min` — magnitude, drives strategy sizing
4. T15 `best_strike_offset` — instrument selection, high practical value

### Feature importance first
Run XGBoost/LightGBM with all ~997 features. Use SHAP values to identify which features
have non-zero importance. Expect 50–150 features to matter; the rest will be noise.
Do not drop features before this step — the domain value of a feature is not always obvious.

### Near-expiry regime
Rows where `days_to_nearest_expiry ≤ 1` (expiry day) behave very differently.
Train a separate sub-model for expiry-day signals or add a strong interaction feature.
Expiry day options have extreme gamma but also extreme theta drag — the dynamics are different.

### Session-level leakage warning
Features in Group N (session accumulators) use data from prior signals the same day.
This is valid for live deployment but ensure your train/test split is by DATE not by row,
otherwise earlier signals from a test day will contaminate the training of later signals.

**Train/test split: by date, not by signal index.**

---

## 9. Minimum Viable Dataset Size

| Category | Min rows for reliable XGBoost | Collection time at avg signals/day |
|----------|------------------------------|-------------------------------------|
| Bootstrap | 100 rows | ~100 trading days (~5 months) |
| First_5 | 200 rows | ~30–40 trading days |
| Main_Session | 500 rows | ~20–30 trading days |

Collect for 15 days minimum before first ML run. Results will be preliminary but directionally
useful. Rerun ML every 2 weeks as dataset grows.

---

## 10. Deliverables Expected from ML Engineer

After analysis, for each of the 3 signal categories:

1. **Feature importance report** — top 50 features per target (SHAP values)
2. **Entry filter rules** — explicit threshold conditions (e.g., "overall_entry_score > 72 AND chain_pcr < 0.8") that achieve T18 ≥ 85% accuracy
3. **Strike selection model** — trained classifier for T15 (best strike offset)
4. **Magnitude model** — regression output for T4 used to size positions
5. **Exit timing model** — regression output for T9 used to set dynamic exit windows
6. **Scalp filter** — binary classifier for T12/T13 enabling the high-frequency scalp strategy
7. **Expiry-day sub-model** — separate models for expiry day signals

These 7 outputs map directly to the configurable parameters in the live trading system.
