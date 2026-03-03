"""
brokers.upstox — Upstox API wrappers.

Modules:
  auth         — OAuth2 login flow + token cache (Playwright + pyotp).
  websocket    — Market data WebSocket: IO thread, data processor, instrument maps.
  orders       — Order placement and status polling (v3 HFT + v2 REST).
  rate_limiter — Per-second rate limit enforcement for order and position APIs.
  capital      — GET /v2/user/get-funds-and-margin (funds & margin data).
  positions    — GET /v2/portfolio/short-term-positions (intraday position book).
  instruments  — GET NSE.json.gz master contract download + decompress.
  market_data  — GET /v3/market-quote/ltp (live LTP for instruments).

Each module exposes a standalone test() function for local debugging.
Run any module directly (python -m brokers.upstox.<module>) to invoke its test().
"""
