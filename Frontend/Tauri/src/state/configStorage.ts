import { DEFAULT_APP_CONFIG, sanitizeAppConfig } from "./defaultConfig";
import type { AppConfig } from "../types";

const LOCAL_STORAGE_KEY = "rank_momentum_tauri_app_config";

interface StorageLoadResult {
  config: AppConfig;
  path: string;
}

async function getInvoke() {
  try {
    const tauri = await import("@tauri-apps/api/tauri");
    return tauri.invoke;
  } catch {
    return null;
  }
}

function fallbackPathLabel(): string {
  return "browser-localStorage";
}

export async function loadAppConfigFromStorage(): Promise<StorageLoadResult> {
  const invoke = await getInvoke();

  if (invoke) {
    try {
      const [raw, path] = await Promise.all([
        invoke<string>("read_app_config"),
        invoke<string>("get_app_config_path"),
      ]);
      const parsed = raw ? JSON.parse(raw) : null;
      return {
        config: sanitizeAppConfig(parsed ?? DEFAULT_APP_CONFIG),
        path: path || fallbackPathLabel(),
      };
    } catch {
      // Fall through to local fallback.
    }
  }

  try {
    const raw = window.localStorage.getItem(LOCAL_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    return {
      config: sanitizeAppConfig(parsed ?? DEFAULT_APP_CONFIG),
      path: fallbackPathLabel(),
    };
  } catch {
    return {
      config: sanitizeAppConfig(DEFAULT_APP_CONFIG),
      path: fallbackPathLabel(),
    };
  }
}

export async function saveAppConfigToStorage(config: AppConfig): Promise<string> {
  // Keep passwords and broker responses out of browser and Tauri storage.
  const payload = JSON.stringify({
    ...config,
    backend: { ...config.backend, password: "" },
    cache: { ...config.cache, credentialsConfig: null, systemConfig: null },
  }, null, 2);
  const invoke = await getInvoke();

  if (invoke) {
    try {
      const path = await invoke<string>("write_app_config", { json: payload });
      return path || fallbackPathLabel();
    } catch {
      // Fall through to local fallback.
    }
  }

  window.localStorage.setItem(LOCAL_STORAGE_KEY, payload);
  return fallbackPathLabel();
}

