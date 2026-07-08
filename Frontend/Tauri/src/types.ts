export type NavPage =
  | "dashboard"
  | "trades"
  | "screener"
  | "insights"
  | "reports"
  | "status"
  | "strategy"
  | "controls"
  | "system"
  | "credentials"
  | "logs"
  | "connections";

export type ConfigName = "strategy" | "system" | "credentials";

/** Slim /status — system state + active positions only. */
export interface BackendStatus {
  is_running?: boolean;
  trading_active?: boolean;
  manual_pause?: boolean;
  session_date?: string;
  market_status?: string;
  mode?: string;
  instance_id?: string;
  heartbeats?: Record<string, number>;
  active_positions?: number;
  positions_active?: PositionRecord[];
  scheduler_phase?: string;
  auto_continue_daily?: boolean;
  preflight_result?: {
    passed: boolean;
    checks: { name: string; ok: boolean; detail: string }[];
  } | null;
  broker_name?: string;
  broker_email?: string;
  last_updated?: string;
}

/** /today/summary — disk-based day summary updated every 5s. */
export interface DaySummary {
  date?: string;
  mode?: string;
  /** True when the backend fell back to the latest previous session (overnight / pre-market). */
  is_previous_session?: boolean;
  updated_at_epoch?: number;
  updated_at_ist?: string;
  positions?: {
    active_count?: number;
    closed_count?: number;
    failed_count?: number;
  };
  pnl?: {
    realized?: number;
    unrealized?: number;
    total?: number;
    total_realistic?: number;
    charges_simulated?: number;
  };
  capital?: {
    starting?: number;
    current?: number;
    broker_available_margin?: number;
    used_margin?: number;
  };
  stats?: Record<string, unknown>;
}

export interface PositionListResponse {
  positions: PositionRecord[];
  count: number;
}

export interface PositionRecord {
  position_details?: {
    id?: string;
    status?: string;
    mode?: string;
    category?: string;
    direction?: string;
    outcome?: string | null;
    created_at_ist?: string;
    closed_at_ist?: string;
    strategy_id?: string;
  };
  instrument_details?: {
    symbol?: string;
    option_type?: string;
    strike?: number;
    quantity?: number;
    trading_symbol?: string;
  };
  entry_details?: {
    filled_price?: number;
    fill_time_ist?: string;
  };
  exit_details?: {
    trigger?: string;
    status?: string;
    filled_price?: number;
    fill_time_ist?: string;
  };
  position_stats?: {
    pnl?: number;
    pnl_pct?: number;
    pnl_realistic?: number;
    final_pnl?: number;
    final_pnl_pct?: number;
    final_pnl_realistic?: number;
    current_ltp?: number;
    holding_time_seconds?: number;
  };
  [key: string]: unknown;
}

export interface LogFileMeta {
  path: string;
  name: string;
  folder: string;
  size: number;
  size_str: string;
  mtime: number;
}

export interface ConnectivityResult {
  backend?: boolean;
  upstox?: boolean;
}

export interface ControlResult {
  ok?: boolean;
  message?: string;
  error?: string;
}

export interface AppConfig {
  schemaVersion: number;
  updatedAt: string;
  backend: {
    baseUrl: string;
    username: string;
    password: string;
  };
  polling: {
    statusMs: number;
    positionsMs: number;
    logsMs: number;
    leaderboardMs: number;
  };
  preferences: {
    theme: "obsidian" | "arctic" | "midnight" | "ember";
    accentHex: string;
    autoRefresh: boolean;
  };
  cache: {
    lastStatus: BackendStatus | null;
    systemConfig: Record<string, unknown> | null;
    strategyConfig: Record<string, unknown> | null;
    credentialsConfig: Record<string, unknown> | null;
  };
}

export interface RuntimeState {
  connected: boolean;
  authReady: boolean;
  authBusy: boolean;
  authenticated: boolean;
  authError: string | null;
  status: BackendStatus | null;
  daySummary: DaySummary | null;
  activePositions: PositionRecord[];
  closedPositions: PositionRecord[];
  connectivity: ConnectivityResult | null;
  lastStatusAt: string | null;
  lastError: string | null;
  initialLoadComplete: boolean;
  /** True while the backend /ws push channel is live (status polling paused). */
  wsConnected: boolean;
}

export interface AuthResult {
  ok?: boolean;
  message?: string;
}
