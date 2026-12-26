import os
import re
import logging

from decimal import Decimal, InvalidOperation
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.errors import IntegrityError

from config import OWNER_TELEGRAM_ID


logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://",
        "postgresql://",
        1,
    )


# ============================================================
# CONNECTIONS
# ============================================================

def get_connection():
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is missing. Add it to Railway Variables."
        )

    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=15,
    )


@contextmanager
def _connection():
    conn = get_connection()

    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _one(query, params=()):
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchone()


def _all(query, params=()):
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall()


def _execute(query, params=()):
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.rowcount


def _now():
    return datetime.now(timezone.utc)


def _admin_id(value):
    return str(value).strip()


# ============================================================
# DATABASE INITIALIZATION
# ============================================================

def initialize_database():
    with _connection() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                CREATE TABLE IF NOT EXISTS admins (
                    telegram_id TEXT PRIMARY KEY,
                    role TEXT NOT NULL DEFAULT 'staff',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS receipts (
                    id BIGSERIAL PRIMARY KEY,

                    receipt_path TEXT,

                    submitted_by_admin_id TEXT,

                    participant_name TEXT,
                    participant_phone TEXT,

                    status TEXT NOT NULL DEFAULT 'pending',

                    bank_type TEXT,
                    transaction_reference TEXT,
                    amount_received NUMERIC(18, 2),

                    approved_by_admin_id TEXT,
                    approved_at TIMESTAMPTZ,

                    complaint_reason TEXT,
                    rejected_reason TEXT,

                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS lottery_numbers (
                    id BIGSERIAL PRIMARY KEY,

                    receipt_id BIGINT NOT NULL
                        REFERENCES receipts(id)
                        ON DELETE CASCADE,

                    lottery_number INTEGER NOT NULL UNIQUE,

                    assigned_by_admin_id TEXT,
                    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS lottery_settings (
                    setting_key TEXT PRIMARY KEY,
                    setting_value TEXT NOT NULL
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS audit_log (
                    id BIGSERIAL PRIMARY KEY,

                    admin_id TEXT,
                    action TEXT NOT NULL,
                    receipt_id BIGINT,

                    details TEXT,

                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)

            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_receipts_status
                ON receipts(status)
            """)

            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_receipts_created
                ON receipts(created_at DESC)
            """)

            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_receipts_reference
                ON receipts(transaction_reference)
            """)

            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_lottery_receipt
                ON lottery_numbers(receipt_id)
            """)

            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_audit_created
                ON audit_log(created_at DESC)
            """)

            cur.execute("""
                INSERT INTO lottery_settings (setting_key, setting_value)
                VALUES
                    ('minimum_number', '1'),
                    ('maximum_number', '30000')
                ON CONFLICT (setting_key) DO NOTHING
            """)

    owner_id = str(OWNER_TELEGRAM_ID).strip()

    if owner_id:
        add_owner(owner_id)

    logger.info("Database initialized successfully.")


# ============================================================
# AUDIT LOG
# ============================================================

def add_audit_log(admin_id, action, receipt_id=None, details=None):
    _execute(
        """
        INSERT INTO audit_log (
            admin_id,
            action,
            receipt_id,
            details
        )
        VALUES (%s, %s, %s, %s)
        """,
        (
            _admin_id(admin_id) if admin_id is not None else None,
            str(action),
            receipt_id,
            str(details) if details is not None else None,
        ),
    )


def get_audit_log(limit=100):
    return _all(
        """
        SELECT *
        FROM audit_log
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (int(limit),),
    )


def get_recent_audit_log(limit=20):
    return get_audit_log(limit)


# ============================================================
# ADMIN MANAGEMENT
# ============================================================

def add_owner(telegram_id):
    telegram_id = _admin_id(telegram_id)

    _execute(
        """
        INSERT INTO admins (telegram_id, role)
        VALUES (%s, 'owner')
        ON CONFLICT (telegram_id)
        DO UPDATE SET role = 'owner'
        """,
        (telegram_id,),
    )

    return True


def is_admin(telegram_id):
    if telegram_id is None:
        return False

    result = _one(
        """
        SELECT telegram_id
        FROM admins
        WHERE telegram_id = %s
        """,
        (_admin_id(telegram_id),),
    )

    return result is not None


def is_owner(telegram_id):
    if telegram_id is None:
        return False

    result = _one(
        """
        SELECT telegram_id
        FROM admins
        WHERE telegram_id = %s
          AND role = 'owner'
        """,
        (_admin_id(telegram_id),),
    )

    return result is not None


def add_staff(telegram_id, added_by=None):
    telegram_id = _admin_id(telegram_id)

    if not telegram_id:
        return False

    # Never downgrade an existing owner.
    _execute(
        """
        INSERT INTO admins (telegram_id, role)
        VALUES (%s, 'staff')
        ON CONFLICT (telegram_id)
        DO UPDATE SET role = admins.role
        """,
        (telegram_id,),
    )

    add_audit_log(
        added_by,
        "add_staff",
        details=f"Staff account: {telegram_id}",
    )

    return True


def remove_staff(telegram_id, removed_by=None):
    telegram_id = _admin_id(telegram_id)

    if is_owner(telegram_id):
        return False

    deleted = _execute(
        """
        DELETE FROM admins
        WHERE telegram_id = %s
          AND role = 'staff'
        """,
        (telegram_id,),
    )

    if deleted:
        add_audit_log(
            removed_by,
            "remove_staff",
            details=f"Removed staff account: {telegram_id}",
        )

    return deleted > 0


def list_staff():
    return _all(
        """
        SELECT telegram_id, role, created_at
        FROM admins
        WHERE role = 'staff'
        ORDER BY created_at
        """
    )


def list_admins():
    return _all(
        """
        SELECT telegram_id, role, created_at
        FROM admins
        ORDER BY
            CASE WHEN role = 'owner' THEN 0 ELSE 1 END,
            created_at
        """
    )


# ============================================================
# RECEIPT CREATION AND RETRIEVAL
# ============================================================

def create_receipt(
    receipt_path=None,
    submitted_by_admin_id=None,
    participant_name=None,
    participant_phone=None,
    **kwargs,
):
    """
    Creates a pending payment record.

    Compatibility aliases:
      file_path -> receipt_path
      admin_id -> submitted_by_admin_id
      submitted_by -> submitted_by_admin_id
    """

    if receipt_path is None:
        receipt_path = kwargs.get("file_path")

    if submitted_by_admin_id is None:
        submitted_by_admin_id = kwargs.get("admin_id")

    if submitted_by_admin_id is None:
        submitted_by_admin_id = kwargs.get("submitted_by")

    result = _one(
        """
        INSERT INTO receipts (
            receipt_path,
            submitted_by_admin_id,
            participant_name,
            participant_phone,
            status
        )
        VALUES (%s, %s, %s, %s, 'pending')
        RETURNING *
        """,
        (
            str(receipt_path) if receipt_path else None,
            (
                _admin_id(submitted_by_admin_id)
                if submitted_by_admin_id is not None
                else None
            ),
            participant_name or None,
            participant_phone or None,
        ),
    )

    return result


def get_receipt(receipt_id):
    return _one(
        """
        SELECT *
        FROM receipts
        WHERE id = %s
        """,
        (int(receipt_id),),
    )


def get_pending_receipts(limit=100):
    return _all(
        """
        SELECT *
        FROM receipts
        WHERE status = 'pending'
        ORDER BY created_at ASC
        LIMIT %s
        """,
        (int(limit),),
    )


def get_approved_receipts(limit=100):
    return _all(
        """
        SELECT *
        FROM receipts
        WHERE status = 'approved'
        ORDER BY approved_at DESC NULLS LAST
        LIMIT %s
        """,
        (int(limit),),
    )


def get_unassigned_approved_receipts(limit=100):
    return _all(
        """
        SELECT r.*
        FROM receipts r
        WHERE r.status = 'approved'
          AND NOT EXISTS (
              SELECT 1
              FROM lottery_numbers ln
              WHERE ln.receipt_id = r.id
          )
        ORDER BY r.approved_at ASC NULLS LAST
        LIMIT %s
        """,
        (int(limit),),
    )


def get_complaints(limit=100):
    return _all(
        """
        SELECT *
        FROM receipts
        WHERE status = 'complaint'
        ORDER BY updated_at DESC
        LIMIT %s
        """,
        (int(limit),),
    )


def get_rejected_receipts(limit=100):
    return _all(
        """
        SELECT *
        FROM receipts
        WHERE status = 'rejected'
        ORDER BY updated_at DESC
        LIMIT %s
        """,
        (int(limit),),
    )


def get_receipt_count(status=None):
    if status:
        result = _one(
            """
            SELECT COUNT(*) AS total
            FROM receipts
            WHERE status = %s
            """,
            (status,),
        )
    else:
        result = _one(
            """
            SELECT COUNT(*) AS total
            FROM receipts
            """
        )

    return int(result["total"]) if result else 0


# ============================================================
# PAYMENT REFERENCE CHECKS
# ============================================================

def find_duplicate_reference(
    transaction_reference,
    exclude_receipt_id=None,
):
    reference = str(transaction_reference or "").strip()

    if not reference:
        return None

    if exclude_receipt_id is not None:
        return _one(
            """
            SELECT *
            FROM receipts
            WHERE LOWER(TRIM(transaction_reference)) = LOWER(%s)
              AND status = 'approved'
              AND id != %s
            LIMIT 1
            """,
            (reference, int(exclude_receipt_id)),
        )

    return _one(
        """
        SELECT *
        FROM receipts
        WHERE LOWER(TRIM(transaction_reference)) = LOWER(%s)
          AND status = 'approved'
        LIMIT 1
        """,
        (reference,),
    )


# ============================================================
# PAYMENT APPROVAL
# ============================================================

def approve_payment(
    receipt_id,
    admin_id,
    bank_type,
    transaction_reference,
    amount_received,
    participant_phone=None,
    participant_name=None,
):
    """
    Approves a payment only.

    Lottery numbers are NOT assigned here.
    """

    receipt_id = int(receipt_id)
    admin_id = _admin_id(admin_id)

    bank_type = str(bank_type or "").strip()
    transaction_reference = str(
        transaction_reference or ""
    ).strip()

    if not is_admin(admin_id):
        raise PermissionError("You are not an authorized admin.")

    if not bank_type:
        raise ValueError("Bank name is required.")

    if not transaction_reference:
        raise ValueError("Transaction reference is required.")

    try:
        amount = Decimal(str(amount_received))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid payment amount.")

    if amount <= 0:
        raise ValueError("Payment amount must be greater than zero.")

    with _connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT *
                FROM receipts
                WHERE id = %s
                FOR UPDATE
                """,
                (receipt_id,),
            )

            receipt = cur.fetchone()

            if not receipt:
                raise ValueError("Payment record not found.")

            if receipt["status"] != "pending":
                raise ValueError(
                    "This payment is no longer pending."
                )

            cur.execute(
                """
                SELECT id
                FROM receipts
                WHERE LOWER(TRIM(transaction_reference)) = LOWER(%s)
                  AND status = 'approved'
                  AND id != %s
                LIMIT 1
                """,
                (transaction_reference, receipt_id),
            )

            duplicate = cur.fetchone()

            if duplicate:
                raise ValueError(
                    "This transaction reference has already been approved."
                )

            cur.execute(
                """
                UPDATE receipts
                SET
                    status = 'approved',
                    bank_type = %s,
                    transaction_reference = %s,
                    amount_received = %s,
                    participant_name = %s,
                    participant_phone = %s,
                    approved_by_admin_id = %s,
                    approved_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (
                    bank_type,
                    transaction_reference,
                    amount,
                    participant_name or None,
                    participant_phone or None,
                    admin_id,
                    receipt_id,
                ),
            )

            cur.execute(
                """
                INSERT INTO audit_log (
                    admin_id,
                    action,
                    receipt_id,
                    details
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    admin_id,
                    "approve_payment",
                    receipt_id,
                    (
                        f"Bank: {bank_type}; "
                        f"Reference: {transaction_reference}; "
                        f"Amount: {amount}"
                    ),
                ),
            )

    return True


# ============================================================
# RECEIPT STATUS / COMPLAINT / REJECTION
# ============================================================

def update_receipt_status(
    receipt_id,
    status,
    admin_id,
    complaint_reason=None,
    reason=None,
):
    receipt_id = int(receipt_id)
    admin_id = _admin_id(admin_id)

    if not is_admin(admin_id):
        return False

    allowed_statuses = {
        "pending",
        "approved",
        "complaint",
        "rejected",
    }

    if status not in allowed_statuses:
        raise ValueError("Invalid receipt status.")

    explanation = complaint_reason or reason

    with _connection() as conn:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT status
                FROM receipts
                WHERE id = %s
                FOR UPDATE
                """,
                (receipt_id,),
            )

            receipt = cur.fetchone()

            if not receipt:
                return False

            if receipt["status"] != "pending":
                return False

            if status == "complaint":
                cur.execute(
                    """
                    UPDATE receipts
                    SET
                        status = 'complaint',
                        complaint_reason = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (explanation, receipt_id),
                )

            elif status == "rejected":
                cur.execute(
                    """
                    UPDATE receipts
                    SET
                        status = 'rejected',
                        rejected_reason = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (explanation, receipt_id),
                )

            else:
                cur.execute(
                    """
                    UPDATE receipts
                    SET status = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (status, receipt_id),
                )

            cur.execute(
                """
                INSERT INTO audit_log (
                    admin_id,
                    action,
                    receipt_id,
                    details
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    admin_id,
                    f"receipt_{status}",
                    receipt_id,
                    explanation,
                ),
            )

    return True


