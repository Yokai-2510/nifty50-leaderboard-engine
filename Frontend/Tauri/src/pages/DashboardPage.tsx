import { useEffect, useState } from "react";
import type { BackendStatus, ControlResult, PositionRecord } from "../types";
import { useRuntimeActions } from "../state/RuntimeContext";
import { useAppConfig } from "../state/AppConfigContext";

interface DashboardPageProps {
  status: BackendStatus | null;
  activePositions: PositionRecord[];
  closedPositions: PositionRecord[];
  onControl: (action: "start" | "stop" | "exitAll") => Promise<ControlResult>;
}

interface NiftyIndex {
  ltp?: number;
  open?: number;
  high?: number;
  low?: number;
  change_pct?: number;
}

function fmt(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
}

function fmtNum(value: number): string {
  return new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 }).format(value);
}

function pnlClass(value: number): string {
  return value > 0 ? "text-success" : value < 0 ? "text-danger" : "";
}

function modeBadge(mode: string | undefined): string {
  if (!mode) return "neutral";
  return mode.toLowerCase() === "live" ? "red" : mode.toLowerCase() === "paper" ? "yellow" : "blue";
}

function marketBadge(s: string | undefined): string {
  if (!s) return "neutral";
  const l = s.toLowerCase();
  if (l === "open" || l === "market_open") return "green";
  if (l === "closed" || l === "market_closed") return "red";
  if (l.includes("pre")) return "yellow";
  return "neutral";
}

function schedulerBadge(phase: string | undefined): string {
  if (!phase) return "neutral";
  const p = phase.toUpperCase();
  if (p === "PHASE_1" || p === "PHASE_2") return "blue";
  if (p === "PHASE_1_DONE") return "green";
  if (p === "PHASE_1_FAIL" || p === "STOPPED") return "red";
  return "neutral";
}

