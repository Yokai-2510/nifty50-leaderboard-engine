"""
config_loader — loads JSON configs and populates state["config"].

Flow:
  1. safe_json_load: reads JSON file with UTF-8 BOM and empty-file protection.
  2. load_configs: loads system_configs → strategy_configs → credentials → defaults.
  3. _build_runtime_paths: resolves {date}/{strategy_id} templates into absolute paths.
  4. _set_config_defaults: fills any missing config keys with sane fallback values.

Notes:
  - system_configs.json uses categorical sections (broker, auth, market, data,
    snapshots, google_sheets, services, api_server).
  - config_loader maps these to flat state["config"] keys for downstream compatibility.
  - All broker-specific URLs are constants in brokers/upstox/*.py — not loaded here.
"""

import json
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, Optional
from loguru import logger


def safe_json_load(filepath: Path, default: Any = None) -> Dict[str, Any]:
    # Loads JSON file; returns default on missing, empty, or corrupt file.
    if default is None:
        default = {}

    if not filepath.exists():
        return default

    try:
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            content = f.read().strip()
            if not content:
                return default
            return json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        try:
            with open(filepath, 'rb') as f:
                raw     = f.read()
                content = raw.decode('utf-8', errors='ignore').strip()
                if not content:
                    return default
                return json.loads(content)
        except Exception:
            logger.warning(f"Failed to load {filepath.name}: {e}")
            return default


def load_configs(state: Dict[str, Any]) -> None:
    # Loads system_configs, strategy_configs, and credentials into state["config"].
    log = logger.bind(module="CONFIG")

    project_root = Path(__file__).resolve().parent.parent.parent  # utils/ → modules/ → Backend/
    source_dir   = project_root / "source"

    if not source_dir.exists():
        source_dir.mkdir(parents=True, exist_ok=True)
        log.info(f"Created source directory: {source_dir}")

    # ------------------------------------------------------------------
    # 1. Load System Configs
    # ------------------------------------------------------------------
    system_config_path = source_dir / "system_configs.json"
    system_config      = safe_json_load(system_config_path)

    # Detect categorical structure (new: has "market" key) vs legacy flat structure
    is_categorical = "market" in system_config

    if is_categorical:
        _load_categorical_system_config(state, system_config)
    else:
        _load_legacy_system_config(state, system_config)

    log.debug("Loaded system_configs.json")

    # ------------------------------------------------------------------
    # 2. Build Runtime Paths
    # ------------------------------------------------------------------
    _build_runtime_paths(state, project_root, state.get("_raw_paths", {}))

    # Clean up temp key
    state.pop("_raw_paths", None)

    # ------------------------------------------------------------------
    # 3. Load Strategy Configs
    # ------------------------------------------------------------------
    strategy_config_path = source_dir / "strategy_configs.json"
    strategy_config      = safe_json_load(strategy_config_path)

    if "strategy" not in state["config"]:
        state["config"]["strategy"] = {}

    state["config"]["strategy"].update(strategy_config)
    normalize_strategy_config(state["config"]["strategy"])
    state["config"]["mode"] = state["config"]["strategy"].get("trading_mode", {}).get("mode", "paper").upper()

    # Per-strategy config blocks: seed/complete "strategies" from the global
    # sections (identical behavior on first boot) and persist the migrated
    # file so the UI can edit each strategy's own block. Existing values are
    # never overwritten — only missing keys are added.
    try:
        from strategy.strategy_registry import ensure_strategy_configs
        if ensure_strategy_configs(state):
            merged = dict(strategy_config)
            merged["strategies"] = state["config"]["strategy"]["strategies"]
            with open(strategy_config_path, "w", encoding="utf-8") as f:
                json.dump(merged, f, indent=2)
            log.info("strategy_configs.json migrated: per-strategy blocks seeded")
    except Exception as e:
        log.warning(f"per-strategy config migration skipped: {e}")

    # Expose paper_trading at top level for convenient access without deep nesting.
    # Canonical path: state["config"]["strategy"]["paper_trading"]
    # Shortcut path:  state["config"]["paper_trading"]
    pt = state["config"]["strategy"].get("paper_trading", {})
    state["config"]["paper_trading"] = pt

    log.debug("Loaded strategy_configs.json")

    # ------------------------------------------------------------------
    # 4. Load Credentials
    # ------------------------------------------------------------------
    _load_credentials(state, source_dir, log)

    # ------------------------------------------------------------------
    # 5. Set Defaults
    # ------------------------------------------------------------------
    _set_config_defaults(state)

    log.success("All configurations loaded")