def save_approved_receipt(receipt_id, admin_id=None, **kwargs):
    """
    Compatibility helper.

    Approval should normally be performed through approve_payment().
    This function does not assign lottery numbers.
    """
    receipt = get_receipt(receipt_id)

    return bool(receipt and receipt["status"] == "approved")


def save_complaint(receipt_id, admin_id, reason=None):
    return update_receipt_status(
        receipt_id,
        "complaint",
        admin_id,
        complaint_reason=reason,
    )


# ============================================================
# LOTTERY RANGE SETTINGS
# ============================================================

def get_lottery_range():
    rows = _all(
        """
        SELECT setting_key, setting_value
        FROM lottery_settings
        WHERE setting_key IN (
            'minimum_number',
            'maximum_number'
        )
        """
    )

    settings = {
        row["setting_key"]: int(row["setting_value"])
        for row in rows
    }

    return (
        settings.get("minimum_number", 1),
        settings.get("maximum_number", 30000),
    )


def set_lottery_range(minimum_number, maximum_number, admin_id=None):
    minimum_number = int(minimum_number)
    maximum_number = int(maximum_number)

    if minimum_number < 1:
        raise ValueError("Minimum number must be at least 1.")

    if maximum_number < minimum_number:
        raise ValueError(
            "Maximum number must be greater than or equal to minimum."
        )

    with _connection() as conn:
        with conn.cursor() as cur:

            # Lock the lottery settings rows while changing the range.
            cur.execute("""
                SELECT setting_key
                FROM lottery_settings
                WHERE setting_key IN (
                    'minimum_number',
                    'maximum_number'
                )
                FOR UPDATE
            """)

            cur.execute(
                """
                SELECT MIN(lottery_number) AS smallest,
                       MAX(lottery_number) AS largest
                FROM lottery_numbers
                """
            )

            assigned = cur.fetchone()

            if assigned["smallest"] is not None:
                if assigned["smallest"] < minimum_number:
                    raise ValueError(
                        "The new minimum would exclude an already assigned number."
                    )

                if assigned["largest"] > maximum_number:
                    raise ValueError(
                        "The new maximum would exclude an already assigned number."
                    )

            cur.execute(
                """
                INSERT INTO lottery_settings (
                    setting_key,
                    setting_value
                )
                VALUES ('minimum_number', %s)
                ON CONFLICT (setting_key)
                DO UPDATE SET setting_value = EXCLUDED.setting_value
                """,
                (str(minimum_number),),
            )

            cur.execute(
                """
                INSERT INTO lottery_settings (
                    setting_key,
                    setting_value
                )
                VALUES ('maximum_number', %s)
                ON CONFLICT (setting_key)
                DO UPDATE SET setting_value = EXCLUDED.setting_value
                """,
                (str(maximum_number),),
            )

            cur.execute(
                """
                INSERT INTO audit_log (
                    admin_id,
                    action,
                    details
                )
                VALUES (%s, %s, %s)
                """,
                (
                    _admin_id(admin_id) if admin_id is not None else None,
                    "change_lottery_range",
                    f"Range changed to {minimum_number}-{maximum_number}",
                ),
            )

    return True


