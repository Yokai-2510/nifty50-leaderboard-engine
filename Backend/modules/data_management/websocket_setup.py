"""
data_management.websocket_setup — thin re-export shim.

All WebSocket IO logic lives in brokers/upstox/websocket.py.
This module re-exports the public entry point for backward compatibility.
"""

from brokers.upstox.websocket import start_io_thread  # noqa: F401

__all__ = ["start_io_thread"]
