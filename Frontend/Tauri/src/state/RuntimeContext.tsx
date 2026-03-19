import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PropsWithChildren,
} from "react";
import { ApiClient } from "../api/client";
import { useAppConfig } from "./AppConfigContext";
import type {
  BackendStatus,
  ConfigName,
  ConnectivityResult,
  ControlResult,
  LogFileMeta,
  PositionRecord,
  RuntimeState,
} from "../types";

/* ──────────────────────────────────────────────────────────────
   Runtime Actions — stable interface, never causes re-renders.
   ────────────────────────────────────────────────────────────── */
export interface RuntimeActions {
  login: (baseUrl: string, username: string, password: string) => Promise<boolean>;
  logout: () => void;
  refreshNow: () => Promise<void>;
  runConnectivityTest: () => Promise<ConnectivityResult | null>;
  runControl: (action: "start" | "stop" | "exitAll" | "shutdown" | "restart" | "killSwitch") => Promise<ControlResult>;
  exitPosition: (positionId: string) => Promise<ControlResult>;
  loadConfigFile: (name: ConfigName) => Promise<Record<string, unknown> | null>;
  saveConfigFile: (name: ConfigName, payload: Record<string, unknown>) => Promise<ControlResult>;
  patchConfigLive: (name: ConfigName, keyPath: string, value: unknown) => Promise<ControlResult>;
  loadLogFiles: () => Promise<LogFileMeta[]>;
  loadLogContent: (filepath: string, level: string, search: string, tags: string) => Promise<string[]>;
  getMarketData: () => Promise<Record<string, unknown> | null>;
  getSnapshotData: (name: string) => Promise<Record<string, unknown> | null>;
  getOvertakeLogs: () => Promise<Record<string, unknown>[] | null>;
  getReportDates: () => Promise<string[]>;
  getReportPositions: (date: string) => Promise<Record<string, unknown>[]>;
  getReportTrades: (date: string) => Promise<Record<string, unknown>[]>;
  getReportSignals: (date: string) => Promise<Record<string, unknown>[]>;
  getReportOverview: (date: string) => Promise<Record<string, unknown> | null>;
  getReportDownloadUrl: (date: string) => string;
  setAutoContinue: (enabled: boolean) => Promise<ControlResult>;
  validateCreds: () => Promise<ControlResult>;
  retryPhase1: () => Promise<ControlResult>;
}

/* ──────────────────────────────────────────────────────────────
   Two separate contexts so pages that only need actions
   (Strategy, System, Credentials, Logs) do NOT re-render
   on every status poll.
   ────────────────────────────────────────────────────────────── */
const RuntimeStateContext = createContext<RuntimeState>({
  connected: false,
  authReady: false,
  authBusy: false,
  authenticated: false,
  authError: null,
  status: null,
  activePositions: [],
  closedPositions: [],
  connectivity: null,
  lastStatusAt: null,
  lastPositionsAt: null,
  lastError: null,
  initialLoadComplete: false,
});

const RuntimeActionsContext = createContext<RuntimeActions>(null!);

/* ── Helpers ──────────────────────────────────────────────────── */
function statusFingerprint(status: BackendStatus | null): string {
  if (!status) return "";
  const snapshot = { ...status };
  delete snapshot.last_updated;
  return JSON.stringify(snapshot);
}

function positionsFingerprint(rows: PositionRecord[]): string {
  return rows
    .map((row) => {
      const meta = row.position_details ?? {};
      const stats = row.position_stats ?? {};
      return [meta.id ?? "", meta.status ?? "", String(stats.current_ltp ?? ""), String(stats.pnl ?? stats.final_pnl ?? "")].join(":");
    })
    .join("|");
}

function configCacheKey(name: ConfigName): "strategyConfig" | "systemConfig" | "credentialsConfig" {
  if (name === "strategy") return "strategyConfig";
  if (name === "system") return "systemConfig";
  return "credentialsConfig";
}

