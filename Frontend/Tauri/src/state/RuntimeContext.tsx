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
import { ApiClient, type StrategyStatus } from "../api/client";
import { useAppConfig } from "./AppConfigContext";
import type {
  BackendStatus,
  ConfigName,
  ConnectivityResult,
  ControlResult,
  DaySummary,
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
  /** Re-fetch disk data (summary + closed positions) on demand — used by
   *  pages that must stay fresh regardless of the auto-refresh preference. */
  refreshDiskNow: () => Promise<void>;
  runConnectivityTest: () => Promise<ConnectivityResult | null>;
  runControl: (action: "start" | "stop" | "exitAll" | "shutdown" | "restart" | "killSwitch") => Promise<ControlResult>;
  exitPosition: (positionId: string) => Promise<ControlResult>;
  loadConfigFile: (name: ConfigName) => Promise<Record<string, unknown> | null>;
  saveConfigFile: (name: ConfigName, payload: Record<string, unknown>) => Promise<ControlResult>;
  patchConfigLive: (name: ConfigName, keyPath: string, value: unknown) => Promise<ControlResult>;
  loadLogFiles: () => Promise<LogFileMeta[]>;
  loadLogContent: (filepath: string, level: string, search: string, tags: string) => Promise<string[]>;
  getMarketData: () => Promise<Record<string, unknown> | null>;
  getOptionVolume: () => Promise<{ rows: Record<string, unknown>[]; last_updated?: string } | null>;
  getSnapshotData: (name: string) => Promise<Record<string, unknown> | null>;
  getOvertakeLogs: () => Promise<Record<string, unknown>[] | null>;
  getVolumeOvertakeLogs: () => Promise<Record<string, unknown>[] | null>;
  getTriadScreener: () => Promise<{ ts: number; rows: Record<string, unknown>[] } | null>;
  getOdcScreener: () => Promise<{ ts: number; ssos?: number; rows: Record<string, unknown>[] } | null>;
  getReportDates: () => Promise<string[]>;
  getReportPositions: (date: string) => Promise<Record<string, unknown>[]>;
  getReportPositionsFull: (date: string) => Promise<PositionRecord[]>;
  getReportTrades: (date: string) => Promise<Record<string, unknown>[]>;
  getReportSignals: (date: string) => Promise<Record<string, unknown>[]>;
  getReportOverview: (date: string) => Promise<Record<string, unknown> | null>;
  getReportDownloadUrl: (date: string) => string;
  setAutoContinue: (enabled: boolean) => Promise<ControlResult>;
  validateCreds: () => Promise<ControlResult>;
  retryPhase1: () => Promise<ControlResult>;
  getStrategiesStatus: () => Promise<StrategyStatus[]>;
  getStaticIp: () => Promise<{ ok: boolean; registered?: Record<string, unknown>; public_ip?: string; message?: string } | null>;
  updateStaticIp: (primaryIp: string, secondaryIp?: string) => Promise<ControlResult & { tokens_invalidated?: boolean }>;
  getInsights: () => Promise<{ overall: Record<string, unknown>; by_strategy: Record<string, unknown>[]; by_date: Record<string, unknown>[] } | null>;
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
  daySummary: null,
  activePositions: [],
  closedPositions: [],
  connectivity: null,
  lastStatusAt: null,
  lastError: null,
  initialLoadComplete: false,
  wsConnected: false,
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
      const entry = row.entry_details ?? {};
      const exit = row.exit_details ?? {};
      return [
        meta.id ?? "",
        meta.status ?? "",
        String(stats.current_ltp ?? ""),
        String(stats.pnl ?? ""),
        String(stats.final_pnl ?? ""),
        String(stats.final_pnl_pct ?? ""),
        entry.fill_time_ist ?? "",
        exit.fill_time_ist ?? "",
      ].join(":");
    })
    .join("|");
}

function summaryFingerprint(s: DaySummary | null): string {
  if (!s) return "";
  return `${s.updated_at_epoch ?? 0}`;
}

function configCacheKey(name: ConfigName): "strategyConfig" | "systemConfig" | "credentialsConfig" {
  if (name === "strategy") return "strategyConfig";
  if (name === "system") return "systemConfig";
  return "credentialsConfig";
}