export function DashboardPage({ status, activePositions, closedPositions, onControl }: DashboardPageProps) {
  const actions = useRuntimeActions();
  const { config } = useAppConfig();

  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [nifty, setNifty] = useState<NiftyIndex | null>(null);

  useEffect(() => {
    actions.getMarketData().then((data) => {
      if (data) {
        const ni = (data as Record<string, unknown>).nifty_index;
        if (ni && typeof ni === "object") setNifty(ni as NiftyIndex);
      }
    });
  }, [actions]);

  /* ── Derived ────────────────────────────────────────────────── */
  const isRunning = status?.trading_active ?? false;
  const activeCount = status?.active_positions ?? activePositions.length;
  const closedCount = status?.closed_positions ?? closedPositions.length;

  const pc = status?.paper_capital;
  const wins = pc?.wins ?? 0;
  const losses = pc?.losses ?? 0;
  const totalTrades = wins + losses;
  const winRate = totalTrades > 0 ? (wins / totalTrades) * 100 : 0;
  const totalPnl = status?.pnl?.total ?? 0;

  const totalProfit = closedPositions.reduce((sum, pos) => {
    const pnl = pos.position_stats?.final_pnl ?? pos.position_stats?.pnl ?? 0;
    return pnl > 0 ? sum + pnl : sum;
  }, 0);
  const totalLoss = closedPositions.reduce((sum, pos) => {
    const pnl = pos.position_stats?.final_pnl ?? pos.position_stats?.pnl ?? 0;
    return pnl < 0 ? sum + Math.abs(pnl) : sum;
  }, 0);

  // Capital: live data or fallback to cached strategy config
  const stratCache = config.cache.strategyConfig as Record<string, unknown> | null;
  const paperCache = (stratCache?.paper_trading ?? {}) as Record<string, unknown>;
  const configuredCapital = (paperCache?.starting_capital as number | undefined) ?? 0;
  const startingCapital = pc?.starting_capital ?? configuredCapital;
  const currentCapital = pc?.current_capital ?? startingCapital;
  const netPnl = pc?.total_pnl_net ?? totalPnl;
  const charges = pc?.total_charges ?? 0;

  const signals = status?.metrics?.total_signals_generated ?? 0;
  const rejected = status?.metrics?.total_signals_rejected ?? 0;
  const executed = status?.metrics?.total_trades_executed ?? closedCount;

  async function trigger(action: "start" | "stop" | "exitAll") {
    setBusy(action);
    setToast(null);
    try {
      const res = await onControl(action);
      const ok = res.ok ?? false;
      setToast({ message: res.message || (ok ? "Done" : "Action failed"), ok });
    } catch {
      setToast({ message: "Request failed", ok: false });
    }
    setBusy(null);
    setTimeout(() => setToast(null), 4000);
  }

  return (
    <div className="page-stack">

      {/* ── Market Overview Bar ─────────────────────────────────── */}
      <div className="dashboard-bar">
        <div className="dashboard-bar-item">
          <span className="bar-label">Nifty 50</span>
          <span className="bar-value">{nifty?.ltp ? `\u20B9${fmtNum(nifty.ltp)}` : "\u2014"}</span>
        </div>
        <div className="dashboard-bar-item">
          <span className="bar-label">Change</span>
          <span className={`bar-value ${nifty?.change_pct !== undefined ? (nifty.change_pct >= 0 ? "text-success" : "text-danger") : ""}`}>
            {nifty?.change_pct !== undefined ? `${nifty.change_pct >= 0 ? "+" : ""}${nifty.change_pct.toFixed(2)}%` : "\u2014"}
          </span>
        </div>
        <div className="dashboard-bar-item">
          <span className="bar-label">Market</span>
          <span className="bar-value">
            <span className={`badge ${marketBadge(status?.market_status)}`}>{status?.market_status ?? "Unknown"}</span>
          </span>
        </div>
        <div className="dashboard-bar-item">
          <span className="bar-label">Mode</span>
          <span className="bar-value">
            <span className={`badge ${modeBadge(status?.mode)}`}>{status?.mode?.toUpperCase() ?? "N/A"}</span>
          </span>
        </div>
        <div className="dashboard-bar-item">
          <span className="bar-label">Trading</span>
          <span className={`bar-value ${isRunning ? "text-success" : "text-warning"}`}>
            {isRunning ? "\u25CF Active" : "\u25CF Paused"}
          </span>
        </div>
        <div className="dashboard-bar-item">
          <span className="bar-label">Session Date</span>
          <span className="bar-value" style={{ fontSize: 12 }}>{status?.session_date ?? "\u2014"}</span>
        </div>
      </div>

      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      {/* ── Controls ────────────────────────────────────────────── */}
      <div className="control-box">
        <button
          type="button"
          className={`toggle-btn ${isRunning ? "active" : "paused"}`}
          disabled={busy !== null}
          onClick={() => void trigger(isRunning ? "stop" : "start")}
        >
          {busy === "start" || busy === "stop" ? "..." : isRunning ? "\u23F8 Pause Trading" : "\u25B6 Resume Trading"}
        </button>
        <button
          type="button"
          className="btn danger sm"
          disabled={busy !== null || activeCount === 0}
          title={activeCount === 0 ? "No active positions" : "Exit all open positions"}
          onClick={() => void trigger("exitAll")}
        >
          {busy === "exitAll" ? "Exiting..." : "\u2715 Exit All Positions"}
        </button>
      </div>

      {/* ── 4 Info Cards ────────────────────────────────────────── */}
      <section style={{ display: "grid", gridTemplateColumns: "repeat(4,1fr)", gap: 12 }}>

        <div className="info-card">
          <div className="info-card-header">Positions</div>
          <div className="info-row"><span className="info-label">Active</span><span className="info-value text-accent">{activeCount}</span></div>
          <div className="info-row"><span className="info-label">Closed</span><span className="info-value">{closedCount}</span></div>
          <div className="info-row"><span className="info-label">Wins</span><span className="info-value text-success">{wins}</span></div>
          <div className="info-row"><span className="info-label">Losses</span><span className={`info-value ${losses > 0 ? "text-danger" : ""}`}>{losses}</span></div>
        </div>

        <div className="info-card">
          <div className="info-card-header">P&amp;L</div>
          <div className="info-row"><span className="info-label">Total</span><span className={`info-value ${pnlClass(totalPnl)}`}>{fmt(totalPnl)}</span></div>
          <div className="info-row"><span className="info-label">Profit</span><span className="info-value text-success">{fmt(totalProfit)}</span></div>
          <div className="info-row"><span className="info-label">Loss</span><span className={`info-value ${totalLoss > 0 ? "text-danger" : ""}`}>{fmt(totalLoss)}</span></div>
          <div className="info-row">
            <span className="info-label">Win Rate</span>
            <span className={`info-value ${winRate >= 50 ? "text-success" : winRate > 0 ? "text-warning" : ""}`}>{winRate.toFixed(1)}%</span>
          </div>
        </div>

        <div className="info-card">
          <div className="info-card-header">
            Capital
            {status?.mode && <span className={`badge ${modeBadge(status.mode)}`}>{status.mode.toUpperCase()}</span>}
          </div>
          <div className="info-row"><span className="info-label">Starting</span><span className="info-value">{startingCapital > 0 ? fmt(startingCapital) : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Current</span><span className="info-value">{currentCapital > 0 ? fmt(currentCapital) : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Net P&amp;L</span><span className={`info-value ${pnlClass(netPnl)}`}>{fmt(netPnl)}</span></div>
          <div className="info-row"><span className="info-label">Charges</span><span className="info-value text-warning">{charges > 0 ? fmt(charges) : "\u2014"}</span></div>
        </div>

        <div className="info-card">
          <div className="info-card-header">Session</div>
          <div className="info-row">
            <span className="info-label">Market</span>
            <span className="info-value"><span className={`badge ${marketBadge(status?.market_status)}`}>{status?.market_status ?? "Unknown"}</span></span>
          </div>
          <div className="info-row">
            <span className="info-label">Scheduler</span>
            <span className="info-value"><span className={`badge ${schedulerBadge(status?.scheduler_phase)}`}>{status?.scheduler_phase ?? "IDLE"}</span></span>
          </div>
          <div className="info-row">
            <span className="info-label">Auto-Continue</span>
            <span className={`info-value ${status?.auto_continue_daily ? "text-success" : "text-muted"}`}>{status?.auto_continue_daily ? "ON" : "OFF"}</span>
          </div>
          <div className="info-row"><span className="info-label">Signals</span><span className="info-value">{signals}</span></div>
        </div>
      </section>

      {/* ── Bottom Row ───────────────────────────────────────────── */}
      <section style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>

        <div className="info-card">
          <div className="info-card-header">Strategy Activity</div>
          <div className="info-row"><span className="info-label">Signals Generated</span><span className="info-value">{signals}</span></div>
          <div className="info-row"><span className="info-label">Signals Rejected</span><span className={`info-value ${rejected > 0 ? "text-warning" : ""}`}>{rejected}</span></div>
          <div className="info-row"><span className="info-label">Trades Executed</span><span className="info-value">{executed}</span></div>
          <div className="info-row"><span className="info-label">Active Positions</span><span className="info-value text-accent">{activeCount}</span></div>
        </div>

        <div className="info-card">
          <div className="info-card-header">Nifty 50 Index</div>
          <div className="info-row"><span className="info-label">LTP</span><span className="info-value">{nifty?.ltp ? `\u20B9${fmtNum(nifty.ltp)}` : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Open</span><span className="info-value">{nifty?.open ? `\u20B9${fmtNum(nifty.open)}` : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">High</span><span className="info-value text-success">{nifty?.high ? `\u20B9${fmtNum(nifty.high)}` : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Low</span><span className="info-value text-danger">{nifty?.low ? `\u20B9${fmtNum(nifty.low)}` : "\u2014"}</span></div>
        </div>
      </section>

    </div>
  );
}
