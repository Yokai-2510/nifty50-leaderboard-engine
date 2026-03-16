import { useState } from "react";
import type { BackendStatus } from "../types";

interface StatusPageProps {
  status: BackendStatus | null;
  connected: boolean;
  lastStatusAt: string | null;
  lastPositionsAt: string | null;
}

interface ServiceDef {
  key: string;
  name: string;
  kind: "Thread" | "Service" | "FastAPI";
  heartbeatKey: string;
}

const SERVICES: ServiceDef[] = [
  { key: "ws_io", name: "WebSocket I/O", kind: "Thread", heartbeatKey: "websocket_io" },
  { key: "ws_proc", name: "WebSocket Processor", kind: "Thread", heartbeatKey: "websocket_processor" },
  { key: "leaderboard", name: "Leaderboard Engine", kind: "Thread", heartbeatKey: "leaderboard" },
  { key: "signal", name: "Signal Generator", kind: "Thread", heartbeatKey: "signal_generator" },
  { key: "pos_workers", name: "Position Workers", kind: "Thread", heartbeatKey: "position_workers" },
  { key: "background", name: "Background Service", kind: "Service", heartbeatKey: "background" },
  { key: "snapshot", name: "Snapshot Service", kind: "Service", heartbeatKey: "snapshot" },
  { key: "api", name: "API Server", kind: "FastAPI", heartbeatKey: "api_server" },
];

function isRunning(heartbeatEpoch: number | undefined, isApiServer: boolean): boolean {
  if (heartbeatEpoch === undefined || heartbeatEpoch === null) return false;
  if (heartbeatEpoch === 0) return false;
  const nowSec = Date.now() / 1000;
  const threshold = isApiServer ? 120 : 60;
  return nowSec - heartbeatEpoch < threshold;
}

function heartbeatAge(heartbeatEpoch: number | undefined): string {
  if (heartbeatEpoch === undefined || heartbeatEpoch === null || heartbeatEpoch === 0) return "No heartbeat";
  const ageSec = Math.round(Date.now() / 1000 - heartbeatEpoch);
  if (ageSec < 0) return "Just now";
  if (ageSec < 60) return `${ageSec}s ago`;
  if (ageSec < 3600) {
    const mins = Math.floor(ageSec / 60);
    const secs = ageSec % 60;
    return `${mins}m ${secs}s ago`;
  }
  return "Stale";
}

function formatRupee(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
}

function pnlClass(value: number): string {
  return value >= 0 ? "text-success" : "text-danger";
}

function pollAge(isoStr: string | null): string {
  if (!isoStr) return "-";
  const ageSec = Math.round((Date.now() - new Date(isoStr).getTime()) / 1000);
  if (ageSec < 0) return "just now";
  if (ageSec < 60) return `${ageSec}s ago`;
  return `${Math.floor(ageSec / 60)}m ${ageSec % 60}s ago`;
}

function kindBadgeColor(kind: string): string {
  if (kind === "Thread") return "blue";
  if (kind === "FastAPI") return "green";
  return "yellow";
}