# ---------------------------------------------------------------------------
# Categorical system config (new 9-section format)
# ---------------------------------------------------------------------------

def _load_categorical_system_config(state: Dict[str, Any], sc: Dict[str, Any]) -> None:
    # Maps 9 categorical sections to flat state["config"] keys for downstream compat.

    # --- broker ---
    broker_section = sc.get("broker", {})
    state["config"]["broker"]    = broker_section.get("name", "upstox")
    state["config"]["algo_name"] = broker_section.get("algo_name", "")
    state["config"]["api"]       = broker_section.get("api", {})

    # --- auth ---
    state["config"]["auth"] = sc.get("auth", {})

    # --- market ---
    market = sc.get("market", {})
    state["config"]["ignore_market_hours"] = market.get("ignore_market_hours", False)

    if "timing" not in state["config"]:
        state["config"]["timing"] = {}
    state["config"]["timing"].update(market.get("timing", {}))

    state["config"]["nifty_fetcher"]   = market.get("nifty_fetcher",   {})
    state["config"]["instruments"]     = market.get("instruments",     {})
    state["config"]["websocket"]       = market.get("websocket",       {})
    state["config"]["market_calendar"] = market.get("market_calendar", {})

    # --- data ---
    data = sc.get("data", {})
    state["_raw_paths"]                  = data.get("paths", {})
    state["config"]["logging"]           = data.get("logging",          {})
    state["config"]["clear_on_startup"]  = data.get("clear_on_startup", {})
    state["config"]["data_cleanup"]      = data.get("data_cleanup",     {})

    # --- snapshots ---
    state["config"]["snapshots"] = sc.get("snapshots", {})

    # --- services ---
    services = sc.get("services", {})
    state["config"]["background_service"]  = services.get("background_service",  {})
    state["config"]["resume"]              = services.get("resume",              {})
    state["config"]["system_status"]       = services.get("system_status",       {})
    state["config"]["portfolio_stream"]    = services.get("portfolio_stream",    {})

    # --- api_server ---
    state["config"]["api_server"] = sc.get("api_server", {})

    # --- gui_auth ---
    state["config"]["gui_auth"] = sc.get("gui_auth", {})

    # --- daily_scheduler ---
    state["config"]["daily_scheduler"] = sc.get("daily_scheduler", {})

    # Unused but kept for downstream modules that might reference them
    state["config"]["execution"] = sc.get("execution", {})
    state["config"]["risk"]      = sc.get("risk",      {})


# ---------------------------------------------------------------------------
# Legacy flat system config (backward compat)
# ---------------------------------------------------------------------------

def _load_legacy_system_config(state: Dict[str, Any], sc: Dict[str, Any]) -> None:
    # Flat structure — same mapping as the original config_loader.
    state["config"]["broker"] = sc.get("broker", "upstox")

    if "timing" not in state["config"]:
        state["config"]["timing"] = {}
    state["config"]["timing"].update(sc.get("timing", {}))

    state["config"]["auth"]               = sc.get("auth",               {})
    state["config"]["api"]                = sc.get("api",                {})
    state["config"]["nifty_fetcher"]      = sc.get("nifty_fetcher",      {})
    state["config"]["instruments"]        = sc.get("instruments",        {})
    state["config"]["websocket"]          = sc.get("websocket",          {})
    state["config"]["execution"]          = sc.get("execution",          {})
    state["config"]["risk"]               = sc.get("risk",               {})
    state["config"]["logging"]            = sc.get("logging",            {})
    state["config"]["background_service"] = sc.get("background_service", {})
    state["config"]["resume"]             = sc.get("resume",             {})
    state["config"]["clear_on_startup"]   = sc.get("clear_on_startup",   {})
    state["config"]["snapshots"]          = sc.get("snapshots",          {})

    state["_raw_paths"] = sc.get("paths", {})

    # New keys not present in legacy — set empty
    state["config"]["ignore_market_hours"] = False
    state["config"]["data_cleanup"]        = {}
    state["config"]["ssot_dump"]           = {}
    state["config"]["system_status"]       = {}
    state["config"]["api_server"]          = {}


