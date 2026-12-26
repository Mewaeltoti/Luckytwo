import logging
from pathlib import Path
from datetime import datetime, time
from threading import Lock

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from config import EXPORT_DIR

from database import (
    get_approved_receipts,
    get_complaints,
    get_lottery_numbers,
)


logger = logging.getLogger(__name__)

WORKBOOK_PATH = Path(EXPORT_DIR) / "lottery_payment_records.xlsx"
EXCEL_LOCK = Lock()


APPROVED_COLUMNS = [
    "Payment ID",
    "Bank Type",
    "Transaction Reference",
    "Amount Received",
    "Participant Phone",
    "Receipt Image",
    "Submitted By Admin ID",
    "Approved By Admin ID",
    "Approval Date",
    "Lottery Numbers",
    "Status",
]

LOTTERY_COLUMNS = [
    "Payment ID",
    "Lottery Number",
    "Assigned By Admin ID",
    "Assignment Date",
]

COMPLAINT_COLUMNS = [
    "Payment ID",
    "Bank Type",
    "Transaction Reference",
    "Amount",
    "Participant Phone",
    "Receipt Image",
    "Submitted By Admin ID",
    "Reviewed By Admin ID",
    "Review Date",
    "Status",
    "Reason",
]


def excel_safe(value):
    """Convert timezone-aware datetime/time values to Excel-compatible values."""
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.replace(tzinfo=None)

    if isinstance(value, time) and value.tzinfo is not None:
        return value.replace(tzinfo=None)

    return value


def value(record, key, default=None):
    if record is None:
        return default

    try:
        result = record[key]
        if result is None:
            return default
        return excel_safe(result)
    except (KeyError, IndexError, TypeError):
        return default


def value_any(record, keys, default=None):
    for key in keys:
        result = value(record, key)

        if result is not None:
            return result

    return default


def style_sheet(ws):
    ws.freeze_panes = "A2"

    if ws.max_column and ws.max_row:
        ws.auto_filter.ref = ws.dimensions

    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(
            fill_type="solid",
            fgColor="1F4E78",
        )
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
        )

    for column in ws.columns:
        max_length = 12
        column_letter = get_column_letter(column[0].column)

        for cell in column:
            if cell.value is not None:
                max_length = max(
                    max_length,
                    min(len(str(cell.value)), 45),
                )

        ws.column_dimensions[column_letter].width = max_length + 3


def create_sheet(wb, name, columns):
    if name in wb.sheetnames:
        ws = wb[name]
        ws.delete_rows(1, ws.max_row)
    else:
        ws = wb.create_sheet(name)

    ws.append(columns)
    return ws


def get_numbers_for_payment(payment_id):
    rows = get_lottery_numbers(int(payment_id))
    numbers = []

    for row in rows:
        number = value(row, "lottery_number")

        if number is not None:
            numbers.append(str(number))

    return numbers


def rebuild_workbook():
    """Rebuild the workbook from the database; the database is the source of truth."""
    Path(EXPORT_DIR).mkdir(parents=True, exist_ok=True)

    with EXCEL_LOCK:
        approved = get_approved_receipts()
        complaints = get_complaints()

        wb = Workbook()

        dashboard = wb.active
        dashboard.title = "Dashboard"

        approved_ws = create_sheet(
            wb,
            "Approved Payments",
            APPROVED_COLUMNS,
        )

        lottery_ws = create_sheet(
            wb,
            "Lottery Numbers",
            LOTTERY_COLUMNS,
        )

        complaint_ws = create_sheet(
            wb,
            "Complaint",
            COMPLAINT_COLUMNS,
        )

        bank_totals = {}
        total_amount = 0.0
        total_numbers = 0

        for payment in approved:
            payment_id = value(payment, "id")

            bank = value_any(
                payment,
                ("bank_type", "bank_name", "provider"),
                "Other",
            )

            amount = value_any(
                payment,
                ("amount_received", "amount"),
                0,
            )

            phone = value(payment, "participant_phone")
            numbers = get_numbers_for_payment(payment_id)

            approved_ws.append([
                payment_id,
                bank,
                value(payment, "transaction_reference"),
                amount,
                phone,
                value(payment, "receipt_path"),
                value(payment, "submitted_by"),
                value_any(
                    payment,
                    ("reviewed_by", "approved_by"),
                ),
                value_any(
                    payment,
                    ("reviewed_at", "approved_at"),
                ),
                ", ".join(numbers),
                value(payment, "status", "approved"),
            ])

            try:
                numeric_amount = float(amount or 0)
            except (ValueError, TypeError):
                numeric_amount = 0.0

            bank_totals[bank] = (
                bank_totals.get(bank, 0.0) + numeric_amount
            )

            total_amount += numeric_amount

            lottery_rows = get_lottery_numbers(payment_id)

            for lottery_row in lottery_rows:
                lottery_ws.append([
                    payment_id,
                    value(lottery_row, "lottery_number"),
                    value(lottery_row, "assigned_by"),
                    value(lottery_row, "assigned_at"),
                ])

                total_numbers += 1

        for payment in complaints:
            complaint_ws.append([
                value(payment, "id"),
                value_any(
                    payment,
                    ("bank_type", "bank_name", "provider"),
                ),
                value(payment, "transaction_reference"),
                value_any(
                    payment,
                    ("amount_received", "amount"),
                ),
                value(payment, "participant_phone"),
                value(payment, "receipt_path"),
                value(payment, "submitted_by"),
                value(payment, "reviewed_by"),
                value(payment, "reviewed_at"),
                value(payment, "status"),
                value(payment, "complaint_reason", ""),
            ])

        dashboard.append(["LOTTERY PAYMENT DASHBOARD"])
        dashboard.append([
            "Last Updated",
            datetime.now().isoformat(timespec="seconds"),
        ])
        dashboard.append([])
        dashboard.append(["Summary", "Value"])
        dashboard.append(["Approved Payments", len(approved)])
        dashboard.append([
            "Complaint / Rejected Records",
            len(complaints),
        ])
        dashboard.append([
            "Assigned Lottery Numbers",
            total_numbers,
        ])
        dashboard.append([
            "Total Approved Amount",
            total_amount,
        ])
        dashboard.append([])
        dashboard.append(["Bank Type", "Approved Amount"])

        for bank, amount in sorted(bank_totals.items()):
            dashboard.append([bank, amount])

        for ws in wb.worksheets:
            style_sheet(ws)

        wb.save(WORKBOOK_PATH)

    return WORKBOOK_PATH


def initialize_workbook():
    return rebuild_workbook()


def save_approved_receipt(receipt):
    """Refresh Excel after the database has saved an approval."""
    return rebuild_workbook()


def save_complaint(receipt, reason=None):
    """Refresh Excel after a payment is rejected or moved to Complaint."""
    return rebuild_workbook()


def get_excel_path():
    return WORKBOOK_PATH
