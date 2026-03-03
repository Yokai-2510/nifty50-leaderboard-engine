"""
websocket_utils — builds instrument lists and token maps for WebSocket subscription.

Flow:
  Called once by websocket_data._process_loop after instrument maps are ready.

Functions:
  build_instrument_list   — returns all instrument_keys (stocks + options + Nifty index) for WS subscription.
  build_stock_token_map   — returns {instrument_key: symbol} for stock tick routing.
  build_option_token_map  — returns {instrument_key: (symbol, type, strike)} for option routing.

Notes:
  - Pure functions: read-only access to state["market_data"]; no locks acquired here.
  - Caller (websocket_data) must hold market_data lock if calling during live data flow.
"""

from typing import Dict, Any, List

_NIFTY_INDEX_KEY = "NSE_INDEX|Nifty 50"


def build_instrument_list(state: Dict[str, Any]) -> List[str]:
    # Returns all instrument_keys across stocks, options, and Nifty index for WebSocket subscription.
    instruments = [_NIFTY_INDEX_KEY]

    # Stocks
    for stock in state["market_data"]["stocks"].values():
        instruments.append(stock["instrument_key"])

    # Options
    for chains in state["market_data"]["options"].values():
        for opt in chains.get("CE", {}).values():
            instruments.append(opt["instrument_key"])
        for opt in chains.get("PE", {}).values():
            instruments.append(opt["instrument_key"])

    return instruments


def build_stock_token_map(state: Dict[str, Any]) -> Dict[str, str]:
    # Returns {instrument_key: symbol} for routing stock ticks from _raw_feeds.
    return {
        stock["instrument_key"]: symbol
        for symbol, stock in state["market_data"]["stocks"].items()
    }


def build_option_token_map(state: Dict[str, Any]) -> Dict[str, tuple]:
    # Returns {instrument_key: (symbol, opt_type, strike)} for routing option ticks.
    token_map = {}

    for symbol, chains in state["market_data"]["options"].items():
        for opt_type in ["CE", "PE"]:
            for strike, opt in chains.get(opt_type, {}).items():
                token_map[opt["instrument_key"]] = (symbol, opt_type, strike)

    return token_map
