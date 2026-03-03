"""
simple_rw_test — writes a value into one cell and reads it back.

Run:
  python -m google_sheets.simple_rw_test
"""

from __future__ import annotations

from datetime import datetime

from google_sheets.gsheets_setup import setup_workspace
from utils.config_loader import load_configs
from utils.initialize_state import initialize_state


def _ensure_tab(sheets, spreadsheet_id: str, tab_name: str) -> None:
    meta = sheets.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    titles = {s["properties"]["title"] for s in meta.get("sheets", [])}
    if tab_name in titles:
        return

    sheets.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"requests": [{"addSheet": {"properties": {"title": tab_name}}}]},
    ).execute()


def main() -> None:
    state = initialize_state()
    load_configs(state)

    sheets, spreadsheet_id, _, _ = setup_workspace(state)

    tab_name = "RW_Test"
    _ensure_tab(sheets, spreadsheet_id, tab_name)

    cell = f"{tab_name}!A1"
    write_value = f"hello_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    sheets.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=cell,
        valueInputOption="RAW",
        body={"values": [[write_value]]},
    ).execute()

    response = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=cell,
    ).execute()

    read_value = ""
    values = response.get("values", [])
    if values and values[0]:
        read_value = values[0][0]

    print("[GSHEETS] Spreadsheet ID:", spreadsheet_id)
    print("[GSHEETS] Wrote:", write_value)
    print("[GSHEETS] Read :", read_value)
    print("[GSHEETS] Match:", write_value == read_value)


if __name__ == "__main__":
    main()

