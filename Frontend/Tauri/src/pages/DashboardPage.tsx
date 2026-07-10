import { useState, useEffect, useRef } from "react";
import type { BackendStatus, DaySummary, PositionRecord } from "../types";
import { useRuntimeActions } from "../state/RuntimeContext";
import type { StrategyStatus } from "../api/client";

interface DashboardPageProps {
  status: BackendStatus | null;
  daySummary: DaySummary | null;
  activePositions: PositionRecord[];
  closedPositions: PositionRecord[];
}

function fmt(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
}

function pnlClass(value: number): string {
  return value > 0 ? "text-success" : value < 0 ? "text-danger" : "";
}

function numericValue(value: unknown): number {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return 0;
}

function positionPnl(pos: PositionRecord): number {
  return numericValue(pos.position_stats?.final_pnl ?? pos.position_stats?.pnl);
}

function positionRealisticPnl(pos: PositionRecord): number {
  const stats = pos.position_stats ?? {};
  return numericValue(stats.final_pnl_realistic ?? stats.final_pnl ?? stats.pnl);
}

function rowPnl(row: Record<string, unknown>): number {
  return numericValue(row.pnl);
}

function isWinOutcome(value: unknown, pnl: number): boolean {
  const outcome = String(value ?? "").toUpperCase();
  if (outcome === "WIN") return true;
  if (outcome === "LOSS") return false;
  return pnl > 0;
}

function isLossOutcome(value: unknown, pnl: number): boolean {
  const outcome = String(value ?? "").toUpperCase();
  if (outcome === "LOSS") return true;
  if (outcome === "WIN") return false;
  return pnl < 0;
}

function marketBadge(s: string | undefined): string {
  if (!s) return "neutral";
  const l = s.toLowerCase();
  if (l === "open" || l === "market_open") return "green";
  if (l === "closed" || l === "market_closed") return "red";
  if (l === "holiday" || l === "weekend") return "red";
  if (l.includes("pre")) return "yellow";
  return "neutral";
}

function schedulerBadge(phase: string | undefined): string {
  if (!phase) return "neutral";
  const p = phase.toUpperCase();
  if (p === "SETUP") return "yellow";
  if (p === "PHASE_1" || p === "PHASE_2") return "blue";
  if (p === "PHASE_1_DONE") return "green";
  if (p === "PHASE_1_FAIL" || p === "STOPPED") return "red";
  return "neutral";
}

function modeBadge(mode: string | undefined): string {
  if (!mode) return "neutral";
  return mode.toLowerCase() === "live" ? "red" : mode.toLowerCase() === "paper" ? "yellow" : "blue";
}

