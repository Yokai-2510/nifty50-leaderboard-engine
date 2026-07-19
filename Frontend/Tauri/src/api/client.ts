import type {
  AuthResult,
  BackendStatus,
  ConfigName,
  ConnectivityResult,
  ControlResult,
  DaySummary,
  LogFileMeta,
  PositionListResponse,
} from "../types";

interface RequestOptions {
  query?: Record<string, string | number | boolean | undefined>;
  body?: unknown;
  timeoutMs?: number;
}

export class ApiClient {
  private readonly inflight = new Map<string, Promise<unknown>>();

  constructor(
    private readonly getBaseUrl: () => string,
    private readonly defaultTimeoutMs = 7000,
  ) {}

  private buildUrl(path: string, query?: RequestOptions["query"]): string {
    const root = this.getBaseUrl().trim().replace(/\/+$/, "");
    const url = new URL(`${root}${path}`);
    if (query) {
      Object.entries(query).forEach(([key, value]) => {
        if (value !== undefined) {
          url.searchParams.set(key, String(value));
        }
      });
    }
    return url.toString();
  }

  private async request<T>(
    method: "GET" | "POST" | "PATCH",
    path: string,
    options: RequestOptions = {},
  ): Promise<T> {
    const url = this.buildUrl(path, options.query);
    const bodyText = options.body === undefined ? "" : JSON.stringify(options.body);
    const key = `${method}:${url}:${bodyText}`;
    const existing = this.inflight.get(key);
    if (existing) {
      return existing as Promise<T>;
    }

    const timeoutMs = options.timeoutMs ?? this.defaultTimeoutMs;

    // Use Tauri's native HTTP module when running inside the Tauri runtime.
    // This bypasses WebView2's loopback isolation that blocks requests to
    // 127.0.0.1 / localhost from installed Tauri production builds.
    const inTauri = typeof window !== "undefined" && "__TAURI__" in window;

    const promise = (inTauri ? this.tauriFetch<T>(method, url, bodyText, timeoutMs) : this.browserFetch<T>(method, url, bodyText, timeoutMs))
      .finally(() => { this.inflight.delete(key); });

    this.inflight.set(key, promise);
    return promise;
  }

