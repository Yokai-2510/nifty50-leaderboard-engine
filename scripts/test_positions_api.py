"""Quick debug script: polls /status and /positions, prints what the frontend sees."""
import os
import requests
import json
import sys

BASE = sys.argv[1] if len(sys.argv) > 1 else os.getenv("API_HOST", "http://127.0.0.1:8080")

print(f"=== Testing {BASE} ===\n")

# 1. /status — what Dashboard uses
print("--- /status (positions-related fields) ---")
try:
    r = requests.get(f"{BASE}/status", timeout=10)
    d = r.json()
    print(f"  active_positions:  {d.get('active_positions')}")
    print(f"  closed_positions:  {d.get('closed_positions')}")
    print(f"  positions_version: {d.get('positions_version')}")

    # New embedded positions
    pa = d.get("positions_active", "MISSING")
    pc = d.get("positions_closed", "MISSING")
    if pa == "MISSING":
        print(f"  positions_active:  MISSING (old backend, not embedded)")
    else:
        print(f"  positions_active:  {len(pa)} items")
        for i, p in enumerate(pa):
            det = p.get("position_details", {})
            inst = p.get("instrument_details", {})
            print(f"    [{i}] {inst.get('symbol','?')} status={det.get('status','?')} id={det.get('id','?')}")
    if pc == "MISSING":
        print(f"  positions_closed:  MISSING (old backend, not embedded)")
    else:
        print(f"  positions_closed:  {len(pc)} items")
        for i, p in enumerate(pc):
            det = p.get("position_details", {})
            inst = p.get("instrument_details", {})
            stats = p.get("position_stats", {})
            print(f"    [{i}] {inst.get('symbol','?')} status={det.get('status','?')} pnl={stats.get('final_pnl', stats.get('pnl','?'))}")
except Exception as e:
    print(f"  ERROR: {e}")

# 2. /positions?status_filter=all
print("\n--- /positions?status_filter=all ---")
try:
    r = requests.get(f"{BASE}/positions", params={"status_filter": "all"}, timeout=10)
    d = r.json()
    print(f"  count: {d.get('count')}")
    print(f"  positions type: {type(d.get('positions')).__name__}")
    for i, p in enumerate(d.get("positions", [])):
        det = p.get("position_details", {})
        inst = p.get("instrument_details", {})
        print(f"    [{i}] {inst.get('symbol','?')} status={det.get('status','?')} id={det.get('id','?')}")
except Exception as e:
    print(f"  ERROR: {e}")

# 3. /positions?status_filter=ACTIVE
print("\n--- /positions?status_filter=ACTIVE ---")
try:
    r = requests.get(f"{BASE}/positions", params={"status_filter": "ACTIVE"}, timeout=10)
    d = r.json()
    print(f"  count: {d.get('count')}")
    for i, p in enumerate(d.get("positions", [])):
        det = p.get("position_details", {})
        inst = p.get("instrument_details", {})
        print(f"    [{i}] {inst.get('symbol','?')} id={det.get('id','?')}")
except Exception as e:
    print(f"  ERROR: {e}")

# 4. /positions?status_filter=CLOSED
print("\n--- /positions?status_filter=CLOSED ---")
try:
    r = requests.get(f"{BASE}/positions", params={"status_filter": "CLOSED"}, timeout=10)
    d = r.json()
    print(f"  count: {d.get('count')}")
    for i, p in enumerate(d.get("positions", [])):
        det = p.get("position_details", {})
        inst = p.get("instrument_details", {})
        stats = p.get("position_stats", {})
        print(f"    [{i}] {inst.get('symbol','?')} pnl={stats.get('final_pnl', stats.get('pnl','?'))}")
except Exception as e:
    print(f"  ERROR: {e}")

# 5. Print raw /positions response for first CLOSED position (to see exact schema)
print("\n--- Raw position object (first closed, truncated) ---")
try:
    r = requests.get(f"{BASE}/positions", params={"status_filter": "CLOSED"}, timeout=10)
    d = r.json()
    positions = d.get("positions", [])
    if positions:
        print(json.dumps(positions[0], indent=2, default=str)[:2000])
    else:
        print("  (no closed positions)")
except Exception as e:
    print(f"  ERROR: {e}")

print("\n=== Done ===")
