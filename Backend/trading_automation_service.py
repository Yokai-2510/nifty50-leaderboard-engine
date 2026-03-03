#!/usr/bin/env python3
"""
trading_automation_service — production entry point with graceful crash recovery.

Wraps main() in an outer restart loop so an unhandled exception does not
kill the process permanently during a live trading session.

Lifecycle:
  start ──► main() ──► clean exit  ──► process exits  (e.g. /control/shutdown)
                    ──► crash       ──► wait & restart (up to MAX_CRASHES)
                    ──► restart req ──► restart immediately

Restart request flow:
  POST /control/restart (api_server) sets:
      state["system"]["restart_requested"] = True
      state["system"]["is_running"]        = False
  main() drains → run_loop detects the flag via a shared module-level dict →
  re-runs main() (fresh state, fresh auth, fresh WS connection).

Usage:
  python Backend/trading_automation_service.py   # production (crash recovery)
  python Backend/services/orchestrator.py        # dev / single-shot

Signal handling:
  SIGTERM / SIGINT at the outer loop level sets _stop_flag = True, which
  prevents restart after the current main() returns or crashes.
  main() already handles SIGTERM/SIGINT internally (is_running=False).
"""

import sys
import time
import signal
import traceback
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent          # → Backend/
sys.path.insert(0, str(_BACKEND / "modules"))       # utils, data_management, strategy, …
sys.path.insert(0, str(_BACKEND))                   # services, brokers

# ---------------------------------------------------------------------------
# Shared restart flag — written by api_server's /control/restart endpoint
# ---------------------------------------------------------------------------

# run_loop_state is a module-level dict so api_server can import and mutate it
# without circular imports.  api_server imports this once at app-build time.
run_loop_state: dict = {
    "restart_requested": False,
}

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_CRASHES   = 5    # consecutive crashes before giving up
CRASH_DELAY   = 10   # base seconds before restarting after a crash
CLEAN_RESTART_DELAY = 2   # seconds between a clean-exit restart

# ---------------------------------------------------------------------------
# Outer signal handler — only sets the stop flag, does NOT exit immediately.
# main() has its own SIGTERM handler (is_running=False); this one controls
# whether the outer loop re-runs main() after it exits.
# ---------------------------------------------------------------------------

_stop_flag = False


def _outer_signal_handler(sig, frame):
    global _stop_flag
    _stop_flag = True
    print(f"\n[LOOP] Outer signal {sig} — will not restart after current session")


def run_loop() -> None:
    global _stop_flag

    signal.signal(signal.SIGTERM, _outer_signal_handler)
    signal.signal(signal.SIGINT,  _outer_signal_handler)

    from services.orchestrator import main

    crash_count = 0

    print("[LOOP] run_loop started — entering main() ...")

    while not _stop_flag:
        restart_requested = run_loop_state.get("restart_requested", False)
        run_loop_state["restart_requested"] = False  # consume the flag

        try:
            main()
            crash_count = 0  # clean exit resets crash counter

        except KeyboardInterrupt:
            _stop_flag = True
            print("[LOOP] KeyboardInterrupt — shutting down")
            break

        except SystemExit as e:
            # sys.exit() from main — honour the exit code
            code = e.code if e.code is not None else 0
            print(f"[LOOP] main() called sys.exit({code}) — exiting")
            sys.exit(code)

        except Exception as e:
            crash_count += 1
            print(f"[LOOP] main() CRASHED ({crash_count}/{MAX_CRASHES}): {e}")
            traceback.print_exc()

            if crash_count >= MAX_CRASHES or _stop_flag:
                print("[LOOP] Max crashes reached (or stop requested) — exiting")
                sys.exit(1)

            delay = min(CRASH_DELAY * crash_count, 60)
            print(f"[LOOP] Restarting in {delay}s ...")
            time.sleep(delay)
            continue   # restart — don't fall through to exit below

        # ── Reached here only on a clean exit (no exception) ──────────────
        if _stop_flag:
            print("[LOOP] Clean shutdown — exiting")
            break

        # Check if a restart was requested via /control/restart
        if run_loop_state.get("restart_requested", False) or restart_requested:
            run_loop_state["restart_requested"] = False
            print(f"[LOOP] Restart requested — restarting main() in {CLEAN_RESTART_DELAY}s ...")
            time.sleep(CLEAN_RESTART_DELAY)
            continue

        # Normal clean exit (/control/shutdown with no restart flag)
        print("[LOOP] main() exited cleanly — process exiting")
        break

    print("[LOOP] Process exit")


if __name__ == "__main__":
    run_loop()
