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
  group: "infra" | "market" | "execution";
}

const SERVICES: ServiceDef[] = [
  // Infrastructure — always running while system is up
  { key: "api", name: "API Server", kind: "FastAPI", heartbeatKey: "api_server", group: "infra" },
  { key: "ws_io", name: "WebSocket I/O", kind: "Thread", heartbeatKey: "websocket_io", group: "infra" },
  { key: "ws_proc", name: "WebSocket Processor", kind: "Thread", heartbeatKey: "websocket_processor", group: "infra" },
  { key: "background", name: "Background Service", kind: "Service", heartbeatKey: "background", group: "infra" },
  // Market services — active during market hours
  { key: "leaderboard", name: "Leaderboard Engine", kind: "Thread", heartbeatKey: "leaderboard", group: "market" },
  { key: "signal", name: "Signal Generator", kind: "Thread", heartbeatKey: "signal_generator", group: "market" },
  { key: "snapshot", name: "Snapshot Service", kind: "Service", heartbeatKey: "snapshot_service", group: "market" },
  // Execution — reflects trading_active state
  { key: "trading", name: "Trading Engine", kind: "Thread", heartbeatKey: "position_workers", group: "execution" },
];

const GROUP_LABELS: Record<string, string> = {
  infra: "INFRASTRUCTURE",
  market: "MARKET SERVICES",
  execution: "EXECUTION",
};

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

type ServiceStatus = "running" | "standby" | "offline";

function getServiceState(
  svc: ServiceDef,
  hb: Record<string, number>,
  backendLive: boolean,
  tradingActive: boolean,
): { status: ServiceStatus; label: string; color: string } {
  const isApi = svc.heartbeatKey === "api_server";

  // API server — alive if backend is connected
  if (isApi) {
    if (backendLive) return { status: "running", label: "Running", color: "var(--success)" };
    return { status: "offline", label: "Offline", color: "var(--muted)" };
  }

  let epoch = hb[svc.heartbeatKey];
  // Backward compat: if api_server heartbeat not found, check schedule
  if (epoch === undefined && svc.heartbeatKey === "api_server") {
    epoch = hb["schedule"];
  }

  const alive = isRunning(epoch, false);

  // Trading Engine — special handling
  if (svc.group === "execution") {
    if (!alive) {
      const ep = hb[svc.heartbeatKey];
      if (ep === undefined || ep === null || ep === 0) {
        return { status: "standby", label: "Idle", color: "var(--warning)" };
      }
      return { status: "offline", label: "Offline", color: "var(--muted)" };
    }
    if (!tradingActive) return { status: "standby", label: "Standby", color: "var(--warning)" };
    return { status: "running", label: "Active", color: "var(--success)" };
  }

  if (alive) return { status: "running", label: "Running", color: "var(--success)" };

  // Distinguish "never started" (heartbeat=0 or undefined) from "was running, now stopped"
  if (epoch === undefined || epoch === null || epoch === 0) {
    return { status: "standby", label: "Idle", color: "var(--warning)" };
  }
  return { status: "offline", label: "Offline", color: "var(--muted)" };
}

