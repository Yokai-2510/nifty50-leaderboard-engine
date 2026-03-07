import type {
  AuthResult,
  BackendStatus,
  ConfigName,
  ConnectivityResult,
  ControlResult,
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
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);

    const promise = (async () => {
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
      if (contentType.includes("application/json")) {
        return (await response.json()) as T;
      }
      return (await response.text()) as T;
    })()
      .finally(() => {
        window.clearTimeout(timeout);
        this.inflight.delete(key);
      });

    this.inflight.set(key, promise);
    return promise;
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
}

