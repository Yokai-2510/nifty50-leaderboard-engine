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

interface RuntimeActions {
  login: (baseUrl: string, username: string, password: string) => Promise<boolean>;
  logout: () => void;
  refreshNow: () => Promise<void>;
  runConnectivityTest: () => Promise<ConnectivityResult | null>;
  runControl: (action: "start" | "stop" | "exitAll" | "shutdown" | "restart") => Promise<ControlResult>;
  exitPosition: (positionId: string) => Promise<ControlResult>;
  loadConfigFile: (name: ConfigName) => Promise<Record<string, unknown> | null>;
  saveConfigFile: (name: ConfigName, payload: Record<string, unknown>) => Promise<ControlResult>;
  patchConfigLive: (name: ConfigName, keyPath: string, value: unknown) => Promise<ControlResult>;
  loadLogFiles: () => Promise<LogFileMeta[]>;
  loadLogContent: (filepath: string, level: string, search: string, tags: string) => Promise<string[]>;
}

interface RuntimeContextValue {
  state: RuntimeState;
  actions: RuntimeActions;
}

const RuntimeContext = createContext<RuntimeContextValue | null>(null);

function statusFingerprint(status: BackendStatus | null): string {
  if (!status) {
    return "";
  }
  const snapshot = { ...status };
  delete snapshot.last_updated;
  return JSON.stringify(snapshot);
}

function positionsFingerprint(rows: PositionRecord[]): string {
  return rows
    .map((row) => {
      const meta = row.position_details ?? {};
      const stats = row.position_stats ?? {};
      return [
        meta.id ?? "",
        meta.status ?? "",
        String(stats.current_ltp ?? ""),
        String(stats.pnl ?? stats.final_pnl ?? ""),
      ].join(":");
    })
    .join("|");
}

