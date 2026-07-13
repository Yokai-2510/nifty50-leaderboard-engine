import { useEffect, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import type { ControlResult, PositionRecord } from "../types";
import { tradingViewUrl, isContractLink } from "../tradingview";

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

/* ── Closed Position Detail Panel ────────────────────────────── */
type DetailCategory = "position" | "entry" | "exit" | "stats" | "signal" | "advanced";

const DETAIL_TABS: { id: DetailCategory; label: string }[] = [
  { id: "position", label: "Position" },
  { id: "entry", label: "Entry" },
  { id: "exit", label: "Exit" },
  { id: "stats", label: "Stats" },
  { id: "signal", label: "Signal & Direction" },
  { id: "advanced", label: "Advanced" },
];

export function DetailPanel({ pos }: { pos: PositionRecord }) {
  const [cat, setCat] = useState<DetailCategory>("position");

  function getFields(): Record<string, unknown> {
    switch (cat) {
      case "position":
        return pos.position_details ?? {};
      case "entry": {
        // Entry amount = actual capital deployed (fill price × quantity).
        const ed  = pos.entry_details ?? {};
        const qty = Number(pos.instrument_details?.quantity ?? 0);
        const px  = Number(ed.filled_price ?? 0);
        return {
          ...ed,
          quantity:     qty || "-",
          entry_amount: px > 0 && qty > 0 ? formatRupee(px * qty) : "-",
        };
      }
      case "exit": {
        // Exit amount = proceeds received (fill price × quantity).
        const xd  = pos.exit_details ?? {};
        const ed  = pos.entry_details ?? {};
        const qty = Number(pos.instrument_details?.quantity ?? 0);
        const xpx = Number(xd.filled_price ?? 0);
        const epx = Number(ed.filled_price ?? 0);
        return {
          ...xd,
          quantity:     qty || "-",
          exit_amount:  xpx > 0 && qty > 0 ? formatRupee(xpx * qty) : "-",
          entry_amount: epx > 0 && qty > 0 ? formatRupee(epx * qty) : "-",
          net_amount:   xpx > 0 && epx > 0 && qty > 0 ? formatRupee((xpx - epx) * qty) : "-",
        };
      }
      case "stats":
        return pos.position_stats ?? {};
      case "signal": {
        const sig = (pos as Record<string, unknown>).signal_details as Record<string, unknown> | undefined;
        const pd = pos.position_details ?? {};
        const fields: Record<string, unknown> = {
          category:        pd.category ?? "-",
          direction:       pd.direction ?? "-",
          direction_mode:  sig?.direction_mode ?? "-",
          direction_raw:   sig?.direction_raw ?? "-",
          is_bootstrap:    sig?.is_bootstrap ?? false,
        };
        const ot = sig?.overtake_event as Record<string, unknown> | undefined;
        if (ot && Object.keys(ot).length > 0) {
          fields["overtake_old_rank"]     = ot.old_rank ?? "-";
          fields["overtake_new_rank"]     = ot.new_rank ?? 1;
          fields["overtake_change_pct"]   = ot.change_pct != null ? `${Number(ot.change_pct).toFixed(2)}%` : "-";
          fields["overtake_displaced"]    = ot.previous_rank_1 ?? "-";
        }
        return fields;
      }
      case "advanced": {
        const known = new Set(["position_details", "instrument_details", "entry_details", "exit_details", "position_stats", "signal_details"]);
        const extra: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(pos)) {
          if (!known.has(k)) extra[k] = v;
        }
        if (pos.instrument_details) extra["instrument_details"] = pos.instrument_details;
        return extra;
      }
      default:
        return {};
    }
  }

  const fields = getFields();
  const entries = Object.entries(fields);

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
      {entries.length === 0 ? (
        <span className="text-muted text-sm">No data available</span>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: "6px 24px" }}>
          {entries.map(([key, value]) => (
            <div key={key} style={{ display: "flex", justifyContent: "space-between", padding: "3px 0", borderBottom: "1px solid var(--border)" }}>
              <span className="text-muted text-xs" style={{ marginRight: 12 }}>{key.replace(/_/g, " ")}</span>
              <span className="text-xs" style={{ fontFamily: "var(--font-mono)", fontWeight: 600, textAlign: "right", wordBreak: "break-all" }}>
                {value === null || value === undefined ? "-" : typeof value === "object" ? JSON.stringify(value) : String(value)}
              </span>
            </div>
          ))}
        </div>
      )}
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
  volume_overtake: "Volume OT",
  nd_threshold: "ND Threshold",
};

function strategyLabel(id: string | undefined): string {
  if (!id) return "—";
  return STRATEGY_LABELS[id] ?? id.replace(/_/g, " ").replace(/\w/g, (c) => c.toUpperCase());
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
                  <th>Symbol</th>
                  <th>Strategy</th>
                  <th>Type</th>
                  <th>Strike</th>
                  <th>Entry</th>
                  <th>LTP</th>
                  <th>Qty</th>
                  <th>Entry Amt</th>
                  <th>Current Amt</th>
                  <th>PnL %</th>
                  <th>P&amp;L</th>
                  <th>Entry Time</th>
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
                  active.map((pos, idx) => {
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
                  <th>Mode</th>
                  <th>Symbol</th>
                  <th>Strategy</th>
                  <th>Type</th>
                  <th>Strike</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>Qty</th>
                  <th>Entry Amt</th>
                  <th>Exit Amt</th>
                  <th>PnL %</th>
                  <th>P&amp;L</th>
                  <th>Trigger</th>
                  <th>Entry Time</th>
                  <th>Exit Time</th>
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
                  closed.map((pos, idx) => {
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
