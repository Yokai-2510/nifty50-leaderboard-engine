import type { AppConfig } from "../types";

export const DEFAULT_APP_CONFIG: AppConfig = {
  schemaVersion: 1,
  updatedAt: new Date().toISOString(),
  backend: {
    baseUrl: import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8080",
    username: "admin",
    password: "",
  },
  polling: {
    statusMs: 700,
    positionsMs: 900,
    logsMs: 3000,
    leaderboardMs: 2000,
  },
  preferences: {
    theme: "obsidian",
    accentHex: "#3b82f6",
    autoRefresh: true,
  },
  cache: {
    lastStatus: null,
    systemConfig: null,
    strategyConfig: null,
    credentialsConfig: null,
  },
};

export function sanitizeAppConfig(input: unknown): AppConfig {
  if (!input || typeof input !== "object") {
    return { ...DEFAULT_APP_CONFIG, updatedAt: new Date().toISOString() };
  }
  const src = input as Partial<AppConfig>;
  return {
    schemaVersion: 1,
    updatedAt: new Date().toISOString(),
    backend: {
      baseUrl: src.backend?.baseUrl ?? DEFAULT_APP_CONFIG.backend.baseUrl,
      username: src.backend?.username ?? DEFAULT_APP_CONFIG.backend.username,
      password: src.backend?.password ?? DEFAULT_APP_CONFIG.backend.password,
    },
    polling: {
      statusMs: clampNumber(src.polling?.statusMs, 350, 10000, DEFAULT_APP_CONFIG.polling.statusMs),
      positionsMs: clampNumber(
        src.polling?.positionsMs,
        450,
        15000,
        DEFAULT_APP_CONFIG.polling.positionsMs,
      ),
      logsMs: clampNumber(src.polling?.logsMs, 1000, 30000, DEFAULT_APP_CONFIG.polling.logsMs),
      leaderboardMs: clampNumber(src.polling?.leaderboardMs, 500, 10000, DEFAULT_APP_CONFIG.polling.leaderboardMs),
    },
    preferences: {
      theme: normalizeTheme(src.preferences?.theme),
      accentHex: src.preferences?.accentHex ?? DEFAULT_APP_CONFIG.preferences.accentHex,
      autoRefresh: Boolean(src.preferences?.autoRefresh ?? DEFAULT_APP_CONFIG.preferences.autoRefresh),
    },
    cache: {
      lastStatus: src.cache?.lastStatus ?? null,
      systemConfig: (src.cache?.systemConfig ?? null) as Record<string, unknown> | null,
      strategyConfig: (src.cache?.strategyConfig ?? null) as Record<string, unknown> | null,
      credentialsConfig: (src.cache?.credentialsConfig ?? null) as Record<string, unknown> | null,
    },
  };
}

function clampNumber(value: unknown, min: number, max: number, fallback: number): number {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return fallback;
  }
  return Math.max(min, Math.min(max, Math.round(value)));
}

function normalizeTheme(value: unknown): AppConfig["preferences"]["theme"] {
  if (value === "obsidian" || value === "arctic" || value === "midnight" || value === "ember") {
    return value;
  }
  // Migrate old themes
  if (value === "deep_ocean" || value === "terminal_green") return "obsidian";
  if (value === "snow_graphite") return "arctic";
  return "obsidian";
}
