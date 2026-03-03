"""
writer — batched Google Sheets value writes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple


def batch_write_values(
    sheets_service,
    spreadsheet_id: str,
    payload_by_tab: Dict[str, List[List[Any]]],
    previous_row_counts: Dict[str, int],
) -> Dict[str, int]:
    """
    Push multiple tab payloads in one values.batchUpdate call.

    Uses blank-row padding to clear stale rows when new payload is shorter
    than the previous write for that tab.
    """
    if not payload_by_tab:
        return previous_row_counts

    data = []
    next_counts = dict(previous_row_counts)

    for tab_name, values in payload_by_tab.items():
        if not values:
            values = [[""]]

        row_count = len(values)
        old_count = previous_row_counts.get(tab_name, 0)
        col_count = max(len(r) for r in values) if values else 1

        if old_count > row_count:
            pad_rows = old_count - row_count
            values = values + [[""] * col_count for _ in range(pad_rows)]
            row_count = len(values)

        data.append({
            "range": f"{tab_name}!A1",
            "majorDimension": "ROWS",
            "values": values,
        })

        next_counts[tab_name] = row_count

    body = {
        "valueInputOption": "RAW",
        "data": data,
    }

    sheets_service.spreadsheets().values().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body=body,
    ).execute()

    return next_counts
