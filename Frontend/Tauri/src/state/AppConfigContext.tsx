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
import type { AppConfig } from "../types";
import { DEFAULT_APP_CONFIG, sanitizeAppConfig } from "./defaultConfig";
import { loadAppConfigFromStorage, saveAppConfigToStorage } from "./configStorage";

interface AppConfigContextValue {
  ready: boolean;
  storagePath: string;
  config: AppConfig;
  updateConfig: (updater: (prev: AppConfig) => AppConfig) => void;
  reloadConfig: () => Promise<void>;
  persistNow: () => Promise<void>;
}

const AppConfigContext = createContext<AppConfigContextValue | null>(null);

export function AppConfigProvider({ children }: PropsWithChildren) {
  const [ready, setReady] = useState(false);
  const [storagePath, setStoragePath] = useState("loading");
  const [config, setConfig] = useState<AppConfig>(DEFAULT_APP_CONFIG);

  const saveTimerRef = useRef<number | null>(null);
  const saveInFlightRef = useRef<Promise<void> | null>(null);

  const runSave = useCallback(async (nextConfig: AppConfig) => {
    const sanitized = sanitizeAppConfig(nextConfig);
    saveInFlightRef.current = (async () => {
      const path = await saveAppConfigToStorage(sanitized);
      setStoragePath(path);
    })();
    await saveInFlightRef.current;
    saveInFlightRef.current = null;
  }, []);

  const persistNow = useCallback(async () => {
    if (saveTimerRef.current) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    await runSave(config);
  }, [config, runSave]);

  const scheduleSave = useCallback(
    (nextConfig: AppConfig) => {
      if (saveTimerRef.current) {
        window.clearTimeout(saveTimerRef.current);
      }
      saveTimerRef.current = window.setTimeout(() => {
        void runSave(nextConfig);
        saveTimerRef.current = null;
      }, 250);
    },
    [runSave],
  );

  const updateConfig = useCallback(
    (updater: (prev: AppConfig) => AppConfig) => {
      setConfig((prev) => {
        const next = sanitizeAppConfig(updater(prev));
        if (ready) {
          scheduleSave(next);
        }
        return next;
      });
    },
    [ready, scheduleSave],
  );

  const reloadConfig = useCallback(async () => {
    const { config: loaded, path } = await loadAppConfigFromStorage();
    setConfig(sanitizeAppConfig(loaded));
    setStoragePath(path);
    setReady(true);
  }, []);

  useEffect(() => {
    void reloadConfig();
    return () => {
      if (saveTimerRef.current) {
        window.clearTimeout(saveTimerRef.current);
      }
    };
  }, [reloadConfig]);

  const value = useMemo<AppConfigContextValue>(
    () => ({
      ready,
      storagePath,
      config,
      updateConfig,
      reloadConfig,
      persistNow,
    }),
    [ready, storagePath, config, updateConfig, reloadConfig, persistNow],
  );

  return <AppConfigContext.Provider value={value}>{children}</AppConfigContext.Provider>;
}

export function useAppConfig() {
  const ctx = useContext(AppConfigContext);
  if (!ctx) {
    throw new Error("useAppConfig must be used inside AppConfigProvider");
  }
  return ctx;
}

