import { useState } from "react";
import { useRuntime } from "../state/RuntimeContext";
import type { ConnectivityResult } from "../types";

/* ------------------------------------------------------------------
   Connections Page — Backend info, system controls, service health.
   ------------------------------------------------------------------ */

interface ConnService {
  key: keyof ConnectivityResult;
  label: string;
  desc: string;
  icon: string;
}

const SERVICES: ConnService[] = [
  { key: "backend", label: "Backend", desc: "FastAPI control plane on port 8080", icon: "\u2302" },
  { key: "upstox", label: "Upstox API", desc: "Broker REST + WebSocket connectivity", icon: "\u21C4" },
];

interface ControlAction {
  action: "start" | "stop" | "exitAll" | "restart" | "shutdown";
  label: string;
  desc: string;
  tone: string;
  icon: string;
}

const CONTROLS: ControlAction[] = [
  { action: "start", label: "Resume Trading", desc: "Unpause strategy execution", tone: "ctrl-success", icon: "\u25B6" },
  { action: "stop", label: "Pause Trading", desc: "Pause without exiting positions", tone: "", icon: "\u275A\u275A" },
  { action: "exitAll", label: "Exit All", desc: "Close every open position", tone: "ctrl-danger", icon: "\u2715" },
  { action: "restart", label: "Restart", desc: "Set restart flag for the backend", tone: "ctrl-accent", icon: "\u21BB" },
  { action: "shutdown", label: "Shutdown", desc: "Set shutdown flag for the backend", tone: "ctrl-danger", icon: "\u23FB" },
];

function schedulerBadge(phase: string | undefined): string {
  if (!phase) return "neutral";
  const p = phase.toUpperCase();
  if (p === "PHASE_1" || p === "PHASE_2") return "blue";
  if (p === "PHASE_1_DONE") return "green";
  if (p === "PHASE_1_FAIL") return "red";
  if (p === "STOPPED") return "red";
  return "neutral";
}

function pollAge(isoStr: string | null): string {
  if (!isoStr) return "-";
  const ageSec = Math.round((Date.now() - new Date(isoStr).getTime()) / 1000);
  if (ageSec < 0) return "just now";
  if (ageSec < 60) return `${ageSec}s ago`;
  return `${Math.floor(ageSec / 60)}m ${ageSec % 60}s ago`;
}