# ---------------------------------------------------------------------------
# Credentials loading
# ---------------------------------------------------------------------------

def _load_credentials(state: Dict[str, Any], source_dir: Path, log) -> None:
    if "credentials" not in state["config"]:
        state["config"]["credentials"] = {}

    # Upstox + gsheets from credentials.json
    upstox_path  = source_dir / "credentials.json"
    upstox_creds = safe_json_load(upstox_path)

    if upstox_creds:
        if "upstox" not in state["config"]["credentials"]:
            state["config"]["credentials"]["upstox"] = {}
        state["config"]["credentials"]["upstox"].update(upstox_creds.get("upstox", {}))

        # Account profiles: credentials.json may hold multiple named credential
        # sets under "profiles" with "active_profile" selecting one. The active
        # profile's keys override the flat legacy "upstox" block, which remains
        # both the fallback and the format older files keep working with.
        profiles = upstox_creds.get("profiles")
        active   = upstox_creds.get("active_profile", "")
        if isinstance(profiles, dict) and profiles:
            state["config"]["credentials"]["profiles"]      = profiles
            state["config"]["credentials"]["active_profile"] = active
            chosen = profiles.get(active) if active else None
            if isinstance(chosen, dict) and chosen:
                state["config"]["credentials"]["upstox"].update(
                    {k: v for k, v in chosen.items() if v not in (None, "")})
                log.info(f"credentials: active profile '{active}' applied")

        gs_from_main = upstox_creds.get("google_sheets", {})
        if gs_from_main:
            if "gsheets" not in state["config"]["credentials"]:
                state["config"]["credentials"]["gsheets"] = {}
            state["config"]["credentials"]["gsheets"].update(gs_from_main)

        log.debug("Loaded credentials.json")
    else:
        log.warning("credentials.json missing or empty")

    # Telegram
    telegram_path  = source_dir / "telegram_credentials.json"
    telegram_creds = safe_json_load(telegram_path)
    if telegram_creds:
        if "telegram" not in state["config"]["credentials"]:
            state["config"]["credentials"]["telegram"] = {}
        state["config"]["credentials"]["telegram"].update(telegram_creds.get("telegram", {}))
        log.debug("Loaded telegram_credentials.json")

    # Google Sheets standalone
    gsheets_path  = source_dir / "gsheets_credentials.json"
    gsheets_creds = safe_json_load(gsheets_path)
    if gsheets_creds:
        if "gsheets" not in state["config"]["credentials"]:
            state["config"]["credentials"]["gsheets"] = {}
        state["config"]["credentials"]["gsheets"].update(gsheets_creds.get("gsheets", {}))
        log.debug("Loaded gsheets_credentials.json")


# ---------------------------------------------------------------------------
# Runtime paths
# ---------------------------------------------------------------------------

