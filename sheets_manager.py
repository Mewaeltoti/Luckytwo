import json
import logging
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

from config import (
    GOOGLE_SERVICE_ACCOUNT_FILE,
    GOOGLE_SERVICE_ACCOUNT_JSON,
    GOOGLE_SHEET_ID,
    GOOGLE_SHEET_TAB,
)

logger = logging.getLogger(__name__)

_SHEET_LOCK = Lock()

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

PARTICIPANT_HEADERS = [
    "መለለዪ",
    "ዕለት",
    "ዙር",
    "ሽም",
    "ስልኪ",
    "ባንክ",
    "ቁጽሪ መወከሲ",
    "ዝተኸፍለ (ብር)",
    "ቁጽሪ ዕድል",
    "ዝመዝገቦ",
    "ምንጪ",
    "ዝለኣኸ (ቴሌግራም)",
    "ኩነታት",
]

REJECTED_TAB = "ዝተነጽጉን ጸገማትን"
REJECTED_HEADERS = [
    "መለለዪ",
    "ዕለት",
    "ሽም",
    "ዩዘርነይም",
    "ስልኪ / ID",
    "ምኽንያት",
    "መግለጺ",
    "ቁጽሪ መወከሲ",
    "መጠን",
    "ዝነጸጎ",
    "መጠንቀቕታ ተላኢኹ?",
]


def is_configured() -> bool:
    return bool(
        GOOGLE_SHEET_ID
        and (GOOGLE_SERVICE_ACCOUNT_JSON or GOOGLE_SERVICE_ACCOUNT_FILE)
    )


