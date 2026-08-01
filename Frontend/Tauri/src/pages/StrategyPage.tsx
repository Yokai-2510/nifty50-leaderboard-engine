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

// Volume Overtake retired 2026-07-15 — superseded by TRIAD.
const TABS = ["Bootstrap Orders", "ODC", "Leaderboard Overtake", "ND Threshold", "TRIAD", "Global"] as const;

const STRATEGY_TABS: Record<string, string> = {
  "Bootstrap Orders": "bootstrap",
  "ODC": "odc",
  "Leaderboard Overtake": "leaderboard_overtake",
  "ND Threshold": "nd_threshold",
  "TRIAD": "triad",
};

/** Category sub-tabs inside every strategy tab:
 *  Entry (entry logic + direction + entry filters) · Exit (all exit rules) ·
 *  Orders (instrument, pricing, sizing) · Config (enable, mode, the rest). */
const CATEGORIES = ["Entry", "Exit", "Orders", "Config"] as const;

// Direction ONLY decides CE vs PE and never discards — NEUTRAL falls back to
// the category default. Gating lives in Entry Filters (a separate section).
const DIRECTION_MODES: Record<string, string[]> = {
  bootstrap: ["gap_direction", "post_settlement_bias", "strike_imbalance", "opening_flow"],
  leaderboard_overtake: ["gap_direction", "post_settlement_bias", "nd_direction"],
  nd_threshold: ["nd_direction", "gap_direction", "post_settlement_bias", "strike_imbalance"],
  triad: [],   // direction is fixed: price (VWAP side) decides
  odc: [],     // direction from three-vote unanimity; no selectable mode
};

/** Display names for direction methods (raw config values unchanged). */
const MODE_LABELS: Record<string, string> = {
  post_settlement_bias: "Post Settlement Bias",
  strike_imbalance: "Strike Depth Imbalance",
  opening_flow: "Opening Flow (Net Delta)",
  gap_direction: "Gap Direction",
  nd_direction: "Net Delta",
  fr_side: "Volume Flow Ratio",
};

// Concise, clear descriptions — one or two sentences on how the side is chosen.
const MODE_DESC: Record<string, string> = {
  gap_direction:
    "Gap vs previous close. Gap up beyond the threshold → CE, gap down → PE; inside the band falls back to GAINER→CE / LOSER→PE.",
  post_settlement_bias:
    "Compares CE vs PE premium change since the 09:09 snapshot (summed over the chosen strike bucket). Calls rising faster → CE, puts faster → PE.",
  strike_imbalance:
    "Best-bid vs best-ask depth summed across all strikes. Stronger call-book demand → CE, stronger put-book → PE.",
  opening_flow:
    "Net Delta = CE net-buys − PE net-buys (contracts). Positive → CE, negative → PE.",
  nd_direction:
    "Trades the Net Delta sign directly, ignoring gainer/loser. ND > 0 → CE, ND < 0 → PE.",
  fr_side:
    "Volume Flow Ratio = bullish flow ÷ bearish flow. FR above 1 → CE, below 1 → PE. Same ratio as the Volume Overtake leaderboard.",
};

/** Parameter fields per method — rendered for EVERY method of a strategy so
 *  each direction's config is always visible and editable. */