export function ConnectionsPage() {
  const { state, actions } = useRuntime();
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [testingService, setTestingService] = useState<string | null>(null);

  const conn = state.connectivity;
  const status = state.status;
  const preflight = status?.preflight_result ?? null;

  function flash(message: string, ok: boolean) {
    setToast({ message, ok });
    setTimeout(() => setToast(null), 4000);
  }

  async function testService(key: keyof ConnectivityResult) {
    setTestingService(key);
    const result = await actions.runConnectivityTest();
    if (result) {
      const ok = result[key] ?? false;
      flash(ok ? `${key} is reachable` : `${key} is unreachable`, ok);
    } else {
      flash("Connectivity check failed", false);
    }
    setTestingService(null);
  }

  async function triggerControl(action: ControlAction["action"]) {
    setBusy(action);
    setToast(null);
    const result = await actions.runControl(action);
    const ok = result.ok ?? false;
    flash(result.message || (ok ? "Action completed" : "Action failed"), ok);
    setBusy(null);
  }

  function dotClass(key: keyof ConnectivityResult): string {
    if (!conn) return "dot";
    return conn[key] ? "dot ok" : "dot down";
  }

  function statusLabel(key: keyof ConnectivityResult): string {
    if (!conn) return "Not tested";
    return conn[key] ? "Healthy" : "Unreachable";
  }

  function statusClass(key: keyof ConnectivityResult): string {
    if (!conn) return "text-muted";
    return conn[key] ? "text-success" : "text-danger";
  }

  return (
    <div className="page-stack">
      {toast ? (
        <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div>
      ) : null}

      {/* -- Backend Connection Info ------------------------------ */}
      <section className="card">
        <div className="card-header">
          <h4>Backend Connection</h4>
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "12px 32px", alignItems: "center", padding: "8px 0" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className={`service-dot ${state.connected ? "running" : "offline"}`} />
            <span className={state.connected ? "text-success" : "text-danger"} style={{ fontWeight: 700 }}>
              {state.connected ? "Connected" : "Disconnected"}
            </span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            <span className="text-muted" style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: 1 }}>Base URL</span>
            <span className="text-xs text-mono">{state.status ? "Configured" : "-"}</span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            <span className="text-muted" style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: 1 }}>Last Poll</span>
            <span className="text-xs text-mono">{pollAge(state.lastStatusAt)}</span>
          </div>
        </div>
      </section>

      {/* -- System Controls ------------------------------------- */}
      <section className="card">
        <div className="card-header">
          <h4>System Controls</h4>
        </div>
        <div className="control-grid">
          {CONTROLS.map((ctrl) => (
            <button
              key={ctrl.action}
              type="button"
              className={`control-btn ${ctrl.tone}`}
              disabled={busy !== null}
              onClick={() => void triggerControl(ctrl.action)}
            >
              <span className="ctrl-icon">{ctrl.icon}</span>
              <strong>{busy === ctrl.action ? `${ctrl.label}...` : ctrl.label}</strong>
              <span>{ctrl.desc}</span>
            </button>
          ))}
        </div>
      </section>

      {/* -- External Services ----------------------------------- */}
      <section className="card">
        <div className="card-header">
          <h4>External Services</h4>
        </div>
        <div className="conn-grid">
          {SERVICES.map((svc) => (
            <div className="conn-card" key={svc.key}>
              <div className="conn-card-head">
                <span className={dotClass(svc.key)} />
                <strong>{svc.label}</strong>
              </div>
              <span className={`conn-status ${statusClass(svc.key)}`}>
                {statusLabel(svc.key)}
              </span>
              <p>{svc.desc}</p>
              <button
                type="button"
                className="btn ghost mini"
                disabled={testingService !== null}
                onClick={() => void testService(svc.key)}
              >
                {testingService === svc.key ? "Testing..." : "Test"}
              </button>
            </div>
          ))}
        </div>
      </section>

      {/* -- Scheduler ------------------------------------------- */}
      <section className="card">
        <div className="card-header">
          <h4>Scheduler</h4>
        </div>
        <div className="flex gap-4 items-center" style={{ flexWrap: "wrap" }}>
          <div>
            <span className="text-muted text-xs">Phase</span>
            <div className="mt-2">
              <span className={`badge ${schedulerBadge(status?.scheduler_phase)}`}>
                {status?.scheduler_phase ?? "IDLE"}
              </span>
            </div>
          </div>
          <div>
            <span className="text-muted text-xs">Auto-Continue</span>
            <div className="mt-2">
              <span className={`badge ${status?.auto_continue_daily ? "green" : "neutral"}`}>
                {status?.auto_continue_daily ? "ON" : "OFF"}
              </span>
            </div>
          </div>
          {preflight ? (
            <div>
              <span className="text-muted text-xs">Preflight</span>
              <div className="mt-2">
                <span className={`badge ${preflight.passed ? "green" : "red"}`}>
                  {preflight.passed ? "PASSED" : "FAILED"}
                </span>
              </div>
            </div>
          ) : null}
        </div>

        {preflight?.checks && preflight.checks.length > 0 ? (
          <div className="check-list mt-4">
            {preflight.checks.map((chk, i) => (
              <div className="check-item" key={`${chk.name}-${i}`}>
                <span className={`check-icon ${chk.ok ? "text-success" : "text-danger"}`}>
                  {chk.ok ? "\u2713" : "\u2717"}
                </span>
                <span>{chk.name}</span>
                <span className="check-detail text-muted text-xs">{chk.detail}</span>
              </div>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
