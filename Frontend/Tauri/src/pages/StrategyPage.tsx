import { useCallback, useEffect, useRef, useState } from "react";
import { SwitchField, InputField, SelectField, FormSection, prettyOption } from "../components/FormField";
import { useRuntimeActions } from "../state/RuntimeContext";

/*
 * Strategies page — one tab per strategy, each strategy owns its FULL
 * configuration (enabled, direction logic, entry gates, instrument
 * selection, exit conditions, sizing). The Global tab holds only what is
 * genuinely shared: trading mode, ranking engine, worker/monitor settings,
 * order-confirmation budgets, and the global entry-filter pipeline the
 * leaderboard-overtake strategy runs through.
 */

const TABS = ["Bootstrap Orders", "Leaderboard Overtake", "Volume Overtake", "Global"] as const;

const STRATEGY_TABS: Record<string, string> = {
  "Bootstrap Orders": "bootstrap",
  "Leaderboard Overtake": "leaderboard_overtake",
  "Volume Overtake": "volume_overtake",
};

/** Category sub-tabs inside every strategy tab. */
const CATEGORIES = ["Entry", "Direction", "Instrument", "Exits", "Sizing"] as const;

const DIRECTION_MODES: Record<string, string[]> = {
  bootstrap: ["basic", "post_settlement_bias", "strike_imbalance", "opening_flow", "gap_direction"],
  leaderboard_overtake: ["basic", "post_settlement_bias", "flow_confirm", "nd_direction", "velocity_confirm"],
  volume_overtake: ["fr_side", "nd_direction", "momentum_confirmed", "composite"],
};

const MODE_DESC: Record<string, string> = {
  basic: "GAINER → CE, LOSER → PE. Pure category mapping.",
  post_settlement_bias: "CE vs PE premium sums vs the 09:09 settlement snapshot.",
  strike_imbalance: "Best-bid vs best-ask depth imbalance aggregated across every subscribed strike.",
  opening_flow: "Sign of Net Delta (CEΔ−PEΔ) from aggressor-classified option flow.",
  gap_direction: "Open gap: LTP vs previous close beyond a threshold %.",
  flow_confirm: "Category direction, only when Net Delta agrees.",
  nd_direction: "Trade the Net Delta sign regardless of category.",
  velocity_confirm: "Category direction, only when Delta Velocity agrees (fresh flow).",
  fr_side: "Flow Ratio side: FR > 1 → CE, FR < 1 → PE.",
  momentum_confirmed: "Flow Ratio side, requiring DV and DA to agree.",
  composite: "Majority vote of FR side, ND sign, and DV sign.",
};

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

function getNestedValue(obj: Record<string, unknown>, path: string): unknown {
  return path.split(".").reduce<unknown>((acc, key) => {
    if (acc && typeof acc === "object") return (acc as Record<string, unknown>)[key];
    return undefined;
  }, obj);
}