const MODE_PARAMS: Record<string, { key: string; label: string; desc: string; type: "number" | "select"; options?: string[]; suffix?: string }[]> = {
  post_settlement_bias: [
    { key: "bucket", label: "Bucket", desc: "Which strikes to sum premiums over", type: "select", options: ["ATM", "OTM", "ITM"] },
    { key: "strike_count", label: "Strike Count", desc: "Strikes per side (ignored for ATM)", type: "number" },
    { key: "threshold_pct", label: "Threshold %", desc: "Min CE-vs-PE premium change gap", type: "number", suffix: "%" },
  ],
  strike_imbalance: [
    { key: "threshold", label: "Threshold", desc: "Depth pressure needed, 0–1 (e.g. 0.15)", type: "number" },
  ],
  opening_flow: [
    { key: "min_abs_nd", label: "Min |Net Delta|", desc: "Min absolute ND (contracts) to pick a side", type: "number" },
  ],
  gap_direction: [
    { key: "threshold_pct", label: "Threshold %", desc: "Min gap vs previous close", type: "number", suffix: "%" },
  ],
  nd_direction: [
    { key: "min_abs_nd", label: "Min |Net Delta|", desc: "Min absolute ND (contracts) to pick a side", type: "number" },
  ],
  fr_side: [
    { key: "min_fr_gap", label: "Min FR Gap", desc: "How far FR must lead 1.0 (0 = any lead)", type: "number" },
  ],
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
    const modeLabel = (m: string) => MODE_LABELS[m] ?? prettyOption(m);

    // ODC: direction requires three independent votes to agree.
    if (sid === "odc") {
      return (
        <FormSection title="DIRECTION LOGIC">
          <div style={{ gridColumn: "1 / -1" }}>
            <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>Fixed by the strategy — the opening-range break</div>
            <div className="text-muted" style={{ fontSize: 12, lineHeight: 1.6, maxWidth: 620 }}>
              Never the gap sign. Direction is the side of the <strong>opening range</strong> that
              spot clears: above the range high → CE, below the range low → PE. The option market
              can <strong>veto</strong> that read but never overrides it — a veto needs the book or
              the chain to be in the bottom decile of the field, i.e. actively disagreeing.
              Missing or neutral option data never vetoes; treating absence as disagreement is what
              made half the universe untradeable. If CE and PE premiums are <strong>both</strong>
              rising materially the chain is repricing volatility rather than direction, and the
              name is skipped.
            </div>
          </div>
        </FormSection>
      );
    }

    // TRIAD: price decides — spot above VWAP → CE side, below → PE side.
    if (sid === "triad") {
      return (
        <FormSection title="DIRECTION LOGIC">
          <div style={{ gridColumn: "1 / -1" }}>
            <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>Fixed by the strategy — the direction of the leg</div>
            <div className="text-muted" style={{ fontSize: 12, lineHeight: 1.6, maxWidth: 620 }}>
              Direction is never configurable and never comes from flow: it is the direction of the
              <strong> leg the stock is already travelling in</strong>. TRIAD does not predict a
              turn; it buys a move that is already established, at the moment it resumes after a
              pause. An ATM option returns roughly <strong>10% for a 1% underlying move</strong>, so
              a stock travelling 3% offers several sufficient entries — being late is affordable,
              being wrong is not. The option market may veto an extreme disagreement but never picks
              the side.
            </div>
          </div>
        </FormSection>
      );
    }

    // ND Threshold decides the side by the crossing itself — no method to pick.
    if (sid === "nd_threshold") {
      return (
        <FormSection title="DIRECTION LOGIC">
          <div style={{ gridColumn: "1 / -1" }}>
            <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>Fixed by the strategy — Threshold Crossing</div>
            <div className="text-muted" style={{ fontSize: 12, lineHeight: 1.6, maxWidth: 620 }}>
              This strategy's direction is not configurable: the crossed threshold IS the direction.
              A cross <strong>above the Bullish ND Threshold buys a CE</strong>; a cross
              <strong> below the Bearish ND Threshold buys a PE</strong>. Set the thresholds and
              the selection caps in the <strong>Entry</strong> tab.
            </div>
          </div>
        </FormSection>
      );
    }

    const mode = String(getNestedValue(config!, `${base}.mode`) ?? DIRECTION_MODES[sid][0]);
    return (
      <>
        <FormSection title="DIRECTION LOGIC">
          <SelectField
            label="Active Method"
            desc="Direction only decides CE vs PE — it never rejects a signal. Whether to enter is decided by Entry Filters."
            keyPath={`${base}.mode`}
            config={config!}
            onPatch={onPatch}
            options={DIRECTION_MODES[sid]}
            optionLabels={MODE_LABELS}
          />
        </FormSection>

        <FormSection title="AVAILABLE METHODS">
          <div style={{ gridColumn: "1 / -1" }}>
            {DIRECTION_MODES[sid].map((m) => (
              <div
                key={m}
                style={{
                  display: "flex", gap: 14, alignItems: "baseline", padding: "9px 4px",
                  borderLeft: m === mode ? "2px solid var(--accent)" : "2px solid transparent",
                  paddingLeft: 10, opacity: m === mode ? 1 : 0.8,
                }}
              >
                <span style={{ fontWeight: 600, fontSize: 12, minWidth: 180, flexShrink: 0 }}>
                  {modeLabel(m)}{m === mode ? "  ✓" : ""}
                </span>
                <span className="text-muted" style={{ fontSize: 12, lineHeight: 1.55, maxWidth: 560 }}>{MODE_DESC[m]}</span>
              </div>
            ))}
          </div>
        </FormSection>

        {/* Parameter card for EVERY method — each direction's config is always
            visible and editable; the active method is marked. */}
        {DIRECTION_MODES[sid].map((m) => {
          const params = MODE_PARAMS[m];
          if (!params || params.length === 0) return null;
          return (
            <FormSection key={m} title={`${modeLabel(m).toUpperCase()} — PARAMETERS${m === mode ? "  (ACTIVE)" : ""}`}>
              {params.map((p) =>
                p.type === "select" ? (
                  <SelectField key={p.key} label={p.label} desc={p.desc} keyPath={`${base}.${m}.${p.key}`} config={config!} onPatch={onPatch} options={p.options ?? []} />
                ) : (
                  <InputField key={p.key} label={p.label} desc={p.desc} keyPath={`${base}.${m}.${p.key}`} config={config!} onPatch={onPatch} type="number" width="sm" suffix={p.suffix} />
                ),
              )}
            </FormSection>
          );
        })}
      </>
    );
  }

  function entryFiltersSection(sid: string) {
    const base = `strategies.${sid}.entry_filters`;
    return (
      <FormSection title="FLOW ENTRY FILTERS">
        <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
          Filters decide whether to enter (direction already picked the side). Each rejects the signal when live flow disagrees with the chosen side.
        </div>
        <SwitchField label="Require Net Delta Agreement" desc="Enter only if Net Delta agrees with the side (CE needs ND>0, PE needs ND<0)" keyPath={`${base}.flow_agreement.enabled`} config={config!} onPatch={onPatch} />
        <InputField label="Min |Net Delta|" desc="Minimum absolute ND (contracts) required" keyPath={`${base}.flow_agreement.min_abs_nd`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <SwitchField label="Require Delta Velocity Agreement" desc="Enter only if Delta Velocity (fresh flow) agrees with the side" keyPath={`${base}.velocity_agreement.enabled`} config={config!} onPatch={onPatch} />
        <InputField label="Min |Delta Velocity|" desc="Minimum absolute DV (contracts/sec) required" keyPath={`${base}.velocity_agreement.min_abs_dv`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <SwitchField label="Require Delta Acceleration Agreement" desc="Enter only if Delta Acceleration agrees with the side (flow strengthening, not fading)" keyPath={`${base}.acceleration_agreement.enabled`} config={config!} onPatch={onPatch} />
        <InputField label="Min |Delta Acceleration|" desc="Minimum absolute DA (contracts/sec²) required" keyPath={`${base}.acceleration_agreement.min_abs_da`} config={config!} onPatch={onPatch} type="number" width="sm" />
      </FormSection>
    );
  }

  function instrumentSection(sid: string) {
    const base = `strategies.${sid}.instrument_selection`;
    return (
      <FormSection title="INSTRUMENT SELECTION">
        <SelectField label="Strike Reference" keyPath={`${base}.strike_reference`} config={config!} onPatch={onPatch} options={["ATM", "OTM", "ITM"]} />
        <InputField label="Strike Offset" keyPath={`${base}.strike_offset`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <SelectField label="Entry Price Source" desc="Where the entry limit is anchored. 'ask' = marketable buy that crosses the spread for an instant fill (recommended)." keyPath={`${base}.order_placement.entry_price_source`} config={config!} onPatch={onPatch} options={["ask", "mid", "bid", "ltp"]} />
        <InputField label="Entry Slippage %" desc="Buffer added to the entry anchor. Larger = crosses deeper = fills more certainly (fill-first)." keyPath={`${base}.order_placement.entry_slippage_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
        <SelectField label="Exit Price Source" desc="'bid' = marketable sell that crosses down into bids for an instant exit (recommended)." keyPath={`${base}.order_placement.exit_price_source`} config={config!} onPatch={onPatch} options={["bid", "mid", "ask", "ltp"]} />
        <InputField label="Exit Slippage %" keyPath={`${base}.order_placement.exit_slippage_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" />
        <SelectField label="Product" desc="NSE STOCK OPTIONS: use D (Delivery/NRML). Intraday (I) is not offered for stock options and would be rejected. D relies on the strategy's own EOD square-off." keyPath={`${base}.order_placement.product`} config={config!} onPatch={onPatch} options={["D", "I"]} />
        <SelectField label="Order Type" desc="NSE stock options accept LIMIT only — MARKET orders are not permitted." keyPath={`${base}.order_placement.order_type`} config={config!} onPatch={onPatch} options={["LIMIT"]} />
        <SelectField label="Entry Validity" desc="IOC = fill-what-you-can-now then cancel (no resting buy above market). Pairs with the entry retry loop." keyPath={`${base}.order_placement.entry_validity`} config={config!} onPatch={onPatch} options={["IOC", "DAY"]} />
        <SelectField label="Exit Validity" desc="DAY = a marketable sell fills instantly and any remainder rests until filled (safest for exits)." keyPath={`${base}.order_placement.exit_validity`} config={config!} onPatch={onPatch} options={["DAY", "IOC"]} />
        <InputField label="Entry Retry Attempts" desc="Re-fire an unfilled entry, re-priced from a fresh quote each time, for instant fills on fast markets. 0 = single shot." keyPath={`${base}.order_placement.entry_retry_attempts`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <InputField label="Exit Retry Attempts" desc="Re-fire a rejected exit with a fresh price. Exits must get out, so keep >= 2." keyPath={`${base}.order_placement.exit_retry_attempts`} config={config!} onPatch={onPatch} type="number" width="sm" />
        <InputField label="Fill Confirm Timeout" desc="Seconds to poll the broker for a fill before treating the attempt as unfilled and retrying." keyPath={`${base}.order_placement.confirmation_timeout_seconds`} config={config!} onPatch={onPatch} type="number" suffix="s" width="sm" />
      </FormSection>
    );
  }

  function exitSections(sid: string) {
    const base = `strategies.${sid}.exit_conditions`;
    return (
      <>
        {sid === "odc" ? (
          <FormSection title="REVERSAL-EVIDENCE EXITS (primary)">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
              No profit target, no timers. The drive is ridden until evidence says it is over. Stop-loss / trailing / EOD below run from fill as the risk frame.
            </div>
            <SwitchField label="Exit on Structure Break" desc="Spot returns through the FAR side of the opening range. Deliberately tolerates a dip back INTO the range: ODC's best entries frequently dip before they run, and exiting at the break level would stop those out at the worst possible moment." keyPath={`strategies.${sid}.exit.exit_on_structure_break`} config={config!} onPatch={onPatch} />
            <SwitchField label="Exit on Participation Collapse" desc="Participation falls below its opening baseline AND the score falls below the field median, for several consecutive scans — the drive has stopped being the market's business. Requires BOTH, so one quiet tick cannot trigger it." keyPath={`strategies.${sid}.exit.exit_on_participation_collapse`} config={config!} onPatch={onPatch} />
            <InputField label="Structure-Break Buffer %" desc="Spot must break the range edge by this much before the exit fires — filters quote noise." keyPath={`strategies.${sid}.exit.structure_break_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Collapse Score Pct" desc="Score percentile below which the name counts as fading. 0.50 = below the field median." keyPath={`strategies.${sid}.exit.collapse_score_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Collapse Participation" desc="Participation below this multiple of the stock's own opening-range volume rate counts as fading. 1.00 = back to its opening pace." keyPath={`strategies.${sid}.exit.collapse_participation`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Collapse Min Scans" desc="Consecutive fading scans required before exiting. Higher = looser, rides more of the burst." keyPath={`strategies.${sid}.exit.collapse_min_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Signal-Exit Min Hold" desc="Grace period (seconds) before the two signal exits above may fire. Hard SL / trailing / EOD in the position monitor are never delayed by this." keyPath={`strategies.${sid}.exit.min_hold_seconds`} config={config!} onPatch={onPatch} type="number" suffix="s" width="sm" />
          </FormSection>
        ) : null}
        {sid === "triad" ? (
          <FormSection title="REVERSAL-EVIDENCE EXITS (primary)">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
              No profit target and no timers — the trade ends when reversal EVIDENCE appears. Hold time is emergent: minutes-to-hours while the move keeps printing frontiers on efficient impact. Risk exits below run from second zero as backstops.
            </div>
            <SwitchField label="Exit on Structure Break" desc="Spot back through the level the entry was built on — the pullback extreme for a resumption, the leg origin for a breakout. If price is below the low the move resumed from, the thing that was bought did not happen." keyPath={`strategies.${sid}.exit.exit_on_structure_break`} config={config!} onPatch={onPatch} />
            <SwitchField label="Exit on Momentum Collapse" desc="The score AND participation both fall away for several consecutive scans — the move has stopped being the market's business. Requires BOTH, so a single quiet tick cannot trigger it." keyPath={`strategies.${sid}.exit.exit_on_momentum_collapse`} config={config!} onPatch={onPatch} />
            <InputField label="Signal-Exit Min Hold" desc="Grace period (seconds) before the two signal exits above may fire. Hard SL / trailing / EOD in the position monitor are never delayed by this." keyPath={`strategies.${sid}.exit.min_hold_seconds`} config={config!} onPatch={onPatch} type="number" suffix="s" width="sm" />
            <InputField label="Structure-Break Buffer %" desc="Spot must break the structural level by this much before the exit fires — filters quote noise." keyPath={`strategies.${sid}.exit.structure_break_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Collapse Score Pct" desc="Score percentile below which the name counts as fading. 0.40 = well into the bottom half of the field." keyPath={`strategies.${sid}.exit.collapse_score_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Collapse Participation" desc="Participation below this multiple of the stock's own typical volume rate counts as fading." keyPath={`strategies.${sid}.exit.collapse_participation`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Collapse Min Scans" desc="Consecutive fading scans required before exiting. Higher = holds through quiet patches." keyPath={`strategies.${sid}.exit.collapse_min_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
        ) : null}
        {sid === "nd_threshold" ? (
          <FormSection title="THRESHOLD EXIT (primary)">
            <SwitchField label="Exit on Threshold" desc="Exit immediately when ND crosses back past the entry threshold — CE when ND falls below the Bullish threshold, PE when ND rises above the Bearish threshold." keyPath={`strategies.${sid}.entry.exit_on_threshold`} config={config!} onPatch={onPatch} />
          </FormSection>
        ) : null}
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
          <InputField label="Entry Cutoff" desc="Blocks NEW entries once this many seconds remain before square-off. Without it, an entry placed moments before square-off is force-closed on the next monitor tick, paying full round-trip cost for zero runway." keyPath={`${base}.eod_exit.entry_cutoff_seconds`} config={config!} onPatch={onPatch} type="number" suffix="sec" width="sm" />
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
        <>
          <FormSection title="FIRING WINDOW">
            <InputField label="Fire After" desc="Wait this many seconds past 09:15 before firing (avoids brokers treating 09:15:00.000 as an AMO)" keyPath={`strategies.${sid}.entry.fire_after_seconds`} config={config!} onPatch={onPatch} type="number" width="sm" suffix="sec" />
            <InputField label="Deadline" desc="Stop trying this many seconds after 09:15 (guards mid-day restart re-fires)" keyPath={`strategies.${sid}.entry.entry_window_seconds`} config={config!} onPatch={onPatch} type="number" width="sm" suffix="sec" />
          </FormSection>
          <FormSection title="TICK GATES">
            <SwitchField label="Wait for First Tick" desc="Hold entry until the stock has a live post-open tick" keyPath={`strategies.${sid}.entry.wait_for_first_tick`} config={config!} onPatch={onPatch} />
            <SwitchField label="Wait for ALL Stocks" desc="Wait until every constituent has a post-9:15 tick before ranking the top gainer/loser, so selection uses complete data. Does NOT reject — proceeds after the timeout below." keyPath={`strategies.${sid}.entry.wait_for_all_stocks`} config={config!} onPatch={onPatch} />
            <InputField label="All-Stocks Timeout" desc="Max seconds to wait for every stock to tick; after this, rank with whatever arrived" keyPath={`strategies.${sid}.entry.all_stocks_timeout_seconds`} config={config!} onPatch={onPatch} type="number" width="sm" suffix="sec" />
            <SwitchField label="Wait for ALL Strikes" desc="Wait until every subscribed strike has a post-9:15 tick (for strike-aggregating direction). Does NOT reject — proceeds after the timeout below." keyPath={`strategies.${sid}.entry.wait_for_all_strikes`} config={config!} onPatch={onPatch} />
            <InputField label="All-Strikes Timeout" desc="Max seconds to wait for strike ticks; after this, fire anyway with whatever arrived" keyPath={`strategies.${sid}.entry.all_strikes_timeout_seconds`} config={config!} onPatch={onPatch} type="number" width="sm" suffix="sec" />
          </FormSection>
          {entryFiltersSection(sid)}
        </>
      );
    }
    if (sid === "odc") {
      return (
        <>
          <FormSection title="OPENING DRIVE CAPTURE">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
              Buys the few stocks whose opening move is a genuine, <strong>participated</strong>,
              one-directional break out of the <strong>opening range</strong>. Session VWAP, session
              ATR and per-stock volume baselines are meaningless in the first minutes, so ODC
              substitutes references that ARE valid at the open: the opening range for VWAP, its
              width for ATR, and each stock's <strong>own</strong> volume rate during that range as
              the participation baseline. The window is a <strong>deadline, not a delay</strong> — a
              stock that qualifies at +20s is entered at +20s. If nothing qualifies,
              <strong> ODC trades nothing that day</strong>. Live table: Screener → ODC.
            </div>
            <InputField label="Opening Range" desc="Seconds spent forming the opening range. No entry can fire before this elapses: while the range is still forming every new extreme IS the range, so a breakout is not yet a defined event." keyPath={`strategies.${sid}.entry.or_seconds`} config={config!} onPatch={onPatch} type="number" width="sm" suffix="sec" />
            <InputField label="Entry Window" desc="Seconds after market open during which entries may fire. 900 = until 09:30, when session-based references become meaningful and TRIAD takes over. Open positions are NOT force-closed at the window edge." keyPath={`strategies.${sid}.entry.entry_window_seconds`} config={config!} onPatch={onPatch} type="number" width="sm" suffix="sec" />
            <InputField label="Rolling Window" desc="Scans used for every rolling metric. Short (20) because the open moves faster than the rest of the session." keyPath={`strategies.${sid}.entry.window_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Break Buffer %" desc="Spot must clear the range edge by this much to count as a break — rejects a mere touch." keyPath={`strategies.${sid}.entry.break_buffer_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
          </FormSection>
          <FormSection title="BREAK QUALITY">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
              A break must be participated and clean. A break on no participation is a drift through
              a thin level, not residual demand transacting.
            </div>
            <InputField label="Min Participation" desc="Volume rate as a multiple of the stock's OWN volume rate during the opening range. 1.20 = accelerating. A cross-sectional median would be biased: a habitually heavy name sits above the field median every day regardless of whether anything is happening in it." keyPath={`strategies.${sid}.entry.min_participation`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Min Efficiency Pct" desc="Directional-efficiency percentile of the field. 0.65 = the break must be cleaner than roughly two thirds of the universe." keyPath={`strategies.${sid}.entry.min_eff_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Score Floor Pct" desc="Composite score percentile required. High (0.90) because the open is noisy and demands a clear leader." keyPath={`strategies.${sid}.entry.entry_score_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Top K" desc="Cross-sectional rank required. 2 = only the two strongest breaks in the universe." keyPath={`strategies.${sid}.entry.top_k`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Veto Pct" desc="An option family in this bottom percentile ACTIVELY contradicts the break and blocks it. Absent or neutral option data never vetoes." keyPath={`strategies.${sid}.entry.veto_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Book Max Spread %" desc="Quotes wider than this carry no intent and are excluded from the order-book family. Opening books are legitimately wider than mid-session ones." keyPath={`strategies.${sid}.entry.book_max_spread_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
          </FormSection>
          <FormSection title="COST GATE">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
              Every trade must be able to pay its own round trip. Target move ={" "}
              <strong>max(OR-width mult × range width, escape fraction × distance travelled, floor)</strong>,
              expected return from the live greeks. This is what makes the very wide opening books
              (80%+ spreads occur) unselectable regardless of how good the signal is.
            </div>
            <InputField label="Cost Multiple" desc="Expected return must be at least this many times the round-trip cost (spread + charges + 2 × slippage)." keyPath={`strategies.${sid}.entry.cost_multiple`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Charges %" desc="Round-trip charges as a percent of premium: brokerage, STT, exchange, GST, stamp." keyPath={`strategies.${sid}.entry.charges_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Slippage %" desc="Modelled slippage per leg. The aggressive-limit cushion is NOT counted: the exchange fills a marketable limit at the resting order's price." keyPath={`strategies.${sid}.entry.slippage_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="OR-Width Multiple" desc="Target move as a multiple of the opening range's own width — the volatility reference that replaces the ATR that does not exist yet." keyPath={`strategies.${sid}.entry.or_width_multiple`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Escape Fraction" desc="Target move as a fraction of the distance already travelled out of the range. Lets a stock that has proven it can move be sized against its own demonstrated range." keyPath={`strategies.${sid}.entry.escape_fraction`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Target Floor %" desc="Absolute floor on the target move, as a percent of spot." keyPath={`strategies.${sid}.entry.target_floor_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Strike Max Spread %" desc="Strikes quoted wider than this are unselectable. A round trip pays the spread twice." keyPath={`strategies.${sid}.entry.strike_max_spread_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
          </FormSection>
          <FormSection title="CAPACITY">
            <InputField label="Max Entries" desc="Total ODC entries for the session." keyPath={`strategies.${sid}.entry.max_entries`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Max Concurrent" desc="Open ODC positions at once." keyPath={`strategies.${sid}.entry.max_concurrent`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Max Per Direction" desc="Open positions on the same side, so a single wrong read on market direction cannot take every slot." keyPath={`strategies.${sid}.entry.max_per_direction`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="ND Confidence Floor" desc="Absolute Net Delta at or above which flow counts as a strong reading, recorded as a confidence multiplier on the signal. 0 disables. Never affects eligibility." keyPath={`strategies.${sid}.entry.nd_confidence_floor`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
          {entryFiltersSection(sid)}
        </>
      );
    }
    if (sid === "triad") {
      return (
        <>
          <FormSection title="PULLBACK CONTINUATION">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs" >
              Buys a stock already in an established directional leg, at the moment that leg{" "}
              <strong>resumes after a healthy pause</strong>.{" "}
              <code>NEUTRAL → TRENDING → PULLBACK → RESUMPTION</code>. The heart of the entry is the
              volume profile of the pause: a retracement on <strong>falling</strong> volume is
              profit-taking into thin opposition, whereas one on <strong>rising</strong> volume is
              genuine opposing supply and often marks a reversal. Compared as medians, so one large
              print cannot flip it. Selection is a <strong>percentile rank</strong> of a composite
              over four independent families — never a chain of mandatory conditions, because each
              extra AND shrinks the surviving population and ends up selecting whoever satisfied
              every gate at once. Live table: Screener → TRIAD.
            </div>
            <InputField label="Trend Score Pct" desc="Score percentile a stock must hold to qualify as TRENDING." keyPath={`strategies.${sid}.entry.trend_score_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Trend Sustain Scans" desc="Consecutive scans the score must hold that level before the leg is recognised." keyPath={`strategies.${sid}.entry.trend_sustain_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Retrace Min" desc="Fraction of the leg that must retrace before a pause counts as a PULLBACK. Below this it is noise." keyPath={`strategies.${sid}.entry.retrace_min`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Retrace Max" desc="Beyond this fraction the leg is broken, not pausing, and the setup is abandoned." keyPath={`strategies.${sid}.entry.retrace_max`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Pullback Volume Ratio" desc="THE core condition. Median participation during the pause must be below this multiple of the median during the leg. 0.80 = the pause must be genuinely quieter." keyPath={`strategies.${sid}.entry.pullback_vol_ratio`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Resume Participation" desc="Participation must return to at least this level for the resumption to count — volume has to come back with the price." keyPath={`strategies.${sid}.entry.resume_part_min`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Pullback Max Scans" desc="A pause that never resumes is not a pause. After this many scans the setup is abandoned so a symbol cannot occupy PULLBACK all session." keyPath={`strategies.${sid}.entry.pullback_max_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Trend Stall Scans" desc="Scans without a new extreme AND without retracing into the pullback band before the leg counts as fizzled. Geometric on purpose: a score floor here would fire on scan one of every pullback and make the resumption entry unreachable." keyPath={`strategies.${sid}.entry.trend_stall_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Rolling Window" desc="Scans used for every rolling metric." keyPath={`strategies.${sid}.entry.window_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
          <FormSection title="BREAKOUT CONCESSION">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs" >
              For a leg that keeps leading but never pauses. A looser path in, so it carries its own
              efficiency floor and a tighter rank cap — and resumptions always win a contested slot.
              Keep the scan count <strong>high</strong>: at 5 scans the concession armed after five
              seconds of trending, fired, and starved the pullback path of every slot.
            </div>
            <SwitchField label="Breakout Entries" desc="Allow entry on a sustained leg that never pulls back. Off = pullback resumptions only." keyPath={`strategies.${sid}.entry.breakout_enabled`} config={config!} onPatch={onPatch} />
            <InputField label="Breakout Scans" desc="Consecutive TRENDING scans, with no qualifying pullback, before a breakout may fire. 120 ≈ two minutes of sustained leadership." keyPath={`strategies.${sid}.entry.breakout_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Breakout Top K" desc="Rank cap for breakout entries — tighter than the resumption cap." keyPath={`strategies.${sid}.entry.breakout_top_k`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Breakout Min Efficiency" desc="Absolute directional-efficiency floor. The only thing preventing the loosest entry path from buying chop." keyPath={`strategies.${sid}.entry.breakout_min_eff`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
          <FormSection title="COST GATE">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs" >
              Every trade must be able to pay its own round trip. Target move ={" "}
              <strong>max(ATR mult × leg ATR, leg fraction × current leg, floor)</strong>, expected
              return from the live greeks on the specific strike that would be bought.{" "}
              <strong>Calibration matters:</strong> sized against one unit of short-horizon ATR
              (~0.4%) an ATM option returns ~4% against a ~7.8% requirement, so every candidate in
              the universe is rejected and the strategy runs all day without firing once. The target
              must be the <strong>leg it intends to capture</strong>, not the noise floor.
            </div>
            <InputField label="Cost Multiple" desc="Expected return must be at least this many times the round-trip cost (spread + charges + 2 × slippage)." keyPath={`strategies.${sid}.entry.cost_multiple`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Charges %" desc="Round-trip charges as a percent of premium: brokerage, STT, exchange, GST, stamp." keyPath={`strategies.${sid}.entry.charges_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Slippage %" desc="Modelled slippage per leg. The aggressive-limit cushion is NOT counted: the exchange fills a marketable limit at the resting order's price." keyPath={`strategies.${sid}.entry.slippage_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="ATR Multiple" desc="Target move as a multiple of the stock's longer-horizon ATR." keyPath={`strategies.${sid}.entry.atr_multiple`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Leg Fraction" desc="Target move as a fraction of the leg already travelled. Lets a stock that has proven it can travel be sized against its own demonstrated range." keyPath={`strategies.${sid}.entry.leg_fraction`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Target Floor %" desc="Absolute floor on the target move, as a percent of spot." keyPath={`strategies.${sid}.entry.target_floor_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Strike Max Spread %" desc="Strikes quoted wider than this are unselectable. A round trip pays the spread twice." keyPath={`strategies.${sid}.entry.strike_max_spread_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
          </FormSection>
          <FormSection title="SELECTION & CAPACITY">
            <InputField label="Score Floor Pct" desc="Composite score percentile required at entry. With a full 50-name field the rank cap binds first — this is the guard for a DEGRADED feed, where 'top 3 of five symbols' would wave anything through." keyPath={`strategies.${sid}.entry.entry_score_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Top K" desc="Cross-sectional rank required for a resumption entry." keyPath={`strategies.${sid}.entry.top_k`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Veto Pct" desc="An option family in this bottom percentile ACTIVELY contradicts the leg and blocks the trade. Absent or neutral option data never vetoes — treating absence as disagreement made half the universe untradeable." keyPath={`strategies.${sid}.entry.veto_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Book Max Spread %" desc="Quotes wider than this are defensive placeholders rather than intent, and are excluded from the order-book family." keyPath={`strategies.${sid}.entry.book_max_spread_pct`} config={config!} onPatch={onPatch} type="number" suffix="%" width="sm" />
            <InputField label="Max Bullish Stocks" desc="Concurrent CE cap; when more qualify, the highest composite score wins the slots." keyPath={`strategies.${sid}.entry.max_bullish_stocks`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Max Bearish Stocks" desc="Concurrent PE cap (same cross-sectional selection)." keyPath={`strategies.${sid}.entry.max_bearish_stocks`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <SwitchField label="Allow Re-entry" desc="Allow a stock to be traded again after its position closed. One open position per stock either way, and the episode must cool first." keyPath={`strategies.${sid}.entry.allow_reentry`} config={config!} onPatch={onPatch} />
            <InputField label="Max Entries / Symbol / Day" desc="Daily entry budget per stock — every round trip has a fixed real cost, so trade count itself is bounded." keyPath={`strategies.${sid}.entry.max_entries_per_symbol`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Max Entries / Day" desc="Total TRIAD entries per session. 0 = unlimited." keyPath={`strategies.${sid}.entry.max_entries_per_day`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Episode Release Pct" desc="Score percentile a traded symbol must fall below before it may fire again. Without this hysteresis a ranked system re-enters the same move repeatedly and compounds one wrong read." keyPath={`strategies.${sid}.entry.episode_release_pct`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Episode Release Scans" desc="Consecutive cooled scans required to release the episode." keyPath={`strategies.${sid}.entry.episode_release_scans`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="ND Confidence Floor" desc="Absolute Net Delta at or above which flow counts as a strong reading, recorded as a confidence multiplier on the signal. 0 disables. Never affects eligibility." keyPath={`strategies.${sid}.entry.nd_confidence_floor`} config={config!} onPatch={onPatch} type="number" width="sm" />
          </FormSection>
          {entryFiltersSection(sid)}
        </>
      );
    }
    if (sid === "nd_threshold") {
      return (
        <>
          <FormSection title="ENTRY THRESHOLDS (crossing)">
            <InputField label="Bullish ND Threshold" desc="Contracts. Enter a CE the moment a stock's Net Delta CROSSES above this level (prev ND < this AND current ND ≥ this). 2000000 = +20 lakh." keyPath={`strategies.${sid}.entry.bullish_nd_threshold`} config={config!} onPatch={onPatch} type="number" />
            <InputField label="Bearish ND Threshold" desc="Contracts. Enter a PE the moment ND CROSSES below this level (prev ND > this AND current ND ≤ this). -2000000 = −20 lakh." keyPath={`strategies.${sid}.entry.bearish_nd_threshold`} config={config!} onPatch={onPatch} type="number" />
          </FormSection>
          <FormSection title="SELECTION (when many cross at once)">
            <InputField label="Max Bullish Stocks" desc="Concurrent CE cap. When several stocks cross above at once, only the strongest (highest ND) are taken, up to this many." keyPath={`strategies.${sid}.entry.max_bullish_stocks`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <InputField label="Max Bearish Stocks" desc="Concurrent PE cap. When several cross below at once, only the strongest (most negative ND) are taken, up to this many." keyPath={`strategies.${sid}.entry.max_bearish_stocks`} config={config!} onPatch={onPatch} type="number" width="sm" />
            <SwitchField label="Allow Re-entry" desc="Allow a stock to be traded again on a FRESH crossover after its previous position closed. Off = one trade per stock per session. (Only one position per stock is ever open, either way.)" keyPath={`strategies.${sid}.entry.allow_reentry`} config={config!} onPatch={onPatch} />
            <SwitchField label="Exit on Threshold" desc="Exit immediately when ND crosses back past the entry threshold — CE when ND falls below the Bullish threshold, PE when ND rises above the Bearish threshold. SL / target / time / EOD still apply on top." keyPath={`strategies.${sid}.entry.exit_on_threshold`} config={config!} onPatch={onPatch} />
          </FormSection>
          {entryFiltersSection(sid)}
        </>
      );
    }
    return (
      <>
        <FormSection title="OVERTAKE GATES">
          <SwitchField label="Discard Churn Overtakes" desc="Block ping-pong rank-1 re-entries" keyPath="entry_filters.discard_overtakes.enabled" config={config!} onPatch={onPatch} />
          <SwitchField label="Reject Pair Flip" desc="Block A→B immediately after B→A" keyPath="entry_filters.discard_overtakes.reject_pair_flip" config={config!} onPatch={onPatch} />
          <InputField label="Pair Cooldown" desc="Min gap between the same pair triggering" keyPath="entry_filters.discard_overtakes.pair_cooldown_seconds" config={config!} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Symbol Cooldown" desc="Min gap for the same symbol regardless of pair" keyPath="entry_filters.discard_overtakes.symbol_cooldown_seconds" config={config!} onPatch={onPatch} type="number" suffix="sec" />
          <SwitchField label="Change % Threshold" desc="Reject if the stock hasn't moved enough from prev close" keyPath="entry_filters.change_pct_threshold.enabled" config={config!} onPatch={onPatch} />
          <SwitchField label="Premium Range Filter" desc="Reject options with LTP outside the workable range" keyPath="entry_filters.premium.enabled" config={config!} onPatch={onPatch} />
          <InputField label="Min LTP" keyPath="entry_filters.premium.min_ltp" config={config!} onPatch={onPatch} type="number" suffix="INR" />
          <InputField label="Max LTP" keyPath="entry_filters.premium.max_ltp" config={config!} onPatch={onPatch} type="number" suffix="INR" />
        </FormSection>

        <FormSection title="STALE TICK GUARD">
          <SwitchField
            label="Stale Tick Guard"
            desc="Master switch. Blocks entry when the option's live data looks untrustworthy. Entry is always priced at the ASK, never the last-traded price."
            keyPath="entry_filters.stale_tick_guard.enabled" config={config!} onPatch={onPatch} />
          <SwitchField
            label="Require Two-Sided Quote"
            desc="Reject if there is no live bid AND ask. Keep ON — this is the real protection."
            keyPath="entry_filters.stale_tick_guard.require_two_sided_quote" config={config!} onPatch={onPatch} />
          <InputField
            label="Max Spread"
            desc="Reject if (ask − bid) / ask exceeds this. FRACTION, not percent: 0.15 = 15%. The genuine liquidity guard — keep it tight."
            keyPath="entry_filters.stale_tick_guard.max_spread_pct" config={config!} onPatch={onPatch} type="number" width="md" />
          <InputField
            label="Max Trade Age"
            desc="Reject if the option's LAST TRADE is older than this. Thin options (COALINDIA, ONGC) don't print every 30s — too low and they can never enter. 300000 = 5 min."
            keyPath="entry_filters.stale_tick_guard.max_trade_age_ms" config={config!} onPatch={onPatch} type="number" suffix="ms" width="md" />
          <InputField
            label="LTP-vs-Book Tolerance"
            desc="Reject if the last-traded price drifts this far outside the live bid/ask. FRACTION: 0.50 = 50%. Safe to keep loose — you buy at the ask, so a stale LTP cannot affect your fill."
            keyPath="entry_filters.stale_tick_guard.ltp_book_tolerance_pct" config={config!} onPatch={onPatch} type="number" width="md" />
        </FormSection>
        {entryFiltersSection(sid)}
      </>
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
        {/* Category sub-tabs — Entry / Exit / Orders / Config */}
        <div className="tab-bar" style={{ marginBottom: 12 }}>
          {CATEGORIES.map((c) => (
            <button key={c} type="button" className={`tab-btn${subTab === c ? " active" : ""}`} onClick={() => setSubTab(c)}>
              {c}
            </button>
          ))}
        </div>

        {subTab === "Entry" && (
          <>
            {entrySection(sid)}
            {directionSection(sid)}
          </>
        )}
        {subTab === "Exit" && exitSections(sid)}
        {subTab === "Orders" && (
          <>
            {instrumentSection(sid)}
            {sizingSection(sid)}
          </>
        )}
        {subTab === "Config" && (
          <FormSection title="STRATEGY">
            <div style={{ gridColumn: "1 / -1" }} className="text-muted text-xs">
              {String(getNestedValue(config!, `strategies.${sid}.description`) ?? "")}
            </div>
            <SwitchField
              label="Strategy Enabled"
              desc="Master switch for this strategy"
              keyPath={`strategies.${sid}.enabled`}
              config={config!}
              onPatch={onPatch}
            />
            <SelectField
              label="Trading Mode"
              desc="Per-strategy: Paper simulates fills locally; Live places real broker orders. Independent of the other strategies."
              keyPath={`strategies.${sid}.trading_mode.mode`}
              config={config!}
              onPatch={onPatch}
              options={["paper", "live"]}
            />
          </FormSection>
        )}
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
