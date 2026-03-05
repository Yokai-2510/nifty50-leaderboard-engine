import { useMemo, useState, type CSSProperties } from "react";
import { AppConfigProvider, useAppConfig } from "./state/AppConfigContext";
import { RuntimeProvider, useRuntime } from "./state/RuntimeContext";
import { Sidebar } from "./components/Sidebar";
import { LoginPage } from "./pages/LoginPage";
import { DashboardPage } from "./pages/DashboardPage";
import { TradesPage } from "./pages/TradesPage";
import { StatusPage } from "./pages/StatusPage";
import { ConfigPage } from "./pages/ConfigPage";
import { LogsPage } from "./pages/LogsPage";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { NavPage } from "./types";

const NAV_ITEMS: Array<{ id: NavPage; label: string; caption: string }> = [
  { id: "dashboard", label: "Dashboard", caption: "Live overview + controls" },
  { id: "trades", label: "Trades", caption: "Active and closed positions" },
  { id: "status", label: "Status", caption: "Runtime and heartbeats" },
  { id: "strategy", label: "Strategy", caption: "Strategy config JSON" },
  { id: "system", label: "System", caption: "System config JSON" },
  { id: "credentials", label: "Credentials", caption: "Credentials JSON" },
  { id: "logs", label: "Logs", caption: "Structured log reader" },
  { id: "connections", label: "Connections", caption: "Connectivity and controls" },
  { id: "settings", label: "Settings", caption: "Desktop app preferences" },
];

function RootContent() {
  const [currentPage, setCurrentPage] = useState<NavPage>("dashboard");
  const { config } = useAppConfig();
  const { state, actions } = useRuntime();

  const themeClass = useMemo(() => `theme-${config.preferences.theme}`, [config.preferences.theme]);
  const shellStyle = useMemo(
    () =>
      ({
        "--accent": config.preferences.accentHex,
      }) as CSSProperties,
    [config.preferences.accentHex],
  );

  async function handleLogin(host: string, username: string, password: string) {
    const ok = await actions.login(host, username, password);
    if (ok) {
      await actions.refreshNow();
    }
  }

  if (!state.authReady) {
    return <main className="login-shell">Loading configuration...</main>;
  }

  if (!state.authenticated) {
    return (
      <LoginPage
        defaultHost={config.backend.baseUrl}
        defaultUser={config.backend.username}
        defaultPassword={config.backend.password}
        busy={state.authBusy}
        error={state.authError}
        onLogin={handleLogin}
      />
    );
  }

  return (
    <div
      className={`app-shell ${themeClass} ${config.preferences.compactCards ? "compact" : ""}`}
      style={shellStyle}
    >
      <Sidebar current={currentPage} connected={state.connected} items={NAV_ITEMS} onSelect={setCurrentPage} />
      <main className="main-pane">
        <header className="topbar">
          <div>
            <h2>{labelForPage(currentPage)}</h2>
            <p>Control plane available 24x7. Trading activity follows market schedule and manual pause.</p>
          </div>
          <div className="row-actions">
            <button type="button" className="btn ghost mini" onClick={() => void actions.refreshNow()}>
              Refresh
            </button>
            <button type="button" className="btn ghost mini" onClick={() => actions.logout()}>
              Logout
            </button>
          </div>
        </header>
        <section className="page-content">{renderPage(currentPage, state, actions)}</section>
      </main>
    </div>
  );
}

function renderPage(
  currentPage: NavPage,
  state: ReturnType<typeof useRuntime>["state"],
  actions: ReturnType<typeof useRuntime>["actions"],
) {
  if (currentPage === "dashboard") {
    return (
      <DashboardPage
        status={state.status}
        activePositions={state.activePositions}
        closedPositions={state.closedPositions}
        onRefresh={actions.refreshNow}
        onControl={(action) => actions.runControl(action)}
      />
    );
  }
  if (currentPage === "trades") {
    return <TradesPage active={state.activePositions} closed={state.closedPositions} onExit={actions.exitPosition} />;
  }
  if (currentPage === "status") {
    return (
      <StatusPage
        status={state.status}
        connected={state.connected}
        lastStatusAt={state.lastStatusAt}
        lastPositionsAt={state.lastPositionsAt}
      />
    );
  }
  if (currentPage === "strategy") {
    return <ConfigPage configName="strategy" title="Strategy Configuration (Backend source/strategy_configs.json)" />;
  }
  if (currentPage === "system") {
    return <ConfigPage configName="system" title="System Configuration (Backend source/system_configs.json)" />;
  }
  if (currentPage === "credentials") {
    return <ConfigPage configName="credentials" title="Credentials Configuration (Backend source/credentials.json)" />;
  }
  if (currentPage === "logs") {
    return <LogsPage />;
  }
  if (currentPage === "connections") {
    return <ConnectionsPage />;
  }
  return <SettingsPage />;
}

function labelForPage(page: NavPage): string {
  return NAV_ITEMS.find((item) => item.id === page)?.label ?? "Dashboard";
}

export default function App() {
  return (
    <AppConfigProvider>
      <RuntimeProvider>
        <RootContent />
      </RuntimeProvider>
    </AppConfigProvider>
  );
}