export function StrategyPage() {
  const actions = useRuntimeActions();
  const [config, setConfig] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<(typeof TABS)[number]>(TABS[0]);
  const [subTab, setSubTab] = useState<(typeof CATEGORIES)[number]>(CATEGORIES[0]);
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

  const hasBlocks = typeof getNestedValue(config, "strategies.bootstrap") === "object";
  const tradingMode = String(getNestedValue(config, "trading_mode.mode") ?? "paper");

  /* ── Reusable per-strategy sections ─────────────────────────── */

  function directionSection(sid: string) {
    const base = `strategies.${sid}.direction`;
    const mode = String(getNestedValue(config!, `${base}.mode`) ?? "basic");
    return (
      <>
        <FormSection title="DIRECTION LOGIC">
          <SelectField label="Mode" desc={MODE_DESC[mode] ?? ""} keyPath={`${base}.mode`} config={config!} onPatch={onPatch} options={DIRECTION_MODES[sid]} />
          <SwitchField label="Reject on Neutral" desc="NEUTRAL rejects the entry instead of falling back to GAINER→CE / LOSER→PE" keyPath={`${base}.reject_on_neutral`} config={config!} onPatch={onPatch} />
        </FormSection>

        <FormSection title="AVAILABLE METHODS">
          <div style={{ gridColumn: "1 / -1" }}>
            {DIRECTION_MODES[sid].map((m) => (
              <div
                key={m}
                style={{
                  display: "flex", gap: 12, alignItems: "baseline", padding: "7px 4px",
                  borderLeft: m === mode ? "2px solid var(--accent)" : "2px solid transparent",
                  paddingLeft: 10, opacity: m === mode ? 1 : 0.75,
                }}
              >
                <span style={{ fontWeight: 600, fontSize: 12, minWidth: 170 }}>
                  {prettyOption(m)}{m === mode ? "  ✓" : ""}
                </span>
                <span className="text-muted" style={{ fontSize: 12 }}>{MODE_DESC[m]}</span>
              </div>
            ))}
          </div>
        </FormSection>

        {mode === "post_settlement_bias" && (
          <FormSection title="POST-SETTLEMENT BIAS PARAMS">
            <SelectField label="Bucket" keyPath={`${base}.post_settlement_bias.bucket`} config={config!} onPatch={onPatch} options={["ATM", "OTM", "ITM"]} />
            <InputField label="Strike Count" keyPath={`${base}.post_settlement_bias.strike_count`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Threshold %" keyPath={`${base}.post_settlement_bias.threshold_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
        )}
        {mode === "strike_imbalance" && (
          <FormSection title="STRIKE IMBALANCE PARAMS">
            <InputField label="Threshold" desc="Net depth pressure needed (0–1); e.g. 0.15" keyPath={`${base}.strike_imbalance.threshold`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        )}
        {(mode === "opening_flow" || mode === "nd_direction") && (
          <FormSection title="NET DELTA PARAMS">
            <InputField label="Min |ND|" desc="Minimum absolute Net Delta (contracts) before a side is picked" keyPath={`${base}.${mode}.min_abs_nd`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        )}
        {mode === "gap_direction" && (
          <FormSection title="GAP DIRECTION PARAMS">
            <InputField label="Threshold %" desc="Minimum open gap vs prev close" keyPath={`${base}.gap_direction.threshold_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
          </FormSection>
        )}
        {mode === "flow_confirm" && (
          <FormSection title="FLOW CONFIRM PARAMS">
            <InputField label="Min |ND|" keyPath={`${base}.flow_confirm.min_abs_nd`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        )}
        {mode === "velocity_confirm" && (
          <FormSection title="VELOCITY CONFIRM PARAMS">
            <InputField label="Min |DV|" desc="Minimum Delta Velocity (contracts/sec)" keyPath={`${base}.velocity_confirm.min_abs_dv`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        )}
        {(mode === "fr_side" || mode === "momentum_confirmed") && (
          <FormSection title="FLOW RATIO PARAMS">
            <InputField label="Min FR Gap" desc="FR must lead 1.0 by this much (0 = any lead)" keyPath={`${base}.${mode}.min_fr_gap`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        )}
        {mode === "composite" && (
          <FormSection title="COMPOSITE PARAMS">
            <InputField label="Min Votes" desc="Votes (of FR/ND/DV) needed for a side" keyPath={`${base}.composite.min_votes`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        )}
      </>
    );
  }

  function instrumentSection(sid: string) {
    const base = `strategies.${sid}.instrument_selection`;
    return (
      <FormSection title="INSTRUMENT SELECTION">
        <SelectField label="Strike Reference" keyPath={`${base}.strike_reference`} config={config!} onPatch={onPatch} options={["ATM", "OTM", "ITM"]} />
        <InputField label="Strike Offset" keyPath={`${base}.strike_offset`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <SelectField label="Entry Price Source" keyPath={`${base}.order_placement.entry_price_source`} config={config!} onPatch={onPatch} options={["ask", "mid", "bid", "ltp"]} />
        <InputField label="Entry Slippage %" keyPath={`${base}.order_placement.entry_slippage_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
        <SelectField label="Exit Price Source" keyPath={`${base}.order_placement.exit_price_source`} config={config!} onPatch={onPatch} options={["bid", "mid", "ask", "ltp"]} />
        <InputField label="Exit Slippage %" keyPath={`${base}.order_placement.exit_slippage_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
      </FormSection>
    );
  }

  function exitSections(sid: string) {
    const base = `strategies.${sid}.exit_conditions`;
    return (
      <>
        <FormSection title="STOP LOSS (Priority 1)">
          <SwitchField label="Enabled" keyPath={`${base}.stop_loss.enabled`} config={config!} onPatch={onPatch} />
          <InputField label="Percentage" desc="e.g. -8.0 = exit at 8% loss" keyPath={`${base}.stop_loss.percentage`} config={config!} onPatch={onPatch} type="number" suffix="% (negative)" />
        </FormSection>
        <FormSection title="TAKE PROFIT (Priority 2)">
          <SwitchField label="Enabled" keyPath={`${base}.target.enabled`} config={config!} onPatch={onPatch} />
          <InputField label="Percentage" keyPath={`${base}.target.percentage`} config={config!} onPatch={onPatch} type="number" suffix="%" />
        </FormSection>
        <FormSection title="TRAILING STOP (Priority 3)">
          <SwitchField label="Enabled" keyPath={`${base}.trailing_stop.enabled`} config={config!} onPatch={onPatch} />
          <InputField label="Activation %" keyPath={`${base}.trailing_stop.activation_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
          <InputField label="Trail Distance %" keyPath={`${base}.trailing_stop.trail_distance_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
        </FormSection>
        <FormSection title="TRAILING TARGET (Priority 4)">
          <SwitchField label="Enabled" keyPath={`${base}.trailing_target.enabled`} config={config!} onPatch={onPatch} />
          <InputField label="Activation %" keyPath={`${base}.trailing_target.activation_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
          <InputField label="Extend Distance %" keyPath={`${base}.trailing_target.extend_distance_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
          <InputField label="Max Extension %" keyPath={`${base}.trailing_target.max_extension_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
        </FormSection>
        <FormSection title="TIME EXIT (Priority 5)">
          <SwitchField label="Enabled" keyPath={`${base}.time_exit.enabled`} config={config!} onPatch={onPatch} />
          <InputField label="Holding Time" keyPath={`${base}.time_exit.holding_seconds`} config={config!} onPatch={onPatch} type="number" suffix="seconds" />
        </FormSection>
        <FormSection title="EOD SQUARE-OFF (Priority 6)">
          <SwitchField label="Enabled" keyPath={`${base}.eod_exit.enabled`} config={config!} onPatch={onPatch} />
          <InputField label="Square-Off Time" desc="HH:MM:SS format" keyPath={`${base}.eod_exit.square_off_time`} config={config!} onPatch={onPatch} />
        </FormSection>
      </>
    );
  }

  function sizingSection(sid: string) {
    const base = `strategies.${sid}.positions`;
    return (
      <FormSection title="POSITION SIZING">
        <InputField label="Position Size (Lots)" keyPath={`${base}.position_size_lots`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <InputField label="Max Per Symbol" keyPath={`${base}.max_positions_per_symbol`} config={config!} onPatch={onPatch} type="number" width="sm" />
      </FormSection>
    );
  }

  function entrySection(sid: string) {
    if (sid === "bootstrap") {
      return (
        <FormSection title="ENTRY GATES">
          <SwitchField label="Wait for First Tick" desc="Hold entry until the stock has a live post-open tick" keyPath={`strategies.${sid}.entry.wait_for_first_tick`} config={config!} onPatch={onPatch} />
          <SwitchField label="Wait for ALL Strikes" desc="Hold entry until every subscribed strike has a live post-9:15 tick (for strike-aggregating direction logics)" keyPath={`strategies.${sid}.entry.wait_for_all_strikes`} config={config!} onPatch={onPatch} />
          <InputField label="Entry Window" desc="Seconds after market open in which bootstrap may fire" keyPath={`strategies.${sid}.entry.entry_window_seconds`} config={config!} onPatch={onPatch} type="number" suffix="sec" />
        </FormSection>
      );
    }
    if (sid === "volume_overtake") {
      return (
        <FormSection title="ENTRY GATES">
          <InputField label="Category Cooldown" desc="Min gap between entries on the same FR side" keyPath={`strategies.${sid}.entry.cooldown_seconds`} config={config!} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Symbol Cooldown" desc="Min gap before re-entering the same symbol" keyPath={`strategies.${sid}.entry.symbol_cooldown_seconds`} config={config!} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Min FR Gap" desc="New leader's Flow Ratio must be at least this far from 1.0" keyPath={`strategies.${sid}.entry.min_fr_gap`} config={config!} onPatch={onPatch} type="number" width="sm" />
          <InputField label="Min Total Volume" desc="Flow-Ratio leaderboard eligibility (contracts)" keyPath="option_flow.min_total_volume" config={config!} onPatch={onPatch} type="number" width="sm" />
        </FormSection>
      );
    }
    return (
      <FormSection title="ENTRY GATES">
        <SwitchField label="Discard Churn Overtakes" desc="Block ping-pong rank-1 re-entries" keyPath="entry_filters.discard_overtakes.enabled" config={config!} onPatch={onPatch} />
        <SwitchField label="Reject Pair Flip" desc="Block A→B immediately after B→A" keyPath="entry_filters.discard_overtakes.reject_pair_flip" config={config!} onPatch={onPatch} />
        <InputField label="Pair Cooldown" desc="Min gap between the same pair triggering" keyPath="entry_filters.discard_overtakes.pair_cooldown_seconds" config={config!} onPatch={onPatch} type="number" suffix="sec" />
        <InputField label="Symbol Cooldown" desc="Min gap for the same symbol regardless of pair" keyPath="entry_filters.discard_overtakes.symbol_cooldown_seconds" config={config!} onPatch={onPatch} type="number" suffix="sec" />
        <SwitchField label="Change % Threshold" desc="Reject if the stock hasn't moved enough from prev close" keyPath="entry_filters.change_pct_threshold.enabled" config={config!} onPatch={onPatch} />
        <SwitchField label="Premium Range Filter" desc="Reject options with LTP outside the workable range" keyPath="entry_filters.premium.enabled" config={config!} onPatch={onPatch} />
        <InputField label="Min LTP" keyPath="entry_filters.premium.min_ltp" config={config!} onPatch={onPatch} type="number" suffix="INR" />
        <InputField label="Max LTP" keyPath="entry_filters.premium.max_ltp" config={config!} onPatch={onPatch} type="number" suffix="INR" />
      </FormSection>
    );
  }

  function strategyTab(sid: string) {
    if (!hasBlocks) {
      return (
        <p className="text-muted" style={{ padding: 16 }}>
          Per-strategy blocks not present yet — they are seeded automatically on the next backend restart.
        </p>
      );
    }
    return (
      <>
        <FormSection title="STRATEGY">
          <SwitchField
            label="Strategy Enabled"
            desc={String(getNestedValue(config!, `strategies.${sid}.description`) ?? "")}
            keyPath={`strategies.${sid}.enabled`}
            config={config!}
            onPatch={onPatch}
          />
        </FormSection>

        {/* Category sub-tabs — one concern per view instead of one long stack */}
        <div className="tab-bar" style={{ marginBottom: 12 }}>
          {CATEGORIES.map((c) => (
            <button key={c} type="button" className={`tab-btn${subTab === c ? " active" : ""}`} onClick={() => setSubTab(c)}>
              {c}
            </button>
          ))}
        </div>

        {subTab === "Entry" && entrySection(sid)}
        {subTab === "Direction" && directionSection(sid)}
        {subTab === "Instrument" && instrumentSection(sid)}
        {subTab === "Exits" && exitSections(sid)}
        {subTab === "Sizing" && sizingSection(sid)}
      </>
    );
  }

  return (
    <div className="page-stack">
      {/* -- Save Bar ------------------------------------------------ */}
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
          <button
            key={t}
            type="button"
            className={`tab-btn${tab === t ? " active" : ""}`}
            onClick={() => { setTab(t); setSubTab(CATEGORIES[0]); }}
          >
            {t}
          </button>
        ))}
      </div>

      {/* Strategy tabs */}
      {STRATEGY_TABS[tab] && strategyTab(STRATEGY_TABS[tab])}

      {/* ============================================================
          TAB: Global — genuinely shared settings only
          ============================================================ */}
      {tab === "Global" && (
        <>
          <FormSection title="EXECUTION MODE">
            <SelectField label="Trading Mode" desc="Paper: simulated fills. Live: real broker orders." keyPath="trading_mode.mode" config={config} onPatch={onPatch} options={["paper", "live"]} />
          </FormSection>

          {tradingMode === "paper" && (
            <FormSection title="PAPER CAPITAL">
              <InputField label="Starting Capital" keyPath="paper_trading.starting_capital" config={config} onPatch={onPatch} type="number" suffix="INR" />
              <SwitchField label="Simulate Charges" desc="Deduct NFO round-trip charges from PnL" keyPath="paper_trading.simulate_charges" config={config} onPatch={onPatch} />
              <SwitchField label="Show Realistic PnL" desc="Display net-of-charges PnL" keyPath="paper_trading.show_realistic_pnl" config={config} onPatch={onPatch} />
            </FormSection>
          )}

          {tradingMode === "live" && (
            <FormSection title="LIVE ORDER SETTINGS">
              <SwitchField label="Place Actual Orders" desc="Send real orders to broker" keyPath="trading_mode.place_actual_orders" config={config} onPatch={onPatch} />
              <SwitchField label="Require Broker Confirmation" desc="Wait for broker order confirmation before tracking" keyPath="trading_mode.require_broker_confirmation" config={config} onPatch={onPatch} />
            </FormSection>
          )}

          <FormSection title="RANKING ENGINE">
            <SwitchField label="Leaderboard Enabled" keyPath="leaderboard.enabled" config={config} onPatch={onPatch} />
            <SwitchField label="Exclude Circuit Limits" keyPath="leaderboard.exclude_circuit_limits" config={config} onPatch={onPatch} />
            <InputField label="Circuit Limit Threshold" keyPath="leaderboard.circuit_limit_threshold_pct" config={config} onPatch={onPatch} type="number" suffix="%" />
            <SwitchField label="Exclude Suspended Stocks" desc="Filter zero-volume stocks" keyPath="leaderboard.exclude_suspended_stocks" config={config} onPatch={onPatch} />
          </FormSection>

          <FormSection title="POSITION WORKERS">
            <InputField label="Max Positions" desc="Concurrent position worker slots (all strategies combined)" keyPath="positions.max_positions" config={config} onPatch={onPatch} type="number" width="sm" />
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
