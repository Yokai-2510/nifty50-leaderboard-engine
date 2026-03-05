import { useEffect, useState } from "react";
import { useAppConfig } from "../state/AppConfigContext";

export function SettingsPage() {
  const { config, storagePath, updateConfig, persistNow } = useAppConfig();
  const [message, setMessage] = useState<string | null>(null);

  const [baseUrl, setBaseUrl] = useState(config.backend.baseUrl);
  const [username, setUsername] = useState(config.backend.username);
  const [password, setPassword] = useState(config.backend.password);
  const [statusMs, setStatusMs] = useState(String(config.polling.statusMs));
  const [positionsMs, setPositionsMs] = useState(String(config.polling.positionsMs));
  const [logsMs, setLogsMs] = useState(String(config.polling.logsMs));
  const [theme, setTheme] = useState(config.preferences.theme);
  const [accentHex, setAccentHex] = useState(config.preferences.accentHex);
  const [compactCards, setCompactCards] = useState(config.preferences.compactCards);
  const [autoRefresh, setAutoRefresh] = useState(config.preferences.autoRefresh);

  useEffect(() => {
    setBaseUrl(config.backend.baseUrl);
    setUsername(config.backend.username);
    setPassword(config.backend.password);
    setStatusMs(String(config.polling.statusMs));
    setPositionsMs(String(config.polling.positionsMs));
    setLogsMs(String(config.polling.logsMs));
    setTheme(config.preferences.theme);
    setAccentHex(config.preferences.accentHex);
    setCompactCards(config.preferences.compactCards);
    setAutoRefresh(config.preferences.autoRefresh);
  }, [config]);

  async function save() {
    updateConfig((prev) => ({
      ...prev,
      updatedAt: new Date().toISOString(),
      backend: {
        baseUrl: baseUrl.trim(),
        username: username.trim(),
        password,
      },
      polling: {
        statusMs: Number(statusMs),
        positionsMs: Number(positionsMs),
        logsMs: Number(logsMs),
      },
      preferences: {
        ...prev.preferences,
        theme,
        accentHex,
        compactCards,
        autoRefresh,
      },
    }));
    await persistNow();
    setMessage("Settings saved");
  }

  return (
    <div className="page-stack">
      {message ? <section className="toast">{message}</section> : null}
      <section className="panel">
        <div className="panel-head">
          <h3>App Settings</h3>
          <span>{storagePath}</span>
        </div>

        <div className="form-grid">
          <label>
            Backend URL
            <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
          </label>
          <label>
            Username
            <input value={username} onChange={(e) => setUsername(e.target.value)} />
          </label>
          <label>
            Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <label>
            Status Poll (ms)
            <input type="number" value={statusMs} onChange={(e) => setStatusMs(e.target.value)} />
          </label>
          <label>
            Positions Poll (ms)
            <input type="number" value={positionsMs} onChange={(e) => setPositionsMs(e.target.value)} />
          </label>
          <label>
            Logs Poll (ms)
            <input type="number" value={logsMs} onChange={(e) => setLogsMs(e.target.value)} />
          </label>
          <label>
            Theme
            <select value={theme} onChange={(e) => setTheme(e.target.value as typeof theme)}>
              <option value="deep_ocean">Deep Ocean</option>
              <option value="snow_graphite">Snow Graphite</option>
              <option value="terminal_green">Terminal Green</option>
            </select>
          </label>
          <label>
            Accent Color
            <input value={accentHex} onChange={(e) => setAccentHex(e.target.value)} />
          </label>
          <label className="checkbox">
            <input type="checkbox" checked={compactCards} onChange={(e) => setCompactCards(e.target.checked)} />
            Compact Cards
          </label>
          <label className="checkbox">
            <input type="checkbox" checked={autoRefresh} onChange={(e) => setAutoRefresh(e.target.checked)} />
            Auto Refresh Polling
          </label>
        </div>

        <div className="row-actions">
          <button type="button" className="btn primary" onClick={() => void save()}>
            Save Settings
          </button>
        </div>
      </section>
    </div>
  );
}

