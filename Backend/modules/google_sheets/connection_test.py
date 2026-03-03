"""
connection_test — quick connectivity check for configured Google Sheets credentials.

Run:
  python -m google_sheets.connection_test
"""

from __future__ import annotations

from utils.initialize_state import initialize_state
from utils.config_loader import load_configs
from google_sheets.gsheets_setup import setup_workspace


def main() -> None:
    state = initialize_state()
    load_configs(state)

    sheets, spreadsheet_id, tabs, _ = setup_workspace(state)
    meta = sheets.spreadsheets().get(spreadsheetId=spreadsheet_id, fields="spreadsheetUrl").execute()

    print("[GSHEETS] Connection OK")
    print(f"[GSHEETS] Spreadsheet ID: {spreadsheet_id}")
    print(f"[GSHEETS] URL: {meta.get('spreadsheetUrl', 'N/A')}")
    print(f"[GSHEETS] Tabs: {', '.join(tabs.values())}")


if __name__ == "__main__":
    main()
