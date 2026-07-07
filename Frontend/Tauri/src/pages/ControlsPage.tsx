import { useEffect, useState } from "react";
import type { BackendStatus, ControlResult } from "../types";
import { useRuntimeActions } from "../state/RuntimeContext";

interface ControlsPageProps {
  status: BackendStatus | null;
  activeCount: number;
  onControl: (action: "start" | "stop" | "exitAll") => Promise<ControlResult>;
}

interface StaticIpState {
  loading: boolean;
  registered: Record<string, unknown> | null;
  publicIp: string;
  error: string | null;
}

export function ControlsPage({ status, activeCount, onControl }: ControlsPageProps) {
  const actions = useRuntimeActions();

  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [showKillConfirm, setShowKillConfirm] = useState(false);
  const [ipState, setIpState] = useState<StaticIpState>({ loading: false, registered: null, publicIp: "", error: null });
  const [newIp, setNewIp] = useState("");
  const [ipConfirmText, setIpConfirmText] = useState("");
  const [showIpConfirm, setShowIpConfirm] = useState(false);

  const isRunning = status?.trading_active ?? false;
  const isPaused = status?.manual_pause ?? false;
  const autoContinue = status?.auto_continue_daily ?? true;
  const marketStatus = (status?.market_status ?? "").toLowerCase();
  const isMarketLive = marketStatus === "open" || marketStatus === "market_open" || marketStatus.includes("pre");

  function flash(message: string, ok: boolean) {
    setToast({ message, ok });
    setTimeout(() => setToast(null), 4000);
  }

  async function trigger(action: "start" | "stop" | "exitAll") {
    setBusy(action);
    try {
      const res = await onControl(action);
      flash(res.message || (res.ok ? "Done" : "Action failed"), res.ok ?? false);
    } catch {
      flash("Request failed", false);
    }
    setBusy(null);
  }

  async function toggleAutoContinue() {
    setBusy("autoContinue");
    try {
      const res = await actions.setAutoContinue(!autoContinue);
      flash(res.ok ? `Auto-trade ${!autoContinue ? "enabled" : "disabled"}` : "Failed to toggle", res.ok ?? false);
    } catch {
      flash("Request failed", false);
    }
    setBusy(null);
  }

  async function handleKillSwitch() {
    setShowKillConfirm(false);
    setBusy("killSwitch");
    try {
      const res = await actions.runControl("killSwitch");
      flash(res.message || (res.ok ? "Kill switch activated" : "Kill switch failed"), res.ok ?? false);
    } catch {
      flash("Kill switch request failed", false);
    }
    setBusy(null);
  }

  function friendlyIpError(message: string | undefined): string {
    const raw = message || "Failed to load";
    if (/UDAPI100050|invalid token|401/i.test(raw)) {
      return "Broker token expired or not yet issued — registered IPs will show after the next login (pre-market auth around 08:00 IST).";
    }
    if (/No access token/i.test(raw)) {
      return "Not authenticated with the broker yet — registered IPs will show after the next login (pre-market auth around 08:00 IST).";
    }
    return raw;
  }

  async function loadStaticIp() {
    setIpState((prev) => ({ ...prev, loading: true, error: null }));
    const res = await actions.getStaticIp();
    if (res && res.ok) {
      setIpState({ loading: false, registered: res.registered ?? null, publicIp: res.public_ip ?? "", error: null });
    } else {
      setIpState({ loading: false, registered: null, publicIp: res?.public_ip ?? "", error: friendlyIpError(res?.message) });
    }
  }

  useEffect(() => { void loadStaticIp(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  async function submitIpUpdate() {
    if (ipConfirmText !== "UPDATE IP") return;
    setShowIpConfirm(false);
    setIpConfirmText("");
    setBusy("staticIp");
    try {
      const res = await actions.updateStaticIp(newIp.trim());
      if (res.ok) {
        flash(res.tokens_invalidated
          ? "Static IP updated — ALL ACCESS TOKENS INVALIDATED, re-authenticate now"
          : "Static IP updated", true);
        setNewIp("");
        await loadStaticIp();
      } else {
        flash(res.message || "Static IP update failed", false);
      }
    } catch {
      flash("Static IP request failed", false);
    }
    setBusy(null);
  }

  const tradingStatus = isRunning
    ? { label: "ONLINE", color: "var(--success)" }
    : isPaused
      ? { label: "PAUSED", color: "var(--warning)" }
      : { label: "OFFLINE", color: "var(--danger)" };

  const registered = ipState.registered ?? {};

  return (
    <div className="page-stack">
      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      {/* Trading controls */}
      <section className="panel">
        <div className="panel-head">
          <h3>Trading Controls</h3>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span style={{ width: 10, height: 10, borderRadius: "50%", backgroundColor: tradingStatus.color, display: "inline-block" }} />
            <span style={{ fontWeight: 600, fontSize: 13 }}>{tradingStatus.label}</span>
          </div>
        </div>
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", padding: "8px 0" }}>
          <button
            type="button"
            className={`toggle-btn ${isRunning ? "active" : "paused"}`}
            disabled={!isMarketLive || busy !== null}
            title={!isMarketLive ? "Only available during market hours" : ""}
            onClick={() => void trigger(isRunning ? "stop" : "start")}
          >
            {busy === "start" || busy === "stop" ? "..." : isRunning ? "Pause Trading" : "Resume Trading"}
          </button>
          <button
            type="button"
            className={`btn sm ${autoContinue ? "primary" : "ghost"}`}
            disabled={busy !== null}
            title={autoContinue ? "Auto-trade is ON — will trade next day" : "Auto-trade is OFF — will NOT trade next day"}
            onClick={() => void toggleAutoContinue()}
          >
            {busy === "autoContinue" ? "..." : autoContinue ? "Auto-Trade: ON" : "Auto-Trade: OFF"}
          </button>
          <button
            type="button"
            className="btn danger sm"
            disabled={busy !== null || activeCount === 0}
            title={activeCount === 0 ? "No active positions" : "Exit all open positions"}
            onClick={() => void trigger("exitAll")}
          >
            {busy === "exitAll" ? "Exiting..." : `Exit All Positions${activeCount > 0 ? ` (${activeCount})` : ""}`}
          </button>
        </div>
      </section>

      {/* Kill switch */}
      <section className="panel" style={{ border: "1px solid var(--danger)" }}>
        <div className="panel-head">
          <h3 style={{ color: "var(--danger)" }}>Kill Switch</h3>
        </div>
        <p className="text-muted" style={{ fontSize: 13, marginBottom: 12 }}>
          Immediately exits all open positions and halts trading for the rest of the day. Cannot be undone.
        </p>
        <button
          type="button"
          className="btn sm"
          disabled={busy !== null}
          onClick={() => setShowKillConfirm(true)}
          style={{ backgroundColor: "var(--danger)", color: "#fff", fontWeight: 700, border: "2px solid var(--danger)", textTransform: "uppercase", letterSpacing: "1px", fontSize: 11 }}
        >
          {busy === "killSwitch" ? "..." : "Activate Kill Switch"}
        </button>
      </section>

      {/* Static IP management */}
      <section className="panel">
        <div className="panel-head" style={{ justifyContent: "space-between" }}>
          <h3>Broker Static IP</h3>
          <button type="button" className="btn ghost sm" disabled={ipState.loading} onClick={() => void loadStaticIp()}>
            {ipState.loading ? "Loading..." : "Refresh"}
          </button>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12, marginBottom: 14 }}>
          <div className="info-card">
            <div className="info-card-header">Registered Primary</div>
            <div className="text-mono" style={{ fontSize: 15, fontWeight: 700, padding: "6px 0" }}>
              {String(registered.primary_ip ?? "—")}
            </div>
          </div>
          <div className="info-card">
            <div className="info-card-header">Registered Secondary</div>
            <div className="text-mono" style={{ fontSize: 15, fontWeight: 700, padding: "6px 0" }}>
              {String(registered.secondary_ip ?? "—")}
            </div>
          </div>
          <div className="info-card">
            <div className="info-card-header">This Server&apos;s Public IP</div>
            <div className="text-mono" style={{ fontSize: 15, fontWeight: 700, padding: "6px 0" }}>
              {ipState.publicIp || "—"}
            </div>
          </div>
        </div>
        {ipState.error && <p className="text-danger" style={{ fontSize: 12, marginBottom: 8 }}>{ipState.error}</p>}
        <div className="card" style={{ padding: "12px 16px", border: "1px solid var(--warning)", background: "rgba(255,193,7,0.06)", marginBottom: 12 }}>
          <span style={{ fontWeight: 600, color: "var(--warning)", fontSize: 12 }}>
            WARNING: updating the static IP INVALIDATES all access tokens immediately and Upstox allows only ONE update per calendar week.
          </span>
        </div>
        <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
          <input
            type="text"
            value={newIp}
            placeholder={ipState.publicIp ? `New primary IP (this server: ${ipState.publicIp})` : "New primary IP (e.g. 13.235.100.86)"}
            onChange={(e) => setNewIp(e.target.value)}
            style={{ minWidth: 300 }}
          />
          {ipState.publicIp && newIp.trim() !== ipState.publicIp && (
            <button
              type="button"
              className="btn ghost sm"
              title="Fill with this server's current public IP"
              onClick={() => setNewIp(ipState.publicIp)}
            >
              Use this server&apos;s IP ({ipState.publicIp})
            </button>
          )}
          <button
            type="button"
            className="btn danger sm"
            disabled={busy !== null || !/^\d{1,3}(\.\d{1,3}){3}$/.test(newIp.trim())}
            onClick={() => setShowIpConfirm(true)}
          >
            {busy === "staticIp" ? "Updating..." : "Update Static IP"}
          </button>
        </div>
      </section>

      {/* Kill switch confirm modal */}
      {showKillConfirm && (
        <div className="modal-backdrop" onClick={() => setShowKillConfirm(false)}>
          <div className="modal-box" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 400, textAlign: "center" }}>
            <div style={{ padding: "24px 20px" }}>
              <div style={{ fontSize: 36, marginBottom: 12 }}>&#9888;</div>
              <h3 style={{ marginBottom: 8 }}>Activate Kill Switch?</h3>
              <p className="text-muted" style={{ fontSize: 13, marginBottom: 20 }}>
                This will immediately exit all open positions and halt trading for the rest of the day.
              </p>
              <div style={{ display: "flex", gap: 12, justifyContent: "center" }}>
                <button type="button" className="btn ghost" onClick={() => setShowKillConfirm(false)}>Cancel</button>
                <button
                  type="button"
                  className="btn sm"
                  onClick={() => void handleKillSwitch()}
                  style={{ backgroundColor: "var(--danger)", color: "#fff", fontWeight: 700, border: "2px solid var(--danger)" }}
                >
                  Confirm Kill Switch
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Static IP confirm modal (typed confirmation) */}
      {showIpConfirm && (
        <div className="modal-backdrop" onClick={() => setShowIpConfirm(false)}>
          <div className="modal-box" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 460 }}>
            <div style={{ padding: "24px 20px" }}>
              <h3 style={{ marginBottom: 8, color: "var(--danger)" }}>Update Static IP to {newIp.trim()}?</h3>
              <p className="text-muted" style={{ fontSize: 13, marginBottom: 8 }}>
                All access tokens will be INVALIDATED immediately — the system must re-authenticate
                before it can trade again. Upstox permits one update per calendar week.
              </p>
              <p className="text-muted" style={{ fontSize: 13, marginBottom: 12 }}>
                Type <strong>UPDATE IP</strong> to confirm:
              </p>
              <input
                type="text"
                value={ipConfirmText}
                onChange={(e) => setIpConfirmText(e.target.value)}
                placeholder="UPDATE IP"
                style={{ width: "100%", marginBottom: 16 }}
              />
              <div style={{ display: "flex", gap: 12, justifyContent: "flex-end" }}>
                <button type="button" className="btn ghost" onClick={() => { setShowIpConfirm(false); setIpConfirmText(""); }}>Cancel</button>
                <button
                  type="button"
                  className="btn sm"
                  disabled={ipConfirmText !== "UPDATE IP"}
                  onClick={() => void submitIpUpdate()}
                  style={{ backgroundColor: "var(--danger)", color: "#fff", fontWeight: 700, border: "2px solid var(--danger)" }}
                >
                  Confirm Update
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