# ============================================================
# LOTTERY NUMBER FORMATTING AND PARSING
# ============================================================

def normalize_lottery_number(number):
    """
    Converts '001', '01', and '1' to the same integer value.
    """

    text = str(number).strip()

    if not text.isdigit():
        raise ValueError(f"Invalid lottery number: {text}")

    value = int(text)

    if value < 1:
        raise ValueError("Lottery number must be at least 1.")

    return value


def format_lottery_number(number):
    value = normalize_lottery_number(number)
    return f"{value:02d}"


def parse_lottery_input(text):
    """
    Accepts comma-separated or space-separated numbers.

    Examples:
      01, 02, 03
      1 2 3
      001, 2, 03
    """

    if not text:
        raise ValueError("Enter at least one lottery number.")

    parts = re.split(r"[\s,;]+", str(text).strip())

    numbers = []

    for part in parts:
        if not part:
            continue

        numbers.append(normalize_lottery_number(part))

    if not numbers:
        raise ValueError("Enter at least one lottery number.")

    if len(numbers) != len(set(numbers)):
        raise ValueError("You entered a duplicate number.")

    return numbers


# ============================================================
# LOTTERY NUMBER AVAILABILITY
# ============================================================

def get_lottery_number_status(numbers):
    """
    Returns a dictionary with:
      available: list of free numbers
      taken: list of assigned numbers
      invalid: list outside configured range
      numbers: detailed result for each requested number
    """

    minimum, maximum = get_lottery_range()

    normalized = []

    for number in numbers:
        normalized.append(normalize_lottery_number(number))

    if not normalized:
        return {
            "available": [],
            "taken": [],
            "invalid": [],
            "numbers": [],
        }

    rows = _all(
        """
        SELECT lottery_number, receipt_id
        FROM lottery_numbers
        WHERE lottery_number = ANY(%s)
        """,
        (normalized,),
    )

    taken_lookup = {
        row["lottery_number"]: row["receipt_id"]
        for row in rows
    }

    available = []
    taken = []
    invalid = []
    details = []

    for number in normalized:

        if number < minimum or number > maximum:
            status = "INVALID"
            invalid.append(number)
            receipt_id = None

        elif number in taken_lookup:
            status = "TAKEN"
            taken.append(number)
            receipt_id = taken_lookup[number]

        else:
            status = "FREE"
            available.append(number)
            receipt_id = None

        details.append({
            "number": number,
            "formatted": format_lottery_number(number),
            "status": status,
            "receipt_id": receipt_id,
        })

    return {
        "available": available,
        "taken": taken,
        "invalid": invalid,
        "numbers": details,
    }