/* ── Provider ─────────────────────────────────────────────────── */
export function RuntimeProvider({ children }: PropsWithChildren) {
  const { ready, config, updateConfig } = useAppConfig();

  const [state, setState] = useState<RuntimeState>({
    connected: false,
    authReady: false,
    authBusy: false,
    authenticated: false,
    authError: null,
    status: null,
    activePositions: [],
    closedPositions: [],
    connectivity: null,
    lastStatusAt: null,
    lastPositionsAt: null,
    lastError: null,
    initialLoadComplete: false,
  });

  const statusInFlightRef = useRef(false);
  const positionsInFlightRef = useRef(false);
  const statusFpRef = useRef("");
  const activeFpRef = useRef("");
  const closedFpRef = useRef("");
  const positionsVersionRef = useRef<number>(-1);
  const client = useMemo(
    () => new ApiClient(() => config.backend.baseUrl, 7000),
    [config.backend.baseUrl],
  );

  useEffect(() => {
    if (!ready) return;
    setState((prev) => ({ ...prev, authReady: true, authError: null }));
  }, [ready]);

  /* ── Polling callbacks ──────────────────────────────────────── */
  const refreshStatus = useCallback(async () => {
    if (statusInFlightRef.current) return;
    statusInFlightRef.current = true;
    try {
      const status = await client.getStatus();
      const nextFp = statusFingerprint(status);

      // Extract positions embedded in /status (bypasses broken /positions fetch in Tauri)
      const raw = status as Record<string, unknown>;
      const nextActive = (Array.isArray(raw?.positions_active) ? raw.positions_active : []) as PositionRecord[];
      const nextClosed = (Array.isArray(raw?.positions_closed) ? raw.positions_closed : []) as PositionRecord[];
      // Debug: log on first successful load or when count changes
      if (nextClosed.length > 0 && closedFpRef.current === "") {
        console.log(`[RT] positions_closed received: ${nextClosed.length} items`);
      }
      const activeFp = positionsFingerprint(nextActive);
      const closedFp = positionsFingerprint(nextClosed);

      setState((prev) => ({
        ...prev,
        connected: true,
        status: nextFp && nextFp === statusFpRef.current ? prev.status : status,
        activePositions: activeFp === activeFpRef.current ? prev.activePositions : nextActive,
        closedPositions: closedFp === closedFpRef.current ? prev.closedPositions : nextClosed,
        lastStatusAt: new Date().toISOString(),
        lastPositionsAt: new Date().toISOString(),
        lastError: null,
      }));
      if (nextFp && nextFp !== statusFpRef.current) statusFpRef.current = nextFp;
      activeFpRef.current = activeFp;
      closedFpRef.current = closedFp;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setState((prev) => ({ ...prev, connected: false, lastError: message }));
    } finally {
      statusInFlightRef.current = false;
    }
  }, [client]);

  const refreshPositions = useCallback(async (force?: boolean) => {
    if (positionsInFlightRef.current) return;

    // Skip fetch if backend version hasn't changed (version-based polling)
    // Also force-fetch when /status count disagrees with local fingerprints
    if (!force) {
      const currentVersion = state.status?.positions_version;
      const countChanged = (state.status?.active_positions ?? 0) > 0 && activeFpRef.current === ""
                        || (state.status?.closed_positions ?? 0) > 0 && closedFpRef.current === "";
      if (currentVersion !== undefined && currentVersion === positionsVersionRef.current && !countChanged) {
        return; // No position mutations since last fetch
      }
    }

    positionsInFlightRef.current = true;
    try {
      const [active, closed] = await Promise.all([
        client.getPositions("ACTIVE"),
        client.getPositions("CLOSED"),
      ]);
      const nextActive = active?.positions ?? [];
      const nextClosed = closed?.positions ?? [];
      const activeFp = positionsFingerprint(nextActive);
      const closedFp = positionsFingerprint(nextClosed);

      // Update the version ref from latest status
      const ver = state.status?.positions_version;
      if (ver !== undefined) positionsVersionRef.current = ver;

      setState((prev) => ({
        ...prev,
        connected: true,
        activePositions: activeFp === activeFpRef.current ? prev.activePositions : nextActive,
        closedPositions: closedFp === closedFpRef.current ? prev.closedPositions : nextClosed,
        lastPositionsAt: new Date().toISOString(),
        lastError: null,
      }));

      activeFpRef.current = activeFp;
      closedFpRef.current = closedFp;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setState((prev) => ({ ...prev, connected: false, lastError: message }));
    } finally {
      positionsInFlightRef.current = false;
    }
  }, [client, state.status?.positions_version]);

  const refreshNow = useCallback(async () => {
    // Only call refreshStatus — positions are embedded in /status.
    // Do NOT call refreshPositions: Tauri HTTP breaks on /positions endpoint
    // and overwrites the good position data with empty arrays.
    await refreshStatus();
  }, [refreshStatus]);

  /* ── Status polling loop ────────────────────────────────────── */
  useEffect(() => {
    if (!state.authenticated || !config.preferences.autoRefresh) return;
    let cancelled = false;
    let failures = 0;
    let timerId: number | null = null;
    const run = async () => {
      const startedAt = Date.now();
      try { await refreshStatus(); failures = 0; } catch { failures += 1; }
      if (!cancelled) {
        const base = config.polling.statusMs;
        const backoff = Math.min(base * Math.max(1, failures), 6000);
        const drift = Date.now() - startedAt;
        timerId = window.setTimeout(run, Math.max(200, backoff - drift));
      }
    };
    void run();
    return () => { cancelled = true; if (timerId) window.clearTimeout(timerId); };
  }, [state.authenticated, config.preferences.autoRefresh, config.polling.statusMs, refreshStatus]);

  /* ── Positions polling loop — DISABLED ──────────────────────── */
  /* Positions are now embedded in /status response (positions_active, positions_closed).
     The separate /positions endpoint is broken in Tauri's HTTP layer, and its polling
     loop was overwriting the good data extracted from /status with empty arrays.
     All position data now flows through refreshStatus() above. */

  /* ── Action implementations ─────────────────────────────────── */
  const login = useCallback(
    async (baseUrl: string, username: string, password: string) => {
      setState((prev) => ({ ...prev, authBusy: true, authError: null }));
      try {
        const loginClient = new ApiClient(() => baseUrl.trim(), 7000);
        const result = await loginClient.authLogin(username, password);
        if (result?.ok) {
          updateConfig((prev) => ({
            ...prev,
            updatedAt: new Date().toISOString(),
            backend: { ...prev.backend, baseUrl: baseUrl.trim(), username, password },
          }));
          setState((prev) => ({ ...prev, authenticated: true, authBusy: false, authError: null, connected: true }));
          try {
            await refreshNow();
            setState((prev) => ({ ...prev, initialLoadComplete: true }));
          } catch { /* polling will retry */ }
          return true;
        }
        setState((prev) => ({ ...prev, authenticated: false, authBusy: false, authError: result?.message || "Invalid credentials", connected: false }));
        return false;
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setState((prev) => ({ ...prev, authenticated: false, authBusy: false, authError: message, connected: false }));
        return false;
      }
    },
    [updateConfig, refreshNow],
  );

  const logout = useCallback(() => {
    setState((prev) => ({ ...prev, authenticated: false, connected: false, authError: null }));
  }, []);

  const runConnectivityTest = useCallback(async () => {
    try {
      const result = await client.testConnectivity();
      setState((prev) => ({ ...prev, connectivity: result, connected: true }));
      return result;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setState((prev) => ({ ...prev, connected: false, lastError: message }));
      return null;
    }
  }, [client]);

  const runControl = useCallback(
    async (action: "start" | "stop" | "exitAll" | "shutdown" | "restart" | "killSwitch") => {
      try {
        const response =
          action === "start" ? await client.startTrading()
            : action === "stop" ? await client.stopTrading()
              : action === "exitAll" ? await client.exitAllPositions()
                : action === "shutdown" ? await client.shutdown()
                  : action === "killSwitch" ? await client.killSwitch()
                    : await client.restart();
        await refreshNow();
        return response ?? { ok: false, message: "No response" };
      } catch (error) {
        return { ok: false, message: error instanceof Error ? error.message : String(error) };
      }
    },
    [client, refreshNow],
  );

  const exitPosition = useCallback(
    async (positionId: string) => {
      try {
        const response = await client.exitPosition(positionId);
        await refreshNow();
        return response ?? { ok: false, message: "No response" };
      } catch (error) {
        return { ok: false, message: error instanceof Error ? error.message : String(error) };
      }
    },
    [client, refreshNow],
  );

  const loadConfigFile = useCallback(
    async (name: ConfigName) => {
      try {
        const data = await client.getConfigFile(name);
        updateConfig((prev) => ({
          ...prev,
          updatedAt: new Date().toISOString(),
          cache: { ...prev.cache, [configCacheKey(name)]: data },
        }));
        return data;
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setState((prev) => ({ ...prev, lastError: message }));
        return null;
      }
    },
    [client, updateConfig],
  );

  const saveConfigFile = useCallback(
    async (name: ConfigName, payload: Record<string, unknown>) => {
      try {
        const response = await client.saveConfigFile(name, payload);
        if (response?.ok) {
          updateConfig((prev) => ({
            ...prev,
            updatedAt: new Date().toISOString(),
            cache: { ...prev.cache, [configCacheKey(name)]: payload },
          }));
        }
        return response ?? { ok: false, message: "No response" };
      } catch (error) {
        return { ok: false, message: error instanceof Error ? error.message : String(error) };
      }
    },
    [client, updateConfig],
  );

  const patchConfigLive = useCallback(
    async (name: ConfigName, keyPath: string, value: unknown) => {
      try {
        const response = await client.patchConfigLive(name, keyPath, value);
        return response ?? { ok: false, message: "No response" };
      } catch (error) {
        return { ok: false, message: error instanceof Error ? error.message : String(error) };
      }
    },
    [client],
  );

  const loadLogFiles = useCallback(async () => {
    try { return await client.getLogFiles(); } catch { return []; }
  }, [client]);

  const loadLogContent = useCallback(
    async (filepath: string, level: string, search: string, tags: string) => {
      try { return await client.getLogContent(filepath, level, search, tags); } catch { return []; }
    },
    [client],
  );

  const getMarketData = useCallback(async (): Promise<Record<string, unknown> | null> => {
    try { return await client.getMarketData() as Record<string, unknown>; } catch { return null; }
  }, [client]);

  const getSnapshotData = useCallback(async (name: string): Promise<Record<string, unknown> | null> => {
    try { return await client.getSnapshotData(name); } catch { return null; }
  }, [client]);

  const getOvertakeLogs = useCallback(async (): Promise<Record<string, unknown>[] | null> => {
    try {
      const result = await client.getOvertakeLogs();
      return result?.overtakes ?? null;
    } catch { return null; }
  }, [client]);

  const getReportDates = useCallback(async (): Promise<string[]> => {
    try {
      const result = await client.getReportDates();
      return result?.dates ?? [];
    } catch { return []; }
  }, [client]);

  const getReportPositions = useCallback(async (date: string): Promise<Record<string, unknown>[]> => {
    try {
      const result = await client.getReportPositions(date);
      return result?.positions ?? [];
    } catch { return []; }
  }, [client]);

  const getReportTrades = useCallback(async (date: string): Promise<Record<string, unknown>[]> => {
    try {
      const result = await client.getReportTrades(date);
      return result?.trades ?? [];
    } catch { return []; }
  }, [client]);

  const getReportSignals = useCallback(async (date: string): Promise<Record<string, unknown>[]> => {
    try {
      const result = await client.getReportSignals(date);
      return result?.signals ?? [];
    } catch { return []; }
  }, [client]);

  const getReportOverview = useCallback(async (date: string): Promise<Record<string, unknown> | null> => {
    try {
      return await client.getReportOverview(date) ?? null;
    } catch { return null; }
  }, [client]);

  const getReportDownloadUrl = useCallback((date: string): string => {
    return client.getReportDownloadUrl(date);
  }, [client]);

  const setAutoContinue = useCallback(async (enabled: boolean): Promise<ControlResult> => {
    try {
      const response = await client.setAutoContinue(enabled);
      await refreshStatus();
      return response ?? { ok: false, message: "No response" };
    } catch (error) {
      return { ok: false, message: error instanceof Error ? error.message : String(error) };
    }
  }, [client, refreshStatus]);

  const validateCreds = useCallback(async (): Promise<ControlResult> => {
    try {
      const response = await client.validateCreds();
      await refreshNow();
      return response ?? { ok: false, message: "No response" };
    } catch (error) {
      return { ok: false, message: error instanceof Error ? error.message : String(error) };
    }
  }, [client, refreshNow]);

  const retryPhase1 = useCallback(async (): Promise<ControlResult> => {
    try {
      const response = await client.retryPhase1();
      await refreshNow();
      return response ?? { ok: false, message: "No response" };
    } catch (error) {
      return { ok: false, message: error instanceof Error ? error.message : String(error) };
    }
  }, [client, refreshNow]);

  /* ── Stable actions ref (never changes identity) ────────────── */
  const actionsRef = useRef<RuntimeActions>(null!);
  actionsRef.current = {
    login, logout, refreshNow, runConnectivityTest, runControl,
    exitPosition, loadConfigFile, saveConfigFile, patchConfigLive,
    loadLogFiles, loadLogContent, getMarketData,
    getSnapshotData, getOvertakeLogs, getReportDates,
    getReportPositions, getReportTrades, getReportSignals, getReportOverview, getReportDownloadUrl, setAutoContinue,
    validateCreds, retryPhase1,
  };

  const stableActions = useMemo<RuntimeActions>(() => ({
    login: (...a) => actionsRef.current.login(...a),
    logout: () => actionsRef.current.logout(),
    refreshNow: () => actionsRef.current.refreshNow(),
    runConnectivityTest: () => actionsRef.current.runConnectivityTest(),
    runControl: (a) => actionsRef.current.runControl(a),
    exitPosition: (id) => actionsRef.current.exitPosition(id),
    loadConfigFile: (n) => actionsRef.current.loadConfigFile(n),
    saveConfigFile: (n, p) => actionsRef.current.saveConfigFile(n, p),
    patchConfigLive: (n, k, v) => actionsRef.current.patchConfigLive(n, k, v),
    loadLogFiles: () => actionsRef.current.loadLogFiles(),
    loadLogContent: (...a) => actionsRef.current.loadLogContent(...a),
    getMarketData: () => actionsRef.current.getMarketData(),
    getSnapshotData: (n) => actionsRef.current.getSnapshotData(n),
    getOvertakeLogs: () => actionsRef.current.getOvertakeLogs(),
    getReportDates: () => actionsRef.current.getReportDates(),
    getReportPositions: (d) => actionsRef.current.getReportPositions(d),
    getReportTrades: (d) => actionsRef.current.getReportTrades(d),
    getReportSignals: (d) => actionsRef.current.getReportSignals(d),
    getReportOverview: (d) => actionsRef.current.getReportOverview(d),
    getReportDownloadUrl: (d) => actionsRef.current.getReportDownloadUrl(d),
    setAutoContinue: (e) => actionsRef.current.setAutoContinue(e),
    validateCreds: () => actionsRef.current.validateCreds(),
    retryPhase1: () => actionsRef.current.retryPhase1(),
  }), []);

  return (
    <RuntimeActionsContext.Provider value={stableActions}>
      <RuntimeStateContext.Provider value={state}>
        {children}
      </RuntimeStateContext.Provider>
    </RuntimeActionsContext.Provider>
  );
}

/* ── Hooks ────────────────────────────────────────────────────── */
/** Use when you need live backend state (causes re-render on poll) */
export function useRuntimeState() {
  return useContext(RuntimeStateContext);
}

/** Use when you only need to call actions (NO re-render on poll) */
export function useRuntimeActions() {
  return useContext(RuntimeActionsContext);
}

/** Convenience: returns both state + actions */
export function useRuntime() {
  return { state: useRuntimeState(), actions: useRuntimeActions() };
}