export function StatusPage({ status, connected, lastStatusAt, lastPositionsAt }: StatusPageProps) {
  const [tab, setTab] = useState<"services" | "runtime">("services");
  const hb = status?.heartbeats ?? {};
  const backendLive = connected && status !== null;

  return (
    <div className="page-stack">
      <div className="tab-bar">
        <button type="button" className={`tab-btn ${tab === "services" ? "active" : ""}`} onClick={() => setTab("services")}>Services</button>
        <button type="button" className={`tab-btn ${tab === "runtime" ? "active" : ""}`} onClick={() => setTab("runtime")}>Runtime</button>
      </div>

      {/* -- Services Tab --------------------------------------- */}
      {tab === "services" ? (
        <section className="page-stack" style={{ gap: 6 }}>
          {SERVICES.map((svc) => {
            let epoch = hb[svc.heartbeatKey];
            if (epoch === undefined && svc.heartbeatKey === "api_server") {
              epoch = hb["schedule"];
            }
            const isApi = svc.heartbeatKey === "api_server";
            const alive = isApi && backendLive ? true : isRunning(epoch, isApi);

            return (
              <div
                key={svc.key}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 12,
                  padding: "10px 16px",
                  background: "var(--surface-2)",
                  borderRadius: 6,
                  borderLeft: `3px solid ${alive ? "var(--green)" : "var(--text-muted)"}`,
                }}
              >
                <span className={`service-dot ${alive ? "running" : "offline"}`} />
                <strong style={{ minWidth: 160 }}>{svc.name}</strong>
                <span
                  className={alive ? "text-success" : "text-muted"}
                  style={{ minWidth: 80, fontSize: 13, fontWeight: 600 }}
                >
                  {alive ? "Running" : "Offline"}
                </span>
                <span className="text-muted text-xs" style={{ minWidth: 100 }}>
                  {epoch && epoch > 0 ? heartbeatAge(epoch) : "No heartbeat"}
                </span>
                <span className={`badge ${kindBadgeColor(svc.kind)}`} style={{ marginLeft: "auto", fontSize: 10 }}>
                  {svc.kind}
                </span>
              </div>
            );
          })}
        </section>
      ) : null}

      {/* -- Runtime Tab ---------------------------------------- */}
      {tab === "runtime" ? (
        <section className="card" style={{ padding: "20px 24px" }}>
          {/* SYSTEM */}
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: 11, letterSpacing: 2, textTransform: "uppercase" }}>System</span>
            <div style={{ flex: 1, height: 1, background: "var(--border)" }} />
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "8px 32px", marginBottom: 24 }}>
            <RuntimeChip label="Is Running" value={status?.is_running ? "\u2713" : "\u2717"} ok={status?.is_running} />
            <RuntimeChip label="Trading Active" value={status?.trading_active ? "\u2713" : "\u2717"} ok={status?.trading_active} />
            <RuntimeChip label="Mode" value={status?.mode ?? "-"} />
            <RuntimeChip label="Market Status" value={status?.market_status ?? "-"} />
            <RuntimeChip label="Session Date" value={status?.session_date ?? "-"} />
          </div>

          {/* PERFORMANCE */}
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: 11, letterSpacing: 2, textTransform: "uppercase" }}>Performance</span>
            <div style={{ flex: 1, height: 1, background: "var(--border)" }} />
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "8px 32px", marginBottom: 24 }}>
            <RuntimeChip
              label="Positions"
              value={`${status?.active_positions ?? 0} active / ${status?.closed_positions ?? 0} closed`}
            />
            <RuntimeChip
              label="Total PnL"
              value={formatRupee(status?.pnl?.total ?? 0)}
              className={pnlClass(status?.pnl?.total ?? 0)}
            />
            <RuntimeChip
              label="Realized"
              value={formatRupee(status?.pnl?.realized ?? 0)}
              className={pnlClass(status?.pnl?.realized ?? 0)}
            />
            <RuntimeChip
              label="Unrealized"
              value={formatRupee(status?.pnl?.unrealized ?? 0)}
              className={pnlClass(status?.pnl?.unrealized ?? 0)}
            />
          </div>

          {/* SCHEDULER */}
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: 11, letterSpacing: 2, textTransform: "uppercase" }}>Scheduler</span>
            <div style={{ flex: 1, height: 1, background: "var(--border)" }} />
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "8px 32px", marginBottom: 24 }}>
            <RuntimeChip label="Phase" value={status?.scheduler_phase ?? "IDLE"} />
            <RuntimeChip
              label="Auto Continue"
              value={status?.auto_continue_daily === undefined ? "-" : status.auto_continue_daily ? "\u2713" : "\u2717"}
              ok={status?.auto_continue_daily}
            />
          </div>

          {/* CONNECTIVITY */}
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: 11, letterSpacing: 2, textTransform: "uppercase" }}>Connectivity</span>
            <div style={{ flex: 1, height: 1, background: "var(--border)" }} />
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "8px 32px" }}>
            <RuntimeChip label="Backend" value={connected ? "Connected" : "Disconnected"} ok={connected} />
            <RuntimeChip label="Status Poll" value={pollAge(lastStatusAt)} />
            <RuntimeChip label="Positions Poll" value={pollAge(lastPositionsAt)} />
          </div>
        </section>
      ) : null}
    </div>
  );
}

interface RuntimeChipProps {
  label: string;
  value: string;
  ok?: boolean;
  className?: string;
}

function RuntimeChip({ label, value, ok, className }: RuntimeChipProps) {
  let valueClass = className ?? "";
  if (ok === true && !className) valueClass = "text-success";
  if (ok === false && !className) valueClass = "text-danger";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <span className="text-muted" style={{ fontSize: 10, fontWeight: 600, textTransform: "uppercase", letterSpacing: 1 }}>{label}</span>
      <span className={`text-sm font-bold ${valueClass}`} style={{ fontFamily: "var(--font-mono)" }}>{value}</span>
    </div>
  );
}
