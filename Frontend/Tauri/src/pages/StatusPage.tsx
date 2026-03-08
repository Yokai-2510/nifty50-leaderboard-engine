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
  description: string;
  heartbeatKey: string;
}

const SERVICES: ServiceDef[] = [
  { key: "ws_io", name: "WebSocket I/O", kind: "Thread", description: "Upstox market feed", heartbeatKey: "websocket_io" },
  { key: "ws_proc", name: "WebSocket Processor", kind: "Thread", description: "Feed parsing and SSOT update", heartbeatKey: "websocket_processor" },
  { key: "leaderboard", name: "Leaderboard Engine", kind: "Thread", description: "50ms Nifty 50 rank cycle", heartbeatKey: "leaderboard" },
  { key: "signal", name: "Signal Generator", kind: "Thread", description: "Entry filter pipeline", heartbeatKey: "signal_generator" },
  { key: "pos_workers", name: "Position Workers", kind: "Thread", description: "Per-position exit monitor", heartbeatKey: "position_workers" },
  { key: "background", name: "Background Service", kind: "Service", description: "Capital sync and state heartbeat", heartbeatKey: "background" },
  { key: "gsheets", name: "Google Sheets", kind: "Service", description: "9-tab live sync daemon", heartbeatKey: "google_sheets" },
  { key: "snapshot", name: "Snapshot Service", kind: "Service", description: "Timed leaderboard snapshots", heartbeatKey: "snapshot" },
  { key: "api", name: "API Server", kind: "FastAPI", description: "REST control plane", heartbeatKey: "api_server" },
];

function isRunning(heartbeatEpoch: number | undefined, isApiServer: boolean): boolean {
  if (heartbeatEpoch === undefined || heartbeatEpoch === null) return false;
  if (heartbeatEpoch === 0) return false;
  // If the epoch is very small (< year 2000 as epoch sec = 946684800), it's likely not a valid timestamp
  // If it's a valid epoch, check if it's within the last 60 seconds
  const nowSec = Date.now() / 1000;
  // API server heartbeat might use a different mechanism - be more lenient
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
  // Very stale - show as offline hint
  return "Stale";
}

function formatTimestamp(value: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("en-IN", { hour12: false });
}

function formatRupee(value: number): string {
  const v = Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
}

function pnlClass(value: number): string {
  return value >= 0 ? "text-success" : "text-danger";
}

export function StatusPage({ status, connected, lastStatusAt, lastPositionsAt }: StatusPageProps) {
  const [tab, setTab] = useState<"services" | "runtime">("services");
  const hb = status?.heartbeats ?? {};

  // Determine if backend is actually running (we're connected and getting data)
  const backendLive = connected && status !== null;

  return (
    <div className="page-stack">
      <div className="tab-bar">
        <button type="button" className={`tab-btn ${tab === "services" ? "active" : ""}`} onClick={() => setTab("services")}>Services</button>
        <button type="button" className={`tab-btn ${tab === "runtime" ? "active" : ""}`} onClick={() => setTab("runtime")}>Runtime</button>
      </div>

      {/* ── Services Tab ───────────────────────────────────────── */}
      {tab === "services" ? (
        <section className="service-grid">
          {SERVICES.map((svc) => {
            let epoch = hb[svc.heartbeatKey];
            if (epoch === undefined && svc.heartbeatKey === "api_server") {
              epoch = hb["schedule"];
            }
            // If backend is live and this is the API server, it's implicitly running
            const isApi = svc.heartbeatKey === "api_server";
            const alive = isApi && backendLive ? true : isRunning(epoch, isApi);

            return (
              <div className="service-card" key={svc.key}>
                <div className="service-card-head">
                  <span className={`service-dot ${alive ? "running" : "offline"}`} />
                  <strong>{svc.name}</strong>
                  <span className="service-badge">{svc.kind}</span>
                </div>
                <p>{svc.description}</p>
                <span className={`service-status ${alive ? "text-success" : "text-muted"}`}>
                  {alive ? "Running" : "Offline"}
                  {epoch && epoch > 0 ? ` \u00B7 ${heartbeatAge(epoch)}` : ""}
                </span>
              </div>
            );
          })}
        </section>
      ) : null}

      {/* ── Runtime Tab ────────────────────────────────────────── */}
      {tab === "runtime" ? (
        <section className="card">
          <RuntimeRow label="Is Running" value={status?.is_running ? "Yes" : "No"} />
          <RuntimeRow label="Trading Active" value={status?.trading_active ? "Yes" : "No"} />
          <RuntimeRow label="Trading Mode" value={status?.mode ?? "-"} />
          <RuntimeRow label="Market Status" value={status?.market_status ?? "-"} />
          <RuntimeRow label="Session Date" value={status?.session_date ?? "-"} />
          <RuntimeRow label="Instance ID" value={status?.instance_id ?? "-"} mono />

          <div className="section-title mt-4">Positions</div>
          <RuntimeRow label="Active Positions" value={String(status?.active_positions ?? 0)} />
          <RuntimeRow label="Closed Positions" value={String(status?.closed_positions ?? 0)} />

          <div className="section-title mt-4">PnL</div>
          <RuntimeRow label="Total PnL" value={formatRupee(status?.pnl?.total ?? 0)} className={pnlClass(status?.pnl?.total ?? 0)} />
          <RuntimeRow label="Realized" value={formatRupee(status?.pnl?.realized ?? 0)} className={pnlClass(status?.pnl?.realized ?? 0)} />
          <RuntimeRow label="Unrealized" value={formatRupee(status?.pnl?.unrealized ?? 0)} className={pnlClass(status?.pnl?.unrealized ?? 0)} />

          <div className="section-title mt-4">Scheduler</div>
          <RuntimeRow label="Scheduler Phase" value={status?.scheduler_phase ?? "-"} />
          <RuntimeRow label="Auto Continue" value={status?.auto_continue_daily === undefined ? "-" : status.auto_continue_daily ? "Yes" : "No"} />

          <div className="section-title mt-4">Polling</div>
          <RuntimeRow label="Connected" value={connected ? "Yes" : "No"} className={connected ? "text-success" : "text-danger"} />
          <RuntimeRow label="Last Status Poll" value={formatTimestamp(lastStatusAt)} />
          <RuntimeRow label="Last Positions Poll" value={formatTimestamp(lastPositionsAt)} />
        </section>
      ) : null}
    </div>
  );
}

interface RuntimeRowProps {
  label: string;
  value: string;
  mono?: boolean;
  className?: string;
}

function RuntimeRow({ label, value, mono, className }: RuntimeRowProps) {
  return (
    <div className="form-row">
      <div className="form-row-left">
        <span className="text-muted text-sm">{label}</span>
      </div>
      <div className="form-row-right">
        <span className={`text-sm font-bold ${mono ? "text-mono" : ""} ${className ?? ""}`}>
          {value}
        </span>
      </div>
    </div>
  );
}
