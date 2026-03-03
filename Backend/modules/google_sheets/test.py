"""
google_sheets.test — simple sample writer using an existing spreadsheet.

Why this version:
  - Avoids creating new spreadsheet files (can fail on Drive quota limits).
  - Writes sample data into separate tabs inside one configured spreadsheet.
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from google.auth.exceptions import TransportError
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


BASE_DIR = Path(__file__).resolve().parents[2]  # google_sheets/ → modules/ → Backend/
CREDENTIALS_FILE = BASE_DIR / "source" / "credentials.json"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
]


with open(CREDENTIALS_FILE, "r", encoding="utf-8") as f:
    raw = json.load(f)

google_creds = raw["google_sheets"]
spreadsheet_id = google_creds.get("spreadsheet_id", "").strip()
if not spreadsheet_id:
    raise RuntimeError(
        "Missing google_sheets.spreadsheet_id in source/credentials.json. "
        "Provide an existing sheet ID and share it with the service account."
    )

creds = Credentials.from_service_account_info(google_creds, scopes=SCOPES)
sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)


def execute_with_retry(request_builder, op_name: str, retries: int = 4, delay_sec: float = 1.5):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return request_builder.execute()
        except (TransportError, socket.gaierror) as e:
            last_err = e
            if attempt < retries:
                time.sleep(delay_sec * attempt)
                continue
        except HttpError as e:
            # Do not retry hard API errors (permissions, bad request, etc.)
            raise RuntimeError(f"{op_name} failed with Google API error: {e}") from e
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(delay_sec * attempt)
                continue
    raise RuntimeError(
        f"{op_name} failed after {retries} retries. "
        f"Likely DNS/network issue reaching Google APIs. Last error: {last_err}"
    ) from last_err


def ensure_tab(title: str) -> None:
    req = sheets.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"requests": [{"addSheet": {"properties": {"title": title}}}]},
    )
    try:
        execute_with_retry(req, op_name=f"ensure_tab({title})")
    except RuntimeError as e:
        if "already exists" not in str(e):
            raise


def write_data(tab_title: str, values: list[list]) -> None:
    ensure_tab(tab_title)
    execute_with_retry(
        sheets.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"{tab_title}!A1",
            valueInputOption="RAW",
            body={"values": values},
        ),
        op_name=f"write_data({tab_title})",
    )


def main() -> None:
    tab_defs = {
        "Signals": [
            ["signal_id", "symbol", "category", "option_type", "entry_price", "status"],
            ["SIG_001", "NIFTY", "GAINER", "CE", 22150, "ACCEPTED"],
        ],
        "PnL": [
            [
                "position_id",
                "symbol",
                "status_group",
                "quantity",
                "lot_size",
                "entry_price",
                "exit_price_or_ltp",
                "gross_pnl",
                "pnl_pct",
                "fees",
                "net_pnl",
                "exit_trigger",
                "entry_time",
                "exit_time",
            ],
            ["POS_001", "NIFTY", "CLOSED", 1, 75, 22150, 22310, 12000, 0.72, 75, 11925, "TARGET", "09:16:02", "09:18:20"],
            ["POS_002", "BANKNIFTY", "ACTIVE", 1, 35, 47200, 47135, -2275, -0.14, 0, -2275, "", "09:23:44", ""],
        ],
        "Latency": [
            ["stage", "ms"],
            ["order_place", 18.6],
        ],
    }

    for tab, rows in tab_defs.items():
        write_data(tab, rows)

    print(f"[GSHEETS TEST] Updated spreadsheet: {spreadsheet_id}")
    print("[GSHEETS TEST] Tabs written:")
    for tab in tab_defs:
        print(f"  - {tab}")


if __name__ == "__main__":
    main()
