import { useState } from "react";
import type { ControlResult, PositionRecord } from "../types";

interface TradesPageProps {
  active: PositionRecord[];
  closed: PositionRecord[];
  onExit: (positionId: string) => Promise<ControlResult>;
}

export function TradesPage({ active, closed, onExit }: TradesPageProps) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function triggerExit(positionId: string) {
    setBusyId(positionId);
    const result = await onExit(positionId);
    setMessage(result.message || (result.ok ? "Exit trigger set" : "Exit failed"));
    setBusyId(null);
  }

  return (
    <div className="page-stack">
      {message ? <section className="toast">{message}</section> : null}

      <section className="panel">
        <div className="panel-head">
          <h3>Active Positions</h3>
          <span>{active.length} rows</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Symbol</th>
                <th>Direction</th>
                <th>Qty</th>
                <th>Entry</th>
                <th>LTP</th>
                <th>PnL</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {active.map((row, idx) => {
                const meta = row.position_details ?? {};
                const instrument = row.instrument_details ?? {};
                const entry = row.entry_details ?? {};
                const stats = row.position_stats ?? {};
                const id = String(meta.id ?? `active-${idx}`);
                const pnl = Number(stats.pnl ?? stats.final_pnl ?? 0);
                return (
                  <tr key={id}>
                    <td>{id}</td>
                    <td>{String(instrument.symbol ?? instrument.trading_symbol ?? "-")}</td>
                    <td>{String(meta.direction ?? "-")}</td>
                    <td>{String(instrument.quantity ?? "-")}</td>
                    <td>{formatMoney(Number(entry.filled_price ?? 0))}</td>
                    <td>{formatMoney(Number(stats.current_ltp ?? 0))}</td>
                    <td className={pnl >= 0 ? "good-text" : "danger-text"}>{formatMoney(pnl)}</td>
                    <td>
                      <button
                        type="button"
                        className="btn danger mini"
                        disabled={busyId !== null}
                        onClick={() => void triggerExit(id)}
                      >
                        {busyId === id ? "..." : "Exit"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h3>Closed Positions</h3>
          <span>{closed.length} rows</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Symbol</th>
                <th>Outcome</th>
                <th>Entry</th>
                <th>Exit</th>
                <th>Final PnL</th>
              </tr>
            </thead>
            <tbody>
              {closed.map((row, idx) => {
                const meta = row.position_details ?? {};
                const instrument = row.instrument_details ?? {};
                const entry = row.entry_details ?? {};
                const exit = row.exit_details ?? {};
                const stats = row.position_stats ?? {};
                const id = String(meta.id ?? `closed-${idx}`);
                const pnl = Number(stats.final_pnl ?? stats.pnl ?? 0);
                return (
                  <tr key={id}>
                    <td>{id}</td>
                    <td>{String(instrument.symbol ?? instrument.trading_symbol ?? "-")}</td>
                    <td>{String(meta.outcome ?? "-")}</td>
                    <td>{formatMoney(Number(entry.filled_price ?? 0))}</td>
                    <td>{formatMoney(Number(exit.filled_price ?? 0))}</td>
                    <td className={pnl >= 0 ? "good-text" : "danger-text"}>{formatMoney(pnl)}</td>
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

