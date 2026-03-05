import { useState } from "react";
import { StatCard } from "../components/StatCard";
import type { BackendStatus, ControlResult, PositionRecord } from "../types";

interface DashboardPageProps {
  status: BackendStatus | null;
  activePositions: PositionRecord[];
  closedPositions: PositionRecord[];
  onRefresh: () => Promise<void>;
  onControl: (action: "start" | "stop" | "exitAll") => Promise<ControlResult>;
}

export function DashboardPage({
  status,
  activePositions,
  closedPositions,
  onRefresh,
  onControl,
}: DashboardPageProps) {
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "start" | "stop" | "exitAll">(null);

  async function trigger(action: "start" | "stop" | "exitAll") {
    setBusy(action);
    const res = await onControl(action);
    setActionMessage(res.message || (res.ok ? "Action completed" : "Action failed"));
    setBusy(null);
  }

  return (
    <div className="page-stack">
      <section className="hero">
        <div>
          <h2>Market Runtime</h2>
          <p>GUI stays active all day. Trading logic follows schedule and manual controls.</p>
        </div>
        <div className="row-actions">
          <button type="button" className="btn ghost" onClick={() => void onRefresh()}>
            Refresh
          </button>
          <button
            type="button"
            className="btn success"
            onClick={() => void trigger("start")}
            disabled={busy !== null}
          >
            {busy === "start" ? "Starting..." : "Start / Resume"}
          </button>
          <button
            type="button"
            className="btn warn"
            onClick={() => void trigger("stop")}
            disabled={busy !== null}
          >
            {busy === "stop" ? "Pausing..." : "Pause"}
          </button>
          <button
            type="button"
            className="btn danger"
            onClick={() => void trigger("exitAll")}
            disabled={busy !== null}
          >
            {busy === "exitAll" ? "Exiting..." : "Exit All"}
          </button>
        </div>
      </section>

      {actionMessage ? <section className="toast">{actionMessage}</section> : null}

      <section className="card-grid">
        <StatCard
          title="System Running"
          value={status?.is_running ? "Yes" : "No"}
          tone={status?.is_running ? "good" : "warn"}
        />
        <StatCard
          title="Trading Active"
          value={status?.trading_active ? "Yes" : "No"}
          hint={status?.manual_pause ? "Manual pause enabled" : "Schedule controlled"}
          tone={status?.trading_active ? "good" : "warn"}
        />
        <StatCard title="Market Status" value={status?.market_status ?? "Unknown"} />
        <StatCard title="Mode" value={status?.mode ?? "paper"} />
        <StatCard title="Active Positions" value={status?.active_positions ?? activePositions.length} />
        <StatCard title="Closed Positions" value={status?.closed_positions ?? closedPositions.length} />
        <StatCard
          title="Signals"
          value={status?.metrics?.total_signals_generated ?? 0}
          hint={`Rejected: ${status?.metrics?.total_signals_rejected ?? 0}`}
        />
        <StatCard
          title="Paper Net PnL"
          value={formatMoney(status?.paper_capital?.total_pnl_net ?? 0)}
          tone={(status?.paper_capital?.total_pnl_net ?? 0) >= 0 ? "good" : "danger"}
        />
      </section>

      <section className="panel">
        <div className="panel-head">
          <h3>Live Active Positions</h3>
          <span>{activePositions.length} rows</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Symbol</th>
                <th>Direction</th>
                <th>Qty</th>
                <th>LTP</th>
                <th>PnL</th>
              </tr>
            </thead>
            <tbody>
              {activePositions.slice(0, 14).map((pos, idx) => {
                const meta = pos.position_details ?? {};
                const instrument = pos.instrument_details ?? {};
                const stats = pos.position_stats ?? {};
                return (
                  <tr key={String(meta.id ?? `active-${idx}`)}>
                    <td>{String(meta.id ?? "-")}</td>
                    <td>{String(instrument.symbol ?? instrument.trading_symbol ?? "-")}</td>
                    <td>{String(meta.direction ?? "-")}</td>
                    <td>{String(instrument.quantity ?? "-")}</td>
                    <td>{formatMoney(stats.current_ltp ?? 0)}</td>
                    <td className={(stats.pnl ?? 0) >= 0 ? "good-text" : "danger-text"}>
                      {formatMoney(stats.pnl ?? stats.final_pnl ?? 0)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function formatMoney(value: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(Number.isFinite(value) ? value : 0);
}