def _build_runtime_paths(
    state:          Dict[str, Any],
    project_root:   Path,
    path_templates: Dict[str, Any],
) -> None:
    # Resolves path templates, substituting {date} with today and {strategy_id}.
    log   = logger.bind(module="CONFIG")
    today = datetime.now().strftime("%Y-%m-%d")

    # Strategy ID from strategy_configs or default
    strategy_id = state["config"].get("strategy", {}).get("_strategy_id", "default")

    paths = {}
    paths["root"] = str(project_root)

    # No date substitution
    paths["cache"]  = str(project_root / path_templates.get("cache",  "data/cache"))
    paths["source"] = str(project_root / path_templates.get("source", "source"))

    # With date + strategy_id substitution
    def _resolve(key: str, default: str) -> str:
        raw = path_templates.get(key, default)
        return str(project_root / raw.replace("{date}", today).replace("{strategy_id}", strategy_id))

    paths["session_root"]    = _resolve("session_root",    "data/{date}")
    paths["strategies_root"] = _resolve("strategies_root", "data/{date}/strategies")
    paths["strategy_root"]   = _resolve("strategy_root",   "data/{date}/strategies/{strategy_id}")
    paths["logs"]            = _resolve("logs",            "data/{date}/strategies/{strategy_id}/logs")
    paths["orders"]          = _resolve("orders",          "data/{date}/strategies/{strategy_id}/orders")
    paths["snapshots"]       = _resolve("snapshots",       "data/{date}/strategies/{strategy_id}/snapshots")
    paths["positions"]       = _resolve("positions",       "data/{date}/strategies/{strategy_id}/positions")
    paths["analysis"]        = _resolve("analysis",        "data/{date}/strategies/{strategy_id}/analysis")
    paths["api_logs"]        = _resolve("api_logs",        "data/{date}/strategies/{strategy_id}/api_logs")

    state["config"]["paths"] = paths
    log.debug(f"Runtime paths built for {today}")


# ---------------------------------------------------------------------------
# Config defaults
# ---------------------------------------------------------------------------

