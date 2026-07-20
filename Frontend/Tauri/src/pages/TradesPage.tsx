import { useEffect, useState, type ReactNode } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import type { ControlResult, PositionRecord } from "../types";
import { tradingViewUrl, isContractLink } from "../tradingview";
import { useSort, SortTh } from "../sorting";

/* ── Candlestick glyph (inherits currentColor, crisp at any size) ── */
function CandlestickIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <g stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
        <line x1="5" y1="1.5" x2="5" y2="14.5" />
        <line x1="11" y1="3" x2="11" y2="13" />
      </g>
      <rect x="3" y="4.5" width="4" height="6.5" rx="1" fill="currentColor" />
      <rect x="9" y="6.5" width="4" height="4.5" rx="1" fill="currentColor" />
    </svg>
  );
}

/* ── Symbol cell + TradingView chart button ──────────────────── */
export function SymbolCell({ pos }: { pos: PositionRecord }) {
  const inst = (pos.instrument_details ?? {}) as Record<string, unknown>;
  const label = String(inst.symbol ?? inst.trading_symbol ?? "-");
  const url = tradingViewUrl(inst);
  const exact = isContractLink(inst);
  const contract = String(inst.trading_symbol ?? label);

  return (
    <span className="symbol-cell">
      <span className="sym">{label}</span>
      {url ? (
        <a
          className={`tv-btn${exact ? "" : " approx"}`}
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open ${contract} chart on TradingView`}
          title={exact
            ? `View ${contract} on TradingView`
            : `Exact contract unavailable — opens ${label} (underlying) on TradingView`}
          onClick={(e) => e.stopPropagation()}
        >
          <CandlestickIcon />
        </a>
      ) : null}
    </span>
  );
}

/* ── Position Detail Modal (active trades — tab-based) ─────── */
function PositionDetailModal({ pos, onClose }: { pos: PositionRecord; onClose: () => void }) {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <span style={{ fontWeight: 700, fontSize: 14 }}>
            {(pos.instrument_details?.symbol ?? "Position")} — Full Details
          </span>
          <button type="button" className="btn ghost sm" onClick={onClose}>✕</button>
        </div>
        <div style={{ padding: "8px 0" }}>
          <DetailPanel pos={pos} />
        </div>
      </div>
    </div>
  );
}

/* ── Position Detail Panel ────────────────────────────────────── */
type DetailCategory = "performance" | "entry" | "exit" | "direction" | "risk" | "raw";

const DETAIL_TABS: { id: DetailCategory; label: string }[] = [
  { id: "performance", label: "Performance" },
  { id: "entry", label: "Entry" },
  { id: "exit", label: "Exit" },
  { id: "direction", label: "Signal & Direction" },
  { id: "risk", label: "Risk & Position" },
  { id: "raw", label: "Raw" },
];

const STRATEGY_NAMES: Record<string, string> = {
  bootstrap: "Bootstrap",
  leaderboard_overtake: "Leaderboard Overtake",
  volume_overtake: "Volume Overtake",
  nd_threshold: "ND Threshold",
  triad: "TRIAD",
  odc: "ODC",
};

const DIRECTION_MODE_NAMES: Record<string, string> = {
  gap_direction: "Gap Direction",
  post_settlement_bias: "Post-Settlement Bias",
  strike_imbalance: "Strike Imbalance",
  nd_direction: "Opening Flow (ND)",
  opening_flow: "Opening Flow (ND)",
  fr_side: "Flow Ratio",
  nd_threshold_cross: "ND Threshold Crossing",
  triad_confirm: "TRIAD Confirm (all six signs)",
  triad_trap: "TRIAD Trap (crowd capitulation)",
  odc_votes: "ODC (three-vote unanimity)",
  basic: "Category (Basic)",
};

/* — formatting helpers — */
const dash = (v: unknown) => v === null || v === undefined || v === "" || v === "None" ? "—" : String(v);

function fmtClock(ist: unknown): string {
  // "2026-07-14T09:17:27.784+05:30" -> "09:17:27.784"
  const s = String(ist ?? "");
  const m = s.match(/T(\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?)/);
  return m ? m[1] : dash(ist);
}

function fmtDur(sec: unknown): string {
  const s = Number(sec ?? 0);
  if (!Number.isFinite(s) || s <= 0) return "—";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = Math.floor(s % 60);
  if (h > 0) return `${h}h ${m}m ${r}s`;
  if (m > 0) return `${m}m ${r}s`;
  return `${r}s`;
}

function fmtMs(ms: unknown): string {
  const v = Number(ms);
  if (!Number.isFinite(v)) return "—";
  if (v < 1) return "<1 ms";
  if (v < 1000) return `${v.toFixed(0)} ms`;
  return `${(v / 1000).toFixed(2)} s`;
}

function fmtFlow(v: unknown): string {
  // Flow metrics (ND/DV/DA) read best in lakhs.
  const n = Number(v);
  if (!Number.isFinite(n)) return dash(v);
  if (Math.abs(n) >= 100000) return `${n >= 0 ? "+" : "−"}${(Math.abs(n) / 100000).toFixed(2)}L`;
  return `${n >= 0 ? "+" : "−"}${Math.abs(n).toLocaleString("en-IN")}`;
}

const yesNo = (v: unknown) => v === true ? "Yes" : v === false ? "No" : dash(v);

/* — layout atoms — */
function KV({ label, value, cls }: { label: string; value: ReactNode; cls?: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 12, padding: "4px 0", borderBottom: "1px solid var(--border)" }}>
      <span className="text-muted text-xs" style={{ whiteSpace: "nowrap" }}>{label}</span>
      <span className={`text-xs ${cls ?? ""}`} style={{ fontFamily: "var(--font-mono)", fontWeight: 600, textAlign: "right" }}>{value}</span>
    </div>
  );
}

function Sec({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div style={{ marginBottom: 14 }}>
      <div className="text-muted" style={{ fontSize: 10, fontWeight: 700, letterSpacing: "0.08em", textTransform: "uppercase", marginBottom: 4 }}>{title}</div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(250px, 1fr))", gap: "0 28px" }}>{children}</div>
    </div>
  );
}

/* Sections render only rows whose data actually exists — a historical CSV
   record shows a compact panel instead of a wall of dashes and ₹0.00. */

export function DetailPanel({ pos }: { pos: PositionRecord }) {
  const [cat, setCat] = useState<DetailCategory>("performance");

  const rec  = pos as Record<string, any>;
  const pd   = rec.position_details ?? {};
  const inst = rec.instrument_details ?? {};
  const ed   = rec.entry_details ?? {};
  const xd   = rec.exit_details ?? {};
  const st   = rec.position_stats ?? {};
  const adv  = rec.advanced_details ?? {};
  const lat  = adv.latency ?? {};
  const bias = adv.bias_calculation ?? {};
  const ot   = adv.overtake_event ?? rec.signal_details?.overtake_event ?? {};
  const ohlc = st.holding_ohlc ?? {};

  const isOpen  = pd.status === "ACTIVE";
  const qty     = Number(inst.quantity ?? 0);
  const entryPx = Number(ed.filled_price ?? 0);
  const exitPx  = isOpen ? Number(st.current_ltp ?? 0) : Number(xd.filled_price ?? 0);
  const peak    = Number(st.peak_price ?? 0);
  const low     = Number(st.lowest_price ?? 0);
  const pnl     = Number(st.final_pnl ?? st.pnl ?? 0);
  const pnlPct  = Number(st.final_pnl_pct ?? st.pnl_pct ?? 0);
  const mfePct  = Number(st.max_favorable_move ?? 0);
  const maePct  = Number(st.max_adverse_move ?? 0);
  const cls     = (v: number) => (v >= 0 ? "text-success" : "text-danger");
  const sid     = String(pd.strategy_id ?? "");
  const modeKey = String(adv.direction_mode ?? bias.mode ?? "");

  function body(): ReactNode {
    switch (cat) {
      case "performance": {
        // Capture ratio: how much of the best excursion was actually kept.
        const capture = mfePct > 0 ? Math.max(0, Math.min(150, (pnlPct / mfePct) * 100)) : null;
        const realistic = st.final_pnl_realistic ?? st.pnl_realistic;
        const hasPeak = peak > 0 && entryPx > 0;
        const hasLow  = low > 0 && entryPx > 0;
        const hasExcursion = hasPeak || hasLow || mfePct !== 0 || maePct !== 0;
        return (
          <>
            <Sec title="Result">
              <KV label={isOpen ? "Live P&L" : "Net P&L"} value={`${formatRupee(pnl)}   (${formatPnlPct(pnlPct)})`} cls={cls(pnl)} />
              {realistic != null ? <KV label="P&L After Charges" value={formatRupee(Number(realistic))} cls={cls(Number(realistic))} /> : null}
              {Number(st.charges_simulated ?? 0) > 0 ? <KV label="Charges (simulated)" value={formatRupee(Number(st.charges_simulated))} /> : null}
              {hasExcursion ? <KV label="Max Favorable (MFE)" value={`+${mfePct.toFixed(2)}%${hasPeak ? `   ${formatRupee((peak - entryPx) * qty)}` : ""}`} cls="text-success" /> : null}
              {hasExcursion ? <KV label="Max Adverse (MAE)" value={`${maePct.toFixed(2)}%${hasLow ? `   ${formatRupee((low - entryPx) * qty)}` : ""}`} cls="text-danger" /> : null}
              {capture !== null ? <KV label="Capture of Best Move" value={`${capture.toFixed(0)}%`} /> : null}
            </Sec>
            <Sec title="Premium Journey">
              {entryPx > 0 ? <KV label="Entry" value={`${formatRupee(entryPx)} @ ${fmtClock(ed.fill_time_ist)}`} /> : null}
              {hasPeak ? <KV label="Peak (best)" value={`${formatRupee(peak)} @ ${fmtClock(ohlc.high_time_ist)}`} cls="text-success" /> : null}
              {hasLow ? <KV label="Low (worst)" value={`${formatRupee(low)} @ ${fmtClock(ohlc.low_time_ist)}`} cls="text-danger" /> : null}
              {exitPx > 0 ? <KV label={isOpen ? "Last (live)" : "Exit"} value={`${formatRupee(exitPx)}${!isOpen && fmtClock(xd.fill_time_ist) !== "—" ? ` @ ${fmtClock(xd.fill_time_ist)}` : ""}`} /> : null}
            </Sec>
            <Sec title="Money & Time">
              {entryPx > 0 ? <KV label="Entry Amount" value={formatRupee(entryPx * qty)} /> : null}
              {exitPx > 0 ? <KV label={isOpen ? "Current Amount" : "Exit Amount"} value={formatRupee(exitPx * qty)} /> : null}
              {Number(st.holding_time_seconds ?? 0) > 0 ? <KV label="Holding Time" value={fmtDur(st.holding_time_seconds)} /> : null}
              {Number(st.price_updates_count ?? 0) > 0 ? <KV label="Ticks Observed" value={Number(st.price_updates_count).toLocaleString("en-IN")} /> : null}
            </Sec>
          </>
        );
      }

      case "entry": {
        const slip = entryPx > 0 && Number(ed.signal_price ?? 0) > 0 ? entryPx - Number(ed.signal_price) : null;
        return (
          <>
            <Sec title="Prices">
              {Number(ed.signal_price ?? 0) > 0 ? <KV label="Signal Price" value={formatRupee(Number(ed.signal_price))} /> : null}
              {Number(ed.order_price ?? 0) > 0 ? <KV label="Order Price (limit)" value={formatRupee(Number(ed.order_price))} /> : null}
              <KV label="Filled Price" value={formatRupee(entryPx)} />
              {slip !== null ? <KV label="Slippage vs Signal" value={`${slip >= 0 ? "+" : ""}${slip.toFixed(2)} (${((slip / Number(ed.signal_price)) * 100).toFixed(2)}%)`} cls={slip > 0 ? "text-danger" : "text-success"} /> : null}
              {Number(ed.spot_price ?? 0) > 0 ? <KV label="Spot at Entry" value={formatRupee(Number(ed.spot_price))} /> : null}
            </Sec>
            <Sec title="Size">
              <KV label="Quantity" value={Number(inst.lots ?? 0) > 0 && Number(inst.lot_size ?? 0) > 0 ? `${qty}  (${inst.lots} lot × ${inst.lot_size})` : String(qty)} />
              {entryPx > 0 ? <KV label="Capital Deployed" value={formatRupee(entryPx * qty)} /> : null}
            </Sec>
            <Sec title="Timeline">
              {fmtClock(ed.signal_time_ist) !== "—" ? <KV label="Signal" value={fmtClock(ed.signal_time_ist)} /> : null}
              {fmtClock(ed.fill_time_ist) !== "—" ? <KV label="Fill" value={fmtClock(ed.fill_time_ist)} /> : null}
              {lat.signal_to_fill_ms != null ? <KV label="Signal → Fill" value={fmtMs(lat.signal_to_fill_ms)} /> : null}
            </Sec>
            <Sec title="Order">
              {ed.status ? <KV label="Status" value={dash(ed.status)} cls={ed.status === "FILLED" ? "text-success" : "text-danger"} /> : null}
              {ed.broker_confirmed != null ? <KV label="Broker Confirmed" value={yesNo(ed.broker_confirmed)} /> : null}
              {ed.order_id ? <KV label="Order ID" value={String(ed.order_id)} /> : null}
              {ed.rejection_reason && ed.rejection_reason !== "None" ? <KV label="Rejection" value={String(ed.rejection_reason)} cls="text-danger" /> : null}
            </Sec>
          </>
        );
      }

      case "exit": {
        if (isOpen) return <span className="text-muted text-sm">Position is still open — no exit yet.</span>;
        const trigPx = Number(xd.trigger_price ?? 0);
        const slip = exitPx > 0 && trigPx > 0 ? exitPx - trigPx : null;
        return (
          <>
            <Sec title="Trigger">
              <KV label="Trigger" value={<span className="badge yellow" style={{ fontSize: 10 }}>{dash(xd.trigger)}</span>} />
              {trigPx > 0 ? <KV label="Trigger Price" value={formatRupee(trigPx)} /> : null}
              {fmtClock(xd.trigger_time_ist) !== "—" ? <KV label="Trigger Time" value={fmtClock(xd.trigger_time_ist)} /> : null}
            </Sec>
            <Sec title="Prices">
              {Number(xd.order_price ?? 0) > 0 ? <KV label="Order Price (limit)" value={formatRupee(Number(xd.order_price))} /> : null}
              <KV label="Filled Price" value={formatRupee(exitPx)} />
              {slip !== null ? <KV label="Slippage vs Trigger" value={`${slip >= 0 ? "+" : ""}${slip.toFixed(2)}`} cls={slip < 0 ? "text-danger" : "text-success"} /> : null}
              {exitPx > 0 ? <KV label="Proceeds" value={formatRupee(exitPx * qty)} /> : null}
            </Sec>
            <Sec title="Timeline">
              {fmtClock(xd.fill_time_ist) !== "—" ? <KV label="Fill" value={fmtClock(xd.fill_time_ist)} /> : null}
              {lat.trigger_to_exit_fill_ms != null ? <KV label="Trigger → Fill" value={fmtMs(lat.trigger_to_exit_fill_ms)} /> : null}
            </Sec>
            <Sec title="Order">
              {xd.status ? <KV label="Status" value={dash(xd.status)} cls={xd.status === "FILLED" ? "text-success" : "text-danger"} /> : null}
              {xd.broker_confirmed != null ? <KV label="Broker Confirmed" value={yesNo(xd.broker_confirmed)} /> : null}
              {xd.order_id ? <KV label="Order ID" value={String(xd.order_id)} /> : null}
              {Number(xd.retry_count ?? 0) > 0 ? <KV label="Retries" value={String(xd.retry_count)} /> : null}
              {xd.manual_source ? <KV label="Manual Source" value={String(xd.manual_source)} /> : null}
            </Sec>
          </>
        );
      }

      case "direction": {
        const header = (
          <Sec title="Decision">
            <KV label="Strategy" value={STRATEGY_NAMES[sid] ?? dash(sid)} />
            <KV label="Category" value={dash(pd.category)} />
            <KV label="Direction" value={dash(pd.direction)} cls={pd.direction === "BULLISH" ? "text-success" : pd.direction === "BEARISH" ? "text-danger" : ""} />
            <KV label="Method" value={DIRECTION_MODE_NAMES[modeKey] ?? dash(modeKey)} />
          </Sec>
        );
        if (sid === "nd_threshold") {
          const ndv = bias.nd ?? ot.nd;
          const thr = bias.threshold ?? ot.threshold;
          const dvv = bias.dv ?? ot.dv;
          const dav = bias.da ?? ot.da;
          const hasAny = ndv != null || dvv != null || dav != null;
          return (
            <>
              {header}
              {hasAny ? (
                <Sec title="ND Crossing">
                  {ndv != null ? <KV label="Net Delta at Cross" value={fmtFlow(ndv)} /> : null}
                  {thr != null ? <KV label="Threshold" value={fmtFlow(thr)} /> : null}
                  {(bias.side ?? ot.side) ? <KV label="Side Taken" value={dash(bias.side ?? ot.side)} /> : null}
                  {dvv != null ? <KV label="Velocity (DV) at Signal" value={fmtFlow(dvv)} cls={Number(dvv) >= 0 ? "text-success" : "text-danger"} /> : null}
                  {dav != null ? <KV label="Acceleration (DA) at Signal" value={fmtFlow(dav)} cls={Number(dav) >= 0 ? "text-success" : "text-danger"} /> : null}
                  {dav != null ? <KV label="Flow State at Entry" value={Number(dav) >= 0 ? "building" : "decaying ⚠"} cls={Number(dav) >= 0 ? "text-success" : "text-danger"} /> : null}
                </Sec>
              ) : <span className="text-muted text-xs">Signal metrics were not recorded for this position.</span>}
            </>
          );
        }
        if (sid === "leaderboard_overtake" || sid === "volume_overtake") {
          return (
            <>
              {header}
              <Sec title="Overtake Event">
                <KV label="Rank Move" value={`${dash(ot.old_rank)} → ${dash(ot.new_rank ?? 1)}`} />
                <KV label="Displaced" value={dash(ot.previous_rank_1)} />
                <KV label="Change %" value={ot.change_pct != null ? `${Number(ot.change_pct).toFixed(2)}%` : "—"} />
                {ot.nd != null ? <KV label="Net Delta" value={fmtFlow(ot.nd)} /> : null}
                {ot.dv != null ? <KV label="Velocity (DV)" value={fmtFlow(ot.dv)} /> : null}
                {ot.ratio != null ? <KV label="Flow Ratio" value={Number(ot.ratio).toFixed(2)} /> : null}
              </Sec>
            </>
          );
        }
        // bootstrap + fallback: render whatever the bias calculation recorded, with formatting.
        const skip = new Set(["mode", "side"]);
        return (
          <>
            {header}
            {Object.keys(bias).length > 0 ? (
              <Sec title="Bias Calculation">
                {Object.entries(bias).filter(([k]) => !skip.has(k)).map(([k, v]) => (
                  <KV key={k} label={k.replace(/_/g, " ")}
                    value={typeof v === "number" ? (Math.abs(v) >= 100000 ? fmtFlow(v) : Number(v).toLocaleString("en-IN", { maximumFractionDigits: 4 })) : typeof v === "object" ? JSON.stringify(v) : dash(v)} />
                ))}
              </Sec>
            ) : <span className="text-muted text-sm">No bias data recorded.</span>}
          </>
        );
      }

      case "risk": {
        return (
          <>
            {Number(st.stop_loss_price ?? 0) > 0 || Number(st.target_price ?? 0) > 0 || st.trailing_sl_active || st.trailing_target_active ? (
              <Sec title="Risk Levels">
                {Number(st.stop_loss_price ?? 0) > 0 ? <KV label="Stop Loss" value={formatRupee(Number(st.stop_loss_price))} cls="text-danger" /> : null}
                {Number(st.target_price ?? 0) > 0 ? <KV label="Target" value={formatRupee(Number(st.target_price))} cls="text-success" /> : null}
                {st.trailing_sl_active != null ? <KV label="Trailing SL" value={st.trailing_sl_active ? `active @ ${formatRupee(Number(st.trailing_sl_level ?? 0))} (peak ${formatRupee(Number(st.trailing_sl_peak ?? 0))})` : "inactive"} /> : null}
                {st.trailing_target_active != null ? <KV label="Trailing Target" value={st.trailing_target_active ? `active @ ${formatRupee(Number(st.trailing_target_level ?? 0))}` : "inactive"} /> : null}
              </Sec>
            ) : null}
            <Sec title="Position">
              <KV label="Mode" value={<span className="badge yellow">{String(pd.mode ?? "paper").toUpperCase()}</span>} />
              <KV label="Status" value={dash(pd.status)} />
              {pd.outcome ? <KV label="Outcome" value={dash(pd.outcome)} cls={pd.outcome === "WIN" ? "text-success" : pd.outcome === "LOSS" ? "text-danger" : ""} /> : null}
              {pd.worker_id != null ? <KV label="Worker" value={dash(pd.worker_id)} /> : null}
              {fmtClock(pd.created_at_ist) !== "—" ? <KV label="Created" value={fmtClock(pd.created_at_ist)} /> : null}
              {fmtClock(pd.closed_at_ist) !== "—" ? <KV label="Closed" value={fmtClock(pd.closed_at_ist)} /> : null}
            </Sec>
            <Sec title="Instrument">
              <KV label="Contract" value={dash(inst.trading_symbol)} />
              {inst.instrument_token ? <KV label="Token" value={dash(inst.instrument_token)} /> : null}
              {Number(inst.lot_size ?? 0) > 0 ? <KV label="Lot Size" value={String(inst.lot_size)} /> : null}
              {pd.id ? <KV label="Position ID" value={<span style={{ fontSize: 10 }}>{String(pd.id)}</span>} /> : null}
            </Sec>
          </>
        );
      }

      case "raw":
        return (
          <pre className="text-xs" style={{ maxHeight: 360, overflow: "auto", margin: 0, fontFamily: "var(--font-mono)", whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
            {JSON.stringify(pos, null, 2)}
          </pre>
        );

      default:
        return null;
    }
  }

  return (
    <div style={{ padding: "12px 16px", background: "var(--bg-muted)", borderRadius: 6 }}>
      <div style={{ display: "flex", gap: 4, marginBottom: 12, flexWrap: "wrap" }}>
        {DETAIL_TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`btn sm ${cat === t.id ? "primary" : "ghost"}`}
            onClick={() => setCat(t.id)}
            style={{ fontSize: 11, padding: "4px 10px" }}
          >
            {t.label}
          </button>
        ))}
      </div>
      {body()}
    </div>
  );
}

interface TradesPageProps {
  active: PositionRecord[];
  closed: PositionRecord[];
  onExit: (positionId: string) => Promise<ControlResult>;
}

function formatRupee(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
}

function formatPnlPct(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  const sign = v >= 0 ? "+" : "";
  return `${sign}${v.toFixed(2)}%`;
}

function formatTradeTime(value: string | undefined): string {
  if (!value) return "-";
  const text = String(value);
  const originalMatch = text.match(/T?(\d{2}:\d{2}:\d{2})(\.\d{1,3})?/);
  if (originalMatch) {
    return `${originalMatch[1]}${originalMatch[2] ?? ""}`;
  }
  try {
    const date = new Date(text);
    if (Number.isNaN(date.getTime())) {
      return text;
    }
    const hh = String(date.getHours()).padStart(2, "0");
    const mm = String(date.getMinutes()).padStart(2, "0");
    const ss = String(date.getSeconds()).padStart(2, "0");
    const ms = String(date.getMilliseconds()).padStart(3, "0");
    return `${hh}:${mm}:${ss}.${ms}`;
  } catch {
    return text;
  }
}

function isExitInProgress(pos: PositionRecord): boolean {
  const meta = pos.position_details ?? {};
  const exit = pos.exit_details ?? {};
  const status = String(exit.status ?? "").toUpperCase();
  return meta.status === "ACTIVE" && (
    Boolean(exit.trigger) ||
    ["PENDING", "PLACED", "ORDER_PLACED", "OPEN", "PARTIALLY_FILLED", "FILLED"].includes(status)
  );
}

const STRATEGY_LABELS: Record<string, string> = {
  bootstrap: "Bootstrap",
  leaderboard_overtake: "Leaderboard OT",
  volume_overtake: "Volume OT",   // retired — kept for historical trades
  nd_threshold: "ND Threshold",
  triad: "TRIAD",
  odc: "ODC",
};

// NOTE: the word-boundary below must stay a literal two-char escape. A patch
// script once wrote a real 0x08 byte here, leaving a regex that matched
// nothing, so unmapped ids fell through uncapitalised.
function strategyLabel(id: string | undefined): string {
  if (!id) return "—";
  return STRATEGY_LABELS[id] ?? id.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function TradesPage({ active, closed, onExit }: TradesPageProps) {
  const [tab, setTab] = useState<"active" | "closed">("active");
  const actions = useRuntimeActions();

  // Keep closed positions fresh while this page is open, independent of the
  // global auto-refresh preference — the API can refuse connections in
  // bursts (it shares a process with the live engine), so a page-local
  // retry loop guarantees the data eventually lands and stays.
  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try { await actions.refreshDiskNow(); } catch { /* next tick retries */ }
    };
    void tick();
    const timer = window.setInterval(() => { if (!cancelled) void tick(); }, 4000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [actions]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [detailPos, setDetailPos] = useState<PositionRecord | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  // Column sorting: header click orders by that column (desc → asc → natural).
  const getPosVal = (p: PositionRecord, k: string): unknown => {
    const rec = p as Record<string, any>;
    const i = rec.instrument_details ?? {}, e = rec.entry_details ?? {}, x = rec.exit_details ?? {};
    const st = rec.position_stats ?? {}, m = rec.position_details ?? {};
    switch (k) {
      case "symbol": return i.symbol;
      case "strategy": return m.strategy_id;
      case "type": return i.option_type;
      case "strike": return i.strike;
      case "entry": return e.filled_price;
      case "exit": return x.filled_price;
      case "ltp": return st.current_ltp;
      case "qty": return i.quantity;
      case "entry_amt": return Number(e.filled_price ?? 0) * Number(i.quantity ?? 0);
      case "exit_amt": return Number(x.filled_price ?? 0) * Number(i.quantity ?? 0);
      case "current_amt": return Number(st.current_ltp ?? 0) * Number(i.quantity ?? 0);
      case "pnl_pct": return st.final_pnl_pct ?? st.pnl_pct;
      case "pnl": return st.final_pnl ?? st.pnl;
      case "trigger": return x.trigger;
      case "mode": return m.mode;
      case "entry_time": return e.fill_time_ist;
      case "exit_time": return x.fill_time_ist;
      default: return undefined;
    }
  };
  const activeSort = useSort(active, getPosVal);
  const closedSort = useSort(closed, getPosVal);

  async function triggerExit(positionId: string) {
    setBusyId(positionId);
    setToast(null);
    try {
      const result = await onExit(positionId);
      const ok = result.ok ?? false;
      setToast({ message: result.message || (ok ? "Exit triggered" : "Exit failed"), ok });
    } catch {
      setToast({ message: "Exit request failed", ok: false });
    }
    setBusyId(null);
    setTimeout(() => setToast(null), 4000);
  }

  const CLOSED_COL_COUNT = 16;

  return (
    <div className="page-stack">
      <div className="tab-bar">
        <button type="button" className={`tab-btn ${tab === "active" ? "active" : ""}`} onClick={() => setTab("active")}>
          Active Trades ({active.length})
        </button>
        <button type="button" className={`tab-btn ${tab === "closed" ? "active" : ""}`} onClick={() => setTab("closed")}>
          Closed Trades ({closed.length})
        </button>
      </div>

      {detailPos ? <PositionDetailModal pos={detailPos} onClose={() => setDetailPos(null)} /> : null}
      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      {/* -- Active Tab (table style with column headers) ------- */}
      {tab === "active" ? (
        <section className="panel">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <SortTh id="symbol" sort={activeSort}>Symbol</SortTh>
                  <SortTh id="strategy" sort={activeSort}>Strategy</SortTh>
                  <SortTh id="type" sort={activeSort}>Type</SortTh>
                  <SortTh id="strike" sort={activeSort}>Strike</SortTh>
                  <SortTh id="entry" sort={activeSort}>Entry</SortTh>
                  <SortTh id="ltp" sort={activeSort}>LTP</SortTh>
                  <SortTh id="qty" sort={activeSort}>Qty</SortTh>
                  <SortTh id="entry_amt" sort={activeSort}>Entry Amt</SortTh>
                  <SortTh id="current_amt" sort={activeSort}>Current Amt</SortTh>
                  <SortTh id="pnl_pct" sort={activeSort}>PnL %</SortTh>
                  <SortTh id="pnl" sort={activeSort}>P&amp;L</SortTh>
                  <SortTh id="entry_time" sort={activeSort}>Entry Time</SortTh>
                  <th style={{ textAlign: "center" }}>Action</th>
                  <th style={{ width: 32 }}></th>
                </tr>
              </thead>
              <tbody>
                {active.length === 0 ? (
                  <tr>
                    <td colSpan={14} style={{ textAlign: "center", padding: "40px 16px" }}>
                      <span className="text-muted">No active positions</span>
                    </td>
                  </tr>
                ) : (
                  activeSort.rows.map((pos, idx) => {
                    const meta = pos.position_details ?? {};
                    const instrument = pos.instrument_details ?? {};
                    const entry = pos.entry_details ?? {};
                    const stats = pos.position_stats ?? {};
                    const id = String(meta.id ?? `active-${idx}`);
                    const pnlPct = stats.pnl_pct ?? 0;
                    const exitPending = isExitInProgress(pos);

                    return (
                      <tr key={id}>
                        <td><SymbolCell pos={pos} /></td>
                        <td><span className="badge blue" style={{ fontSize: 10 }}>{strategyLabel(meta.strategy_id)}</span></td>
                        <td>
                          <span className={`badge ${instrument.option_type === "CE" ? "green" : "red"}`}>
                            {instrument.option_type ?? "-"}
                          </span>
                        </td>
                        <td>{instrument.strike ?? "-"}</td>
                        <td>{formatRupee(entry.filled_price ?? 0)}</td>
                        <td>{formatRupee(stats.current_ltp ?? 0)}</td>
                        <td>{instrument.quantity ?? "-"}</td>
                        <td style={{ fontWeight: 600 }}>
                          {formatRupee(Number(entry.filled_price ?? 0) * Number(instrument.quantity ?? 0))}
                        </td>
                        <td>
                          {formatRupee(Number(stats.current_ltp ?? 0) * Number(instrument.quantity ?? 0))}
                        </td>
                        <td className={pnlPct >= 0 ? "text-success" : "text-danger"} style={{ fontWeight: 700 }}>
                          {formatPnlPct(pnlPct)}
                        </td>
                        <td className={(stats.pnl ?? 0) >= 0 ? "text-success" : "text-danger"} style={{ fontWeight: 700 }}>
                          {formatRupee(stats.pnl ?? 0)}
                        </td>
                        <td className="text-mono text-xs">{formatTradeTime(entry.fill_time_ist)}</td>
                        <td style={{ textAlign: "center" }}>
                          <button
                            type="button"
                            className={`btn ${exitPending ? "warning" : "danger"} sm`}
                            disabled={busyId !== null || exitPending}
                            onClick={() => void triggerExit(id)}
                          >
                            {busyId === id ? "..." : exitPending ? "Exiting..." : "Exit"}
                          </button>
                        </td>
                        <td>
                          <button type="button" className="btn ghost mini" title="View details" onClick={() => setDetailPos(pos)}>▶</button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {/* -- Closed Tab ----------------------------------------- */}
      {tab === "closed" ? (
        <section className="panel">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <SortTh id="mode" sort={closedSort}>Mode</SortTh>
                  <SortTh id="symbol" sort={closedSort}>Symbol</SortTh>
                  <SortTh id="strategy" sort={closedSort}>Strategy</SortTh>
                  <SortTh id="type" sort={closedSort}>Type</SortTh>
                  <SortTh id="strike" sort={closedSort}>Strike</SortTh>
                  <SortTh id="entry" sort={closedSort}>Entry</SortTh>
                  <SortTh id="exit" sort={closedSort}>Exit</SortTh>
                  <SortTh id="qty" sort={closedSort}>Qty</SortTh>
                  <SortTh id="entry_amt" sort={closedSort}>Entry Amt</SortTh>
                  <SortTh id="exit_amt" sort={closedSort}>Exit Amt</SortTh>
                  <SortTh id="pnl_pct" sort={closedSort}>PnL %</SortTh>
                  <SortTh id="pnl" sort={closedSort}>P&amp;L</SortTh>
                  <SortTh id="trigger" sort={closedSort}>Trigger</SortTh>
                  <SortTh id="entry_time" sort={closedSort}>Entry Time</SortTh>
                  <SortTh id="exit_time" sort={closedSort}>Exit Time</SortTh>
                  <th style={{ width: 32 }}></th>
                </tr>
              </thead>
              <tbody>
                {closed.length === 0 ? (
                  <tr>
                    <td colSpan={CLOSED_COL_COUNT} style={{ textAlign: "center", padding: "32px 16px" }}>
                      <span className="text-muted">No closed positions</span>
                    </td>
                  </tr>
                ) : (
                  closedSort.rows.map((pos, idx) => {
                    const meta = pos.position_details ?? {};
                    const instrument = pos.instrument_details ?? {};
                    const entry = pos.entry_details ?? {};
                    const exit = pos.exit_details ?? {};
                    const stats = pos.position_stats ?? {};
                    const id = String(meta.id ?? `closed-${idx}`);
                    const pnlPct = stats.final_pnl_pct ?? stats.pnl_pct ?? 0;
                    const isExpanded = expandedId === id;

                    return [
                      <tr key={id} style={{ cursor: "pointer" }}>
                        <td><span className="badge yellow">{(meta.mode ?? "paper").toUpperCase()}</span></td>
                        <td><SymbolCell pos={pos} /></td>
                        <td><span className="badge blue" style={{ fontSize: 10 }}>{strategyLabel(meta.strategy_id)}</span></td>
                        <td><span className={`badge ${instrument.option_type === "CE" ? "green" : "red"}`}>{instrument.option_type ?? "-"}</span></td>
                        <td>{instrument.strike ?? "-"}</td>
                        <td>{formatRupee(entry.filled_price ?? 0)}</td>
                        <td>{formatRupee(exit.filled_price ?? 0)}</td>
                        <td>{instrument.quantity ?? "-"}</td>
                        <td style={{ fontWeight: 600 }}>
                          {formatRupee(Number(entry.filled_price ?? 0) * Number(instrument.quantity ?? 0))}
                        </td>
                        <td style={{ fontWeight: 600 }}>
                          {formatRupee(Number(exit.filled_price ?? 0) * Number(instrument.quantity ?? 0))}
                        </td>
                        <td className={pnlPct >= 0 ? "text-success" : "text-danger"}>{formatPnlPct(pnlPct)}</td>
                        <td className={(stats.final_pnl ?? stats.pnl ?? 0) >= 0 ? "text-success" : "text-danger"} style={{ fontWeight: 700 }}>
                          {formatRupee(stats.final_pnl ?? stats.pnl ?? 0)}
                        </td>
                        <td>{exit.trigger ?? "-"}</td>
                        <td className="text-mono text-xs">{formatTradeTime(entry.fill_time_ist)}</td>
                        <td className="text-mono text-xs">{formatTradeTime(exit.fill_time_ist)}</td>
                        <td>
                          <button
                            type="button"
                            className="btn ghost mini"
                            title={isExpanded ? "Collapse" : "Expand details"}
                            onClick={() => setExpandedId(isExpanded ? null : id)}
                          >
                            {isExpanded ? "▼" : "▶"}
                          </button>
                        </td>
                      </tr>,
                      isExpanded ? (
                        <tr key={`${id}-detail`}>
                          <td colSpan={CLOSED_COL_COUNT} style={{ padding: 0 }}>
                            <DetailPanel pos={pos} />
                          </td>
                        </tr>
                      ) : null,
                    ];
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  );
}
