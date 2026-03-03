"""
reader — lightweight Google Sheets read helpers.
"""

from __future__ import annotations

from typing import List


def read_values(sheets_service, spreadsheet_id: str, a1_range: str) -> List[List[str]]:
    res = sheets_service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=a1_range,
    ).execute()
    return res.get("values", [])
