from pathlib import Path
import customtkinter as ctk

from ..config_page import ConfigPage

ROOT = Path(__file__).parent.parent.parent


class StrategyPage(ConfigPage):

    def _build(self):
        self._config    = self.app._configs.get("strategy", {})
        self._path      = ROOT / "source" / "strategy_configs.json"
        self._cfgkey    = "strategy"
        self._auto_save = True

        self._page_header(
            "Strategy Configuration",
            "HFT momentum parameters  ·  changes save automatically"
        )

        tabs = self._tabview(self.parent)
        tabs.pack(fill="both", expand=True, padx=20, pady=(8, 0))

        for name in ["Trading Mode", "Paper Trading", "Leaderboard", "Entry Filters",
                     "Direction", "Instruments", "Exit Conditions", "Positions"]:
            tabs.add(name)

        self._tab_trading_mode(tabs.tab("Trading Mode"))
        self._tab_paper_trading(tabs.tab("Paper Trading"))
        self._tab_leaderboard(tabs.tab("Leaderboard"))
        self._tab_entry_filters(tabs.tab("Entry Filters"))
        self._tab_direction(tabs.tab("Direction"))
        self._tab_instruments(tabs.tab("Instruments"))
        self._tab_exit(tabs.tab("Exit Conditions"))
        self._tab_positions(tabs.tab("Positions"))

    # ── Trading Mode ──────────────────────────────────────────────────────────
    def _tab_trading_mode(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)
        c = self._card(s); c.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c, "EXECUTION MODE"); self._sep(c)
        self._bind_option(c, "Trading Mode",
                          "paper — fills simulated at LTP, no orders placed.  "
                          "live — real order placed, broker polled for fill confirmation.",
                          "trading_mode.mode", ["paper", "live"])
        self._bind_switch(c, "Place Actual Orders",
                          "Override: send real orders to Upstox even in paper mode. "
                          "Normally derived automatically from mode.",
                          "trading_mode.place_actual_orders")
        self._bind_switch(c, "Require Broker Confirmation",
                          "Poll Upstox after order placement to confirm the fill. "
                          "Required for live mode.",
                          "trading_mode.require_broker_confirmation")

    # ── Paper Trading ─────────────────────────────────────────────────────────
    def _tab_paper_trading(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "PAPER CAPITAL"); self._sep(c1)
        self._bind_entry(c1, "Starting Capital (₹)",
                         "Virtual wallet size in INR. Paper trades debit/credit against this. "
                         "Resets only on system restart.",
                         "paper_trading.starting_capital", 120)
        self._bind_switch(c1, "Simulate Charges",
                          "Deduct realistic Upstox NFO round-trip charges (brokerage ₹40, STT, "
                          "exchange 0.053%, SEBI 0.0001%, GST 18%, stamp 0.003%) from each "
                          "closed trade's PnL to compute net realistic returns.",
                          "paper_trading.simulate_charges")
        self._bind_switch(c1, "Show Realistic PnL",
                          "Display net-of-charges PnL alongside gross PnL in the Trades page "
                          "and dashboard.",
                          "paper_trading.show_realistic_pnl")

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "SLIPPAGE SIMULATION"); self._sep(c2)
        self._bind_switch(c2, "Disable Slippage (No Orderbook)",
                          "When market is closed (ask = 0 AND bid = 0), use raw LTP for both "
                          "entry and exit so paper trades show zero artificial spread loss. "
                          "Should always be ON for after-hours testing.",
                          "instrument_selection.order_placement.disable_slippage_when_no_orderbook")
        self._bind_entry(c2, "Entry Slippage %",
                         "Add this % above best_ask for entry. 0.1 = 0.1% above ask price. "
                         "Applied only when live orderbook is present.",
                         "instrument_selection.order_placement.entry_slippage_buffer_pct", 80)
        self._bind_entry(c2, "Exit Slippage %",
                         "Subtract this % below best_bid for exit. 0.1 = 0.1% below bid price. "
                         "Applied only when live orderbook is present.",
                         "instrument_selection.order_placement.exit_slippage_buffer_pct", 80)

    # ── Leaderboard ───────────────────────────────────────────────────────────
    def _tab_leaderboard(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)
        c = self._card(s); c.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c, "RANKING ENGINE"); self._sep(c)
        self._bind_switch(c, "Leaderboard Enabled",
                          "Master toggle. Disable to pause all overtake detection.",
                          "leaderboard.enabled")
        self._bind_entry(c, "Update Interval (ms)",
                         "Rank cycle speed. 50 ms = 20 Hz. "
                         "Lower = more sensitive but higher CPU load.",
                         "leaderboard.update_interval_ms", 80)
        self._bind_entry(c, "Top Count",
                         "Number of top gainers tracked on the leaderboard.",
                         "leaderboard.top_count", 80)
        self._bind_entry(c, "Bottom Count",
                         "Number of top losers tracked on the leaderboard.",
                         "leaderboard.bottom_count", 80)
        self._bind_entry(c, "Min Stocks for Ranking",
                         "Skip the rank cycle if fewer than N stocks have valid live prices.",
                         "leaderboard.min_stocks_for_ranking", 80)
        self._bind_entry(c, "Max History Snapshots",
                         "Leaderboard snapshots retained in memory for trend analysis.",
                         "leaderboard.max_history_snapshots", 80)
        self._sep(c)
        self._bind_switch(c, "Exclude Circuit-Limited Stocks",
                          "Filter out stocks at or near their ±circuit limit. "
                          "Avoids illiquid locked stocks generating false overtakes.",
                          "leaderboard.exclude_circuit_limits")
        self._bind_entry(c, "Circuit Limit Threshold %",
                         "Stocks within this % of their circuit limit are excluded.",
                         "leaderboard.circuit_limit_threshold_pct", 80)
        self._bind_switch(c, "Exclude Suspended Stocks",
                          "Filter zero-volume stocks (halted or suspended). "
                          "Detected by volume = 0 in the market feed.",
                          "leaderboard.exclude_suspended_stocks")

    # ── Entry Filters ─────────────────────────────────────────────────────────
    def _tab_entry_filters(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "BOOTSTRAP ORDERS"); self._sep(c1)
        self._bind_switch(c1, "Bootstrap Enabled",
                          "Fire signals at 09:15 open without waiting for an overtake. "
                          "Fires once per session — top gainer + top loser.",
                          "entry_filters.bootstrap_orders.enabled")
        self._bind_switch(c1, "Wait for First Tick",
                          "Skip bootstrap if leaderboard has no live price yet. "
                          "Prevents fills at stale prev_close.",
                          "entry_filters.bootstrap_orders.wait_for_first_tick")

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "CHANGE % THRESHOLD"); self._sep(c2)
        self._bind_switch(c2, "Threshold Enabled",
                          "Reject signals where the stock hasn't moved enough from prev_close.",
                          "entry_filters.change_pct_threshold.enabled")
        self._bind_option(c2, "Mode",
                          "custom — fixed min %.  "
                          "auto_premarket — read thresholds from the 09:10 post-settlement snapshot.",
                          "entry_filters.change_pct_threshold.mode",
                          ["custom", "auto_premarket"])
        self._bind_entry(c2, "Gainer Min %",
                         "Minimum upward % move from prev_close required for a gainer signal.",
                         "entry_filters.change_pct_threshold.gainer_min_pct", 80)
        self._bind_entry(c2, "Loser Min %",
                         "Minimum downward % move required for a loser signal.",
                         "entry_filters.change_pct_threshold.loser_min_pct", 80)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "DISCARD OVERTAKES"); self._sep(c3)
        self._bind_switch(c3, "Filter Enabled",
                          "Block rapid A→B / B→A ping-pong and quick re-entries.",
                          "entry_filters.discard_overtakes.enabled")
        self._bind_switch(c3, "Reject Pair Flip",
                          "Block A→B signal immediately after a B→A (same pair, opposite direction).",
                          "entry_filters.discard_overtakes.reject_pair_flip")
        self._bind_entry(c3, "Pair Cooldown (sec)",
                         "Minimum seconds before the same overtake pair can trigger again.",
                         "entry_filters.discard_overtakes.pair_cooldown_seconds", 80)
        self._bind_entry(c3, "Symbol Cooldown (sec)",
                         "Minimum seconds before the same symbol triggers regardless of pair.",
                         "entry_filters.discard_overtakes.symbol_cooldown_seconds", 80)

        c4 = self._card(s); c4.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c4, "SPREAD FILTER"); self._sep(c4)
        self._bind_switch(c4, "Spread Filter Enabled",
                          "Reject illiquid options with an excessively wide bid-ask spread.",
                          "entry_filters.spread.enabled")
        self._bind_entry(c4, "Max Spread %",
                         "(ask − bid) / ask × 100 ceiling. Options above this are rejected.",
                         "entry_filters.spread.max_spread_pct", 80)
        self._bind_switch(c4, "Reject Zero Bid",
                          "Hard reject if bid = 0 (buy side of book is empty).",
                          "entry_filters.spread.reject_zero_bid")
        self._bind_switch(c4, "Reject Zero Ask",
                          "Hard reject if ask = 0 (sell side of book is empty).",
                          "entry_filters.spread.reject_zero_ask")

        c5 = self._card(s); c5.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c5, "VOLUME & PREMIUM FILTERS"); self._sep(c5)
        self._bind_switch(c5, "Volume Filter Enabled",
                          "Apply minimum volume floors. Usually disabled — "
                          "option volume is noisy at signal time.",
                          "entry_filters.volume.enabled")
        self._bind_entry(c5, "Min Stock Volume",
                         "Minimum daily volume for the underlying stock.",
                         "entry_filters.volume.min_stock_volume", 100)
        self._bind_entry(c5, "Min Option Volume",
                         "Minimum daily traded volume for the option contract.",
                         "entry_filters.volume.min_option_volume", 100)
        self._sep(c5)
        self._bind_switch(c5, "Premium Filter Enabled",
                          "Reject options outside a workable LTP price range.",
                          "entry_filters.premium.enabled")
        self._bind_entry(c5, "Min LTP (₹)",
                         "Too cheap = gamma noise and a thin order book.",
                         "entry_filters.premium.min_ltp", 80)
        self._bind_entry(c5, "Max LTP (₹)",
                         "Too expensive = wide spread and high risk per lot.",
                         "entry_filters.premium.max_ltp", 80)

    # ── Direction Prediction ──────────────────────────────────────────────────
    def _tab_direction(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "PREDICTION MODE"); self._sep(c1)
        self._bind_option(c1, "Direction Mode",
                          "basic — Gainer stock → CE, Loser stock → PE, always.  "
                          "post_settlement_bias — compare vs 09:10 post-settlement snapshot premiums.  "
                          "ring_buffer_bias — live CE vs PE velocity comparison (pre-30-second config).",
                          "direction_prediction.mode",
                          ["basic", "post_settlement_bias", "ring_buffer_bias"])
        self._bind_switch(c1, "Reject on Conflict",
                          "Reject signal if direction conflicts with stock category "
                          "(e.g. Gainer stock gets BEARISH bias).",
                          "direction_prediction.reject_on_conflict")
        self._bind_switch(c1, "Fallback to Basic",
                          "When bias is NEUTRAL, fall back to basic category direction "
                          "instead of rejecting the signal.",
                          "direction_prediction.allow_neutral")
        self._bind_switch(c1, "Smoothing Enabled",
                          "Majority-vote over last N bias readings to reduce flip-flop noise.",
                          "direction_prediction.smoothing_enabled")
        self._bind_entry(c1, "Smoothing Periods",
                         "Number of recent bias readings used for majority vote.",
                         "direction_prediction.smoothing_periods", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "RING BUFFER BIAS CONFIG"); self._sep(c2)
        self._bind_option(c2, "Strike Reference",
                          "ATM — single ATM strike.  OTM — sum strike_count OTM strikes outward.  ITM — sum strike_count ITM strikes inward.",
                          "direction_prediction.ring_buffer_bias.bucket",
                          ["ATM", "OTM", "ITM"])
        self._bind_entry(c2, "Strike Count",
                         "For OTM/ITM: number of strikes to sum in the velocity comparison. ATM always uses 1 strike.",
                         "direction_prediction.ring_buffer_bias.strike_count", 80)
        self._bind_entry(c2, "Threshold %",
                         "Minimum total velocity differential (CE sum vs PE sum) to declare a bias.",
                         "direction_prediction.ring_buffer_bias.threshold_pct", 80)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "POST-SETTLEMENT BIAS CONFIG"); self._sep(c3)
        self._bind_option(c3, "Strike Reference",
                          "ATM — single ATM premium.  OTM — sum strike_count OTM premiums vs snapshot.  ITM — sum strike_count ITM premiums.",
                          "direction_prediction.post_settlement_bias.bucket",
                          ["ATM", "OTM", "ITM"])
        self._bind_entry(c3, "Strike Count",
                         "For OTM/ITM: number of strikes to sum for CE and PE. ATM always uses 1 strike.",
                         "direction_prediction.post_settlement_bias.strike_count", 80)
        self._bind_entry(c3, "Threshold %",
                         "Minimum % differential between CE premium sum rise and PE sum rise to declare a bias.",
                         "direction_prediction.post_settlement_bias.threshold_pct", 80)

    # ── Instrument Selection ──────────────────────────────────────────────────
    def _tab_instruments(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "STRIKE SELECTION"); self._sep(c1)
        self._bind_option(c1, "Selection Mode",
                          "custom — fixed strike offset from ATM.  "
                          "dynamic — score ATM ± candidate_range strikes by composite momentum score.",
                          "instrument_selection.mode", ["custom", "dynamic"])
        self._bind_option(c1, "Strike Reference",
                          "ATM — at-the-money strike.  OTM — out-of-the-money.  ITM — in-the-money. Used in custom mode.",
                          "instrument_selection.strike_reference", ["ATM", "OTM", "ITM"])
        self._bind_entry(c1, "Strike Offset",
                         "Strikes out from ATM (0 = ATM, 1 = one step away). "
                         "Used in custom mode.",
                         "instrument_selection.strike_offset", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "DYNAMIC SCORING"); self._sep(c2)
        self._bind_entry(c2, "Candidate Range",
                         "Strikes each side of ATM to evaluate in dynamic mode.",
                         "instrument_selection.dynamic.candidate_range", 80)
        self._bind_entry(c2, "Velocity Weight",
                         "Weight for price velocity in the composite score (weights should sum to 1.0).",
                         "instrument_selection.dynamic.velocity_weight", 80)
        self._bind_entry(c2, "Imbalance Weight",
                         "Weight for bid-ask order imbalance in the composite score.",
                         "instrument_selection.dynamic.imbalance_weight", 80)
        self._bind_entry(c2, "Volume Weight",
                         "Weight for open-interest signal in the composite score.",
                         "instrument_selection.dynamic.volume_weight", 80)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "ORDER PLACEMENT"); self._sep(c3)
        self._bind_option(c3, "Entry Price Source",
                          "ask — best_ask + slippage fills nearly as fast as a market order.",
                          "instrument_selection.order_placement.entry_price_source",
                          ["ask", "mid", "bid"])
        self._bind_entry(c3, "Entry Slippage %",
                         "Add this % above ask for aggressive entry fill.",
                         "instrument_selection.order_placement.entry_slippage_buffer_pct", 80)
        self._bind_option(c3, "Exit Price Source",
                          "bid — best_bid − slippage for competitive aggressive sell.",
                          "instrument_selection.order_placement.exit_price_source",
                          ["bid", "mid", "ask"])
        self._bind_entry(c3, "Exit Slippage %",
                         "Subtract this % below bid for fast exit fill.",
                         "instrument_selection.order_placement.exit_slippage_buffer_pct", 80)

    # ── Exit Conditions ───────────────────────────────────────────────────────
    def _tab_exit(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        for title, fields in [
            ("STOP LOSS  —  Priority 1", [
                ("Enabled",          "switch", "exit_conditions.stop_loss.enabled",
                 "Hard floor exit. Evaluated first on every monitor tick."),
                ("Percentage %",     "entry",  "exit_conditions.stop_loss.percentage",
                 "Negative value — e.g. -8.0 exits at 8% loss from entry fill price."),
            ]),
            ("TAKE PROFIT TARGET  —  Priority 2", [
                ("Enabled",          "switch", "exit_conditions.target.enabled",
                 "Profit-lock exit. When trailing_target is enabled, this becomes the ceiling."),
                ("Percentage %",     "entry",  "exit_conditions.target.percentage",
                 "Positive value — e.g. 15.0 exits at 15% gain from entry fill price."),
            ]),
            ("TRAILING TARGET  —  Priority 3", [
                ("Enabled",          "switch", "exit_conditions.trailing_target.enabled",
                 "Instead of exiting at target %, arms a trailing target that extends take-profit "
                 "upward as LTP rises. Exits on pullback to trail level or at max_extension_pct ceiling."),
                ("Activation %",     "entry",  "exit_conditions.trailing_target.activation_pct",
                 "PnL % required to arm the trailing target. Must be ≤ target %."),
                ("Extend Distance %","entry",  "exit_conditions.trailing_target.extend_distance_pct",
                 "Trailing gap below peak LTP. Exit triggers when LTP drops this % from peak."),
                ("Max Extension %",  "entry",  "exit_conditions.trailing_target.max_extension_pct",
                 "Hard ceiling — force exits regardless of trailing target at this PnL %."),
            ]),
            ("TRAILING STOP  —  Priority 4", [
                ("Enabled",          "switch", "exit_conditions.trailing_stop.enabled",
                 "Arms when PnL % ≥ activation_pct. Trails below peak LTP. Level only moves up."),
                ("Activation %",     "entry",  "exit_conditions.trailing_stop.activation_pct",
                 "PnL % threshold that arms the trailing stop."),
                ("Trail Distance %", "entry",  "exit_conditions.trailing_stop.trail_distance_pct",
                 "% below peak LTP to set the trailing stop level."),
            ]),
            ("TIME EXIT  —  Priority 5", [
                ("Enabled",          "switch", "exit_conditions.time_exit.enabled",
                 "Force-close if held longer than holding_seconds regardless of PnL."),
                ("Holding (sec)",    "entry",  "exit_conditions.time_exit.holding_seconds",
                 "Maximum hold duration in seconds before a forced exit."),
            ]),
            ("EOD SQUARE-OFF  —  Priority 6", [
                ("Enabled",          "switch", "exit_conditions.eod_exit.enabled",
                 "Square off all remaining positions at square_off_time to avoid overnight risk."),
                ("Square-off Time",  "entry",  "exit_conditions.eod_exit.square_off_time",
                 "Time to force-close all open positions (HH:MM:SS format)."),
            ]),
        ]:
            card = self._card(s); card.pack(fill="x", padx=8, pady=8)
            self._section_lbl(card, title); self._sep(card)
            for lbl, ftype, key, desc in fields:
                if ftype == "switch":
                    self._bind_switch(card, lbl, desc, key)
                else:
                    self._bind_entry(card, lbl, desc, key, 100)

    # ── Positions ─────────────────────────────────────────────────────────────
    def _tab_positions(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "POSITION LIMITS"); self._sep(c1)
        self._bind_entry(c1, "Max Concurrent Positions",
                         "Simultaneous PositionWorker threads = max open trades at once.",
                         "positions.max_positions", 80)
        self._bind_entry(c1, "Position Size (Lots)",
                         "Lots per trade.",
                         "positions.position_size_lots", 80)
        self._bind_entry(c1, "Max Positions per Symbol",
                         "1 prevents pyramiding into the same underlying stock.",
                         "positions.max_positions_per_symbol", 80)
        self._bind_entry(c1, "Exit Conditions Monitor Interval (ms)",
                         "Exit-condition check loop speed. 25 ms = real-time SL/TP monitoring.",
                         "positions.monitor_interval_ms", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "ORDER CONFIRMATION"); self._sep(c2)
        self._bind_entry(c2, "Confirmation Timeout (sec)",
                         "Max wait for broker fill confirmation after order placement.",
                         "positions.confirmation_timeout_seconds", 80)
        self._bind_entry(c2, "Exit Retry Attempts",
                         "Retries for a failed exit order before marking position FAILED.",
                         "positions.exit_retry_attempts", 80)
        self._bind_entry(c2, "Exit Timeout (sec)",
                         "Total budget in seconds for exit order completion including retries.",
                         "positions.exit_timeout_seconds", 80)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "BROKER SYNC  (live mode only)"); self._sep(c3)
        self._bind_switch(c3, "Broker Sync Enabled",
                          "Background positions API poll for live PnL and fill confirmation. "
                          "Disabled in paper mode.",
                          "positions.broker_sync.enabled")
        self._bind_switch(c3, "Manual Close Detection",
                          "Detect positions closed directly via the Upstox platform.",
                          "positions.broker_sync.manual_detection_enabled")
        self._bind_entry(c3, "Poll Interval (sec)",
                         "1 s for real-time PnL. Increase to reduce API load.",
                         "positions.broker_sync.poll_interval_seconds", 80)