def check_lottery_numbers(numbers):
    return get_lottery_number_status(numbers)


def get_free_lottery_count():
    minimum, maximum = get_lottery_range()

    result = _one(
        """
        SELECT COUNT(*) AS total
        FROM lottery_numbers
        WHERE lottery_number BETWEEN %s AND %s
        """,
        (minimum, maximum),
    )

    total_range = maximum - minimum + 1
    taken = int(result["total"]) if result else 0

    return max(0, total_range - taken)


# ============================================================
# LOTTERY NUMBER ASSIGNMENT
# ============================================================

def assign_lottery_numbers(
    receipt_id,
    numbers,
    admin_id,
):
    """
    Assigns numbers to an already approved payment.

    This function:
      - Requires an approved payment.
      - Locks lottery assignment operations.
      - Checks the range again inside the lock.
      - Checks availability again inside the lock.
      - Prevents duplicate numbers.
      - Prevents assigning numbers twice to the same payment.
    """

    receipt_id = int(receipt_id)
    admin_id = _admin_id(admin_id)

    if not is_admin(admin_id):
        raise PermissionError("You are not an authorized admin.")

    normalized = [
        normalize_lottery_number(number)
        for number in numbers
    ]

    if not normalized:
        raise ValueError("No lottery numbers were provided.")

    if len(normalized) != len(set(normalized)):
        raise ValueError("Duplicate lottery numbers were entered.")

    with _connection() as conn:
        with conn.cursor() as cur:

            # Serialize assignments and range changes.
            cur.execute(
                "SELECT pg_advisory_xact_lock(%s)",
                (72819461,),
            )

            cur.execute(
                """
                SELECT *
                FROM receipts
                WHERE id = %s
                FOR UPDATE
                """,
                (receipt_id,),
            )

            receipt = cur.fetchone()

            if not receipt:
                raise ValueError("Payment record not found.")

            if receipt["status"] != "approved":
                raise ValueError(
                    "Lottery numbers can only be assigned to approved payments."
                )

            cur.execute(
                """
                SELECT COUNT(*) AS total
                FROM lottery_numbers
                WHERE receipt_id = %s
                """,
                (receipt_id,),
            )

            existing = cur.fetchone()

            if int(existing["total"]) > 0:
                raise ValueError(
                    "This payment already has lottery numbers assigned."
                )

            # Recheck the current range after obtaining the lock.
            cur.execute(
                """
                SELECT setting_key, setting_value
                FROM lottery_settings
                WHERE setting_key IN (
                    'minimum_number',
                    'maximum_number'
                )
                """
            )

            settings = {
                row["setting_key"]: int(row["setting_value"])
                for row in cur.fetchall()
            }

            minimum = settings.get("minimum_number", 1)
            maximum = settings.get("maximum_number", 30000)

            invalid = [
                number
                for number in normalized
                if number < minimum or number > maximum
            ]

            if invalid:
                raise ValueError(
                    "Numbers outside the current lottery range: "
                    + ", ".join(
                        format_lottery_number(number)
                        for number in invalid
                    )
                )

            cur.execute(
                """
                SELECT lottery_number
                FROM lottery_numbers
                WHERE lottery_number = ANY(%s)
                """,
                (normalized,),
            )

            taken = [
                row["lottery_number"]
                for row in cur.fetchall()
            ]

            if taken:
                raise ValueError(
                    "These numbers have already been assigned: "
                    + ", ".join(
                        format_lottery_number(number)
                        for number in taken
                    )
                )

            for number in normalized:
                cur.execute(
                    """
                    INSERT INTO lottery_numbers (
                        receipt_id,
                        lottery_number,
                        assigned_by_admin_id
                    )
                    VALUES (%s, %s, %s)
                    """,
                    (
                        receipt_id,
                        number,
                        admin_id,
                    ),
                )

            cur.execute(
                """
                INSERT INTO audit_log (
                    admin_id,
                    action,
                    receipt_id,
                    details
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    admin_id,
                    "assign_lottery_numbers",
                    receipt_id,
                    ", ".join(
                        format_lottery_number(number)
                        for number in normalized
                    ),
                ),
            )

    return [
        format_lottery_number(number)
        for number in normalized
    ]


# ============================================================
# ASSIGNED NUMBER RETRIEVAL
# ============================================================

def get_lottery_numbers(receipt_id):
    rows = _all(
        """
        SELECT lottery_number
        FROM lottery_numbers
        WHERE receipt_id = %s
        ORDER BY lottery_number
        """,
        (int(receipt_id),),
    )

    return [
        format_lottery_number(row["lottery_number"])
        for row in rows
    ]


def get_lottery_number_details(number):
    number = normalize_lottery_number(number)

    return _one(
        """
        SELECT
            ln.lottery_number,
            ln.receipt_id,
            ln.assigned_by_admin_id,
            ln.assigned_at,
            r.participant_name,
            r.participant_phone,
            r.bank_type,
            r.transaction_reference,
            r.status
        FROM lottery_numbers ln
        JOIN receipts r ON r.id = ln.receipt_id
        WHERE ln.lottery_number = %s
        """,
        (number,),
    )


def get_lottery_stats():
    minimum, maximum = get_lottery_range()

    result = _one(
        """
        SELECT
            COUNT(*) AS assigned,
            COUNT(DISTINCT receipt_id) AS payments
        FROM lottery_numbers
        WHERE lottery_number BETWEEN %s AND %s
        """,
        (minimum, maximum),
    )

    total = maximum - minimum + 1
    assigned = int(result["assigned"]) if result else 0

    return {
        "minimum": minimum,
        "maximum": maximum,
        "total": total,
        "assigned": assigned,
        "free": max(0, total - assigned),
        "payments": int(result["payments"]) if result else 0,
    }


# ============================================================
# PAYMENT REPORTS AND SUMMARIES
# ============================================================

def get_payment_summary():
    rows = _all(
        """
        SELECT
            status,
            COUNT(*) AS total
        FROM receipts
        GROUP BY status
        """
    )

    return {
        row["status"]: int(row["total"])
        for row in rows
    }


def get_total_approved_amount():
    result = _one(
        """
        SELECT COALESCE(SUM(amount_received), 0) AS total
        FROM receipts
        WHERE status = 'approved'
        """
    )

    return Decimal(str(result["total"] or 0))


def get_all_receipts(limit=1000):
    return _all(
        """
        SELECT *
        FROM receipts
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (int(limit),),
    )