def _set_config_defaults(state: Dict[str, Any]) -> None:
    # Fills missing config keys with sane fallbacks; never overwrites loaded values.

    # --- Timing ---
    timing = state["config"].setdefault("timing", {})
    timing.setdefault("market_open",        "09:15:00")
    timing.setdefault("market_close",       "15:30:00")
    timing.setdefault("square_off_time",    "15:28:00")
    timing.setdefault("auto_shutdown_time", "15:45:00")

    # --- API (behavioral only — no URLs) ---
    api = state["config"].setdefault("api", {})
    api.setdefault("order_rate_limit",        20)
    api.setdefault("position_rate_limit",     20)
    api.setdefault("order_request_timeout",   10)
    api.setdefault("position_sync_timeout",   10)
    api.setdefault("master_contract_timeout", 60)
    api.setdefault("browser_auth_timeout_ms", 60000)

    # --- Auth ---
    auth = state["config"].setdefault("auth", {})
    auth.setdefault("token_reset_time",        "03:30")
    auth.setdefault("token_expiry_buffer_min", 5)
    auth.setdefault("headless",                True)
    auth.setdefault("login_timeout_sec",       60)

    # --- Instruments ---
    inst = state["config"].setdefault("instruments", {})
    inst.setdefault("expiry_days_ahead",   7)
    inst.setdefault("weekly_only",         False)
    inst.setdefault("atm_strike_range",    5)
    inst.setdefault("default_strike_step", 0.05)
    _dyn = inst.setdefault("dynamic_subscription", {})
    _dyn.setdefault("enabled",           False)
    _dyn.setdefault("subscribe_range",   8)
    _dyn.setdefault("map_range",         15)
    _dyn.setdefault("poll_interval_sec", 5)
    _dyn.setdefault("min_desired_guard", 20)

    # --- Display ---
    display = state["config"].setdefault("display", {})
    display.setdefault("interval_seconds", 3)
    display.setdefault("clear_screen",     True)
    sections = display.setdefault("sections", {})
    sections.setdefault("system",      True)
    sections.setdefault("capital",     False)
    sections.setdefault("leaderboard", True)
    sections.setdefault("signals",     True)
    sections.setdefault("positions",   True)
    sections.setdefault("pnl",         True)
    sections.setdefault("heartbeats",  False)

    # --- Background Service ---
    bg = state["config"].setdefault("background_service", {})
    bg.setdefault("capital_sync_interval_seconds",   300)

    # --- Resume ---
    resume = state["config"].setdefault("resume", {})
    resume.setdefault("resume_on_restart",          False)
    resume.setdefault("close_positions_on_startup", False)

    # --- Clear on startup ---
    cos = state["config"].setdefault("clear_on_startup", {})
    cos.setdefault("enabled",             False)
    cos.setdefault("clear_logs",          False)
    cos.setdefault("clear_snapshots",     False)
    cos.setdefault("clear_session_state", False)

    # --- Startup diagnostics ---
    diag = state["config"].setdefault("startup_diagnostics", {})
    diag.setdefault("print_capital",          False)
    diag.setdefault("print_broker_positions", False)
    diag.setdefault("print_session_stats",    False)
    diag.setdefault("print_leaderboard",      False)

    # --- Data cleanup ---
    dc = state["config"].setdefault("data_cleanup", {})
    dc.setdefault("enabled",        False)
    dc.setdefault("retention_days", 30)

    # --- SSOT dump ---
    sd = state["config"].setdefault("ssot_dump", {})
    sd.setdefault("enabled",           True)
    sd.setdefault("interval_seconds",  60)

    # --- System status ---
    ss = state["config"].setdefault("system_status", {})
    ss.setdefault("enabled",                 False)
    ss.setdefault("update_interval_seconds", 10)

    # --- API server ---
    api_srv = state["config"].setdefault("api_server", {})
    api_srv.setdefault("enabled",                          False)
    api_srv.setdefault("host",                             "0.0.0.0")
    api_srv.setdefault("port",                             8080)
    api_srv.setdefault("instance_id",                      "local")
    api_srv.setdefault("cors_origins",                     ["http://localhost:3000"])
    api_srv.setdefault("state_broadcast_interval_seconds", 3)

    # --- Daily scheduler ---
    ds = state["config"].setdefault("daily_scheduler", {})
    ds.setdefault("enabled",                       False)
    ds.setdefault("premarket_check_time",          "08:00:00")
    ds.setdefault("trading_start_offset_minutes",  30)
    ds.setdefault("auto_continue_daily",           True)
    ds.setdefault("use_manual_timings",            False)
    ds.setdefault("manual_premarket_time",         "08:00:00")
    ds.setdefault("manual_trading_start_time",     "08:45:00")
    ds.setdefault("manual_auto_shutdown_time",     "15:45:00")

    # --- Market hours bypass ---
    state["config"].setdefault("ignore_market_hours", False)

    # --- Market calendar ---
    cal = state["config"].setdefault("market_calendar", {})
    cal.setdefault("enabled",                  True)
    cal.setdefault("ignore_market_day",         False)
    cal.setdefault("use_api_timings",           True)
    cal.setdefault("exchange",                  "NFO")
    cal.setdefault("api_timeout_seconds",       10)
    cal.setdefault("fallback_to_config_on_error", True)

    # --- Paper trading ---
    pt = state["config"].setdefault("paper_trading", {})
    pt.setdefault("starting_capital",  500000)
    pt.setdefault("simulate_charges",  True)
    pt.setdefault("show_realistic_pnl", True)

    # --- Mode / Broker ---
    state["config"].setdefault("mode",   "PAPER")
    state["config"].setdefault("broker", "upstox")

    # --- Runtime data (populated by fetchers, not JSON) ---
    state["config"].setdefault("nifty_50_symbols", [])


