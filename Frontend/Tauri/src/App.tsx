import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { AppConfigProvider, useAppConfig } from "./state/AppConfigContext";
import { RuntimeProvider, useRuntime } from "./state/RuntimeContext";
import { Sidebar } from "./components/Sidebar";
import { LoadingScreen } from "./components/LoadingScreen";
import { LoginPage } from "./pages/LoginPage";
import { DashboardPage } from "./pages/DashboardPage";
import { TradesPage } from "./pages/TradesPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { InsightsPage } from "./pages/InsightsPage";
import { ReportsPage } from "./pages/ReportsPage";
import { StatusPage } from "./pages/StatusPage";
import { StrategyPage } from "./pages/StrategyPage";
import { ControlsPage } from "./pages/ControlsPage";
import { SystemPage } from "./pages/SystemPage";
import { CredentialsPage } from "./pages/CredentialsPage";
import { LogsPage } from "./pages/LogsPage";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import type { NavPage } from "./types";

const NAV_ITEMS: Array<{ id: NavPage; label: string; icon: string }> = [
  { id: "dashboard", label: "Dashboard", icon: "\u25A3" },
  { id: "trades", label: "Trades", icon: "\u21C4" },
  { id: "screener", label: "Screener", icon: "\u25C8" },
  { id: "insights", label: "Analytics", icon: "\u25ED" },
  { id: "reports", label: "Reports", icon: "\u25A4" },
  { id: "status", label: "Status", icon: "\u25CE" },
  { id: "strategy", label: "Strategies", icon: "\u27E1" },
  { id: "controls", label: "Controls", icon: "\u2699" },
  { id: "system", label: "System", icon: "\u2630" },
  { id: "credentials", label: "Credentials", icon: "\u26BF" },
  { id: "logs", label: "Logs", icon: "\u2261" },
  { id: "connections", label: "Connections", icon: "\u2295" },
];

const PAGE_META: Record<NavPage, { title: string; sub: string }> = {
  dashboard: { title: "Dashboard", sub: "System overview \u2014 Nifty 50 constituents algo setup" },
  trades: { title: "Trades", sub: "Active and closed positions" },
  screener: { title: "Screener", sub: "Live leaderboard, overtake logs, and option-volume snapshots" },
  insights: { title: "Analytics", sub: "Historical performance \u2014 overall and per strategy" },
  reports: { title: "Reports", sub: "Historical session reports" },
  status: { title: "Status", sub: "Service health and runtime info" },
  strategy: { title: "Strategies", sub: "Per-strategy configuration \u2014 each strategy owns its full config" },
  controls: { title: "Controls", sub: "Trading actions, kill switch, and broker controls" },
  system: { title: "System", sub: "System configuration" },
  credentials: { title: "Credentials", sub: "Service credentials" },
  logs: { title: "Logs", sub: "Structured log viewer" },
  connections: { title: "Connections", sub: "Connectivity tests and system controls" },
};

function RootContent() {
  const [currentPage, setCurrentPage] = useState<NavPage>("dashboard");
  const { config } = useAppConfig();
  const { state, actions } = useRuntime();

  const themeClass = useMemo(() => `theme-${config.preferences.theme}`, [config.preferences.theme]);
  const shellStyle = useMemo(
    () => ({ "--accent": config.preferences.accentHex }) as CSSProperties,
    [config.preferences.accentHex],
  );

  /* ── Auto-download Excel report after market close ──────────── */
  // Fires ONLY on an observed open→closed transition within this app
  // session. Logging in while the market is already closed must never
  // trigger it — and the file is fetched as a blob because browsers ignore
  // the download attribute on cross-origin URLs and would NAVIGATE to the
  // API (blank JSON page) instead of downloading.
  const autoDownloadedRef = useRef<string | null>(null);
  const wasMarketOpenRef = useRef(false);
  useEffect(() => {
    const marketStatus = state.status?.market_status?.toLowerCase() ?? "";
    const sessionDate = state.status?.session_date ?? "";
    const isOpen = marketStatus === "open" || marketStatus === "market_open" || marketStatus.includes("pre");
    const isClosed = marketStatus === "closed" || marketStatus === "market_closed";

    if (isOpen) {
      wasMarketOpenRef.current = true;
      return;
    }
    if (!isClosed || !wasMarketOpenRef.current || !sessionDate || autoDownloadedRef.current === sessionDate) return;
    autoDownloadedRef.current = sessionDate;
    wasMarketOpenRef.current = false;

    const url = actions.getReportDownloadUrl(sessionDate);
    void (async () => {
      try {
        const resp = await fetch(url);
        if (!resp.ok) return; // report not generated yet — skip silently
        const blob = await resp.blob();
        const objectUrl = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = objectUrl;
        link.download = `report_${sessionDate}.xlsx`;
        link.style.display = "none";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(objectUrl);
      } catch { /* network hiccup — never disturb the UI for a convenience download */ }
    })();
  }, [state.status?.market_status, state.status?.session_date, actions]);

  async function handleLogin(host: string, username: string, password: string) {
    const ok = await actions.login(host, username, password);
    if (ok) await actions.refreshNow();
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

  if (!state.initialLoadComplete) {
    return (
      <div className={`${themeClass}`} style={shellStyle}>
        <LoadingScreen progress={65} statusText="Loading market data..." />
      </div>
    );
  }

  const meta = PAGE_META[currentPage];

  return (
    <div className={`app-shell ${themeClass}`} style={shellStyle}>
      <Sidebar
        current={currentPage}
        connected={state.connected}
        items={NAV_ITEMS}
        onSelect={setCurrentPage}
        onLogout={() => actions.logout()}
      />
      <main className="main-pane">
        <header className="topbar">
          <div>
            <h2>{meta.title}</h2>
            <p>{meta.sub}</p>
          </div>
        </header>
        <section className="page-content">{renderPage(currentPage, state, actions)}</section>
      </main>
    </div>
  );
}

function renderPage(
  page: NavPage,
  state: ReturnType<typeof useRuntime>["state"],
  actions: ReturnType<typeof useRuntime>["actions"],
) {
  switch (page) {
    case "dashboard":
      return (
        <DashboardPage
          status={state.status}
          daySummary={state.daySummary}
          activePositions={state.activePositions}
          closedPositions={state.closedPositions}
        />
      );
    case "trades":
      return <TradesPage active={state.activePositions} closed={state.closedPositions} onExit={actions.exitPosition} />;
    case "screener":
      return <AnalyticsPage />;
    case "insights":
      return <InsightsPage />;
    case "reports":
      return <ReportsPage />;
    case "status":
      return (
        <StatusPage
          status={state.status}
          connected={state.connected}
          lastStatusAt={state.lastStatusAt}
          lastPositionsAt={state.lastStatusAt}
        />
      );
    case "strategy":
      return <StrategyPage />;
    case "controls":
      return (
        <ControlsPage
          status={state.status}
          activeCount={state.activePositions.length}
          onControl={(action) => actions.runControl(action)}
        />
      );
    case "system":
      return <SystemPage />;
    case "credentials":
      return <CredentialsPage />;
    case "logs":
      return <LogsPage />;
    case "connections":
      return <ConnectionsPage />;
    default:
      return null;
  }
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