export function DashboardPage({ status, daySummary, activePositions, closedPositions }: DashboardPageProps) {
  const actions = useRuntimeActions();

  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [disconnectWarning, setDisconnectWarning] = useState(false);
  const [reportTradeRows, setReportTradeRows] = useState<Record<string, unknown>[]>([]);
  const [strategies, setStrategies] = useState<StrategyStatus[]>([]);
  const wasConnectedRef = useRef(false);

  // Per-strategy cards — refreshed every 5s while the page is mounted
  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      const rows = await actions.getStrategiesStatus();
      if (!cancelled && rows.length) setStrategies(rows);
    };
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [actions]);

  // Backend disconnection warning
  const isConnected = status !== null;
  useEffect(() => {
    if (isConnected) {
      wasConnectedRef.current = true;
      setDisconnectWarning(false);
    } else if (wasConnectedRef.current) {
      setDisconnectWarning(true);
    }
  }, [isConnected]);

  /* -- Derived from daySummary (disk) or fallback to /status ---- */
  const isRunning = status?.trading_active ?? false;
  const isPaused = status?.manual_pause ?? false;

  const activeCount = activePositions.length || (status?.active_positions ?? 0);
  const closedCount = daySummary?.positions?.closed_count ?? closedPositions.length ?? 0;
  const sessionDate = daySummary?.date || status?.session_date || "";

  useEffect(() => {
    let cancelled = false;

    if (!sessionDate || closedCount === 0 || closedPositions.length > 0) {
      setReportTradeRows([]);
      return () => { cancelled = true; };
    }

    actions.getReportTrades(sessionDate).then((rows) => {
      if (!cancelled) {
        setReportTradeRows(rows);
      }
    }).catch(() => {
      if (!cancelled) {
        setReportTradeRows([]);
      }
    });

    return () => { cancelled = true; };
  }, [actions, sessionDate, closedCount, closedPositions.length]);

  // Capital from daySummary. IMPORTANT: 0 or negative are REAL values (a
  // drained/dummy account has negative available margin) — only undefined
  // means "no data". Rendering used to hide anything <= 0 as "—".
  const cap = daySummary?.capital;
  const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
  const startingCapital = isNum(cap?.starting) ? cap.starting : null;
  const currentCapital = isNum(cap?.current) ? cap.current : null;
  const brokerFunds = isNum(cap?.broker_available_margin) ? cap.broker_available_margin : null;

  // PnL from daySummary (disk, updated every 5s)
  const totalPnl = daySummary?.pnl?.total ?? 0;
  const charges = isNum(daySummary?.pnl?.charges_simulated) ? daySummary.pnl.charges_simulated : null;
  const walletRealistic = startingCapital !== null && currentCapital !== null && startingCapital !== 0
    ? currentCapital - startingCapital
    : null;
  const totalRealistic = closedPositions.length > 0
    ? closedPositions.reduce((sum, pos) => sum + positionRealisticPnl(pos), 0)
    : walletRealistic ?? (totalPnl - (charges ?? 0));

  // Stats from daySummary
  const stats = daySummary?.stats ?? {};
  const pnlRows = closedPositions.length > 0
    ? closedPositions.map((pos) => ({
      pnl: positionPnl(pos),
      outcome: pos.position_details?.outcome,
    }))
    : reportTradeRows.map((row) => ({
      pnl: rowPnl(row),
      outcome: row.outcome,
    }));
  const computedWins = pnlRows.filter((row) => isWinOutcome(row.outcome, row.pnl)).length;
  const computedLosses = pnlRows.filter((row) => isLossOutcome(row.outcome, row.pnl)).length;
  const wins = Number(stats.wins ?? computedWins) || computedWins;
  const losses = Number(stats.losses ?? computedLosses) || computedLosses;
  // Prefer win_rate from summary if available, else compute from wins/losses
  const statsWinRate = Number(stats.win_rate ?? 0);
  const totalTrades = wins + losses;
  const winRate = statsWinRate > 0 ? statsWinRate : totalTrades > 0 ? (wins / totalTrades) * 100 : 0;

  const totalProfit = pnlRows.reduce((sum, row) => row.pnl > 0 ? sum + row.pnl : sum, 0);
  const totalLoss = pnlRows.reduce((sum, row) => row.pnl < 0 ? sum + Math.abs(row.pnl) : sum, 0);

  // Signals — not in daySummary; these come from /status which no longer has them.
  // We'll derive from stats if available.
  const signals = Number(stats.total_entries_confirmed ?? 0);
  const rejected = Number(stats.total_entries_rejected ?? 0);

  const autoContinue = status?.auto_continue_daily ?? true;

  /* -- Trading status indicator --------------------------------- */
  const tradingStatus = isRunning
    ? { label: "ONLINE", color: "green", pulse: true }
    : isPaused
      ? { label: "PAUSED", color: "yellow", pulse: false }
      : { label: "OFFLINE", color: "red", pulse: false };

  return (
    <div className="page-stack">

      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      {/* -- Status strip (actions live on the Controls page) --------- */}
      <div className="card" style={{ padding: "12px 16px", display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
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
        {daySummary?.is_previous_session && daySummary?.date && (
          <span className="badge yellow" title="Today's session has not started — showing the last completed session">
            LAST SESSION: {daySummary.date}
          </span>
        )}
        <span className={`badge ${autoContinue ? "green" : "neutral"}`}>{autoContinue ? "AUTO-TRADE ON" : "AUTO-TRADE OFF"}</span>
        <span className="text-muted text-xs">Actions moved to the Controls page</span>
      </div>

      {/* -- Per-strategy cards --------------------------------------- */}
      {strategies.length > 0 && (
        <section style={{ display: "grid", gridTemplateColumns: `repeat(${Math.min(strategies.length, 4)},1fr)`, gap: 12 }}>
          {strategies.map((s) => (
            <div className="info-card" key={s.id}>
              <div className="info-card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span>{s.name}</span>
                <span className={`badge ${s.enabled ? "green" : "neutral"}`} style={{ fontSize: 10 }}>
                  {s.enabled ? "ENABLED" : "OFF"}
                </span>
              </div>
              <div className="info-row"><span className="info-label">Active</span><span className="info-value text-accent">{s.active}</span></div>
              <div className="info-row"><span className="info-label">Closed</span><span className="info-value">{s.closed}</span></div>
              <div className="info-row">
                <span className="info-label">Realized P&amp;L</span>
                <span className={`info-value ${pnlClass(s.pnl_realized)}`}>{fmt(s.pnl_realized)}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Unrealized</span>
                <span className={`info-value ${pnlClass(s.pnl_unrealized)}`}>{fmt(s.pnl_unrealized)}</span>
              </div>
            </div>
          ))}
        </section>
      )}

      {/* SETUP Phase Banner */}
      {status?.scheduler_phase === "SETUP" && (
        <div className="card" style={{
          padding: "20px 24px",
          border: "1px solid var(--warning)",
          background: "rgba(255, 193, 7, 0.08)",
          textAlign: "center",
        }}>
          <h3 style={{ marginBottom: 8, color: "var(--warning)" }}>First-Time Setup Required</h3>
          <p className="text-muted" style={{ fontSize: 13, marginBottom: 4 }}>
            Upstox credentials are not configured. Go to the <strong>Credentials</strong> page to enter your API key, secret, TOTP, and PIN, then click <strong>Connect Upstox</strong> to validate.
          </p>
          <p className="text-muted" style={{ fontSize: 12 }}>
            The scheduler will remain in SETUP mode until credentials are validated.
          </p>
        </div>
      )}

      {/* Phase 1 Failure — Retry Banner */}
      {status?.scheduler_phase === "PHASE_1_FAIL" && (
        <div className="card" style={{
          padding: "16px 24px",
          border: "1px solid var(--danger)",
          background: "rgba(220, 53, 69, 0.08)",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
        }}>
          <div>
            <span style={{ fontWeight: 600, color: "var(--danger)" }}>Pre-market checks failed</span>
            <span className="text-muted" style={{ fontSize: 12, marginLeft: 8 }}>No trading today unless retried.</span>
          </div>
          <button
            type="button"
            className="btn primary sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("retryPhase1");
              setToast(null);
              try {
                const res = await actions.retryPhase1();
                const ok = res.ok ?? false;
                setToast({ message: res.message || (ok ? "Retrying Phase 1..." : "Retry failed"), ok });
              } catch {
                setToast({ message: "Retry request failed", ok: false });
              }
              setBusy(null);
              setTimeout(() => setToast(null), 4000);
            }}
            style={{ fontWeight: 600 }}
          >
            {busy === "retryPhase1" ? "Retrying..." : "Retry Phase 1"}
          </button>
        </div>
      )}

      {/* Backend Disconnected Warning */}
      {disconnectWarning && (
        <div style={{
          position: "fixed", bottom: 20, left: "50%", transform: "translateX(-50%)",
          background: "var(--danger)", color: "#fff", padding: "12px 24px", borderRadius: 8,
          fontWeight: 600, fontSize: 13, zIndex: 9999, boxShadow: "0 4px 20px rgba(0,0,0,0.4)",
          display: "flex", alignItems: "center", gap: 12,
        }}>
          Backend connection lost. Check server status.
          <button type="button" className="btn ghost sm" onClick={() => setDisconnectWarning(false)}
            style={{ color: "#fff", border: "1px solid rgba(255,255,255,0.4)", padding: "4px 10px", fontSize: 11 }}>
            Dismiss
          </button>
        </div>
      )}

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
          <div className="info-row"><span className="info-label">Realistic</span><span className={`info-value ${pnlClass(totalRealistic)}`}>{fmt(totalRealistic)}</span></div>
          <div className="info-row"><span className="info-label">Profit</span><span className="info-value text-success">{fmt(totalProfit)}</span></div>
          <div className="info-row"><span className="info-label">Loss</span><span className={`info-value ${totalLoss > 0 ? "text-danger" : ""}`}>{fmt(totalLoss)}</span></div>
        </div>

        {/* Capital Card */}
        <div className="info-card">
          <div className="info-card-header">Capital</div>
          <div className="info-row"><span className="info-label">Starting</span><span className={`info-value ${startingCapital !== null && startingCapital < 0 ? "text-danger" : ""}`}>{startingCapital !== null ? fmt(startingCapital) : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Current</span><span className={`info-value ${startingCapital !== null && currentCapital !== null ? pnlClass(currentCapital - startingCapital) : ""}`}>{currentCapital !== null ? fmt(currentCapital) : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Broker Funds</span><span className={`info-value ${brokerFunds !== null && brokerFunds < 0 ? "text-danger" : ""}`}>{brokerFunds !== null ? fmt(brokerFunds) : "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Charges</span><span className="info-value text-warning">{charges !== null ? fmt(charges) : "\u2014"}</span></div>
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
          <div className="info-row"><span className="info-label">Win Rate</span>
            <span className={`info-value ${winRate >= 50 ? "text-success" : winRate > 0 ? "text-warning" : ""}`}>{winRate.toFixed(1)}%</span>
          </div>
        </div>
      </section>

      {/* -- Bottom: Account + Strategy Activity (2 horizontal cards) -- */}
      <section style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>

        {/* Account Info */}
        <div className="info-card">
          <div className="info-card-header">Account</div>
          <div className="info-row"><span className="info-label">Broker</span><span className="info-value">Upstox</span></div>
          <div className="info-row"><span className="info-label">Account</span><span className="info-value">{status?.broker_name || "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Email</span><span className="info-value text-muted" style={{ fontSize: 12 }}>{status?.broker_email || "\u2014"}</span></div>
          <div className="info-row"><span className="info-label">Mode</span><span className="info-value"><span className={`badge ${modeBadge(status?.mode)}`}>{(status?.mode ?? "paper").toUpperCase()}</span></span></div>
        </div>

        {/* Strategy Activity */}
        <div className="info-card">
          <div className="info-card-header">Strategy Activity</div>
          <div className="info-row"><span className="info-label">Total Signals</span><span className="info-value">{signals + rejected}</span></div>
          <div className="info-row"><span className="info-label">Accepted</span><span className={`info-value ${signals > 0 ? "text-success" : ""}`}>{signals}</span></div>
          <div className="info-row"><span className="info-label">Rejected</span><span className={`info-value ${rejected > 0 ? "text-warning" : ""}`}>{rejected}</span></div>
          <div className="info-row"><span className="info-label">Trades Closed</span><span className="info-value">{closedCount}</span></div>
        </div>

      </section>

    </div>
  );
}