def normalize_strategy_config(strategy_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize strategy trading mode fields to prevent mixed-mode configs.
    mode=paper -> no live order placement, no broker confirmation required.
    mode=live  -> live order placement + broker confirmation required.
    """
    if not isinstance(strategy_cfg, dict):
        return strategy_cfg

    trading_mode = strategy_cfg.setdefault("trading_mode", {})
    mode = str(trading_mode.get("mode", "paper")).strip().lower()
    if mode not in {"paper", "live"}:
        mode = "paper"

    trading_mode["mode"] = mode
    trading_mode["place_actual_orders"] = (mode == "live")
    trading_mode["require_broker_confirmation"] = (mode == "live")
    return strategy_cfg


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def apply_system_config_to_ssot(state: Dict[str, Any], system_cfg: Dict[str, Any]) -> None:
    """
    Applies a categorical system_configs dict directly to the flat SSOT config.
    Called by api_server after every system PATCH to keep SSOT in sync.
    Does NOT touch runtime-only keys: paths, headers, strategy, credentials, mode.
    """
    _load_categorical_system_config(state, system_cfg)
    state.pop("_raw_paths", None)  # cleaned up; paths need no rebuild on a live PATCH


def build_system_config_from_ssot(state: Dict[str, Any]) -> dict:
    """
    Reconstructs the categorical system_configs.json dict from the flat SSOT config.
    Used by the SSOT dump thread to persist in-memory config changes to disk.
    NOTE: data.paths is intentionally excluded — those are runtime absolute paths
    and the template strings live only in the JSON file.
    """
    cfg = state["config"]
    return {
        "broker": {
            "name":        cfg.get("broker", "upstox"),
            "api":         cfg.get("api", {}),
            "force_fetch": {
                "login":       cfg.get("force_fetch_login",       False),
                "nifty50":     cfg.get("force_fetch_nifty50",     False),
                "instruments": cfg.get("force_fetch_instruments", False),
            },
        },
        "auth":  cfg.get("auth", {}),
        "market": {
            "ignore_market_hours": cfg.get("ignore_market_hours", False),
            "timing":              cfg.get("timing",            {}),
            "market_calendar":     cfg.get("market_calendar",   {}),
            "nifty_fetcher":       cfg.get("nifty_fetcher",     {}),
            "instruments":         cfg.get("instruments",        {}),
            "websocket":           cfg.get("websocket",          {}),
        },
        # data.paths omitted — see note above
        "data": {
            "logging":          cfg.get("logging",          {}),
            "clear_on_startup": cfg.get("clear_on_startup", {}),
            "data_cleanup":     cfg.get("data_cleanup",     {}),
        },
        "snapshots":     cfg.get("snapshots",     {}),
        "display":       cfg.get("display",       {}),
        "services": {
            "background_service":  cfg.get("background_service",  {}),
            "resume":              cfg.get("resume",              {}),
            "startup_diagnostics": cfg.get("startup_diagnostics", {}),
            "ssot_dump":           cfg.get("ssot_dump",           {}),
            "system_status":       cfg.get("system_status",       {}),
        },
        "api_server":      cfg.get("api_server", {}),
        "gui_auth":        cfg.get("gui_auth",   {}),
        "daily_scheduler": cfg.get("daily_scheduler", {}),
    }


def get_config_value(state: Dict[str, Any], key_path: str, default: Any = None) -> Any:
    # Reads a nested config value by dot-notation key (e.g. "strategy.hard_stop_loss_pct").
    keys  = key_path.split(".")
    value = state["config"]

    try:
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default
        return value
    except (KeyError, TypeError):
        return default


def reload_config(state: Dict[str, Any]) -> bool:
    # Reloads config from disk; preserves runtime-only values (mode, auth headers).
    try:
        with state["locks"]["config"]:
            runtime_mode    = state["config"].get("mode")
            runtime_headers = state["config"].get("headers", {})

            load_configs(state)

            state["config"]["mode"]    = runtime_mode
            state["config"]["headers"] = runtime_headers

        logger.bind(module="CONFIG").success("Configuration reloaded")
        return True

    except Exception as e:
        logger.bind(module="CONFIG").error(f"Failed to reload config: {e}")
        return False


def validate_required_configs(state: Dict[str, Any]) -> bool:
    # Returns True if all required config keys are present; logs missing keys on failure.
    required_paths = [
        "timing.market_open",
        "timing.market_close",
    ]

    missing = [p for p in required_paths if get_config_value(state, p) is None]

    if missing:
        logger.bind(module="CONFIG").error(f"Missing required configs: {missing}")
        return False

    if state["config"].get("mode") == "LIVE":
        creds          = state["config"].get("credentials", {}).get("upstox", {})
        required_creds = ["api_key", "api_secret", "redirect_uri", "totp_key", "mobile_no", "pin"]
        missing_creds  = [c for c in required_creds if not creds.get(c)]

        if missing_creds:
            logger.bind(module="CONFIG").error(f"Missing LIVE credentials: {missing_creds}")
            return False

    return True