export function StatusPage({ status, connected, lastStatusAt, lastPositionsAt }: StatusPageProps) {
  const [tab, setTab] = useState<"services" | "runtime">("services");
  const hb = status?.heartbeats ?? {};
  const backendLive = connected && status !== null;
  const tradingActive = status?.trading_active === true;

  const groups = ["infra", "market", "execution"] as const;

  return (
    <div className="page-stack">
      <div className="tab-bar">
        <button type="button" className={`tab-btn ${tab === "services" ? "active" : ""}`} onClick={() => setTab("services")}>Services</button>
        <button type="button" className={`tab-btn ${tab === "runtime" ? "active" : ""}`} onClick={() => setTab("runtime")}>Runtime</button>
      </div>

      {/* -- Services Tab --------------------------------------- */}
      {tab === "services" ? (
        <section className="page-stack" style={{ gap: 20 }}>
          {groups.map((group) => {
            const svcs = SERVICES.filter((s) => s.group === group);
            return (
              <div key={group}>
                <SectionLabel>{GROUP_LABELS[group]}</SectionLabel>
                <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 8 }}>
                  {svcs.map((svc) => {
                    const epoch = svc.heartbeatKey === "api_server" ? undefined : hb[svc.heartbeatKey];
                    const svcState = getServiceState(svc, hb, backendLive, tradingActive);

                    return (
                      <div
                        key={svc.key}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 12,
                          padding: "10px 16px",
                          background: "var(--bg-muted)",
                          borderRadius: 6,
                          borderLeft: `3px solid ${svcState.color}`,
                        }}
                      >
                        <span
                          style={{
                            width: 8,
                            height: 8,
                            borderRadius: "50%",
                            background: svcState.color,
                            boxShadow: svcState.status !== "offline" ? `0 0 6px ${svcState.color}` : "none",
                            flexShrink: 0,
                          }}
                        />
                        <strong style={{ minWidth: 180 }}>{svc.name}</strong>
                        <span
                          style={{
                            minWidth: 80,
                            fontSize: 13,
                            fontWeight: 600,
                            color: svcState.color,
                          }}
                        >
                          {svcState.label}
                        </span>
                        <span className="text-muted text-xs" style={{ minWidth: 100 }}>
                          {svc.heartbeatKey === "api_server"
                            ? (backendLive ? "Connected" : "Disconnected")
                            : (epoch && epoch > 0 ? heartbeatAge(epoch) : "No heartbeat")}
                        </span>
                        <span className={`badge ${kindBadgeColor(svc.kind)}`} style={{ marginLeft: "auto", fontSize: 10 }}>
                          {svc.kind}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </section>
      ) : null}

      {/* -- Runtime Tab ---------------------------------------- */}
      {tab === "runtime" ? (
        <section className="page-stack" style={{ gap: 16 }}>
          {/* SYSTEM */}
          <div className="panel" style={{ padding: "16px 20px" }}>
            <SectionLabel>System</SectionLabel>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(180px, 1fr))", gap: 16, marginTop: 12 }}>
              <StatusIndicator label="Is Running" active={status?.is_running} />
              <StatusIndicator label="Trading Active" active={status?.trading_active} />
              <RuntimeCard label="Mode" value={status?.mode ?? "-"} />
              <RuntimeCard label="Market Status" value={status?.market_status ?? "-"} />
              <RuntimeCard label="Session Date" value={status?.session_date ?? "-"} />
            </div>
          </div>

          {/* PERFORMANCE */}
          <div className="panel" style={{ padding: "16px 20px" }}>
            <SectionLabel>Performance</SectionLabel>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(180px, 1fr))", gap: 16, marginTop: 12 }}>
              <RuntimeCard
                label="Positions"
                value={`${status?.active_positions ?? 0} active / ${status?.closed_positions ?? 0} closed`}
              />
              <RuntimeCard
                label="Total PnL"
                value={formatRupee(status?.pnl?.total ?? 0)}
                className={pnlClass(status?.pnl?.total ?? 0)}
              />
              <RuntimeCard
                label="Realized"
                value={formatRupee(status?.pnl?.realized ?? 0)}
                className={pnlClass(status?.pnl?.realized ?? 0)}
              />
              <RuntimeCard
                label="Unrealized"
                value={formatRupee(status?.pnl?.unrealized ?? 0)}
                className={pnlClass(status?.pnl?.unrealized ?? 0)}
              />
            </div>
          </div>

          {/* SCHEDULER */}
          <div className="panel" style={{ padding: "16px 20px" }}>
            <SectionLabel>Scheduler</SectionLabel>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(180px, 1fr))", gap: 16, marginTop: 12 }}>
              <RuntimeCard label="Phase" value={status?.scheduler_phase ?? "IDLE"} />
              <StatusIndicator label="Auto Continue" active={status?.auto_continue_daily} />
            </div>
          </div>

          {/* CONNECTIVITY */}
          <div className="panel" style={{ padding: "16px 20px" }}>
            <SectionLabel>Connectivity</SectionLabel>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(180px, 1fr))", gap: 16, marginTop: 12 }}>
              <StatusIndicator label="Backend" active={connected} activeLabel="Connected" inactiveLabel="Disconnected" />
              <RuntimeCard label="Status Poll" value={pollAge(lastStatusAt)} />
              <RuntimeCard label="Positions Poll" value={pollAge(lastPositionsAt)} />
            </div>
          </div>
        </section>
      ) : null}
    </div>
  );
}

function SectionLabel({ children }: { children: React.ReactNode }) {
  return (
    <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: 12, letterSpacing: 1.5, textTransform: "uppercase" }}>
      {children}
    </span>
  );
}

interface RuntimeCardProps {
  label: string;
  value: string;
  className?: string;
}

function RuntimeCard({ label, value, className }: RuntimeCardProps) {
  return (
    <div style={{
      display: "flex",
      flexDirection: "column",
      gap: 4,
      padding: "10px 14px",
      background: "var(--bg-muted)",
      borderRadius: 8,
    }}>
      <span style={{ fontSize: 11, fontWeight: 500, color: "var(--muted)", textTransform: "uppercase", letterSpacing: 0.5 }}>
        {label}
      </span>
      <span className={className ?? ""} style={{ fontSize: 14, fontWeight: 700 }}>
        {value}
      </span>
    </div>
  );
}

interface StatusIndicatorProps {
  label: string;
  active?: boolean;
  activeLabel?: string;
  inactiveLabel?: string;
}

function StatusIndicator({ label, active, activeLabel = "Active", inactiveLabel = "Inactive" }: StatusIndicatorProps) {
  const isOn = active === true;
  return (
    <div style={{
      display: "flex",
      flexDirection: "column",
      gap: 4,
      padding: "10px 14px",
      background: "var(--bg-muted)",
      borderRadius: 8,
    }}>
      <span style={{ fontSize: 11, fontWeight: 500, color: "var(--muted)", textTransform: "uppercase", letterSpacing: 0.5 }}>
        {label}
      </span>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <span style={{
          width: 8,
          height: 8,
          borderRadius: "50%",
          background: isOn ? "var(--success)" : "var(--muted)",
          boxShadow: isOn ? "0 0 6px var(--success)" : "none",
          flexShrink: 0,
        }} />
        <span style={{ fontSize: 14, fontWeight: 700, color: isOn ? "var(--success)" : "var(--muted)" }}>
          {isOn ? activeLabel : inactiveLabel}
        </span>
      </div>
    </div>
  );
}
