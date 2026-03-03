"""
brokers.upstox.instruments — master contract download for NSE instruments.

Downloads the NSE.json.gz master contract from Upstox CDN, decompresses it,
and saves it to the local cache directory.

URL constant:
  _MASTER_CONTRACT_URL — https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz

API: GET (CDN asset — no auth required)
  URL: https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz

  Response: binary gzip content of a JSON array
    [
      {
        "instrument_key":    "NSE_EQ|INE009A01021",   # unique key for API calls
        "exchange_token":    "3456",                   # numeric exchange token
        "tradingsymbol":     "INFY",                   # trading symbol
        "trading_symbol":    "INFY",                   # alias field (same)
        "name":              "INFOSYS LTD",            # company name
        "last_price":        0.0,                      # last known price (often 0)
        "expiry":            null,                     # epoch ms for derivatives, null for EQ
        "strike_price":      null,                     # for options only
        "tick_size":         5.0,                      # minimum price movement (paise)
        "lot_size":          1,                        # lot size (1 for EQ)
        "instrument_type":   "EQ",                    # EQ | CE | PE | FUT
        "option_type":       null,                     # CE or PE for options
        "exchange":          "NSE",                    # exchange name
        "segment":           "NSE_EQ",                 # NSE_EQ | NSE_FO
        "isin":              "INE009A01021",            # ISIN code
        "underlying_symbol": "INFY",                   # for derivatives
        "asset_symbol":      "INFY",                   # alternate underlying
        "underlying_key":    "NSE_EQ|INE009A01021"    # underlying instrument key
      },
      ...   # ~100k+ rows covering all NSE EQ, FO, INDEX instruments
    ]

Functions:
  download_master_contract — download NSE.json.gz, decompress to master.json in cache dir.
  test                     — standalone: download to data/cache/ and report row count.
"""

import gzip
import json
from pathlib import Path
from typing import Optional

import requests


# ---------------------------------------------------------------------------
# URL constant
# ---------------------------------------------------------------------------

_MASTER_CONTRACT_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


# ---------------------------------------------------------------------------
# Public function
# ---------------------------------------------------------------------------

def download_master_contract(
    cache_dir:    Path,
    headers:      dict,
    timeout:      int  = 60,
    gz_filename:  str  = "master.json.gz",
    json_filename: str = "master.json",
    url:          Optional[str] = None,
) -> bool:
    """
    Download and decompress the Upstox NSE master contract.

    Args:
        cache_dir     : local directory to save files.
        headers       : dict with Authorization header (required by Upstox CDN).
        timeout       : HTTP request timeout in seconds (default 60; file is large).
        gz_filename   : filename to save the raw .gz file (default master.json.gz).
        json_filename : filename to save the decompressed JSON (default master.json).
        url           : override URL (default _MASTER_CONTRACT_URL).

    Returns:
        True on success, False on failure.
    """
    fetch_url  = url or _MASTER_CONTRACT_URL
    gz_path    = cache_dir / gz_filename
    json_path  = cache_dir / json_filename

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)

        response = requests.get(fetch_url, headers=headers, timeout=timeout)
        response.raise_for_status()

        with open(gz_path, "wb") as f:
            f.write(response.content)

        with gzip.open(gz_path, "rt", encoding="utf-8") as gz_file:
            data = json.load(gz_file)

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f)

        return True

    except Exception as e:
        print(f"[instruments] download_master_contract failed: {e}")
        return False


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: download master contract to data/cache/ and print row count.
    Run directly:  python -m brokers.upstox.instruments
    """
    import sys

    cache_path = Path("data/cache/access_token.json")
    if not cache_path.exists():
        print("[instruments] No cached token at data/cache/access_token.json")
        sys.exit(1)

    with open(cache_path) as f:
        cache = json.load(f)

    token     = cache.get("access_token", "")
    headers   = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    cache_dir = Path("data/cache")

    print(f"[instruments] Downloading from {_MASTER_CONTRACT_URL} ...")
    ok = download_master_contract(cache_dir, headers)

    if not ok:
        print("[instruments] Download failed")
        sys.exit(1)

    json_path = cache_dir / "master.json"
    with open(json_path) as f:
        data = json.load(f)

    from collections import Counter
    segments = Counter(row.get("segment", "?") for row in data)

    print(f"[instruments] Total instruments : {len(data):,}")
    for seg, count in sorted(segments.items()):
        print(f"  {seg:<20} : {count:,}")
    print("[instruments] OK")


if __name__ == "__main__":
    test()