def _load_credentials():
    from google.oauth2.service_account import Credentials

    if GOOGLE_SERVICE_ACCOUNT_JSON:
        raw = GOOGLE_SERVICE_ACCOUNT_JSON
        # Support either raw JSON or base64-encoded JSON if needed
        if not raw.lstrip().startswith("{"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8")
        info = json.loads(raw)
        return Credentials.from_service_account_info(info, scopes=SCOPES)

    if GOOGLE_SERVICE_ACCOUNT_FILE:
        return Credentials.from_service_account_file(
            GOOGLE_SERVICE_ACCOUNT_FILE,
            scopes=SCOPES,
        )

    raise RuntimeError(
        "Google Sheets credentials missing. Set GOOGLE_SERVICE_ACCOUNT_JSON "
        "or GOOGLE_SERVICE_ACCOUNT_FILE."
    )


def _get_spreadsheet():
    import gspread

    if not GOOGLE_SHEET_ID:
        raise RuntimeError("GOOGLE_SHEET_ID is not set.")

    creds = _load_credentials()
    client = gspread.authorize(creds)
    return client.open_by_key(GOOGLE_SHEET_ID)


def _ensure_tabs(spreadsheet):
    import gspread

    try:
        participants_ws = spreadsheet.worksheet(GOOGLE_SHEET_TAB)
    except gspread.WorksheetNotFound:
        participants_ws = spreadsheet.add_worksheet(
            title=GOOGLE_SHEET_TAB,
            rows=1000,
            cols=len(PARTICIPANT_HEADERS) + 2,
        )

    existing_header = participants_ws.row_values(1)
    if existing_header != PARTICIPANT_HEADERS:
        if not existing_header:
            participants_ws.update("A1", [PARTICIPANT_HEADERS])
        else:
            # Ensure at least our headers exist without wiping user data
            participants_ws.insert_row(PARTICIPANT_HEADERS, index=1)

    # Ensure Dashboard summary tab exists
    try:
        dashboard_ws = spreadsheet.worksheet("Dashboard")
    except gspread.WorksheetNotFound:
        dashboard_ws = spreadsheet.add_worksheet(
            title="Dashboard",
            rows=30,
            cols=6,
        )
        tab_ref = f"'{GOOGLE_SHEET_TAB}'"
        dashboard_rows = [
            ["ዕድለኛ ሎተሪ — ጸብጻብ", ""],
            ["መወዳእታ ዝተሐደሰ", datetime.now(timezone.utc).isoformat(timespec="seconds")],
            ["", ""],
            ["መለክዒ", "ዋጋ"],
            ["ጠቕላላ ተሳተፍቲ", f"=COUNTA({tab_ref}!A2:A)"],
            ["ጠቕላላ ዝተኣከበ (ብር)", f"=SUM({tab_ref}!H2:H)"],
            ["ፍሉያት ቁጽሪ ስልኪ", f"=COUNTA(UNIQUE(FILTER({tab_ref}!E2:E, {tab_ref}!E2:E<>\"\")))"],
        ]
        dashboard_ws.update("A1", dashboard_rows, value_input_option="USER_ENTERED")

    return participants_ws, dashboard_ws


def get_status() -> Dict[str, Any]:
    if not is_configured():
        return {
            "configured": False,
            "connected": False,
            "sheet_id": GOOGLE_SHEET_ID or None,
            "tab": GOOGLE_SHEET_TAB,
            "message": "Set GOOGLE_SHEET_ID and GOOGLE_SERVICE_ACCOUNT_JSON to enable live sync.",
        }

    try:
        spreadsheet = _get_spreadsheet()
        return {
            "configured": True,
            "connected": True,
            "sheet_id": GOOGLE_SHEET_ID,
            "sheet_title": spreadsheet.title,
            "tab": GOOGLE_SHEET_TAB,
            "sheet_url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/edit",
            "message": "Connected to Google Sheets.",
        }
    except Exception as exc:
        logger.warning("Google Sheets status check failed: %s", exc)
        return {
            "configured": True,
            "connected": False,
            "sheet_id": GOOGLE_SHEET_ID,
            "tab": GOOGLE_SHEET_TAB,
            "sheet_url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/edit",
            "message": str(exc),
        }


def _record_to_row(record: Dict[str, Any]) -> List[Any]:
    lucky_numbers = record.get("lucky_numbers")
    if isinstance(lucky_numbers, list):
        lucky_str = ", ".join(str(n) for n in lucky_numbers)
    else:
        lucky_str = str(lucky_numbers or "")

    created_at = record.get("created_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    if hasattr(created_at, "isoformat"):
        created_at = created_at.isoformat(timespec="seconds")

    amount = record.get("amount_received", 0)
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        amount = 0.0

    status_raw = str(record.get("status", "approved"))
    status_ti = "ዝጸደቐ" if status_raw == "approved" else status_raw

    return [
        record.get("id", ""),
        str(created_at),
        record.get("round_name", "Round 1"),
        record.get("participant_name", ""),
        str(record.get("participant_phone", "")),
        record.get("bank_type", ""),
        record.get("transaction_reference", ""),
        amount,
        lucky_str,
        record.get("recorded_by", "staff"),
        record.get("source", "telegram"),
        record.get("telegram_sender", ""),
        status_ti,
    ]


def append_participant_record(record: Dict[str, Any]) -> Tuple[bool, str]:
    if not is_configured():
        return False, "Google Sheets not configured"

    with _SHEET_LOCK:
        try:
            spreadsheet = _get_spreadsheet()
            participants_ws, dashboard_ws = _ensure_tabs(spreadsheet)
            row = _record_to_row(record)
            participants_ws.append_row(row, value_input_option="USER_ENTERED")
            dashboard_ws.update(
                "B2",
                [[datetime.now(timezone.utc).isoformat(timespec="seconds")]],
            )
            return True, "Synced to Google Sheet"
        except Exception as exc:
            logger.exception("Failed to append record to Google Sheet")
            return False, str(exc)


def get_sheet_records() -> Dict[str, Any]:
    if not is_configured():
        return {
            "configured": False,
            "connected": False,
            "headers": PARTICIPANT_HEADERS,
            "rows": [],
            "message": "Google Sheets not configured.",
        }

    with _SHEET_LOCK:
        try:
            spreadsheet = _get_spreadsheet()
            participants_ws, _ = _ensure_tabs(spreadsheet)
            all_values = participants_ws.get_all_values()
            if not all_values:
                return {
                    "configured": True,
                    "connected": True,
                    "headers": PARTICIPANT_HEADERS,
                    "rows": [],
                    "sheet_url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/edit",
                }
            headers = all_values[0]
            rows = []
            for raw_row in all_values[1:]:
                if not any(cell.strip() for cell in raw_row):
                    continue
                item = {}
                for idx, header in enumerate(headers):
                    item[header] = raw_row[idx] if idx < len(raw_row) else ""
                rows.append(item)
            return {
                "configured": True,
                "connected": True,
                "headers": headers,
                "rows": rows,
                "total": len(rows),
                "sheet_title": spreadsheet.title,
                "sheet_url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/edit",
            }
        except Exception as exc:
            logger.exception("Failed to read Google Sheet records")
            return {
                "configured": True,
                "connected": False,
                "headers": PARTICIPANT_HEADERS,
                "rows": [],
                "message": str(exc),
            }


def append_rejected_record(record: Dict[str, Any]) -> Tuple[bool, str]:
    """Append a rejected / fake / underpaid receipt to the 'Rejected & Issues' Google Sheet tab."""
    if not is_configured():
        return False, "Google Sheets not configured"

    with _SHEET_LOCK:
        try:
            import gspread
            spreadsheet = _get_spreadsheet()
            try:
                ws = spreadsheet.worksheet(REJECTED_TAB)
            except gspread.WorksheetNotFound:
                ws = spreadsheet.add_worksheet(
                    title=REJECTED_TAB,
                    rows=1000,
                    cols=len(REJECTED_HEADERS) + 2,
                )
            existing_header = ws.row_values(1)
            if existing_header != REJECTED_HEADERS:
                if not existing_header:
                    ws.update("A1", [REJECTED_HEADERS])
                else:
                    ws.insert_row(REJECTED_HEADERS, index=1)

            row = [
                record.get("inbox_id", ""),
                record.get("rejected_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
                record.get("sender_name", ""),
                record.get("sender_username", ""),
                record.get("sender_phone") or record.get("sender_id") or "",
                record.get("reason", ""),
                record.get("note", ""),
                record.get("detected_reference", ""),
                record.get("detected_amount", "") or "",
                record.get("rejected_by", "staff"),
                "እወ" if record.get("notified") else "ኣይኮነን",
            ]
            ws.append_row(row, value_input_option="USER_ENTERED")
            return True, "ኣብ 'ዝተነጽጉን ጸገማትን' ተመዝጊቡ"
        except Exception as exc:
            logger.exception("Failed to append rejected record to Google Sheet")
            return False, str(exc)


def sync_all_records(records: List[Dict[str, Any]]) -> Tuple[bool, str, int]:
    if not is_configured():
        return False, "Google Sheets not configured", 0

    with _SHEET_LOCK:
        try:
            spreadsheet = _get_spreadsheet()
            participants_ws, dashboard_ws = _ensure_tabs(spreadsheet)
            values = [PARTICIPANT_HEADERS] + [_record_to_row(r) for r in records]
            participants_ws.clear()
            participants_ws.update("A1", values, value_input_option="USER_ENTERED")
            dashboard_ws.update(
                "B2",
                [[datetime.now(timezone.utc).isoformat(timespec="seconds")]],
            )
            return True, f"Synced {len(records)} records to Google Sheet.", len(records)
        except Exception as exc:
            logger.exception("Full sync to Google Sheet failed")
            return False, str(exc), 0