function numberFrom(value: unknown, fallback = 0): number {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

function stringFrom(value: unknown, fallback = ""): string {
  if (value === null || value === undefined) return fallback;
  return String(value);
}

function reportTradeToPosition(row: Record<string, unknown>, date: string, index: number, mode = "paper"): PositionRecord {
  const symbol = stringFrom(row.symbol, "-");
  const entryTime = stringFrom(row.entry_time);
  const exitTime = stringFrom(row.exit_time);
  const id = stringFrom(row.position_id, `report-${date}-${index}-${symbol}-${entryTime}`);
  const pnl = numberFrom(row.pnl);
  const pnlPct = numberFrom(row.pnl_pct);
  const holdSeconds = numberFrom(row.holding_seconds, numberFrom(row.hold_seconds, numberFrom(row.hold_time)));

  return {
    position_details: {
      id,
      status: "CLOSED",
      mode,
      category: stringFrom(row.category),
      direction: stringFrom(row.direction),
      outcome: stringFrom(row.outcome) || null,
      created_at_ist: entryTime,
      closed_at_ist: exitTime,
      strategy_id: stringFrom(row.strategy),
    },
    instrument_details: {
      symbol,
      option_type: stringFrom(row.option_type),
      strike: numberFrom(row.strike),
      quantity: numberFrom(row.quantity),
      trading_symbol: stringFrom(row.trading_symbol, symbol),
    },
    entry_details: {
      filled_price: numberFrom(row.entry_price),
      fill_time_ist: entryTime,
    },
    exit_details: {
      trigger: stringFrom(row.trigger),
      status: "FILLED",
      filled_price: numberFrom(row.exit_price),
      fill_time_ist: exitTime,
    },
    position_stats: {
      pnl,
      pnl_pct: pnlPct,
      final_pnl: pnl,
      final_pnl_pct: pnlPct,
      holding_time_seconds: holdSeconds,
    },
    signal_details: {},
  };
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
    daySummary: null,
    activePositions: [],
    closedPositions: [],
    connectivity: null,
    lastStatusAt: null,
    lastError: null,
    initialLoadComplete: false,
    wsConnected: false,
  });

  const statusInFlightRef = useRef(false);
  const diskInFlightRef = useRef(false);
  const statusFpRef = useRef("");
  const closedFpRef = useRef("");
  const summaryFpRef = useRef("");
  const sessionDateRef = useRef("");
  const client = useMemo(
    () => new ApiClient(() => config.backend.baseUrl, 7000),
    [config.backend.baseUrl],
  );

  useEffect(() => {
    if (!ready) return;
    setState((prev) => ({ ...prev, authReady: true, authError: null }));
  }, [ready]);

  /* ── Polling callbacks ──────────────────────────────────────── */

  /** Poll /status — active positions from memory SSOT. */
  const refreshStatus = useCallback(async () => {
    if (statusInFlightRef.current) return;
    statusInFlightRef.current = true;
    try {
      const status = await client.getStatus();
      const nextFp = statusFingerprint(status);
      if (status.session_date) {
        sessionDateRef.current = status.session_date;
      }

      // Extract active positions embedded in /status
      const raw = status as Record<string, unknown>;
      const nextActive = (Array.isArray(raw?.positions_active) ? raw.positions_active : []) as PositionRecord[];

      const shouldSetStatus = Boolean(nextFp) && nextFp !== statusFpRef.current;
      setState((prev) => ({
        ...prev,
        connected: true,
        status: shouldSetStatus ? status : prev.status,
        activePositions: nextActive,
        lastStatusAt: new Date().toISOString(),
        lastError: null,
      }));
      if (shouldSetStatus) statusFpRef.current = nextFp;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setState((prev) => ({ ...prev, connected: false, lastError: message }));
    } finally {
      statusInFlightRef.current = false;
    }
  }, [client]);

  /** Poll /today/summary + /today/positions/closed — disk-based data. */
  const refreshDiskData = useCallback(async () => {
    if (diskInFlightRef.current) return;
    diskInFlightRef.current = true;
    try {
      let summary: DaySummary | null = null;
      try {
        summary = await client.getTodaySummary();
      } catch {
        summary = null;
      }

      const nextSummaryFp = summaryFingerprint(summary);
      let nextClosed: PositionRecord[] = [];
      let closedFetchOk = false;
      try {
        const closedResult = await client.getTodayClosedPositions();
        nextClosed = closedResult?.positions ?? [];
        closedFetchOk = true;
      } catch {
        nextClosed = [];
      }

      const closedCount = Number(summary?.positions?.closed_count ?? 0);
      const sessionDate = summary?.date || sessionDateRef.current || new Date().toISOString().slice(0, 10);

      if (nextClosed.length === 0 && closedCount > 0) {
        // Prefer the FULL nested records from disk — the detail panel needs
        // MFE/MAE, holding OHLC, latency and bias data, none of which exist
        // in the flat report-trades CSV rows.
        try {
          const full = await client.getReportPositionsFull(sessionDate);
          nextClosed = ((full?.positions ?? []) as PositionRecord[]).filter(
            (p) => p?.position_details?.status === "CLOSED",
          );
          if (nextClosed.length > 0) closedFetchOk = true;
        } catch {
          /* fall through to the CSV reconstruction below */
        }
      }
      if (nextClosed.length === 0 && closedCount > 0) {
        try {
          const reportTrades = await client.getReportTrades(sessionDate);
          nextClosed = (reportTrades?.trades ?? []).map((row, index) =>
            reportTradeToPosition(row, sessionDate, index, summary?.mode ?? "paper"),
          );
          if (nextClosed.length > 0) closedFetchOk = true;
        } catch {
          /* keep whatever we already have */
        }
      }

      // A failed/timed-out fetch must NEVER wipe an already-loaded closed
      // list back to empty — during the market-open load spike the API can
      // exceed the client timeout and the old code blanked the tab.
      const skipClosedUpdate = !closedFetchOk && nextClosed.length === 0;
      const closedFp = positionsFingerprint(nextClosed);

      // IMPORTANT: decide once, BEFORE queueing setState, and hand the
      // updater a constant. Comparing against the ref INSIDE the updater
      // raced: React 18 runs updaters at commit time, after the ref below
      // had already been advanced — the comparison then always read "same"
      // and the state never took the new data (closed list stuck empty).
      const shouldSetSummary = summary !== null && nextSummaryFp !== summaryFpRef.current;
      const shouldSetClosed = !skipClosedUpdate && closedFp !== closedFpRef.current;

      setState((prev) => ({
        ...prev,
        daySummary: shouldSetSummary ? summary : prev.daySummary,
        closedPositions: shouldSetClosed ? nextClosed : prev.closedPositions,
      }));
      if (summary) {
        summaryFpRef.current = nextSummaryFp;
      }
      if (!skipClosedUpdate) {
        closedFpRef.current = closedFp;
      }
    } finally {
      diskInFlightRef.current = false;
    }
  }, [client]);

  const refreshNow = useCallback(async () => {
    await Promise.all([refreshStatus(), refreshDiskData()]);
  }, [refreshStatus, refreshDiskData]);

  /* ── WebSocket push channel (live updates without polling) ──── */
  // Connects to the backend /ws and streams status + summary updates.
  // While connected, the /status polling loop pauses; the moment the
  // socket drops, polling resumes automatically (fallback-first design).
  // Deliberately NOT gated on the auto-refresh preference: the push channel
  // is the replacement for polling, and a live trading UI must never be
  // frozen on a stale login snapshot.
  useEffect(() => {
    if (!state.authenticated) return;
    let disposed = false;
    let ws: WebSocket | null = null;
    let retryTimer: number | null = null;

    const connect = () => {
      if (disposed) return;
      try {
        ws = new WebSocket(client.getWsUrl());
      } catch {
        retryTimer = window.setTimeout(connect, 5000);
        return;
      }
      ws.onopen = () => {
        if (disposed || !ws) return;
        ws.send(JSON.stringify({ subscribe: ["status", "summary"] }));
        setState((prev) => ({ ...prev, wsConnected: true, connected: true }));
      };
      ws.onmessage = (event) => {
        if (disposed) return;
        try {
          const msg = JSON.parse(String(event.data));
          if (msg.topic === "status" && msg.data) {
            const data = msg.data as Record<string, unknown>;
            if (typeof data.session_date === "string" && data.session_date) {
              sessionDateRef.current = data.session_date;
            }
            const nextActive = (Array.isArray(data.positions_active) ? data.positions_active : []) as PositionRecord[];
            setState((prev) => ({
              ...prev,
              connected: true,
              // WS payload is a subset of /status — merge over the last full
              // status so fields it doesn't carry (heartbeats, preflight, …)
              // survive until the next REST refresh.
              status: { ...(prev.status ?? {}), ...data } as BackendStatus,
              activePositions: nextActive,
              lastStatusAt: new Date().toISOString(),
              lastError: null,
            }));
          } else if (msg.topic === "summary" && msg.data) {
            setState((prev) => ({ ...prev, daySummary: msg.data as DaySummary }));
          }
        } catch { /* malformed frame — ignore */ }
      };
      const onDown = () => {
        if (disposed) return;
        setState((prev) => ({ ...prev, wsConnected: false }));
        retryTimer = window.setTimeout(connect, 5000);
      };
      ws.onclose = onDown;
      ws.onerror = () => { try { ws?.close(); } catch { /* noop */ } };
    };

    connect();
    return () => {
      disposed = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      try { ws?.close(); } catch { /* noop */ }
      setState((prev) => ({ ...prev, wsConnected: false }));
    };
  }, [state.authenticated, config.preferences.autoRefresh, client]);

  /* ── Status polling loop (fallback when the WS is down) ─────── */
  useEffect(() => {
    if (!state.authenticated || !config.preferences.autoRefresh) return;
    if (state.wsConnected) return;   // push channel active — no polling needed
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
  }, [state.authenticated, state.wsConnected, config.preferences.autoRefresh, config.polling.statusMs, refreshStatus]);

  /* ── Disk data polling loop — summary + closed positions ── */
  useEffect(() => {
    if (!state.authenticated || !config.preferences.autoRefresh) return;
    let cancelled = false;
    let timerId: number | null = null;
    const run = async () => {
      try { await refreshDiskData(); } catch { /* ignore */ }
      if (!cancelled) {
        timerId = window.setTimeout(run, Math.max(500, config.polling.positionsMs));
      }
    };
    void run();
    return () => { cancelled = true; if (timerId) window.clearTimeout(timerId); };
  }, [state.authenticated, config.preferences.autoRefresh, config.polling.positionsMs, refreshDiskData]);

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
          } catch { /* retried below */ }
          setState((prev) => ({ ...prev, initialLoadComplete: true }));
          // The API shares a process with the trading engine and can refuse
          // connections in bursts under load — one failed login-time fetch
          // must not leave the app on a stale snapshot, so retry a few times
          // regardless of the auto-refresh preference.
          void (async () => {
            for (let attempt = 0; attempt < 3; attempt++) {
              await new Promise((resolve) => setTimeout(resolve, 4000));
              try { await refreshNow(); } catch { /* next attempt */ }
            }
          })();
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

  const getOptionVolume = useCallback(async (): Promise<{ rows: Record<string, unknown>[]; last_updated?: string } | null> => {
    try { return await client.getOptionVolume(); } catch { return null; }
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

  const getVolumeOvertakeLogs = useCallback(async (): Promise<Record<string, unknown>[] | null> => {
    try {
      const result = await client.getVolumeOvertakeLogs();
      return result?.overtakes ?? null;
    } catch { return null; }
  }, [client]);

  const getTriadScreener = useCallback(async (): Promise<{ ts: number; rows: Record<string, unknown>[] } | null> => {
    try { return await client.getTriadScreener(); } catch { return null; }
  }, [client]);

  const getOdcScreener = useCallback(async (): Promise<{ ts: number; ssos?: number; rows: Record<string, unknown>[] } | null> => {
    try { return await client.getOdcScreener(); } catch { return null; }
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

  const getReportPositionsFull = useCallback(async (date: string): Promise<PositionRecord[]> => {
    try {
      const result = await client.getReportPositionsFull(date);
      return (result?.positions ?? []) as PositionRecord[];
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

  const getStrategiesStatus = useCallback(async (): Promise<StrategyStatus[]> => {
    try {
      const result = await client.getStrategiesStatus();
      return result?.strategies ?? [];
    } catch { return []; }
  }, [client]);

  const getStaticIp = useCallback(async () => {
    try { return await client.getStaticIp(); } catch { return null; }
  }, [client]);

  const updateStaticIp = useCallback(async (primaryIp: string, secondaryIp?: string) => {
    try {
      return await client.updateStaticIp(primaryIp, secondaryIp) ?? { ok: false, message: "No response" };
    } catch (error) {
      return { ok: false, message: error instanceof Error ? error.message : String(error) };
    }
  }, [client]);

  const getInsights = useCallback(async () => {
    try { return await client.getInsights(); } catch { return null; }
  }, [client]);

  /* ── Stable actions ref (never changes identity) ────────────── */
  const actionsRef = useRef<RuntimeActions>(null!);
  actionsRef.current = {
    login, logout, refreshNow, refreshDiskNow: refreshDiskData, runConnectivityTest, runControl,
    exitPosition, loadConfigFile, saveConfigFile, patchConfigLive,
    loadLogFiles, loadLogContent, getMarketData,
    getSnapshotData, getOvertakeLogs, getVolumeOvertakeLogs, getTriadScreener, getOdcScreener, getReportDates,
    getReportPositions, getReportTrades, getReportSignals, getReportOverview, getReportDownloadUrl, setAutoContinue,
    validateCreds, retryPhase1,
    getOptionVolume, getReportPositionsFull,
    getStrategiesStatus, getStaticIp, updateStaticIp, getInsights,
  };

  const stableActions = useMemo<RuntimeActions>(() => ({
    login: (...a) => actionsRef.current.login(...a),
    logout: () => actionsRef.current.logout(),
    refreshNow: () => actionsRef.current.refreshNow(),
    refreshDiskNow: () => actionsRef.current.refreshDiskNow(),
    runConnectivityTest: () => actionsRef.current.runConnectivityTest(),
    runControl: (a) => actionsRef.current.runControl(a),
    exitPosition: (id) => actionsRef.current.exitPosition(id),
    loadConfigFile: (n) => actionsRef.current.loadConfigFile(n),
    saveConfigFile: (n, p) => actionsRef.current.saveConfigFile(n, p),
    patchConfigLive: (n, k, v) => actionsRef.current.patchConfigLive(n, k, v),
    loadLogFiles: () => actionsRef.current.loadLogFiles(),
    loadLogContent: (...a) => actionsRef.current.loadLogContent(...a),
    getMarketData: () => actionsRef.current.getMarketData(),
    getOptionVolume: () => actionsRef.current.getOptionVolume(),
    getSnapshotData: (n) => actionsRef.current.getSnapshotData(n),
    getOvertakeLogs: () => actionsRef.current.getOvertakeLogs(),
    getVolumeOvertakeLogs: () => actionsRef.current.getVolumeOvertakeLogs(),
    getTriadScreener: () => actionsRef.current.getTriadScreener(),
    getOdcScreener: () => actionsRef.current.getOdcScreener(),
    getReportDates: () => actionsRef.current.getReportDates(),
    getReportPositions: (d) => actionsRef.current.getReportPositions(d),
    getReportPositionsFull: (d) => actionsRef.current.getReportPositionsFull(d),
    getReportTrades: (d) => actionsRef.current.getReportTrades(d),
    getReportSignals: (d) => actionsRef.current.getReportSignals(d),
    getReportOverview: (d) => actionsRef.current.getReportOverview(d),
    getReportDownloadUrl: (d) => actionsRef.current.getReportDownloadUrl(d),
    setAutoContinue: (e) => actionsRef.current.setAutoContinue(e),
    validateCreds: () => actionsRef.current.validateCreds(),
    retryPhase1: () => actionsRef.current.retryPhase1(),
    getStrategiesStatus: () => actionsRef.current.getStrategiesStatus(),
    getStaticIp: () => actionsRef.current.getStaticIp(),
    updateStaticIp: (p, s) => actionsRef.current.updateStaticIp(p, s),
    getInsights: () => actionsRef.current.getInsights(),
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
