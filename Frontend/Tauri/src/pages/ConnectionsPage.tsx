import { useState } from "react";
import { StatCard } from "../components/StatCard";
import { useRuntime } from "../state/RuntimeContext";

export function ConnectionsPage() {
  const { state, actions } = useRuntime();
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  async function trigger(action: "start" | "stop" | "exitAll" | "shutdown" | "restart") {
    setBusy(action);
    const result = await actions.runControl(action);
    setMessage(result.message || (result.ok ? "Action completed" : "Action failed"));
    setBusy(null);
  }

  async function testConnectivity() {
    setBusy("connectivity");
    const result = await actions.runConnectivityTest();
    setMessage(result ? "Connectivity checks completed" : "Connectivity check failed");
    setBusy(null);
  }

  return (
    <div className="page-stack">
      {message ? <section className="toast">{message}</section> : null}

      <section className="card-grid">
        <StatCard
          title="Backend State"
          value={state.connectivity?.backend ? "Healthy" : "Unknown"}
          tone={state.connectivity?.backend ? "good" : "warn"}
        />
        <StatCard
          title="Upstox API"
          value={state.connectivity?.upstox ? "Reachable" : "Not verified"}
          tone={state.connectivity?.upstox ? "good" : "warn"}
        />
        <StatCard
          title="Google Sheets"
          value={state.connectivity?.google_sheets ? "Reachable" : "Not verified"}
          tone={state.connectivity?.google_sheets ? "good" : "warn"}
        />
      </section>

      <section className="panel">
        <div className="panel-head">
          <h3>Controls</h3>
          <button type="button" className="btn ghost" onClick={() => void testConnectivity()} disabled={busy !== null}>
            {busy === "connectivity" ? "Testing..." : "Test Connectivity"}
          </button>
        </div>
        <div className="row-actions">
          <button
            type="button"
            className="btn success"
            onClick={() => void trigger("start")}
            disabled={busy !== null}
          >
            Resume Trading
          </button>
          <button type="button" className="btn warn" onClick={() => void trigger("stop")} disabled={busy !== null}>
            Pause Trading
          </button>
          <button type="button" className="btn danger" onClick={() => void trigger("exitAll")} disabled={busy !== null}>
            Exit All
          </button>
          <button
            type="button"
            className="btn ghost"
            onClick={() => void trigger("restart")}
            disabled={busy !== null}
          >
            Restart Flag
          </button>
          <button
            type="button"
            className="btn ghost"
            onClick={() => void trigger("shutdown")}
            disabled={busy !== null}
          >
            Shutdown Flag
          </button>
        </div>
      </section>
    </div>
  );
}

