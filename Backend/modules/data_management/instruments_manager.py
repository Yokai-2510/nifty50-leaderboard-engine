"""
instruments_manager — downloads master contract and builds stock/option maps in state.

Flow:
  1. fetch_master_contract: download NSE.json.gz from Upstox, decompress to master.json.
  2. build_instrument_maps: load master.json into DataFrame, map Nifty 50 stocks + option chains.
  3. _map_stocks: filter NSE_EQ rows for Nifty 50 symbols → state["market_data"]["stocks"].
  4. _map_options: filter NSE_FO rows for nearest expiry, ATM ± range → state["market_data"]["options"].

Functions:
  fetch_master_contract   — downloads and decompresses master contract; uses cache if available.
  build_instrument_maps   — orchestrates stock + option mapping from master.json.
  get_option_chain        — returns the full CE/PE chain dict for a symbol.
  get_atm_strikes         — returns ATM strike for CE and PE given a spot price.

Notes:
  - Master contract is large (~100k rows); uses pandas for filtering efficiency.
  - Options are filtered to nearest weekly/monthly expiry only.
  - ATM range is configured via state["config"]["instruments"]["atm_strike_range"] (default ±5).
  - force_fetch_instruments=True in system_configs bypasses the cache check.
"""

import json
import time
import pandas as pd
from pathlib import Path
from typing import Dict, Any, List
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from loguru import logger

from brokers.upstox.instruments import download_master_contract

_IST = ZoneInfo("Asia/Kolkata")
_DAILY_REFRESH_HOUR = 7   # Re-fetch master contract if cache is from before 07:00 IST


def _master_cache_is_stale(json_path) -> bool:
    """Return True if the cached master.json is from before today's 07:00 IST."""
    if not json_path.exists():
        return True
    mtime = datetime.fromtimestamp(json_path.stat().st_mtime, tz=_IST)
    now   = datetime.now(_IST)
    today_refresh = now.replace(hour=_DAILY_REFRESH_HOUR, minute=0,
                                second=0, microsecond=0)
    return mtime.date() < now.date() or (mtime.date() == now.date()
                                         and mtime < today_refresh)


def fetch_master_contract(state: Dict[str, Any]) -> bool:
    # Downloads NSE.json.gz from Upstox and decompresses to master.json; skips if cached.
    logger_inst = logger.bind(module="INSTRUMENTS")
    
    cache_dir = Path(state["config"]["paths"]["cache"])
    master_filename = state["config"]["instruments"].get("master_filename", "master.json")
    master_gz_filename = state["config"]["instruments"].get("master_gz_filename", "master.json.gz")
    
    master_json_path = cache_dir / master_filename
    master_gz_path = cache_dir / master_gz_filename
    
    master_url = state["config"]["instruments"].get("master_url")
    
    force_fetch = state["config"].get("force_fetch_instruments", False)
    
    if not force_fetch and not _master_cache_is_stale(master_json_path):
        logger_inst.debug("Using cached master contract")
        return True

    logger_inst.debug("Downloading master contract (this may take a minute)...")

    api_cfg = state["config"].get("api", {})
    headers = state["config"].get("headers", {})
    timeout = api_cfg.get("master_contract_timeout", 60)

    ok = download_master_contract(
        cache_dir=cache_dir,
        headers=headers,
        timeout=timeout,
        gz_filename=master_gz_filename,
        json_filename=master_filename,
        url=master_url or None,
    )

    if ok:
        logger_inst.debug(f"Decompressed to {master_filename}")
    else:
        logger_inst.error("Failed to fetch master contract")

    return ok


