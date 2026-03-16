import { useState } from "react";
import type { BackendStatus, ControlResult, PositionRecord } from "../types";
import { useRuntimeActions } from "../state/RuntimeContext";
import { useAppConfig } from "../state/AppConfigContext";

interface DashboardPageProps {
  status: BackendStatus | null;
  activePositions: PositionRecord[];
  closedPositions: PositionRecord[];
  onControl: (action: "start" | "stop" | "exitAll") => Promise<ControlResult>;
  onKillSwitch: () => Promise<ControlResult>;
}

function fmt(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
}

function pnlClass(value: number): string {
  return value > 0 ? "text-success" : value < 0 ? "text-danger" : "";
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

function modeBadge(mode: string | undefined): string {
  if (!mode) return "neutral";
  return mode.toLowerCase() === "live" ? "red" : mode.toLowerCase() === "paper" ? "yellow" : "blue";
}

export function DashboardPage({ status, activePositions, closedPositions, onControl, onKillSwitch }: DashboardPageProps) {
  const actions = useRuntimeActions();
  const { config } = useAppConfig();

  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  /* -- Derived -------------------------------------------------- */
  const isRunning = status?.trading_active ?? false;
  const isPaused = status?.manual_pause ?? false;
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

  // Capital: determine paper vs live mode
  const isLiveMode = status?.mode?.toLowerCase() === "live";
  const stratCache = config.cache.strategyConfig as Record<string, unknown> | null;
  const paperCache = (stratCache?.paper_trading ?? {}) as Record<string, unknown>;
  const configuredCapital = (paperCache?.starting_capital as number | undefined) ?? 0;
  const startingCapital = pc?.starting_capital ?? configuredCapital;
  const currentCapital = pc?.current_capital ?? startingCapital;
  const charges = pc?.total_charges ?? 0;

  // Live mode capital from status.capital.equity
  const capitalData = status?.capital as Record<string, unknown> | undefined;
  const equityData = (capitalData?.equity ?? {}) as Record<string, unknown>;
  const availableMargin = (equityData?.available_margin as number) ?? 0;
  const usedMargin = (equityData?.used_margin as number) ?? 0;
  const spanMargin = (equityData?.span_margin as number) ?? 0;
  const exposureMargin = (equityData?.exposure_margin as number) ?? 0;

  const signals = status?.metrics?.total_signals_generated ?? 0;
  const rejected = status?.metrics?.total_signals_rejected ?? 0;
  const executed = status?.metrics?.total_trades_executed ?? closedCount;

  // Fix 7: Determine if market is in a tradeable state for pause/resume
  const marketStatus = (status?.market_status ?? "").toLowerCase();
  const isMarketLive = marketStatus === "open" || marketStatus === "market_open" || marketStatus.includes("pre");
  const pauseDisabled = !isMarketLive || busy !== null;

  // Fix 6: Auto-continue state
  const autoContinue = status?.auto_continue_daily ?? true;

  async function toggleAutoContinue() {
    setBusy("autoContinue");
    setToast(null);
    try {
      const response = await actions.setAutoContinue(!autoContinue);
      const ok = response.ok ?? false;
      setToast({ message: ok ? `Auto-trade ${!autoContinue ? "enabled" : "disabled"}` : "Failed to toggle", ok });
    } catch {
      setToast({ message: "Request failed", ok: false });
    }
    setBusy(null);
    setTimeout(() => setToast(null), 4000);
  }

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

  async function handleKillSwitch() {
    setBusy("killSwitch");
    setToast(null);
    try {
      const res = await onKillSwitch();
      const ok = res.ok ?? false;
      setToast({ message: res.message || (ok ? "Kill switch activated" : "Kill switch failed"), ok });
    } catch {
      setToast({ message: "Kill switch request failed", ok: false });
    }
    setBusy(null);
    setTimeout(() => setToast(null), 4000);
  }

  /* -- Trading status indicator --------------------------------- */
  const tradingStatus = isRunning
    ? { label: "ONLINE", color: "green", pulse: true }
    : isPaused
      ? { label: "PAUSED", color: "yellow", pulse: false }
      : { label: "OFFLINE", color: "red", pulse: false };

  return (
    <div className="page-stack">

      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      {/* -- CTA Bar ------------------------------------------------- */}
      <div className="card" style={{ padding: "12px 16px", display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
        {/* Trading Status Indicator */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginRight: "auto" }}>
          <span
            style={{
              width: 10,
              height: 10,
              borderRadius: "50%",
              backgroundColor: tradingStatus.color === "green" ? "var(--success)" : tradingStatus.color === "yellow" ? "var(--warning)" : "var(--danger)",
              display: "inline-block",
              animation: tradingStatus.pulse ? "pulse 1.5s ease-in-out infinite" : "none",
            }}
          />
          <span style={{ fontWeight: 600, fontSize: 13, letterSpacing: "0.5px" }}>{tradingStatus.label}</span>
          {status?.mode && <span className={`badge ${modeBadge(status.mode)}`} style={{ marginLeft: 4 }}>{status.mode.toUpperCase()}</span>}
          {status?.session_date && <span className="text-muted text-sm" style={{ marginLeft: 8 }}>{status.session_date}</span>}
        </div>

        {/* Resume / Pause Toggle — greyed out outside market hours */}
        <button
          type="button"
          className={`toggle-btn ${isRunning ? "active" : "paused"}`}
          disabled={pauseDisabled}
          onClick={() => void trigger(isRunning ? "stop" : "start")}
          title={!isMarketLive ? "Only available during market hours" : ""}
        >
          {busy === "start" || busy === "stop" ? "..." : isRunning ? "Pause Trading" : "Resume Trading"}
        </button>

        {/* Auto-Trade Toggle (next day) */}
        <button
          type="button"
          className={`btn sm ${autoContinue ? "primary" : "ghost"}`}
          disabled={busy !== null}
          onClick={() => void toggleAutoContinue()}
          title={autoContinue ? "Auto-trade is ON — will trade next day" : "Auto-trade is OFF — will NOT trade next day"}
          style={{ fontWeight: 600, fontSize: 11, letterSpacing: "0.3px" }}
        >
          {busy === "autoContinue" ? "..." : autoContinue ? "Auto-Trade: ON" : "Auto-Trade: OFF"}
        </button>

        {/* Exit All Positions */}
        <button
          type="button"
          className="btn danger sm"
          disabled={busy !== null || activeCount === 0}
          title={activeCount === 0 ? "No active positions" : "Exit all open positions"}
          onClick={() => void trigger("exitAll")}
        >
          {busy === "exitAll" ? "Exiting..." : "Exit All Positions"}
        </button>

        {/* Kill Switch */}
        <button
          type="button"
          className="btn sm"
          disabled={busy !== null}
          title="Halt all trading for the rest of the day"
          onClick={() => void handleKillSwitch()}
          style={{
            backgroundColor: "var(--danger)",
            color: "#fff",
            fontWeight: 700,
            border: "2px solid var(--danger)",
            textTransform: "uppercase",
            letterSpacing: "1px",
            fontSize: 11,
          }}
        >
          {busy === "killSwitch" ? "..." : "Kill Switch"}
        </button>
      </div>

      {/* -- 4 Info Cards -------------------------------------------- */}
      <section style={{ display: "grid", gridTemplateColumns: "repeat(4,1fr)", gap: 12 }}>

        {/* Positions Card */}
        <div className="info-card">
          <div className="info-card-header">Positions</div>
          <div className="info-row"><span className="info-label">Active</span><span className="info-value text-accent">{activeCount}</span></div>
          <div className="info-row"><span className="info-label">Closed</span><span className="info-value">{closedCount}</span></div>
          <div className="info-row"><span className="info-label">Wins</span><span className="info-value text-success">{wins}</span></div>
          <div className="info-row"><span className="info-label">Losses</span><span className={`info-value ${losses > 0 ? "text-danger" : ""}`}>{losses}</span></div>
        </div>

        {/* P&L Card */}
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

        {/* Capital Card */}
        <div className="info-card">
          <div className="info-card-header">
            Capital
            {status?.mode && <span className={`badge ${modeBadge(status.mode)}`}>{status.mode.toUpperCase()}</span>}
          </div>
          {isLiveMode ? (
            <>
              <div className="info-row"><span className="info-label">Available Margin</span><span className="info-value">{fmt(availableMargin)}</span></div>
              <div className="info-row"><span className="info-label">Used Margin</span><span className="info-value">{fmt(usedMargin)}</span></div>
              <div className="info-row"><span className="info-label">Span Margin</span><span className="info-value">{fmt(spanMargin)}</span></div>
              <div className="info-row"><span className="info-label">Exposure Margin</span><span className="info-value">{fmt(exposureMargin)}</span></div>
            </>
          ) : (
            <>
              <div className="info-row"><span className="info-label">Starting</span><span className="info-value">{startingCapital > 0 ? fmt(startingCapital) : "\u2014"}</span></div>
              <div className="info-row"><span className="info-label">Current</span><span className="info-value">{currentCapital > 0 ? fmt(currentCapital) : "\u2014"}</span></div>
              <div className="info-row"><span className="info-label">Available</span><span className="info-value">{currentCapital > 0 ? fmt(currentCapital - (usedMargin || 0)) : "\u2014"}</span></div>
              <div className="info-row"><span className="info-label">Charges</span><span className="info-value text-warning">{charges > 0 ? fmt(charges) : "\u2014"}</span></div>
            </>
          )}
        </div>

        {/* Session Card */}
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
          <div className="info-row"><span className="info-label">Total Signals</span><span className="info-value">{signals}</span></div>
        </div>
      </section>

      {/* -- Strategy Activity (full-width) -------------------------- */}
      <div className="info-card">
        <div className="info-card-header">Strategy Activity</div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(5,1fr)", gap: 8 }}>
          <div className="info-row" style={{ flexDirection: "column", alignItems: "center", textAlign: "center" }}>
            <span className="info-value" style={{ fontSize: 20 }}>{signals + rejected}</span>
            <span className="info-label">Total Signals</span>
          </div>
          <div className="info-row" style={{ flexDirection: "column", alignItems: "center", textAlign: "center" }}>
            <span className={`info-value ${signals > 0 ? "text-success" : ""}`} style={{ fontSize: 20 }}>{signals}</span>
            <span className="info-label">Accepted</span>
          </div>
          <div className="info-row" style={{ flexDirection: "column", alignItems: "center", textAlign: "center" }}>
            <span className={`info-value ${rejected > 0 ? "text-warning" : ""}`} style={{ fontSize: 20 }}>{rejected}</span>
            <span className="info-label">Rejected</span>
          </div>
          <div className="info-row" style={{ flexDirection: "column", alignItems: "center", textAlign: "center" }}>
            <span className="info-value" style={{ fontSize: 20 }}>{executed}</span>
            <span className="info-label">Trades Closed</span>
          </div>
          <div className="info-row" style={{ flexDirection: "column", alignItems: "center", textAlign: "center" }}>
            <span className="info-value text-accent" style={{ fontSize: 20 }}>{activeCount}</span>
            <span className="info-label">Active</span>
          </div>
        </div>
      </div>

    </div>
  );
}
