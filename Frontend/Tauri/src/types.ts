export type NavPage =
  | "dashboard"
  | "trades"
  | "analytics"
  | "reports"
  | "status"
  | "strategy"
  | "system"
  | "credentials"
  | "logs"
  | "connections";

export type ConfigName = "strategy" | "system" | "credentials";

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
  closed_positions?: number;
  pnl?: {
    realized?: number;
    unrealized?: number;
    total?: number;
  };
  capital?: Record<string, unknown>;
  paper_capital?: {
    starting_capital?: number;
    current_capital?: number;
    total_pnl?: number;
    total_charges?: number;
    total_pnl_net?: number;
    trades_count?: number;
    wins?: number;
    losses?: number;
  };
  metrics?: {
    total_signals_generated?: number;
    total_signals_rejected?: number;
    total_trades_executed?: number;
  };
  scheduler_phase?: string;
  auto_continue_daily?: boolean;
  preflight_result?: {
    passed: boolean;
    checks: { name: string; ok: boolean; detail: string }[];
  } | null;
  positions_version?: number;
  positions_active?: PositionRecord[];
  positions_closed?: PositionRecord[];
  broker_name?: string;
  broker_email?: string;
  last_updated?: string;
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
  activePositions: PositionRecord[];
  closedPositions: PositionRecord[];
  connectivity: ConnectivityResult | null;
  lastStatusAt: string | null;
  lastPositionsAt: string | null;
  lastError: string | null;
  initialLoadComplete: boolean;
}

export interface AuthResult {
  ok?: boolean;
  message?: string;
}
