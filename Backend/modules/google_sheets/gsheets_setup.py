"""
gsheets_setup — Google Sheets auth, spreadsheet resolution, tab management.
"""

from __future__ import annotations

from datetime import datetime, time as dt_time
from typing import Dict, Tuple

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from google_sheets.gsheets_utils import sanitize_sheet_title, parse_hms
from google_sheets.template import DEFAULT_SHEET_NAMES


_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def build_clients(google_creds: dict):
    creds  = Credentials.from_service_account_info(google_creds, scopes=_SCOPES)
    sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)
    drive  = build("drive",  "v3", credentials=creds, cache_discovery=False)
    return sheets, drive


def resolve_spreadsheet_id(sheets, drive, settings_cfg: dict, google_creds: dict) -> str:
    explicit_id = settings_cfg.get("spreadsheet_id") or google_creds.get("spreadsheet_id")
    if explicit_id:
        return explicit_id

    title = settings_cfg.get("spreadsheet_name") or google_creds.get("spreadsheet_name") or "Trading Dashboard"
    title = sanitize_sheet_title(title)

    if settings_cfg.get("reuse_existing_by_title", True):
        try:
            safe_title = title.replace("'", "\\'")
            query = (
                "mimeType='application/vnd.google-apps.spreadsheet' "
                "and trashed=false "
                f"and name='{safe_title}'"
            )
            res = drive.files().list(q=query, spaces="drive", fields="files(id,name)", pageSize=1).execute()
            files = res.get("files", [])
            if files:
                return files[0]["id"]
        except Exception:
            pass

    body = {"properties": {"title": title}}
    try:
        created = sheets.spreadsheets().create(body=body, fields="spreadsheetId").execute()
        return created["spreadsheetId"]
    except Exception as e:
        raise RuntimeError(
            "Unable to resolve Google spreadsheet ID. "
            "Set google_sheets.spreadsheet_id in system config or credentials.json."
        ) from e


def ensure_tabs(sheets, spreadsheet_id: str, required_tabs: Dict[str, str]) -> Dict[str, int]:
    """Ensure all required tabs exist. Returns {title: sheetId}."""
    meta = sheets.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    existing = {
        s["properties"]["title"]: s["properties"]["sheetId"]
        for s in meta.get("sheets", [])
    }

    requests = []
    for _, title in required_tabs.items():
        if title not in existing:
            requests.append({"addSheet": {"properties": {"title": title}}})

    if requests:
        try:
            sheets.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"requests": requests},
            ).execute()
        except HttpError as e:
            if "already exists" not in str(e):
                raise

        meta = sheets.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
        existing = {
            s["properties"]["title"]: s["properties"]["sheetId"]
            for s in meta.get("sheets", [])
        }

    return existing


def apply_basic_formatting_once(sheets, spreadsheet_id: str, sheet_id_map: Dict[str, int]) -> None:
    """Freeze first row + bold header for all sheets."""
    requests = []
    for _, sheet_id in sheet_id_map.items():
        requests.append({
            "updateSheetProperties": {
                "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                "fields": "gridProperties.frozenRowCount",
            }
        })
        requests.append({
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
                "cell": {"userEnteredFormat": {
                    "textFormat": {"bold": True},
                    "backgroundColor": {"red": 0.9, "green": 0.94, "blue": 0.98},
                }},
                "fields": "userEnteredFormat(textFormat,backgroundColor)",
            }
        })

    if requests:
        sheets.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id, body={"requests": requests}
        ).execute()


def check_existing_tab_data(sheets, spreadsheet_id: str, tab_name: str) -> int:
    """Returns row count of existing data in a tab (0 if empty or error)."""
    try:
        res = sheets.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id, range=f"{tab_name}!A:A"
        ).execute()
        return len(res.get("values", []))
    except Exception:
        return 0


def is_within_clear_window(cfg: dict) -> bool:
    """Check if current time is within the configured clear time window."""
    window = cfg.get("clear_time_window", {})
    if not window.get("enabled", False):
        return True  # No window restriction — always allow

    now = datetime.now().time()
    earliest = parse_hms(window.get("earliest", "00:00:00"), dt_time(0, 0, 0))
    latest   = parse_hms(window.get("latest",   "23:59:59"), dt_time(23, 59, 59))
    return earliest <= now <= latest


def setup_workspace(state: dict) -> Tuple[object, str, Dict[str, str], Dict[str, int]]:
    cfg   = state.get("config", {}).get("google_sheets", {})
    creds = state.get("config", {}).get("credentials", {}).get("gsheets", {})

    sheets, drive  = build_clients(creds)
    spreadsheet_id = resolve_spreadsheet_id(sheets, drive, cfg, creds)

    tab_cfg = cfg.get("sheet_names", {})
    required_tabs = {}
    for key, default_title in DEFAULT_SHEET_NAMES.items():
        required_tabs[key] = tab_cfg.get(key, default_title)

    sheet_id_map = ensure_tabs(sheets, spreadsheet_id, required_tabs)

    if cfg.get("format_on_start", True):
        subset = {title: sheet_id_map[title] for title in required_tabs.values() if title in sheet_id_map}
        apply_basic_formatting_once(sheets, spreadsheet_id, subset)

    return sheets, spreadsheet_id, required_tabs, sheet_id_map


def clear_all_sheet_values(sheets, spreadsheet_id: str) -> None:
    """Clear all values from every tab (keeps sheets/formatting)."""
    meta   = sheets.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    titles = [s["properties"]["title"] for s in meta.get("sheets", []) if s.get("properties", {}).get("title")]
    if not titles:
        return

    ranges = [f"{title}!A:ZZZ" for title in titles]
    sheets.spreadsheets().values().batchClear(
        spreadsheetId=spreadsheet_id, body={"ranges": ranges}
    ).execute()
