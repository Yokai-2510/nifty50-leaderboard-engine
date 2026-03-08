import { useCallback, useEffect, useRef, useState } from "react";
import { SwitchField, InputField, SelectField, FormSection } from "../components/FormField";
import { useRuntimeActions } from "../state/RuntimeContext";

const TABS = [
  "Trading Mode", "Paper Trading", "Leaderboard", "Entry Filters",
  "Direction", "Instruments", "Exit Conditions", "Positions",
] as const;

function setNested(obj: Record<string, unknown>, path: string, value: unknown): Record<string, unknown> {
  const clone = structuredClone(obj);
  const keys = path.split(".");
  let cursor: Record<string, unknown> = clone;
  for (let i = 0; i < keys.length - 1; i++) {
    if (!cursor[keys[i]] || typeof cursor[keys[i]] !== "object") cursor[keys[i]] = {};
    cursor = cursor[keys[i]] as Record<string, unknown>;
  }
  cursor[keys[keys.length - 1]] = value;
  return clone;
}

export function StrategyPage() {
  const actions = useRuntimeActions();
  const [config, setConfig] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<(typeof TABS)[number]>(TABS[0]);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const loadedRef = useRef(false);

  useEffect(() => {
    if (loadedRef.current) return;
    loadedRef.current = true;
    setLoading(true);
    actions.loadConfigFile("strategy").then((data) => {
      setConfig(data);
      setLoading(false);
    });
  }, [actions]);

  /* Local-only patch (no network call, just marks dirty) */
  const onPatch = useCallback(
    async (keyPath: string, value: unknown): Promise<{ ok?: boolean }> => {
      setConfig((prev) => {
        if (!prev) return prev;
        return setNested(prev, keyPath, value);
      });
      setDirty(true);
      return { ok: true };
    },
    [],
  );

  /* Save entire config to backend */
  async function handleSave() {
    if (!config) return;
    setSaving(true);
    setToast(null);
    const result = await actions.saveConfigFile("strategy", config);
    const ok = result.ok ?? false;
    setToast({ message: result.message || (ok ? "Strategy config saved" : "Save failed"), ok });
    if (ok) setDirty(false);
    setSaving(false);
    setTimeout(() => setToast(null), 4000);
  }

  if (loading || !config) {
    return (
      <div className="page-stack">
        <p className="text-muted">{loading ? "Loading strategy config..." : "Failed to load config."}</p>
      </div>
    );
  }

  return (
    <div className="page-stack">
      {/* ── Save Bar ─────────────────────────────────────────── */}
      <div className="save-bar">
        <span className={`save-status ${dirty ? "dirty" : ""}`}>
          {dirty ? "Unsaved changes" : "All changes saved"}
        </span>
        <button type="button" className="btn primary sm" disabled={saving || !dirty} onClick={() => void handleSave()}>
          {saving ? "Saving..." : "Save"}
        </button>
      </div>

      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      <div className="tab-bar">
        {TABS.map((t) => (
          <button key={t} type="button" className={`tab-btn${tab === t ? " active" : ""}`} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>

      {tab === "Trading Mode" && (
        <FormSection title="EXECUTION MODE">
          <SelectField label="Trading Mode" desc="Paper: simulated fills. Live: real broker orders." keyPath="trading_mode.mode" config={config} onPatch={onPatch} options={["paper", "live"]} />
        </FormSection>
      )}

      {tab === "Paper Trading" && (
        <FormSection title="PAPER CAPITAL">
          <InputField label="Starting Capital" keyPath="paper_trading.starting_capital" config={config} onPatch={onPatch} type="number" suffix="INR" />
          <SwitchField label="Simulate Charges" desc="Deduct NFO round-trip charges from PnL" keyPath="paper_trading.simulate_charges" config={config} onPatch={onPatch} />
          <SwitchField label="Show Realistic PnL" desc="Display net-of-charges PnL" keyPath="paper_trading.show_realistic_pnl" config={config} onPatch={onPatch} />
        </FormSection>
      )}

      {tab === "Leaderboard" && (
        <FormSection title="RANKING ENGINE">
          <SwitchField label="Enabled" keyPath="leaderboard.enabled" config={config} onPatch={onPatch} />
          <InputField label="Update Interval" keyPath="leaderboard.update_interval_ms" config={config} onPatch={onPatch} type="number" width="sm" suffix="ms" />
          <InputField label="Top Count" keyPath="leaderboard.top_count" config={config} onPatch={onPatch} type="number" width="sm" />
          <InputField label="Bottom Count" keyPath="leaderboard.bottom_count" config={config} onPatch={onPatch} type="number" width="sm" />
          <InputField label="Min Stocks for Ranking" keyPath="leaderboard.min_stocks_for_ranking" config={config} onPatch={onPatch} type="number" width="sm" />
          <InputField label="Max History Snapshots" keyPath="leaderboard.max_history_snapshots" config={config} onPatch={onPatch} type="number" width="sm" />
          <SwitchField label="Exclude Circuit Limits" keyPath="leaderboard.exclude_circuit_limits" config={config} onPatch={onPatch} />
          <InputField label="Circuit Limit Threshold" keyPath="leaderboard.circuit_limit_threshold_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
          <SwitchField label="Exclude Suspended Stocks" desc="Filter zero-volume stocks" keyPath="leaderboard.exclude_suspended_stocks" config={config} onPatch={onPatch} />
        </FormSection>
      )}

      {tab === "Entry Filters" && (
        <>
          <FormSection title="BOOTSTRAP ORDERS">
            <SwitchField label="Enabled" desc="Fire signals at market open without waiting for overtake" keyPath="entry_filters.bootstrap_orders.enabled" config={config} onPatch={onPatch} />
            <SwitchField label="Wait for First Tick" keyPath="entry_filters.bootstrap_orders.wait_for_first_tick" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="CHANGE % THRESHOLD">
            <SwitchField label="Enabled" keyPath="entry_filters.change_pct_threshold.enabled" config={config} onPatch={onPatch} />
            <SelectField label="Mode" keyPath="entry_filters.change_pct_threshold.mode" config={config} onPatch={onPatch} options={["custom", "auto_premarket"]} />
            <InputField label="Gainer Min %" keyPath="entry_filters.change_pct_threshold.gainer_min_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <InputField label="Loser Min %" keyPath="entry_filters.change_pct_threshold.loser_min_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
          <FormSection title="DISCARD OVERTAKES">
            <SwitchField label="Enabled" desc="Block ping-pong rank-1 re-entries" keyPath="entry_filters.discard_overtakes.enabled" config={config} onPatch={onPatch} />
            <SwitchField label="Reject Pair Flip" keyPath="entry_filters.discard_overtakes.reject_pair_flip" config={config} onPatch={onPatch} />
            <InputField label="Pair Cooldown" keyPath="entry_filters.discard_overtakes.pair_cooldown_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Symbol Cooldown" keyPath="entry_filters.discard_overtakes.symbol_cooldown_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="SPREAD FILTER">
            <SwitchField label="Enabled" keyPath="entry_filters.spread.enabled" config={config} onPatch={onPatch} />
            <InputField label="Max Spread %" keyPath="entry_filters.spread.max_spread_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <SwitchField label="Reject Zero Bid" keyPath="entry_filters.spread.reject_zero_bid" config={config} onPatch={onPatch} />
            <SwitchField label="Reject Zero Ask" keyPath="entry_filters.spread.reject_zero_ask" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="VOLUME & PREMIUM">
            <SwitchField label="Volume Filter" keyPath="entry_filters.volume.enabled" config={config} onPatch={onPatch} />
            <InputField label="Min Stock Volume" keyPath="entry_filters.volume.min_stock_volume" config={config} onPatch={onPatch} type="number" />
            <InputField label="Min Option Volume" keyPath="entry_filters.volume.min_option_volume" config={config} onPatch={onPatch} type="number" />
            <SwitchField label="Premium Filter" keyPath="entry_filters.premium.enabled" config={config} onPatch={onPatch} />
            <InputField label="Min LTP" keyPath="entry_filters.premium.min_ltp" config={config} onPatch={onPatch} type="number" suffix="INR" />
            <InputField label="Max LTP" keyPath="entry_filters.premium.max_ltp" config={config} onPatch={onPatch} type="number" suffix="INR" />
          </FormSection>
        </>
      )}

      {tab === "Direction" && (
        <>
          <FormSection title="PREDICTION MODE">
            <SelectField label="Mode" keyPath="direction_prediction.mode" config={config} onPatch={onPatch} options={["basic", "post_settlement_bias", "ring_buffer_bias"]} />
            <SwitchField label="Reject on Conflict" desc="Reject if GAINER gets BEARISH or vice versa" keyPath="direction_prediction.reject_on_conflict" config={config} onPatch={onPatch} />
            <SwitchField label="Allow Neutral" desc="NEUTRAL falls back to basic category direction" keyPath="direction_prediction.allow_neutral" config={config} onPatch={onPatch} />
            <SwitchField label="Smoothing" keyPath="direction_prediction.smoothing_enabled" config={config} onPatch={onPatch} />
            <InputField label="Smoothing Periods" keyPath="direction_prediction.smoothing_periods" config={config} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
          <FormSection title="POST-SETTLEMENT BIAS">
            <SelectField label="Bucket" keyPath="direction_prediction.post_settlement_bias.bucket" config={config} onPatch={onPatch} options={["ATM", "OTM", "ITM"]} />
            <InputField label="Strike Count" keyPath="direction_prediction.post_settlement_bias.strike_count" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Threshold %" keyPath="direction_prediction.post_settlement_bias.threshold_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
          <FormSection title="RING BUFFER BIAS">
            <SelectField label="Bucket" keyPath="direction_prediction.ring_buffer_bias.bucket" config={config} onPatch={onPatch} options={["ATM", "OTM", "ITM"]} />
            <InputField label="Strike Count" keyPath="direction_prediction.ring_buffer_bias.strike_count" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Threshold %" keyPath="direction_prediction.ring_buffer_bias.threshold_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
        </>
      )}

      {tab === "Instruments" && (
        <>
          <FormSection title="STRIKE SELECTION">
            <SelectField label="Mode" keyPath="instrument_selection.mode" config={config} onPatch={onPatch} options={["custom", "dynamic"]} />
            <SelectField label="Strike Reference" keyPath="instrument_selection.strike_reference" config={config} onPatch={onPatch} options={["ATM", "OTM", "ITM"]} />
            <InputField label="Strike Offset" keyPath="instrument_selection.strike_offset" config={config} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
          <FormSection title="DYNAMIC SCORING">
            <InputField label="Candidate Range" keyPath="instrument_selection.dynamic.candidate_range" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Velocity Weight" keyPath="instrument_selection.dynamic.velocity_weight" config={config} onPatch={onPatch} type="number" suffix="0-1" />
            <InputField label="Imbalance Weight" keyPath="instrument_selection.dynamic.imbalance_weight" config={config} onPatch={onPatch} type="number" suffix="0-1" />
            <InputField label="Volume Weight" keyPath="instrument_selection.dynamic.volume_weight" config={config} onPatch={onPatch} type="number" suffix="0-1" />
          </FormSection>
          <FormSection title="ORDER PLACEMENT">
            <SelectField label="Entry Price Source" keyPath="instrument_selection.order_placement.entry_price_source" config={config} onPatch={onPatch} options={["ask", "mid", "bid"]} />
            <InputField label="Entry Slippage %" keyPath="instrument_selection.order_placement.entry_slippage_buffer_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <SelectField label="Exit Price Source" keyPath="instrument_selection.order_placement.exit_price_source" config={config} onPatch={onPatch} options={["bid", "mid", "ask"]} />
            <InputField label="Exit Slippage %" keyPath="instrument_selection.order_placement.exit_slippage_buffer_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <SwitchField label="Disable Slippage (No OB)" keyPath="instrument_selection.order_placement.disable_slippage_when_no_orderbook" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

      {tab === "Exit Conditions" && (
        <>
          <FormSection title="TAKE PROFIT (Priority 1)">
            <SwitchField label="Enabled" keyPath="exit_conditions.target.enabled" config={config} onPatch={onPatch} />
            <InputField label="Percentage" keyPath="exit_conditions.target.percentage" config={config} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
          <FormSection title="TRAILING STOP — TSL (Priority 2)">
            <SwitchField label="Enabled" keyPath="exit_conditions.trailing_stop.enabled" config={config} onPatch={onPatch} />
            <InputField label="Activation %" keyPath="exit_conditions.trailing_stop.activation_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <InputField label="Trail Distance %" keyPath="exit_conditions.trailing_stop.trail_distance_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
          <FormSection title="TRAILING TARGET (Priority 3)">
            <SwitchField label="Enabled" keyPath="exit_conditions.trailing_target.enabled" config={config} onPatch={onPatch} />
            <InputField label="Activation %" keyPath="exit_conditions.trailing_target.activation_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <InputField label="Extend Distance %" keyPath="exit_conditions.trailing_target.extend_distance_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <InputField label="Max Extension %" keyPath="exit_conditions.trailing_target.max_extension_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
          <FormSection title="STOP LOSS (Priority 4)">
            <SwitchField label="Enabled" keyPath="exit_conditions.stop_loss.enabled" config={config} onPatch={onPatch} />
            <InputField label="Percentage" desc="e.g. -8.0 = exit at 8% loss" keyPath="exit_conditions.stop_loss.percentage" config={config} onPatch={onPatch} type="number" suffix="% (negative)" />
          </FormSection>
          <FormSection title="TIME EXIT (Priority 5)">
            <SwitchField label="Enabled" keyPath="exit_conditions.time_exit.enabled" config={config} onPatch={onPatch} />
            <InputField label="Holding Time" keyPath="exit_conditions.time_exit.holding_seconds" config={config} onPatch={onPatch} type="number" suffix="seconds" />
          </FormSection>
          <FormSection title="EOD SQUARE-OFF (Priority 6)">
            <SwitchField label="Enabled" keyPath="exit_conditions.eod_exit.enabled" config={config} onPatch={onPatch} />
            <InputField label="Square-Off Time" desc="HH:MM:SS format" keyPath="exit_conditions.eod_exit.square_off_time" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

      {tab === "Positions" && (
        <>
          <FormSection title="POSITION LIMITS">
            <InputField label="Max Positions" desc="Concurrent open positions" keyPath="positions.max_positions" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Position Size (Lots)" keyPath="positions.position_size_lots" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Max Per Symbol" keyPath="positions.max_positions_per_symbol" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Monitor Interval" keyPath="positions.monitor_interval_ms" config={config} onPatch={onPatch} type="number" width="sm" suffix="ms" />
          </FormSection>
          <FormSection title="ORDER CONFIRMATION">
            <InputField label="Confirmation Timeout" keyPath="positions.confirmation_timeout_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Exit Retry Attempts" keyPath="positions.exit_retry_attempts" config={config} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Exit Timeout" keyPath="positions.exit_timeout_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="BROKER SYNC">
            <SwitchField label="Enabled" desc="Live-mode background positions API poll" keyPath="positions.broker_sync.enabled" config={config} onPatch={onPatch} />
            <SwitchField label="Manual Detection" desc="Detect positions closed via broker platform" keyPath="positions.broker_sync.manual_detection_enabled" config={config} onPatch={onPatch} />
            <InputField label="Poll Interval" keyPath="positions.broker_sync.poll_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
        </>
      )}
    </div>
  );
}