def build_instrument_maps(state: Dict[str, Any]) -> bool:
    # Loads master.json, maps Nifty 50 stocks and option chains into state["market_data"].
    logger_inst = logger.bind(module="INSTRUMENTS")
    
    try:
        cache_dir = Path(state["config"]["paths"]["cache"])
        master_filename = state["config"]["instruments"].get("master_filename", "master.json")
        master_json_path = cache_dir / master_filename
        
        if not master_json_path.exists():
            logger_inst.error("Master contract not found - run fetch_master_contract first")
            return False
        
        logger_inst.debug("Loading master contract...")
        with open(master_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        df = pd.DataFrame(data)
        logger_inst.debug(f"Loaded {len(df)} raw instruments")

        nifty_symbols = state["config"].get("nifty_50_symbols", [])
        if not nifty_symbols:
            logger_inst.error("Nifty 50 symbols not loaded — run fetch_nifty_50 first")
            return False

        stocks_mapped  = _map_stocks(state, df, nifty_symbols)
        logger_inst.debug(f"Mapped {stocks_mapped} stocks")

        options_mapped = _map_options(state, df, nifty_symbols)
        logger_inst.debug(f"Mapped {options_mapped} option underlyings")

        total_ce, total_pe = _count_option_strikes(state)
        logger_inst.debug(f"CE strikes: {total_ce}, PE strikes: {total_pe}")

        _update_system_status(state, stocks_mapped, options_mapped, total_ce, total_pe, True)

        # Single console-visible summary line
        logger_inst.success(
            f"Instruments — {stocks_mapped} stocks, {options_mapped} underlyings, "
            f"{total_ce} CE / {total_pe} PE strikes"
        )
        return True
        
    except Exception as e:
        logger_inst.error(f"Failed to build instrument maps: {e}")
        _update_system_status(state, 0, 0, 0, 0, False)
        return False


def _map_stocks(state: Dict[str, Any], df: pd.DataFrame, nifty_symbols: List[str]) -> int:
    # Filters NSE_EQ rows for Nifty 50 symbols and writes stock dicts to state["market_data"]["stocks"].
    stocks_segment = state["config"]["instruments"]["segments"]["stocks"]
    eq_df = df[
        (df["segment"] == stocks_segment) &
        (df["trading_symbol"].isin(nifty_symbols))
    ].copy()
    
    eq_df["strike_step"] = eq_df.apply(
        lambda row: max(row.get("tick_size", 100.0), 0.05),
        axis=1
    )
    
    mapped_count = 0
    
    with state["locks"]["market_data"]:
        for _, row in eq_df.iterrows():
            symbol = row["trading_symbol"]
            ltp = row.get("last_price") or 0.0
            
            state["market_data"]["stocks"][symbol] = {
                "token": str(row["exchange_token"]),
                "instrument_token": row["instrument_key"],  # Use full format: NSE_EQ|token
                "instrument_key": row["instrument_key"],
                "isin": row["isin"],
                "name": row.get("name", symbol),
                "lot_size": int(row.get("lot_size", 1)),
                "tick_size": float(row.get("tick_size", 100.0)),
                "strike_step": float(row["strike_step"]),
                
                "ltp": 0.0,
                "prev_close": ltp,
                "open": 0.0,
                "high": 0.0,
                "low": 0.0,
                "volume": 0,
                "ltt": 0,
                "change_pct": 0.0,
            }
            mapped_count += 1
    
    return mapped_count


def _map_options(state: Dict[str, Any], df: pd.DataFrame, nifty_symbols: List[str]) -> int:
    # Maps ATM ± range CE/PE strikes for nearest expiry → state["market_data"]["options"].
    options_segment = state["config"]["instruments"]["segments"]["options"]
    option_types = state["config"]["instruments"]["option_types"]
    
    fo_df = df[
        (df["segment"] == options_segment) &
        (df["instrument_type"].isin(option_types))
    ].copy()
    
    fo_df["expiry_dt"] = pd.to_datetime(fo_df["expiry"], unit="ms", errors="coerce").dt.normalize()
    current_date = pd.Timestamp.now().normalize()
    fo_df = fo_df[fo_df["expiry_dt"] >= current_date].copy()
    
    mapped_count = 0
    
    with state["locks"]["market_data"]:
        for symbol in nifty_symbols:
            sym_df = fo_df[
                (fo_df["underlying_symbol"] == symbol) |
                (fo_df["asset_symbol"] == symbol)
            ].copy()
            
            if sym_df.empty:
                continue
            
            nearest_expiry = sym_df["expiry_dt"].min()
            exp_df = sym_df[sym_df["expiry_dt"] == nearest_expiry].copy()
            
            if exp_df.empty:
                continue
            
            # Calculate ATM strike
            stock_data = state["market_data"]["stocks"].get(symbol, {})
            spot = stock_data.get("ltp") or stock_data.get("prev_close") or 0.0
            
            if spot <= 0:
                spot = exp_df["strike_price"].median()
            
            strikes = sorted(exp_df["strike_price"].unique())
            atm_strike = min(strikes, key=lambda x: abs(x - spot))

            atm_range = state["config"]["instruments"].get("atm_strike_range", 10)
            _dyn = state["config"]["instruments"].get("dynamic_subscription", {})
            if _dyn.get("enabled", False):
                # Map a wider band into the SSOT so tick routing covers the whole
                # range the active ATM±subscribe_range window can drift across.
                atm_range = max(atm_range, int(_dyn.get("map_range", 15)))

            # Compute actual option strike step from the available strikes
            if len(strikes) >= 2:
                diffs = [strikes[i+1] - strikes[i] for i in range(min(len(strikes)-1, 10))]
                step = min(diffs) if diffs else 50
            else:
                step = 50

            min_strike = atm_strike - (atm_range * step)
            max_strike = atm_strike + (atm_range * step)
            
            filtered_df = exp_df[
                (exp_df["strike_price"] >= min_strike) &
                (exp_df["strike_price"] <= max_strike)
            ].copy()
            
            # Initialize chain
            state["market_data"]["options"][symbol] = {"CE": {}, "PE": {}}
            
            lot_size = int(filtered_df.iloc[0].get("lot_size", 1)) if not filtered_df.empty else 1
            
            # Build options
            for _, row in filtered_df.iterrows():
                opt_type = row["instrument_type"]
                strike = int(row["strike_price"])
                
                option_data = {
                    "token": str(row["exchange_token"]),
                    "instrument_token": row["instrument_key"],  # Use full format: NSE_FO|token
                    "strike": strike,
                    "expiry": nearest_expiry.strftime("%Y-%m-%d"),
                    "lot_size": lot_size,
                    "instrument_key": row["instrument_key"],
                    "trading_symbol": row["trading_symbol"],
                    
                    "ltpc": {"ltp": 0.0, "ltt": "", "ltq": "", "cp": 0.0},
                    "best_bid": {"price": 0.0, "quantity": 0},
                    "best_ask": {"price": 0.0, "quantity": 0},
                    "greeks": {"delta": 0.0, "theta": 0.0, "gamma": 0.0, "vega": 0.0, "rho": 0.0},
                    "ohlc": {
                        "daily": {"open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0, "volume": 0, "timestamp": ""},
                        "interval_1min": {"open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0, "volume": 0, "timestamp": ""},
                    },
                    "atp": 0.0, "vtt": "", "oi": 0, "iv": 0.0, "tbq": 0, "tsq": 0,
                }
                
                state["market_data"]["options"][symbol][opt_type][strike] = option_data
            
            mapped_count += 1
    
    return mapped_count


def _count_option_strikes(state: Dict[str, Any]) -> tuple:
    # Returns (total_ce, total_pe) strike counts across all mapped symbols.
    total_ce = 0
    total_pe = 0
    with state["locks"]["market_data"]:
        for symbol, chains in state["market_data"]["options"].items():
            total_ce += len(chains.get("CE", {}))
            total_pe += len(chains.get("PE", {}))
    return total_ce, total_pe


def _update_system_status(state: Dict[str, Any], stocks_mapped: int, options_underlyings: int,
                          total_ce: int, total_pe: int, success: bool) -> None:
    # Writes instrument mapping stats to system_status.json["data_fetches"]["instruments"].
    if not state["config"]["instruments"].get("status_update_enabled", True):
        return
    try:
        source_dir = Path(state["config"]["paths"]["source"])
        status_file = source_dir / "system_status.json"
        
        if status_file.exists() and status_file.stat().st_size > 0:
            with open(status_file, "r") as f:
                full_status = json.load(f)
        else:
            full_status = {}
        
        now_ts = int(time.time())
        now_ist = datetime.fromtimestamp(now_ts, tz=_IST).isoformat(timespec="seconds")
        
        instruments_section = {
            "last_fetch": now_ts,
            "last_fetch_ist": now_ist,
            "stocks_mapped": stocks_mapped,
            "options_underlyings": options_underlyings,
            "total_ce_strikes": total_ce,
            "total_pe_strikes": total_pe,
            "status": "SUCCESS" if success else "FAILED"
        }
        
        full_status.setdefault("data_fetches", {})["instruments"] = instruments_section
        
        with open(status_file, "w") as f:
            json.dump(full_status, f, indent=2)
        
        with state["locks"]["config"]:
            if "system_status" not in state:
                state["system_status"] = {}
            if "data_fetches" not in state["system_status"]:
                state["system_status"]["data_fetches"] = {}
            state["system_status"]["data_fetches"]["instruments"] = instruments_section
        
    except Exception as e:
        logger.bind(module="INSTRUMENTS").warning(f"Could not update system status: {e}")


def get_option_chain(state: Dict[str, Any], symbol: str) -> Dict[str, Any]:
    # Returns the CE/PE option chain dict for a symbol; empty {"CE": {}, "PE": {}} if not found.
    with state["locks"]["market_data"]:
        return state["market_data"]["options"].get(symbol, {"CE": {}, "PE": {}})


def get_atm_strikes(state: Dict[str, Any], symbol: str, spot_price: float) -> Dict[str, int]:
    # Returns {"CE_ATM": int, "PE_ATM": int} nearest-to-spot strikes for a symbol.
    chain = get_option_chain(state, symbol)
    if not chain or not chain.get("CE") or not chain.get("PE"):
        return {"CE_ATM": 0, "PE_ATM": 0}
    
    ce_strikes = sorted(chain["CE"].keys())
    pe_strikes = sorted(chain["PE"].keys())
    
    if not ce_strikes or not pe_strikes:
        return {"CE_ATM": 0, "PE_ATM": 0}
    
    ce_atm = min(ce_strikes, key=lambda x: abs(x - spot_price))
    pe_atm = min(pe_strikes, key=lambda x: abs(x - spot_price))
    
    return {"CE_ATM": ce_atm, "PE_ATM": pe_atm}