function configCacheKey(name: ConfigName): "strategyConfig" | "systemConfig" | "credentialsConfig" {
  if (name === "strategy") {
    return "strategyConfig";
  }
  if (name === "system") {
    return "systemConfig";
  }
  return "credentialsConfig";
}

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
  });

  const statusInFlightRef = useRef(false);
  const positionsInFlightRef = useRef(false);
  const statusFpRef = useRef("");
  const activeFpRef = useRef("");
  const closedFpRef = useRef("");
  const lastStatusCacheWriteRef = useRef(0);

  const client = useMemo(
    () => new ApiClient(() => config.backend.baseUrl, 7000),
    [config.backend.baseUrl],
  );

  useEffect(() => {
    if (!ready) {
      return;
    }
    setState((prev) => ({
      ...prev,
      authReady: true,
      authError: null,
    }));
  }, [ready]);

  const refreshStatus = useCallback(async () => {
    if (statusInFlightRef.current) {
      return;
    }
    statusInFlightRef.current = true;
    try {
      const status = await client.getStatus();
      const nextFp = statusFingerprint(status);
      setState((prev) => ({
        ...prev,
        connected: true,
        status: nextFp && nextFp === statusFpRef.current ? prev.status : status,
        lastStatusAt: new Date().toISOString(),
        lastError: null,
      }));
      if (nextFp && nextFp !== statusFpRef.current) {
        statusFpRef.current = nextFp;
      }

      const now = Date.now();
      if (now - lastStatusCacheWriteRef.current > 20_000) {
        lastStatusCacheWriteRef.current = now;
        updateConfig((prev) => ({
          ...prev,
          updatedAt: new Date().toISOString(),
          cache: {
            ...prev.cache,
            lastStatus: status,
          },
        }));
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setState((prev) => ({
        ...prev,
        connected: false,
        lastError: message,
      }));
    } finally {
      statusInFlightRef.current = false;
    }
  }, [client, updateConfig]);

  const refreshPositions = useCallback(async () => {
    if (positionsInFlightRef.current) {
      return;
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
      setState((prev) => ({
        ...prev,
        connected: false,
        lastError: message,
      }));
    } finally {
      positionsInFlightRef.current = false;
    }
  }, [client]);

  const refreshNow = useCallback(async () => {
    await Promise.all([refreshStatus(), refreshPositions()]);
  }, [refreshPositions, refreshStatus]);

  useEffect(() => {
    if (!state.authenticated || !config.preferences.autoRefresh) {
      return;
    }

    let cancelled = false;
    let failures = 0;
    let timerId: number | null = null;

    const run = async () => {
      const startedAt = Date.now();
      try {
        await refreshStatus();
        failures = 0;
      } catch {
        failures += 1;
      }

      if (!cancelled) {
        const base = config.polling.statusMs;
        const backoff = Math.min(base * Math.max(1, failures), 6000);
        const drift = Date.now() - startedAt;
        const nextDelay = Math.max(200, backoff - drift);
        timerId = window.setTimeout(run, nextDelay);
      }
    };

    void run();
    return () => {
      cancelled = true;
      if (timerId) {
        window.clearTimeout(timerId);
      }
    };
  }, [
    state.authenticated,
    config.preferences.autoRefresh,
    config.polling.statusMs,
    refreshStatus,
  ]);

  useEffect(() => {
    if (!state.authenticated || !config.preferences.autoRefresh) {
      return;
    }

    let cancelled = false;
    let failures = 0;
    let timerId: number | null = null;

    const run = async () => {
      const startedAt = Date.now();
      try {
        await refreshPositions();
        failures = 0;
      } catch {
        failures += 1;
      }

      if (!cancelled) {
        const base = config.polling.positionsMs;
        const backoff = Math.min(base * Math.max(1, failures), 7000);
        const drift = Date.now() - startedAt;
        const nextDelay = Math.max(250, backoff - drift);
        timerId = window.setTimeout(run, nextDelay);
      }
    };

    void run();
    return () => {
      cancelled = true;
      if (timerId) {
        window.clearTimeout(timerId);
      }
    };
  }, [
    state.authenticated,
    config.preferences.autoRefresh,
    config.polling.positionsMs,
    refreshPositions,
  ]);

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
            backend: {
              ...prev.backend,
              baseUrl: baseUrl.trim(),
              username,
              password,
            },
          }));
          setState((prev) => ({
            ...prev,
            authenticated: true,
            authBusy: false,
            authError: null,
            connected: true,
          }));
          return true;
        }
        setState((prev) => ({
          ...prev,
          authenticated: false,
          authBusy: false,
          authError: result?.message || "Invalid credentials",
          connected: false,
        }));
        return false;
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setState((prev) => ({
          ...prev,
          authenticated: false,
          authBusy: false,
          authError: message,
          connected: false,
        }));
        return false;
      }
    },
    [updateConfig],
  );

  const logout = useCallback(() => {
    setState((prev) => ({
      ...prev,
      authenticated: false,
      connected: false,
      authError: null,
    }));
  }, []);

  const runConnectivityTest = useCallback(async () => {
    try {
      const result = await client.testConnectivity();
      setState((prev) => ({
        ...prev,
        connectivity: result,
        connected: true,
      }));
      return result;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setState((prev) => ({
        ...prev,
        connected: false,
        lastError: message,
      }));
      return null;
    }
  }, [client]);

  const runControl = useCallback(
    async (action: "start" | "stop" | "exitAll" | "shutdown" | "restart") => {
      try {
        const response =
          action === "start"
            ? await client.startTrading()
            : action === "stop"
              ? await client.stopTrading()
              : action === "exitAll"
                ? await client.exitAllPositions()
                : action === "shutdown"
                  ? await client.shutdown()
                  : await client.restart();
        await refreshNow();
        return response ?? { ok: false, message: "No response" };
      } catch (error) {
        return {
          ok: false,
          message: error instanceof Error ? error.message : String(error),
        };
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
        return {
          ok: false,
          message: error instanceof Error ? error.message : String(error),
        };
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
          cache: {
            ...prev.cache,
            [configCacheKey(name)]: data,
          },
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
            cache: {
              ...prev.cache,
              [configCacheKey(name)]: payload,
            },
          }));
        }
        return response ?? { ok: false, message: "No response" };
      } catch (error) {
        return {
          ok: false,
          message: error instanceof Error ? error.message : String(error),
        };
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
        return {
          ok: false,
          message: error instanceof Error ? error.message : String(error),
        };
      }
    },
    [client],
  );

  const loadLogFiles = useCallback(async () => {
    try {
      return await client.getLogFiles();
    } catch {
      return [];
    }
  }, [client]);

  const loadLogContent = useCallback(
    async (filepath: string, level: string, search: string, tags: string) => {
      try {
        return await client.getLogContent(filepath, level, search, tags);
      } catch {
        return [];
      }
    },
    [client],
  );

  const value = useMemo<RuntimeContextValue>(
    () => ({
      state,
      actions: {
        login,
        logout,
        refreshNow,
        runConnectivityTest,
        runControl,
        exitPosition,
        loadConfigFile,
        saveConfigFile,
        patchConfigLive,
        loadLogFiles,
        loadLogContent,
      },
    }),
    [
      state,
      login,
      logout,
      refreshNow,
      runConnectivityTest,
      runControl,
      exitPosition,
      loadConfigFile,
      saveConfigFile,
      patchConfigLive,
      loadLogFiles,
      loadLogContent,
    ],
  );

  return <RuntimeContext.Provider value={value}>{children}</RuntimeContext.Provider>;
}

export function useRuntime() {
  const ctx = useContext(RuntimeContext);
  if (!ctx) {
    throw new Error("useRuntime must be used inside RuntimeProvider");
  }
  return ctx;
}

