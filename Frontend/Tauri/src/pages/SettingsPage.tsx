import { useEffect, useState } from "react";
import { useAppConfig } from "../state/AppConfigContext";
import type { AppConfig } from "../types";

/* ──────────────────────────────────────────────────────────────
   Settings Page — Local app preferences (stored on disk).
   Theme applies instantly; Auto Refresh applies instantly.
   Backend and Polling sections have per-card Save buttons.
   ────────────────────────────────────────────────────────────── */

type ThemeId = AppConfig["preferences"]["theme"];

const THEMES: { id: ThemeId; label: string }[] = [
  { id: "deep_ocean", label: "Deep Ocean" },
  { id: "snow_graphite", label: "Snow Graphite" },
  { id: "terminal_green", label: "Nord" },
];

export function SettingsPage() {
  const { config, updateConfig, persistNow } = useAppConfig();

  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);

  /* ── Backend Connection ────────────────────────────────────── */
  const [baseUrl, setBaseUrl] = useState(config.backend.baseUrl);
  const [username, setUsername] = useState(config.backend.username);
  const [password, setPassword] = useState(config.backend.password);

  /* ── Polling ───────────────────────────────────────────────── */
  const [statusMs, setStatusMs] = useState(String(config.polling.statusMs));
  const [positionsMs, setPositionsMs] = useState(String(config.polling.positionsMs));
  const [logsMs, setLogsMs] = useState(String(config.polling.logsMs));

  /* ── Keep local state in sync when config changes externally ─ */
  useEffect(() => {
    setBaseUrl(config.backend.baseUrl);
    setUsername(config.backend.username);
    setPassword(config.backend.password);
    setStatusMs(String(config.polling.statusMs));
    setPositionsMs(String(config.polling.positionsMs));
    setLogsMs(String(config.polling.logsMs));
  }, [config]);

  function flash(message: string, ok = true) {
    setToast({ message, ok });
    setTimeout(() => setToast(null), 3000);
  }

  /* ── Theme: apply immediately on click ──────────────────────── */
  function applyTheme(id: ThemeId) {
    updateConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      preferences: { ...prev.preferences, theme: id },
    }));
    void persistNow();
  }

  /* ── Auto Refresh: apply immediately on toggle ───────────────── */
  function applyAutoRefresh(value: boolean) {
    updateConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      preferences: { ...prev.preferences, autoRefresh: value },
    }));
    void persistNow();
  }

  /* ── Save backend connection settings ───────────────────────── */
  async function saveBackend() {
    updateConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      backend: {
        baseUrl: baseUrl.trim(),
        username: username.trim(),
        password,
      },
    }));
    await persistNow();
    flash("Backend settings saved");
  }

  /* ── Save polling interval settings ─────────────────────────── */
  async function savePolling() {
    updateConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      polling: {
        statusMs: Number(statusMs) || prev.polling.statusMs,
        positionsMs: Number(positionsMs) || prev.polling.positionsMs,
        logsMs: Number(logsMs) || prev.polling.logsMs,
      },
    }));
    await persistNow();
    flash("Polling intervals saved");
  }

  return (
    <div className="page-stack">
      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      {/* ── Appearance ───────────────────────────────────────────── */}
      <section className="card">
        <div className="card-header">
          <h4>Appearance</h4>
        </div>

        <div className="form-group mb-4">
          <label className="form-label">Theme</label>
          <div className="flex gap-2 mt-2">
            {THEMES.map((t) => (
              <button
                key={t.id}
                type="button"
                className={`btn sm ${config.preferences.theme === t.id ? "primary" : "ghost"}`}
                onClick={() => applyTheme(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="form-row">
          <div className="form-row-left">
            <div className="form-label">Auto Refresh</div>
            <div className="form-desc">Enable automatic polling for status and positions</div>
          </div>
          <div className="form-row-right">
            <label className="switch">
              <input
                type="checkbox"
                checked={config.preferences.autoRefresh}
                onChange={(e) => applyAutoRefresh(e.target.checked)}
              />
              <span className="switch-slider" />
            </label>
          </div>
        </div>
      </section>

      {/* ── Backend Connection ────────────────────────────────────── */}
      <section className="card">
        <div className="card-header">
          <h4>Backend Connection</h4>
          <button type="button" className="btn primary sm" onClick={() => void saveBackend()}>
            Save
          </button>
        </div>
        <div className="form-group mb-4">
          <label className="form-label">Backend URL</label>
          <input
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="http://127.0.0.1:8080"
          />
        </div>
        <div className="form-group mb-4">
          <label className="form-label">Username</label>
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="admin"
          />
        </div>
        <div className="form-group mb-4">
          <label className="form-label">Password</label>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
      </section>

      {/* ── Polling Intervals ────────────────────────────────────── */}
      <section className="card">
        <div className="card-header">
          <h4>Polling Intervals</h4>
          <button type="button" className="btn primary sm" onClick={() => void savePolling()}>
            Save
          </button>
        </div>
        <div className="form-group mb-4">
          <label className="form-label">Status Poll (ms)</label>
          <input
            type="number"
            value={statusMs}
            onChange={(e) => setStatusMs(e.target.value)}
            style={{ fontFamily: "var(--font-mono)" }}
          />
        </div>
        <div className="form-group mb-4">
          <label className="form-label">Positions Poll (ms)</label>
          <input
            type="number"
            value={positionsMs}
            onChange={(e) => setPositionsMs(e.target.value)}
            style={{ fontFamily: "var(--font-mono)" }}
          />
        </div>
        <div className="form-group mb-4">
          <label className="form-label">Logs Poll (ms)</label>
          <input
            type="number"
            value={logsMs}
            onChange={(e) => setLogsMs(e.target.value)}
            style={{ fontFamily: "var(--font-mono)" }}
          />
        </div>
      </section>

      {/* ── About ───────────────────────────────────────────────── */}
      <section className="card">
        <div className="card-header">
          <h4>About</h4>
        </div>
        <div className="flex flex-col gap-2">
          {[
            ["System", "Rank Momentum v2"],
            ["Broker", "Upstox v2"],
            ["Strategy", "Rank-1 Overtake Momentum"],
            ["Backend", "FastAPI + Python"],
            ["GUI Framework", "Tauri + React"],
          ].map(([label, value]) => (
            <div key={label} className="flex justify-between items-center" style={{ padding: "6px 0" }}>
              <span className="text-muted text-sm">{label}</span>
              <span className="text-sm">{value}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
