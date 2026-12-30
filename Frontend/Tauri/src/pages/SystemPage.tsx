import { useCallback, useEffect, useRef, useState } from "react";
import { SwitchField, InputField, SelectField, FormSection } from "../components/FormField";
import { useRuntimeActions } from "../state/RuntimeContext";
import { useAppConfig } from "../state/AppConfigContext";
import type { AppConfig } from "../types";

const TABS = [
  "Broker", "Auth", "Market", "Data", "Snapshots", "Services", "Frontend",
] as const;

type ThemeId = AppConfig["preferences"]["theme"];

const THEMES: { id: ThemeId; label: string }[] = [
  { id: "obsidian", label: "Obsidian" },
  { id: "arctic", label: "Arctic" },
  { id: "midnight", label: "Midnight" },
  { id: "ember", label: "Ember" },
];

function setNested(obj: Record<string, unknown>, path: string, value: unknown): Record<string, unknown> {
  const clone = structuredClone(obj);
  const keys = path.split(".");
  let cursor: Record<string, unknown> = clone;
  for (let i = 0; i < keys.length - 1; i++) {
    if (!cursor[keys[i]] || typeof cursor[keys[i]] !== "object") cursor[keys[i]] = {};
    cursor = cursor[keys[i]] as Record<string, unknown>;
  }
  cursor[keys[keys.length - 1]] = value;
  return clone;
}

