#!/usr/bin/env python3
"""
Vijay Trading System — Control Panel
Standalone GUI. Run independently: python gui.py
No dependency on main.py or the trading engine.
"""

from GUI.app import App

if __name__ == "__main__":
    App().mainloop()
