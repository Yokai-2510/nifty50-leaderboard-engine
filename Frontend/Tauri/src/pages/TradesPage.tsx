import { useState, useEffect } from "react";
import type { ControlResult, PositionRecord } from "../types";

/* ── Position Detail Modal ─────────────────────────────────────── */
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
        <pre className="modal-body">{JSON.stringify(pos, null, 2)}</pre>
      </div>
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

function formatHoldTime(seconds: number | undefined): string {
  if (seconds === undefined || seconds === null || !Number.isFinite(seconds)) return "-";
  const totalSeconds = Math.round(Math.abs(seconds));
  const minutes = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  if (minutes === 0) return `${secs}s`;
  return `${minutes}m ${secs}s`;
}

function computeHoldSeconds(pos: PositionRecord): number | undefined {
  const entryTime = pos.entry_details?.fill_time_ist;
  const exitTime = pos.exit_details?.fill_time_ist;
  if (!entryTime || !exitTime) return undefined;
  try {
    const entryMs = new Date(entryTime).getTime();
    const exitMs = new Date(exitTime).getTime();
    if (Number.isNaN(entryMs) || Number.isNaN(exitMs)) return undefined;
    return (exitMs - entryMs) / 1000;
  } catch {
    return undefined;
  }
}

export function TradesPage({ active, closed, onExit }: TradesPageProps) {
  const [tab, setTab] = useState<"active" | "closed">("active");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [detailPos, setDetailPos] = useState<PositionRecord | null>(null);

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

      {/* ── Active Tab (table style with column headers) ─────── */}
      {tab === "active" ? (
        <section className="panel">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Type</th>
                  <th>Strike</th>
                  <th>Entry</th>
                  <th>LTP</th>
                  <th>Lots</th>
                  <th>PnL %</th>
                  <th style={{ textAlign: "center" }}>Action</th>
                  <th style={{ width: 32 }}></th>
                </tr>
              </thead>
              <tbody>
                {active.length === 0 ? (
                  <tr>
                    <td colSpan={8} style={{ textAlign: "center", padding: "40px 16px" }}>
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

                    return (
                      <tr key={id}>
                        <td style={{ fontWeight: 600 }}>{instrument.symbol ?? instrument.trading_symbol ?? "-"}</td>
                        <td>
                          <span className={`badge ${instrument.option_type === "CE" ? "green" : "red"}`}>
                            {instrument.option_type ?? "-"}
                          </span>
                        </td>
                        <td>{instrument.strike ?? "-"}</td>
                        <td>{formatRupee(entry.filled_price ?? 0)}</td>
                        <td>{formatRupee(stats.current_ltp ?? 0)}</td>
                        <td>{instrument.quantity ?? "-"}</td>
                        <td className={pnlPct >= 0 ? "text-success" : "text-danger"} style={{ fontWeight: 700 }}>
                          {formatPnlPct(pnlPct)}
                        </td>
                        <td style={{ textAlign: "center" }}>
                          <button
                            type="button"
                            className="btn danger sm"
                            disabled={busyId !== null}
                            onClick={() => void triggerExit(id)}
                          >
                            {busyId === id ? "..." : "Exit"}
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

      {/* ── Closed Tab ─────────────────────────────────────────── */}
      {tab === "closed" ? (
        <section className="panel">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Mode</th>
                  <th>Symbol</th>
                  <th>Type</th>
                  <th>Strike</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>PnL %</th>
                  <th>Trigger</th>
                  <th>Hold Time</th>
                  <th style={{ width: 32 }}></th>
                </tr>
              </thead>
              <tbody>
                {closed.length === 0 ? (
                  <tr>
                    <td colSpan={9} style={{ textAlign: "center", padding: "32px 16px" }}>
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
                    const holdSecs = computeHoldSeconds(pos);

                    return (
                      <tr key={id}>
                        <td><span className="badge yellow">{(meta.mode ?? "paper").toUpperCase()}</span></td>
                        <td>{instrument.symbol ?? instrument.trading_symbol ?? "-"}</td>
                        <td><span className={`badge ${instrument.option_type === "CE" ? "green" : "red"}`}>{instrument.option_type ?? "-"}</span></td>
                        <td>{instrument.strike ?? "-"}</td>
                        <td>{formatRupee(entry.filled_price ?? 0)}</td>
                        <td>{formatRupee(exit.filled_price ?? 0)}</td>
                        <td className={pnlPct >= 0 ? "text-success" : "text-danger"}>{formatPnlPct(pnlPct)}</td>
                        <td>{exit.trigger ?? "-"}</td>
                        <td>{formatHoldTime(holdSecs)}</td>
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
    </div>
  );
}