export function SystemPage() {
  const actions = useRuntimeActions();
  const { config: appConfig, updateConfig: updateAppConfig, persistNow } = useAppConfig();

  const [config, setConfig] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<(typeof TABS)[number]>(TABS[0]);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const loadedRef = useRef(false);

  /* -- Frontend tab local state --------------------------------- */
  const [baseUrl, setBaseUrl] = useState(appConfig.backend.baseUrl);
  const [username, setUsername] = useState(appConfig.backend.username);
  const [password, setPassword] = useState(appConfig.backend.password);
  const [statusMs, setStatusMs] = useState(String(appConfig.polling.statusMs));
  const [positionsMs, setPositionsMs] = useState(String(appConfig.polling.positionsMs));
  const [logsMs, setLogsMs] = useState(String(appConfig.polling.logsMs));
  const [leaderboardMs, setLeaderboardMs] = useState(String((appConfig.polling as Record<string, unknown>).leaderboardMs ?? 2000));

  useEffect(() => {
    setBaseUrl(appConfig.backend.baseUrl);
    setUsername(appConfig.backend.username);
    setPassword(appConfig.backend.password);
    setStatusMs(String(appConfig.polling.statusMs));
    setPositionsMs(String(appConfig.polling.positionsMs));
    setLogsMs(String(appConfig.polling.logsMs));
    setLeaderboardMs(String((appConfig.polling as Record<string, unknown>).leaderboardMs ?? 2000));
  }, [appConfig]);

  useEffect(() => {
    if (loadedRef.current) return;
    loadedRef.current = true;
    setLoading(true);
    actions.loadConfigFile("system").then((data) => {
      setConfig(data);
      setLoading(false);
    });
  }, [actions]);

  const onPatch = useCallback(
    async (keyPath: string, value: unknown): Promise<{ ok?: boolean }> => {
      setConfig((prev) => {
        if (!prev) return prev;
        return setNested(prev, keyPath, value);
      });
      setDirty(true);
      return { ok: true };
    },
    [],
  );

  async function handleSave() {
    if (!config) return;
    setSaving(true);
    setToast(null);
    const result = await actions.saveConfigFile("system", config);
    const ok = result.ok ?? false;
    setToast({ message: result.message || (ok ? "System config saved" : "Save failed"), ok });
    if (ok) setDirty(false);
    setSaving(false);
    setTimeout(() => setToast(null), 4000);
  }

  /* -- Frontend tab helpers ------------------------------------- */
  function flash(message: string, ok = true) {
    setToast({ message, ok });
    setTimeout(() => setToast(null), 3000);
  }

  function applyTheme(id: ThemeId) {
    updateAppConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      preferences: { ...prev.preferences, theme: id },
    }));
    void persistNow();
  }

  function applyAutoRefresh(value: boolean) {
    updateAppConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      preferences: { ...prev.preferences, autoRefresh: value },
    }));
    void persistNow();
  }

  async function saveBackend() {
    updateAppConfig((prev) => ({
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

  async function savePolling() {
    updateAppConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      polling: {
        statusMs: Number(statusMs) || prev.polling.statusMs,
        positionsMs: Number(positionsMs) || prev.polling.positionsMs,
        logsMs: Number(logsMs) || prev.polling.logsMs,
        leaderboardMs: prev.polling.leaderboardMs,
      },
    }));
    await persistNow();
    flash("Polling intervals saved");
  }

  if (loading || !config) {
    return (
      <div className="page-stack">
        <p className="text-muted">{loading ? "Loading system config..." : "Failed to load config."}</p>
      </div>
    );
  }

  return (
    <div className="page-stack">
      {/* -- Save Bar (for system config tabs, not Frontend tab) ----- */}
      {tab !== "Frontend" && (
        <div className="save-bar">
          <span className={`save-status ${dirty ? "dirty" : ""}`}>
            {dirty ? "Unsaved changes" : "All changes saved"}
          </span>
          <button type="button" className="btn primary sm" disabled={saving || !dirty} onClick={() => void handleSave()}>
            {saving ? "Saving..." : "Save"}
          </button>
        </div>
      )}

      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      <div className="tab-bar">
        {TABS.map((t) => (
          <button key={t} type="button" className={`tab-btn${tab === t ? " active" : ""}`} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>

      {/* ============================================================
          TAB: Broker (removed Force Fetch)
          ============================================================ */}
      {tab === "Broker" && (
        <FormSection title="API TIMEOUTS">
          <InputField label="Order Rate Limit" keyPath="broker.api.order_rate_limit" config={config} onPatch={onPatch} type="number" suffix="req/s" />
          <InputField label="Position Rate Limit" keyPath="broker.api.position_rate_limit" config={config} onPatch={onPatch} type="number" suffix="req/s" />
          <InputField label="Order Request Timeout" keyPath="broker.api.order_request_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Position Sync Timeout" keyPath="broker.api.position_sync_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Nifty Fetch Timeout" keyPath="broker.api.nifty_fetch_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Master Contract Timeout" keyPath="broker.api.master_contract_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
          <InputField label="Browser Auth Timeout" keyPath="broker.api.browser_auth_timeout_ms" config={config} onPatch={onPatch} type="number" suffix="ms" />
        </FormSection>
      )}

      {/* ============================================================
          TAB: Auth
          ============================================================ */}
      {tab === "Auth" && (
        <>
          <FormSection title="TOKEN MANAGEMENT">
            <InputField label="Token Reset Time" desc="HH:MM format" keyPath="auth.token_reset_time" config={config} onPatch={onPatch} />
            <InputField label="Token Expiry Buffer" keyPath="auth.token_expiry_buffer_min" config={config} onPatch={onPatch} type="number" suffix="min" />
          </FormSection>
          <FormSection title="BROWSER AUTH">
            <SwitchField label="Headless" desc="Run browser in invisible mode" keyPath="auth.headless" config={config} onPatch={onPatch} />
            <InputField label="Login Timeout" keyPath="auth.login_timeout_sec" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
        </>
      )}

      {/* ============================================================
          TAB: Market (removed smart_buffer fields, added off_hours_reconnect)
          ============================================================ */}
      {tab === "Market" && (
        <>
          <FormSection title="MARKET HOURS">
            <SwitchField label="Ignore Market Hours" desc="Bypass intraday guard" keyPath="market.ignore_market_hours" config={config} onPatch={onPatch} />
            <InputField label="Market Open" desc="HH:MM:SS" keyPath="market.timing.market_open" config={config} onPatch={onPatch} />
            <InputField label="Market Close" desc="HH:MM:SS" keyPath="market.timing.market_close" config={config} onPatch={onPatch} />
            <InputField label="Square-Off Time" desc="HH:MM:SS" keyPath="market.timing.square_off_time" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="MARKET CALENDAR">
            <SwitchField label="Enabled" desc="Call Upstox holiday API" keyPath="market.market_calendar.enabled" config={config} onPatch={onPatch} />
            <SwitchField label="Use API Timings" keyPath="market.market_calendar.use_api_timings" config={config} onPatch={onPatch} />
            <SwitchField label="Ignore Market Day" desc="Bypass weekend/holiday guard" keyPath="market.market_calendar.ignore_market_day" config={config} onPatch={onPatch} />
            <SelectField label="Exchange" keyPath="market.market_calendar.exchange" config={config} onPatch={onPatch} options={["NFO", "NSE"]} />
            <InputField label="API Timeout" keyPath="market.market_calendar.api_timeout_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <SwitchField label="Fallback on Error" keyPath="market.market_calendar.fallback_to_config_on_error" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="WEBSOCKET">
            <SelectField label="Subscription Mode" keyPath="market.websocket.subscription_mode" config={config} onPatch={onPatch} options={["full", "ltpc"]} />
            <InputField label="Heartbeat Interval" keyPath="market.websocket.heartbeat_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Log Interval" keyPath="market.websocket.log_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Off-Hours Reconnect Interval" keyPath="market.websocket.off_hours_reconnect_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
        </>
      )}

      {/* ============================================================
          TAB: Data
          ============================================================ */}
      {tab === "Data" && (
        <>
          <FormSection title="LOGGING">
            <SelectField label="Level" keyPath="data.logging.level" config={config} onPatch={onPatch} options={["DEBUG", "INFO", "WARNING", "ERROR"]} />
            <InputField label="Rotation Size" keyPath="data.logging.rotation_size_mb" config={config} onPatch={onPatch} type="number" suffix="MB" />
            <InputField label="Retention Days" keyPath="data.logging.retention_days" config={config} onPatch={onPatch} type="number" suffix="days" />
          </FormSection>
          <FormSection title="CLEAR ON STARTUP">
            <SwitchField label="Enabled" keyPath="data.clear_on_startup.enabled" config={config} onPatch={onPatch} />
            <SwitchField label="Clear Logs" keyPath="data.clear_on_startup.clear_logs" config={config} onPatch={onPatch} />
            <SwitchField label="Clear Snapshots" keyPath="data.clear_on_startup.clear_snapshots" config={config} onPatch={onPatch} />
            <SwitchField label="Clear Session State" keyPath="data.clear_on_startup.clear_session_state" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="DATA CLEANUP">
            <SwitchField label="Enabled" keyPath="data.data_cleanup.enabled" config={config} onPatch={onPatch} />
            <InputField label="Retention Days" keyPath="data.data_cleanup.retention_days" config={config} onPatch={onPatch} type="number" suffix="days" />
          </FormSection>
        </>
      )}

      {/* ============================================================
          TAB: Snapshots (dynamic timing UI)
          ============================================================ */}
      {tab === "Snapshots" && (
        <>
          <FormSection title="PRE-MARKET LEADERBOARD">
            <SwitchField label="Enabled" keyPath="snapshots.pre_market_09_08.enabled" config={config} onPatch={onPatch} />
            <SelectField label="Offset From" keyPath="snapshots.pre_market_09_08.offset_from" config={config} onPatch={onPatch} options={["market_open", "market_close"]} />
            <InputField label="Offset Minutes" keyPath="snapshots.pre_market_09_08.offset_minutes" config={config} onPatch={onPatch} type="number" suffix="min" />
            <InputField label="Fallback Time" desc="HH:MM:SS" keyPath="snapshots.pre_market_09_08.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.pre_market_09_08.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="POST SETTLEMENT">
            <SwitchField label="Enabled" keyPath="snapshots.pre_market_settlement_09_10.enabled" config={config} onPatch={onPatch} />
            <SelectField label="Offset From" keyPath="snapshots.pre_market_settlement_09_10.offset_from" config={config} onPatch={onPatch} options={["market_open", "market_close"]} />
            <InputField label="Offset Minutes" keyPath="snapshots.pre_market_settlement_09_10.offset_minutes" config={config} onPatch={onPatch} type="number" suffix="min" />
            <InputField label="Fallback Time" desc="HH:MM:SS" keyPath="snapshots.pre_market_settlement_09_10.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.pre_market_settlement_09_10.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="MARKET OPEN">
            <SwitchField label="Enabled" keyPath="snapshots.market_open_09_15.enabled" config={config} onPatch={onPatch} />
            <SelectField label="Offset From" keyPath="snapshots.market_open_09_15.offset_from" config={config} onPatch={onPatch} options={["market_open", "market_close"]} />
            <InputField label="Offset Minutes" keyPath="snapshots.market_open_09_15.offset_minutes" config={config} onPatch={onPatch} type="number" suffix="min" />
            <InputField label="Fallback Time" desc="HH:MM:SS" keyPath="snapshots.market_open_09_15.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.market_open_09_15.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="EOD">
            <SwitchField label="Enabled" keyPath="snapshots.eod_15_30.enabled" config={config} onPatch={onPatch} />
            <SelectField label="Offset From" keyPath="snapshots.eod_15_30.offset_from" config={config} onPatch={onPatch} options={["market_open", "market_close"]} />
            <InputField label="Offset Minutes" keyPath="snapshots.eod_15_30.offset_minutes" config={config} onPatch={onPatch} type="number" suffix="min" />
            <InputField label="Fallback Time" desc="HH:MM:SS" keyPath="snapshots.eod_15_30.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.eod_15_30.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="LIVE LEADERBOARD">
            <SwitchField label="Enabled" keyPath="snapshots.live_leaderboard.enabled" config={config} onPatch={onPatch} />
            <InputField label="Update Interval" keyPath="snapshots.live_leaderboard.update_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
        </>
      )}

      {/* ============================================================
          TAB: Services (updated, removed Startup Diagnostics, added scheduler)
          ============================================================ */}
      {tab === "Services" && (
        <>
          <FormSection title="BACKGROUND SERVICE">
            <InputField label="Capital Sync Interval" keyPath="services.background_service.capital_sync_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Off-Hours Sync Interval" keyPath="services.background_service.off_hours_sync_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="SESSION MANAGEMENT">
            <SwitchField label="Resume on Restart" keyPath="services.resume.resume_on_restart" config={config} onPatch={onPatch} />
            <SwitchField label="Close Positions on Startup" keyPath="services.resume.close_positions_on_startup" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="SYSTEM STATUS">
            <SwitchField label="Enabled" keyPath="services.system_status.enabled" config={config} onPatch={onPatch} />
            <InputField label="Update Interval" keyPath="services.system_status.update_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="DAILY SCHEDULER">
            <SwitchField label="Enabled" keyPath="daily_scheduler.enabled" config={config} onPatch={onPatch} />
            <InputField label="Premarket Check Time" desc="HH:MM format" keyPath="daily_scheduler.premarket_check_time" config={config} onPatch={onPatch} />
            <InputField label="Trading Start Offset" desc="Minutes before market open" keyPath="daily_scheduler.trading_start_offset_minutes" config={config} onPatch={onPatch} type="number" suffix="min" />
            <SwitchField label="Auto-Continue Daily" keyPath="daily_scheduler.auto_continue_daily" config={config} onPatch={onPatch} />
            <SwitchField label="Use Manual Timings" desc="Override automatic schedule times" keyPath="daily_scheduler.use_manual_timings" config={config} onPatch={onPatch} />
            <InputField label="Manual Phase 1 Time" desc="HH:MM format" keyPath="daily_scheduler.manual_phase1_time" config={config} onPatch={onPatch} />
            <InputField label="Manual Phase 2 Time" desc="HH:MM format" keyPath="daily_scheduler.manual_phase2_time" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

      {/* ============================================================
          TAB: Frontend (replaces SettingsPage)
          ============================================================ */}
      {tab === "Frontend" && (
        <>
          {/* Polling Intervals */}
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
            <div className="form-group mb-4">
              <label className="form-label">Leaderboard Poll (ms)</label>
              <input
                type="number"
                value={leaderboardMs}
                onChange={(e) => setLeaderboardMs(e.target.value)}
                style={{ fontFamily: "var(--font-mono)" }}
              />
            </div>
          </section>

          {/* Appearance */}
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
                    className={`btn sm ${appConfig.preferences.theme === t.id ? "primary" : "ghost"}`}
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
                    checked={appConfig.preferences.autoRefresh}
                    onChange={(e) => applyAutoRefresh(e.target.checked)}
                  />
                  <span className="switch-slider" />
                </label>
              </div>
            </div>
          </section>

          {/* Backend Connection */}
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
              <label className="form-label">Password (this session)</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
          </section>
        </>
      )}
    </div>
  );
}