  private async browserFetch<T>(method: string, url: string, bodyText: string, timeoutMs: number): Promise<T> {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, {
        method,
        signal: controller.signal,
        headers: bodyText ? { "Content-Type": "application/json" } : undefined,
        body: bodyText || undefined,
      });
      if (!response.ok) {
        const message = await response.text();
        throw new Error(message || `HTTP ${response.status}`);
      }
      const contentType = response.headers.get("content-type") || "";
      if (contentType.includes("application/json")) return (await response.json()) as T;
      return (await response.text()) as unknown as T;
    } finally {
      window.clearTimeout(timeout);
    }
  }

  private async tauriFetch<T>(method: string, url: string, bodyText: string, timeoutMs: number): Promise<T> {
    const { fetch: tFetch, Body, ResponseType } = await import("@tauri-apps/api/http");
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const response = await tFetch<string>(url, {
      method: method as any,
      headers: bodyText ? { "Content-Type": "application/json" } : undefined,
      body: bodyText ? Body.text(bodyText) : undefined,
      responseType: ResponseType.Text,
      timeout: Math.max(1, Math.ceil(timeoutMs / 1000)),
    });
    if (!response.ok) {
      throw new Error(response.data || `HTTP ${response.status}`);
    }
    // Tauri v1 on Windows may return header keys in original casing (Content-Type vs content-type)
    const headers = response.headers as Record<string, string>;
    const contentType = headers["content-type"] || headers["Content-Type"] || "";
    if (contentType.includes("application/json")) {
      return (typeof response.data === "string" ? JSON.parse(response.data) : response.data) as T;
    }
    // Fallback: try JSON.parse even without content-type header
    if (typeof response.data === "string" && response.data.startsWith("{")) {
      try { return JSON.parse(response.data) as T; } catch { /* fall through */ }
    }
    return response.data as unknown as T;
  }

  health() {
    return this.request<{ status?: string; timestamp?: string }>("GET", "/health");
  }

  authLogin(username: string, password: string) {
    return this.request<AuthResult>("POST", "/auth/login", {
      body: { username, password },
    });
  }

  getStatus() {
    return this.request<BackendStatus>("GET", "/status");
  }

  getPositions(statusFilter: "all" | "ACTIVE" | "CLOSED") {
    return this.request<PositionListResponse>("GET", "/positions", {
      query: { status_filter: statusFilter },
    });
  }

  getConfigFile(name: ConfigName) {
    return this.request<Record<string, unknown>>("GET", `/config/file/${name}`);
  }

  saveConfigFile(name: ConfigName, data: Record<string, unknown>) {
    return this.request<ControlResult>("POST", `/config/file/${name}`, {
      body: data,
      timeoutMs: 12000,
    });
  }

  patchConfigLive(name: ConfigName, keyPath: string, value: unknown) {
    return this.request<ControlResult>("PATCH", `/config/live/${name}`, {
      body: { key_path: keyPath, value },
    });
  }

  testConnectivity() {
    return this.request<ConnectivityResult>("GET", "/test/connectivity");
  }

  startTrading() {
    return this.request<ControlResult>("POST", "/control/start");
  }

  stopTrading() {
    return this.request<ControlResult>("POST", "/control/stop");
  }

  exitAllPositions() {
    return this.request<ControlResult>("POST", "/control/exit_positions");
  }

  exitPosition(positionId: string) {
    return this.request<ControlResult>("POST", `/control/exit_position/${positionId}`);
  }

  shutdown() {
    return this.request<ControlResult>("POST", "/control/shutdown");
  }

  restart() {
    return this.request<ControlResult>("POST", "/control/restart");
  }

  startDay() {
    return this.request<ControlResult>("POST", "/control/start_day");
  }

  setAutoContinue(enabled: boolean) {
    return this.request<ControlResult>("POST", "/control/auto_continue", {
      body: { enabled },
    });
  }

  getSchedulerStatus() {
    return this.request<{
      enabled: boolean;
      phase: string;
      auto_continue_daily: boolean;
      use_manual_timings: boolean;
      premarket_check_time: string;
      preflight_result: { passed: boolean; checks: { name: string; ok: boolean; detail: string }[] } | null;
    }>("GET", "/scheduler/status");
  }

  getMarketData() {
    return this.request<{
      leaderboard: {
        top_gainers: Record<string, unknown>[];
        top_losers: Record<string, unknown>[];
        most_active: Record<string, unknown>[];
        last_updated: number;
      };
      nifty_index: {
        ltp?: number;
        prev_close?: number;
        open?: number;
        high?: number;
        low?: number;
        change_pct?: number;
      };
      market_day: Record<string, unknown>;
      market_status: string;
    }>("GET", "/market/data");
  }

  getOptionVolume() {
    return this.request<{
      rows: Record<string, unknown>[];
      market_status?: string;
      last_updated?: string;
    }>("GET", "/market/option_volume");
  }

  getTriadScreener() {
    return this.request<{ ts: number; rows: Record<string, unknown>[] }>("GET", "/screener/triad");
  }

  getOdcScreener() {
    return this.request<{ ts: number; ssos?: number; rows: Record<string, unknown>[] }>("GET", "/screener/odc");
  }

  getLogFiles() {
    return this.request<LogFileMeta[]>("GET", "/logs/files");
  }

  getLogContent(filepath: string, level: string, search: string, tags: string) {
    return this.request<string[]>("GET", "/logs/content", {
      query: {
        filepath,
        level,
        search,
        tags,
      },
      timeoutMs: 12000,
    });
  }

  killSwitch() {
    return this.request<ControlResult>("POST", "/control/kill_switch");
  }

  validateCreds() {
    return this.request<ControlResult & { broker_name?: string }>("POST", "/control/validate_creds", {
      timeoutMs: 30000,
    });
  }

  retryPhase1() {
    return this.request<ControlResult>("POST", "/control/retry_phase1");
  }

  getSnapshotData(name: string) {
    return this.request<Record<string, unknown>>("GET", `/snapshots/${name}`);
  }

  getOvertakeLogs() {
    return this.request<{ overtakes: Record<string, unknown>[] }>("GET", "/analytics/overtakes");
  }

  getVolumeOvertakeLogs() {
    return this.request<{ overtakes: Record<string, unknown>[] }>("GET", "/analytics/volume_overtakes");
  }

  getTodaySummary() {
    // Generous timeout: these disk-scan endpoints share the GIL with the
    // trading engine and can respond slowly during the market-open storm.
    return this.request<DaySummary>("GET", "/today/summary", { timeoutMs: 15000 });
  }

  getTodayClosedPositions() {
    return this.request<PositionListResponse>("GET", "/today/positions/closed", { timeoutMs: 15000 });
  }

  getTodayOvertakes() {
    return this.request<{ overtakes: Record<string, unknown>[] }>("GET", "/today/overtakes");
  }

  getReportDates() {
    return this.request<{ dates: string[] }>("GET", "/reports/dates");
  }

  getReportPositions(date: string) {
    return this.request<{ positions: Record<string, unknown>[] }>("GET", `/reports/${date}/positions`);
  }

  getReportPositionsFull(date: string) {
    return this.request<{ positions: Record<string, unknown>[] }>("GET", `/reports/${date}/positions/full`);
  }

  getReportTrades(date: string) {
    return this.request<{ trades: Record<string, unknown>[] }>("GET", `/reports/${date}/trades`);
  }

  getReportSignals(date: string) {
    return this.request<{ signals: Record<string, unknown>[] }>("GET", `/reports/${date}/signals`);
  }

  getReportOverview(date: string) {
    return this.request<Record<string, unknown>>("GET", `/reports/${date}/overview`);
  }

  getReportDownloadUrl(date: string) {
    const root = this.getBaseUrl().trim().replace(/\/+$/, "");
    return `${root}/reports/${date}/download`;
  }

  getStrategiesStatus() {
    return this.request<{ strategies: StrategyStatus[] }>("GET", "/strategies/status");
  }

  getInsights() {
    return this.request<InsightsResponse>("GET", "/analytics/insights", { timeoutMs: 15000 });
  }

  getStaticIp() {
    return this.request<{ ok: boolean; registered?: Record<string, unknown>; public_ip?: string; message?: string }>(
      "GET", "/control/static_ip", { timeoutMs: 15000 });
  }

  updateStaticIp(primaryIp: string, secondaryIp?: string) {
    return this.request<ControlResult & { tokens_invalidated?: boolean }>(
      "POST", "/control/static_ip",
      { body: { primary_ip: primaryIp, secondary_ip: secondaryIp || "" }, timeoutMs: 15000 });
  }

  /** ws:// URL for the backend push channel (same host/port as the REST base). */
  getWsUrl(): string {
    const root = this.getBaseUrl().trim().replace(/\/+$/, "");
    return root.replace(/^http/, "ws") + "/ws";
  }
}

export interface StrategyStatus {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  active: number;
  closed: number;
  failed: number;
  pnl_realized: number;
  pnl_unrealized: number;
}

export interface InsightsResponse {
  overall: Record<string, unknown>;
  by_strategy: Record<string, unknown>[];
  by_date: Record<string, unknown>[];
}

