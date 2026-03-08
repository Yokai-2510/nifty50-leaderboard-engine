import { useCallback, useEffect, useRef, useState } from "react";
import { SwitchField, InputField, SelectField, FormSection } from "../components/FormField";
import { useRuntimeActions } from "../state/RuntimeContext";

const TABS = [
  "Broker", "Auth", "Market", "Data", "Snapshots",
  "Terminal", "Google Sheets", "Services", "API Server",
] as const;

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
  const [config, setConfig] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<(typeof TABS)[number]>(TABS[0]);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const loadedRef = useRef(false);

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

  if (loading || !config) {
    return (
      <div className="page-stack">
        <p className="text-muted">{loading ? "Loading system config..." : "Failed to load config."}</p>
      </div>
    );
  }

  return (
    <div className="page-stack">
      <div className="save-bar">
        <span className={`save-status ${dirty ? "dirty" : ""}`}>
          {dirty ? "Unsaved changes" : "All changes saved"}
        </span>
        <button type="button" className="btn primary sm" disabled={saving || !dirty} onClick={() => void handleSave()}>
          {saving ? "Saving..." : "Save"}
        </button>
      </div>

      {toast ? <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div> : null}

      <div className="tab-bar">
        {TABS.map((t) => (
          <button key={t} type="button" className={`tab-btn${tab === t ? " active" : ""}`} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>

      {tab === "Broker" && (
        <>
          <FormSection title="API TIMEOUTS">
            <InputField label="Order Rate Limit" keyPath="broker.api.order_rate_limit" config={config} onPatch={onPatch} type="number" suffix="req/s" />
            <InputField label="Position Rate Limit" keyPath="broker.api.position_rate_limit" config={config} onPatch={onPatch} type="number" suffix="req/s" />
            <InputField label="Order Request Timeout" keyPath="broker.api.order_request_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Position Sync Timeout" keyPath="broker.api.position_sync_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Nifty Fetch Timeout" keyPath="broker.api.nifty_fetch_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Master Contract Timeout" keyPath="broker.api.master_contract_timeout" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Browser Auth Timeout" keyPath="broker.api.browser_auth_timeout_ms" config={config} onPatch={onPatch} type="number" suffix="ms" />
          </FormSection>
          <FormSection title="FORCE FETCH">
            <SwitchField label="Force Login" desc="Always re-authenticate" keyPath="broker.force_fetch.login" config={config} onPatch={onPatch} />
            <SwitchField label="Force Nifty 50" keyPath="broker.force_fetch.nifty50" config={config} onPatch={onPatch} />
            <SwitchField label="Force Instruments" keyPath="broker.force_fetch.instruments" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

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
            <InputField label="Lookback Seconds" keyPath="market.websocket.smart_buffer.lookback_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Capture Interval" keyPath="market.websocket.smart_buffer.capture_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Heartbeat Interval" keyPath="market.websocket.heartbeat_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Log Interval" keyPath="market.websocket.log_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
        </>
      )}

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

      {tab === "Snapshots" && (
        <>
          <FormSection title="PRE-MARKET 09:08">
            <SwitchField label="Enabled" keyPath="snapshots.pre_market_09_08.enabled" config={config} onPatch={onPatch} />
            <InputField label="Time" keyPath="snapshots.pre_market_09_08.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.pre_market_09_08.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="PRE-SETTLEMENT 09:10">
            <SwitchField label="Enabled" keyPath="snapshots.pre_market_settlement_09_10.enabled" config={config} onPatch={onPatch} />
            <InputField label="Time" keyPath="snapshots.pre_market_settlement_09_10.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.pre_market_settlement_09_10.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="MARKET OPEN 09:15">
            <SwitchField label="Enabled" keyPath="snapshots.market_open_09_15.enabled" config={config} onPatch={onPatch} />
            <InputField label="Time" keyPath="snapshots.market_open_09_15.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.market_open_09_15.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="EOD 15:30">
            <SwitchField label="Enabled" keyPath="snapshots.eod_15_30.enabled" config={config} onPatch={onPatch} />
            <InputField label="Time" keyPath="snapshots.eod_15_30.time" config={config} onPatch={onPatch} />
            <InputField label="Window" keyPath="snapshots.eod_15_30.window_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="LIVE LEADERBOARD">
            <SwitchField label="Enabled" keyPath="snapshots.live_leaderboard.enabled" config={config} onPatch={onPatch} />
            <InputField label="Update Interval" keyPath="snapshots.live_leaderboard.update_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
        </>
      )}

      {tab === "Terminal" && (
        <>
          <FormSection title="TERMINAL DASHBOARD">
            <InputField label="Refresh Interval" keyPath="display.interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <SwitchField label="Clear Screen" keyPath="display.clear_screen" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="VISIBLE SECTIONS">
            <SwitchField label="System" keyPath="display.sections.system" config={config} onPatch={onPatch} />
            <SwitchField label="Capital" keyPath="display.sections.capital" config={config} onPatch={onPatch} />
            <SwitchField label="Leaderboard" keyPath="display.sections.leaderboard" config={config} onPatch={onPatch} />
            <SwitchField label="Signals" keyPath="display.sections.signals" config={config} onPatch={onPatch} />
            <SwitchField label="Positions" keyPath="display.sections.positions" config={config} onPatch={onPatch} />
            <SwitchField label="PnL" keyPath="display.sections.pnl" config={config} onPatch={onPatch} />
            <SwitchField label="Heartbeats" keyPath="display.sections.heartbeats" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

      {tab === "Google Sheets" && (
        <>
          <FormSection title="GOOGLE SHEETS">
            <SwitchField label="Enabled" keyPath="google_sheets.enabled" config={config} onPatch={onPatch} />
            <InputField label="Spreadsheet ID" keyPath="google_sheets.spreadsheet_id" config={config} onPatch={onPatch} width="lg" />
            <InputField label="Spreadsheet Name" keyPath="google_sheets.spreadsheet_name" config={config} onPatch={onPatch} width="lg" />
            <InputField label="Update Interval" keyPath="google_sheets.update_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
            <InputField label="Reconnect Retry" keyPath="google_sheets.reconnect_retry_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="STARTUP BEHAVIOUR">
            <SwitchField label="Clear on Startup" keyPath="google_sheets.clear_sheet_on_startup" config={config} onPatch={onPatch} />
            <SwitchField label="Format on Start" keyPath="google_sheets.format_on_start" config={config} onPatch={onPatch} />
            <SwitchField label="Reuse Existing" keyPath="google_sheets.reuse_existing_by_title" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

      {tab === "Services" && (
        <>
          <FormSection title="BACKGROUND SERVICE">
            <InputField label="Capital Sync Interval" keyPath="services.background_service.capital_sync_interval_seconds" config={config} onPatch={onPatch} type="number" suffix="sec" />
          </FormSection>
          <FormSection title="SESSION RESTORE">
            <SwitchField label="Resume on Restart" keyPath="services.resume.resume_on_restart" config={config} onPatch={onPatch} />
            <SwitchField label="Close Positions on Startup" keyPath="services.resume.close_positions_on_startup" config={config} onPatch={onPatch} />
          </FormSection>
          <FormSection title="STARTUP DIAGNOSTICS">
            <SwitchField label="Print Capital" keyPath="services.startup_diagnostics.print_capital" config={config} onPatch={onPatch} />
            <SwitchField label="Print Broker Positions" keyPath="services.startup_diagnostics.print_broker_positions" config={config} onPatch={onPatch} />
            <SwitchField label="Print Session Stats" keyPath="services.startup_diagnostics.print_session_stats" config={config} onPatch={onPatch} />
            <SwitchField label="Print Leaderboard" keyPath="services.startup_diagnostics.print_leaderboard" config={config} onPatch={onPatch} />
          </FormSection>
        </>
      )}

      {tab === "API Server" && (
        <FormSection title="FASTAPI REST SERVER">
          <SwitchField label="Enabled" keyPath="api_server.enabled" config={config} onPatch={onPatch} />
          <InputField label="Host" keyPath="api_server.host" config={config} onPatch={onPatch} width="lg" />
          <InputField label="Port" keyPath="api_server.port" config={config} onPatch={onPatch} type="number" width="sm" />
          <InputField label="Instance ID" keyPath="api_server.instance_id" config={config} onPatch={onPatch} />
        </FormSection>
      )}
    </div>
  );
}
