#!/usr/bin/env python3
"""
Nifty 50 Leaderboard — Control Panel
Standalone GUI. Run independently: python gui.py
No dependency on main.py or the trading engine.
"""

from GUI.app import App

if __name__ == "__main__":
    App().mainloop()
