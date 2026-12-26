"""
Unified storage layer for the Luckyone Web App.

- When DATABASE_URL is set, stores everything in PostgreSQL alongside bot.py
  (reusing `receipts` and `lottery_numbers`, plus a new `telegram_inbox` table).
- When DATABASE_URL is NOT set (e.g., quick local preview), automatically
  uses a local SQLite database at DATA_DIR/luckyone_web.db so the app starts
  with zero external setup.
"""

import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from bank_detector import detect_bank
from config import DATA_DIR
from receipt_parser import parse_receipt

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

USE_POSTGRES = bool(DATABASE_URL)
SQLITE_PATH = Path(DATA_DIR) / "luckyone_web.db"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_lucky_numbers(raw: str) -> List[int]:
    if not raw or not str(raw).strip():
        raise ValueError("Enter at least one lucky number.")
    parts = re.split(r"[\s,;]+", str(raw).strip())
    numbers: List[int] = []
    seen = set()
    for part in parts:
        if not part:
            continue
        if not part.isdigit():
            raise ValueError(f"Invalid lucky number: '{part}'. Use digits only.")
        num = int(part)
        if num < 1:
            raise ValueError("Lucky numbers must be at least 1.")
        if num not in seen:
            seen.add(num)
            numbers.append(num)
    if not numbers:
        raise ValueError("Enter at least one lucky number.")
    return numbers


def format_lucky_number(num: int) -> str:
    return f"{int(num):02d}"


def _serialize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for k, v in dict(row).items():
        if isinstance(v, datetime):
            out[k] = v.isoformat(timespec="seconds")
        elif isinstance(v, Decimal):
            out[k] = float(v)
        else:
            out[k] = v
    return out


# ============================================================
# CONNECTION HELPERS
# ============================================================

@contextmanager
def _pg_conn():
    import psycopg
    from psycopg.rows import dict_row

    conn = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=15)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


@contextmanager
def _sqlite_conn():
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(SQLITE_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def backend_name() -> str:
    return "postgresql" if USE_POSTGRES else "sqlite"


def initialize_store() -> None:
    if USE_POSTGRES:
        import database
        database.initialize_database()
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS telegram_inbox (
                        id BIGSERIAL PRIMARY KEY,
                        telegram_message_id BIGINT,
                        sender_id TEXT,
                        sender_name TEXT,
                        detected_name TEXT,
                        sender_username TEXT,
                        sender_phone TEXT,
                        caption TEXT,
                        receipt_filename TEXT,
                        detected_bank TEXT,
                        detected_reference TEXT,
                        detected_amount NUMERIC(18, 2),
                        status TEXT NOT NULL DEFAULT 'pending',
                        linked_receipt_id BIGINT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
                cur.execute("""
                    ALTER TABLE telegram_inbox
                    ADD COLUMN IF NOT EXISTS detected_name TEXT
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS bank_sms_inbox (
                        id BIGSERIAL PRIMARY KEY,
                        sender TEXT NOT NULL,
                        message TEXT NOT NULL,
                        sent_stamp TEXT,
                        received_stamp TEXT,
                        sim TEXT,
                        payload_hash TEXT NOT NULL UNIQUE,
                        status TEXT NOT NULL DEFAULT 'pending',
                        linked_receipt_id BIGINT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS lottery_rounds (
                        id BIGSERIAL PRIMARY KEY,
                        round_name TEXT NOT NULL UNIQUE,
                        minimum_number INTEGER NOT NULL DEFAULT 1,
                        maximum_number INTEGER NOT NULL DEFAULT 100,
                        ticket_price NUMERIC(18, 2) NOT NULL DEFAULT 100,
                        is_active BOOLEAN NOT NULL DEFAULT FALSE,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS round_numbers (
                        id BIGSERIAL PRIMARY KEY,
                        round_id BIGINT NOT NULL REFERENCES lottery_rounds(id) ON DELETE CASCADE,
                        receipt_id BIGINT NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
                        lottery_number INTEGER NOT NULL,
                        assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        UNIQUE (round_id, lottery_number)
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS web_record_meta (
                        receipt_id BIGINT PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE,
                        source TEXT NOT NULL DEFAULT 'web',
                        recorded_by TEXT,
                        telegram_sender TEXT,
                        telegram_sender_id TEXT,
                        round_id BIGINT,
                        round_name TEXT,
                        sheet_synced BOOLEAN NOT NULL DEFAULT FALSE,
                        sheet_sync_note TEXT
                    )
                """)
                cur.execute("""
                    ALTER TABLE web_record_meta
                    ADD COLUMN IF NOT EXISTS telegram_sender_id TEXT
                """)
                cur.execute("""
                    ALTER TABLE web_record_meta
                    ADD COLUMN IF NOT EXISTS round_id BIGINT
                """)
                cur.execute("""
                    ALTER TABLE web_record_meta
                    ADD COLUMN IF NOT EXISTS round_name TEXT
                """)
                cur.execute("SELECT COUNT(*) AS c FROM lottery_rounds")
                if int((cur.fetchone() or {}).get("c") or 0) == 0:
                    cur.execute(
                        """
                        INSERT INTO lottery_rounds (round_name, minimum_number, maximum_number, ticket_price, is_active)
                        VALUES ('Round 1', 1, 100, 100, TRUE)
                        """
                    )
                cur.execute("""
                    CREATE INDEX IF NOT EXISTS idx_tg_inbox_status
                    ON telegram_inbox(status, created_at DESC)
                """)
                cur.execute("""
                    CREATE INDEX IF NOT EXISTS idx_bank_sms_status
                    ON bank_sms_inbox(status, created_at DESC)
                """)
        logger.info("Web store initialized (PostgreSQL).")
    else:
        with _sqlite_conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS receipts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    receipt_path TEXT,
                    submitted_by_admin_id TEXT,
                    participant_name TEXT,
                    participant_phone TEXT,
                    status TEXT NOT NULL DEFAULT 'approved',
                    bank_type TEXT,
                    transaction_reference TEXT,
                    amount_received REAL,
                    approved_by_admin_id TEXT,
                    approved_at TEXT,
                    complaint_reason TEXT,
                    rejected_reason TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lottery_numbers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
                    lottery_number INTEGER NOT NULL UNIQUE,
                    assigned_by_admin_id TEXT,
                    assigned_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS telegram_inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_message_id INTEGER,
                    sender_id TEXT,
                    sender_name TEXT,
                    detected_name TEXT,
                    sender_username TEXT,
                    sender_phone TEXT,
                    caption TEXT,
                    receipt_filename TEXT,
                    detected_bank TEXT,
                    detected_reference TEXT,
                    detected_amount REAL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    linked_receipt_id INTEGER,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bank_sms_inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT NOT NULL,
                    message TEXT NOT NULL,
                    sent_stamp TEXT,
                    received_stamp TEXT,
                    sim TEXT,
                    payload_hash TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'pending',
                    linked_receipt_id INTEGER,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lottery_rounds (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    round_name TEXT NOT NULL UNIQUE,
                    minimum_number INTEGER NOT NULL DEFAULT 1,
                    maximum_number INTEGER NOT NULL DEFAULT 100,
                    ticket_price REAL NOT NULL DEFAULT 100,
                    is_active INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS round_numbers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    round_id INTEGER NOT NULL REFERENCES lottery_rounds(id) ON DELETE CASCADE,
                    receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
                    lottery_number INTEGER NOT NULL,
                    assigned_at TEXT NOT NULL,
                    UNIQUE (round_id, lottery_number)
                );

                CREATE TABLE IF NOT EXISTS web_record_meta (
                    receipt_id INTEGER PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE,
                    source TEXT NOT NULL DEFAULT 'web',
                    recorded_by TEXT,
                    telegram_sender TEXT,
                    telegram_sender_id TEXT,
                    round_id INTEGER,
                    round_name TEXT,
                    sheet_synced INTEGER NOT NULL DEFAULT 0,
                    sheet_sync_note TEXT
                );

                CREATE TABLE IF NOT EXISTS lottery_settings (
                    setting_key TEXT PRIMARY KEY,
                    setting_value TEXT NOT NULL
                );

                INSERT OR IGNORE INTO lottery_settings (setting_key, setting_value)
                VALUES ('minimum_number', '1'), ('maximum_number', '100'), ('ticket_price', '100'), ('round_number', '1');
            """)
            inbox_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(telegram_inbox)").fetchall()
            }
            if "detected_name" not in inbox_cols:
                conn.execute("ALTER TABLE telegram_inbox ADD COLUMN detected_name TEXT")
            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(web_record_meta)").fetchall()
            }
            for col_name, col_type in (
                ("telegram_sender_id", "TEXT"),
                ("round_id", "INTEGER"),
                ("round_name", "TEXT"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE web_record_meta ADD COLUMN {col_name} {col_type}")

            if int(conn.execute("SELECT COUNT(*) AS c FROM lottery_rounds").fetchone()["c"]) == 0:
                conn.execute(
                    """
                    INSERT INTO lottery_rounds (round_name, minimum_number, maximum_number, ticket_price, is_active, created_at)
                    VALUES ('Round 1', 1, 100, 100, 1, ?)
                    """,
                    (_now_iso(),),
                )
        logger.info("Web store initialized (SQLite fallback at %s).", SQLITE_PATH)


# ============================================================
# MULTI-ROUND LOTTERY CONFIGURATION & AVAILABLE NUMBERS
# ============================================================

def _format_round(row: Dict[str, Any], taken_count: int = 0) -> Dict[str, Any]:
    r = _serialize_row(row)
    min_num = int(r["minimum_number"])
    max_num = int(r["maximum_number"])
    total = max(0, max_num - min_num + 1)
    return {
        "id": int(r["id"]),
        "round_name": str(r["round_name"]),
        "round_number": str(r["round_name"]),  # backwards-compat alias
        "minimum_number": min_num,
        "maximum_number": max_num,
        "total_numbers": total,
        "ticket_price": float(r["ticket_price"]),
        "is_active": bool(r["is_active"]),
        "taken_count": int(taken_count),
        "free_count": max(0, total - int(taken_count)),
        "created_at": r.get("created_at", ""),
    }


def list_rounds() -> List[Dict[str, Any]]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT lr.*, COUNT(rn.id) AS taken_count
                    FROM lottery_rounds lr
                    LEFT JOIN round_numbers rn ON rn.round_id = lr.id
                    GROUP BY lr.id
                    ORDER BY lr.is_active DESC, lr.id DESC
                    """
                )
                return [_format_round(r, int(r.get("taken_count") or 0)) for r in cur.fetchall()]
    else:
        with _sqlite_conn() as conn:
            rows = conn.execute(
                """
                SELECT lr.*, COUNT(rn.id) AS taken_count
                FROM lottery_rounds lr
                LEFT JOIN round_numbers rn ON rn.round_id = lr.id
                GROUP BY lr.id
                ORDER BY lr.is_active DESC, lr.id DESC
                """
            ).fetchall()
            return [_format_round(r, int(r["taken_count"] or 0)) for r in rows]


def get_active_round(round_id: Optional[int] = None) -> Dict[str, Any]:
    rounds = list_rounds()
    if round_id is not None:
        match = next((r for r in rounds if r["id"] == int(round_id)), None)
        if match:
            return match
    active = next((r for r in rounds if r["is_active"]), None)
    if active:
        return active
    if rounds:
        return rounds[0]
    return create_round(round_name="Round 1", minimum_number=1, maximum_number=100, ticket_price=100, is_active=True)


def create_round(
    *,
    round_name: str,
    minimum_number: int,
    maximum_number: int,
    ticket_price: float,
    is_active: bool = True,
) -> Dict[str, Any]:
    name = str(round_name or "").strip()
    if not name:
        raise ValueError("Round name is required (e.g. Round 2).")
    min_num = int(minimum_number)
    max_num = int(maximum_number)
    price = round(float(ticket_price), 2)
    if min_num < 1:
        raise ValueError("Starting number must be at least 1.")
    if max_num < min_num:
        raise ValueError("Ending number must be greater than or equal to starting number.")
    if price < 0:
        raise ValueError("Ticket price cannot be negative.")

    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                if is_active:
                    cur.execute("UPDATE lottery_rounds SET is_active = FALSE")
                cur.execute(
                    """
                    INSERT INTO lottery_rounds (round_name, minimum_number, maximum_number, ticket_price, is_active)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (name, min_num, max_num, Decimal(str(price)), bool(is_active)),
                )
                return _format_round(cur.fetchone(), 0)
    else:
        with _sqlite_conn() as conn:
            if is_active:
                conn.execute("UPDATE lottery_rounds SET is_active = 0")
            try:
                cur = conn.execute(
                    """
                    INSERT INTO lottery_rounds (round_name, minimum_number, maximum_number, ticket_price, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (name, min_num, max_num, price, 1 if is_active else 0, _now_iso()),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"A round named '{name}' already exists.")
            row = conn.execute("SELECT * FROM lottery_rounds WHERE id = ?", (cur.lastrowid,)).fetchone()
            return _format_round(row, 0)


def update_round(
    round_id: int,
    *,
    round_name: Optional[str] = None,
    minimum_number: int,
    maximum_number: int,
    ticket_price: float,
) -> Dict[str, Any]:
    rid = int(round_id)
    min_num = int(minimum_number)
    max_num = int(maximum_number)
    price = round(float(ticket_price), 2)
    if min_num < 1:
        raise ValueError("Starting number must be at least 1.")
    if max_num < min_num:
        raise ValueError("Ending number must be greater than or equal to starting number.")
    if price < 0:
        raise ValueError("Ticket price cannot be negative.")

    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT MIN(lottery_number) AS s, MAX(lottery_number) AS l FROM round_numbers WHERE round_id = %s",
                    (rid,),
                )
                assigned = cur.fetchone() or {}
                if assigned.get("s") is not None:
                    if assigned["s"] < min_num:
                        raise ValueError(f"Cannot raise start above assigned #{assigned['s']}.")
                    if assigned["l"] > max_num:
                        raise ValueError(f"Cannot lower end below assigned #{assigned['l']}.")
                if round_name and str(round_name).strip():
                    cur.execute(
                        """
                        UPDATE lottery_rounds
                        SET round_name = %s, minimum_number = %s, maximum_number = %s, ticket_price = %s
                        WHERE id = %s
                        """,
                        (str(round_name).strip(), min_num, max_num, Decimal(str(price)), rid),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE lottery_rounds
                        SET minimum_number = %s, maximum_number = %s, ticket_price = %s
                        WHERE id = %s
                        """,
                        (min_num, max_num, Decimal(str(price)), rid),
                    )
                if cur.rowcount == 0:
                    raise ValueError("Round not found.")
    else:
        with _sqlite_conn() as conn:
            assigned = conn.execute(
                "SELECT MIN(lottery_number) AS s, MAX(lottery_number) AS l FROM round_numbers WHERE round_id = ?",
                (rid,),
            ).fetchone()
            if assigned and assigned["s"] is not None:
                if assigned["s"] < min_num:
                    raise ValueError(f"Cannot raise start above assigned #{assigned['s']}.")
                if assigned["l"] > max_num:
                    raise ValueError(f"Cannot lower end below assigned #{assigned['l']}.")
            if round_name and str(round_name).strip():
                cur = conn.execute(
                    """
                    UPDATE lottery_rounds
                    SET round_name = ?, minimum_number = ?, maximum_number = ?, ticket_price = ?
                    WHERE id = ?
                    """,
                    (str(round_name).strip(), min_num, max_num, price, rid),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE lottery_rounds
                    SET minimum_number = ?, maximum_number = ?, ticket_price = ?
                    WHERE id = ?
                    """,
                    (min_num, max_num, price, rid),
                )
            if cur.rowcount == 0:
                raise ValueError("Round not found.")

    return get_active_round(rid)


def activate_round(round_id: int) -> Dict[str, Any]:
    rid = int(round_id)
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM lottery_rounds WHERE id = %s", (rid,))
                if not cur.fetchone():
                    raise ValueError("Round not found.")
                cur.execute("UPDATE lottery_rounds SET is_active = FALSE")
                cur.execute("UPDATE lottery_rounds SET is_active = TRUE WHERE id = %s", (rid,))
    else:
        with _sqlite_conn() as conn:
            if not conn.execute("SELECT id FROM lottery_rounds WHERE id = ?", (rid,)).fetchone():
                raise ValueError("Round not found.")
            conn.execute("UPDATE lottery_rounds SET is_active = 0")
            conn.execute("UPDATE lottery_rounds SET is_active = 1 WHERE id = ?", (rid,))
    return get_active_round(rid)


def get_lottery_config(round_id: Optional[int] = None) -> Dict[str, Any]:
    return get_active_round(round_id)


def update_lottery_config(
    *,
    minimum_number: int,
    maximum_number: int,
    ticket_price: float,
    round_number: str = "1",
    round_id: Optional[int] = None,
) -> Dict[str, Any]:
    target = get_active_round(round_id)
    return update_round(
        target["id"],
        round_name=round_number,
        minimum_number=minimum_number,
        maximum_number=maximum_number,
        ticket_price=ticket_price,
    )


def get_taken_lucky_numbers(round_id: Optional[int] = None) -> List[int]:
    target = get_active_round(round_id)
    rid = int(target["id"])
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT lottery_number FROM round_numbers WHERE round_id = %s ORDER BY lottery_number",
                    (rid,),
                )
                return [int(r["lottery_number"]) for r in cur.fetchall()]
    else:
        with _sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT lottery_number FROM round_numbers WHERE round_id = ? ORDER BY lottery_number",
                (rid,),
            ).fetchall()
            return [int(r["lottery_number"]) for r in rows]


# ============================================================
# TELEGRAM INBOX (FROM PERSONAL ACCOUNT LISTENER)
# ============================================================

def create_inbox_item(
    *,
    telegram_message_id: Optional[int] = None,
    sender_id: Optional[str] = None,
    sender_name: Optional[str] = None,
    detected_name: Optional[str] = None,
    sender_username: Optional[str] = None,
    sender_phone: Optional[str] = None,
    caption: Optional[str] = None,
    receipt_filename: Optional[str] = None,
    detected_bank: Optional[str] = None,
    detected_reference: Optional[str] = None,
    detected_amount: Optional[float] = None,
) -> Dict[str, Any]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO telegram_inbox (
                        telegram_message_id, sender_id, sender_name, detected_name, sender_username,
                        sender_phone, caption, receipt_filename,
                        detected_bank, detected_reference, detected_amount, status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending')
                    RETURNING *
                    """,
                    (
                        telegram_message_id,
                        str(sender_id) if sender_id is not None else None,
                        sender_name or "",
                        detected_name or "",
                        sender_username or "",
                        sender_phone or "",
                        caption or "",
                        receipt_filename or "",
                        detected_bank or "",
                        detected_reference or "",
                        detected_amount,
                    ),
                )
                return _serialize_row(cur.fetchone())
    else:
        now = _now_iso()
        with _sqlite_conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO telegram_inbox (
                    telegram_message_id, sender_id, sender_name, detected_name, sender_username,
                    sender_phone, caption, receipt_filename,
                    detected_bank, detected_reference, detected_amount, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    telegram_message_id,
                    str(sender_id) if sender_id is not None else None,
                    sender_name or "",
                    detected_name or "",
                    sender_username or "",
                    sender_phone or "",
                    caption or "",
                    receipt_filename or "",
                    detected_bank or "",
                    detected_reference or "",
                    detected_amount,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM telegram_inbox WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return _serialize_row(row)


def list_inbox_items(status: str = "pending", limit: int = 100) -> List[Dict[str, Any]]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                if status == "all":
                    cur.execute(
                        "SELECT * FROM telegram_inbox ORDER BY created_at DESC LIMIT %s",
                        (int(limit),),
                    )
                else:
                    cur.execute(
                        """
                        SELECT * FROM telegram_inbox
                        WHERE status = %s
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (status, int(limit)),
                    )
                return [_serialize_row(r) for r in cur.fetchall()]
    else:
        with _sqlite_conn() as conn:
            if status == "all":
                rows = conn.execute(
                    "SELECT * FROM telegram_inbox ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM telegram_inbox
                    WHERE status = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (status, int(limit)),
                ).fetchall()
            return [_serialize_row(r) for r in rows]


def get_inbox_item(inbox_id: int) -> Optional[Dict[str, Any]]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM telegram_inbox WHERE id = %s",
                    (int(inbox_id),),
                )
                row = cur.fetchone()
                return _serialize_row(row) if row else None
    else:
        with _sqlite_conn() as conn:
            row = conn.execute(
                "SELECT * FROM telegram_inbox WHERE id = ?",
                (int(inbox_id),),
            ).fetchone()
            return _serialize_row(row) if row else None


def update_inbox_status(
    inbox_id: int,
    status: str,
    linked_receipt_id: Optional[int] = None,
) -> bool:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE telegram_inbox
                    SET status = %s, linked_receipt_id = COALESCE(%s, linked_receipt_id)
                    WHERE id = %s
                    """,
                    (status, linked_receipt_id, int(inbox_id)),
                )
                return cur.rowcount > 0
    else:
        with _sqlite_conn() as conn:
            cur = conn.execute(
                """
                UPDATE telegram_inbox
                SET status = ?, linked_receipt_id = COALESCE(?, linked_receipt_id)
                WHERE id = ?
                """,
                (status, linked_receipt_id, int(inbox_id)),
            )
            return cur.rowcount > 0


# ============================================================
# BANK SMS INBOX (FROM AUTHENTICATED SMS WEBHOOK)
# ============================================================

def create_bank_sms_item(
    *,
    sender: str,
    message: str,
    sent_stamp: Optional[str],
    received_stamp: Optional[str],
    sim: Optional[str],
    payload_hash: str,
) -> Tuple[Dict[str, Any], bool]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO bank_sms_inbox (
                        sender, message, sent_stamp, received_stamp, sim, payload_hash
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (payload_hash) DO NOTHING
                    RETURNING *
                    """,
                    (sender, message, sent_stamp, received_stamp, sim, payload_hash),
                )
                row = cur.fetchone()
                created = row is not None
                if row is None:
                    cur.execute(
                        "SELECT * FROM bank_sms_inbox WHERE payload_hash = %s",
                        (payload_hash,),
                    )
                    row = cur.fetchone()
                return _serialize_row(row), created
    else:
        with _sqlite_conn() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO bank_sms_inbox (
                    sender, message, sent_stamp, received_stamp, sim,
                    payload_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sender,
                    message,
                    sent_stamp,
                    received_stamp,
                    sim,
                    payload_hash,
                    _now_iso(),
                ),
            )
            created = cur.rowcount > 0
            row = conn.execute(
                "SELECT * FROM bank_sms_inbox WHERE payload_hash = ?",
                (payload_hash,),
            ).fetchone()
            return _serialize_row(row), created


def _bank_sms_reference_options(message: str) -> List[Dict[str, str]]:
    options: List[Dict[str, str]] = []
    explicit_match = re.search(
        r"\b(?:ref(?:erence)?(?:\s*(?:no\.?|number|id))?|transaction\s*(?:id|no\.?|number|reference))"
        r"\s*[:#-]?\s*([A-Z0-9][A-Z0-9/-]{3,})\b",
        message,
        re.IGNORECASE,
    )
    if explicit_match:
        options.append({"label": "Transaction reference", "value": explicit_match.group(1)})

    url_match = re.search(r"https?://[^\s]+", message, re.IGNORECASE)
    if url_match:
        path = urlsplit(url_match.group(0).rstrip(".,;:!?)]}")).path.rstrip("/")
        link_code = path.rsplit("/", 1)[-1]
        if link_code and all(option["value"] != link_code for option in options):
            options.append({"label": "Receipt-link code", "value": link_code})

    from auto_match import parse_bank_sms  # local import: avoids a cycle
    info = parse_bank_sms(message)
    if info and all(option["value"] != info["reference"] for option in options):
        options.insert(0, {"label": "Bank reference", "value": info["reference"]})

    if all(option["value"] != message for option in options):
        options.append({"label": "Full SMS text", "value": message})
    return options


def list_available_bank_sms_items(
    search: str = "",
    limit: int = 20,
    amount: Optional[float] = None,
) -> List[Dict[str, Any]]:
    search_term = str(search or "").strip().lower()
    bounded_limit = min(max(int(limit), 1), 50)
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, sender, message, sent_stamp, received_stamp, sim, created_at
                    FROM bank_sms_inbox
                    WHERE status = 'pending' AND linked_receipt_id IS NULL
                      AND (%s = '' OR LOWER(sender) LIKE %s OR LOWER(message) LIKE %s)
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (search_term, f"%{search_term}%", f"%{search_term}%", bounded_limit),
                )
                items = [_serialize_row(row) for row in cur.fetchall()]
    else:
        with _sqlite_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, sender, message, sent_stamp, received_stamp, sim, created_at
                FROM bank_sms_inbox
                WHERE status = 'pending' AND linked_receipt_id IS NULL
                  AND (? = '' OR LOWER(sender) LIKE ? OR LOWER(message) LIKE ?)
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (search_term, f"%{search_term}%", f"%{search_term}%", bounded_limit),
            ).fetchall()
            items = [_serialize_row(row) for row in rows]

    for item in items:
        item["reference_options"] = _bank_sms_reference_options(item["message"])
        parsed = parse_receipt(item["message"])
        bank, category = detect_bank(f"{item['sender']} {item['message']}")
        item["detected_bank"] = bank if category == "identified" else ""
        sms_amount = parsed.get("amount")
        item["detected_amount"] = float(sms_amount) if sms_amount is not None else None
        item["detected_name"] = parsed.get("sender_name") or ""
        item["amount_matches"] = (
            amount is not None
            and sms_amount is not None
            and round(float(amount), 2) == round(float(sms_amount), 2)
        )

    if amount is not None:
        items.sort(key=lambda item: not item["amount_matches"])

    candidate_refs = {
        option["value"].strip().lower()
        for item in items
        for option in item["reference_options"]
    }
    if not candidate_refs:
        return items
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT LOWER(TRIM(transaction_reference)) AS reference
                    FROM receipts
                    WHERE status = 'approved'
                      AND LOWER(TRIM(transaction_reference)) = ANY(%s)
                    """,
                    (list(candidate_refs),),
                )
                taken_refs = {row["reference"] for row in cur.fetchall()}
    else:
        placeholders = ",".join("?" for _ in candidate_refs)
        with _sqlite_conn() as conn:
            rows = conn.execute(
                f"""
                SELECT LOWER(TRIM(transaction_reference)) AS reference
                FROM receipts
                WHERE status = 'approved'
                  AND LOWER(TRIM(transaction_reference)) IN ({placeholders})
                """,
                tuple(candidate_refs),
            ).fetchall()
            taken_refs = {row["reference"] for row in rows}

    available_items = []
    for item in items:
        item["reference_options"] = [
            option for option in item["reference_options"]
            if option["value"].strip().lower() not in taken_refs
        ]
        if item["reference_options"]:
            available_items.append(item)
    return available_items


def list_bank_sms_items(status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                if status:
                    cur.execute(
                        """
                        SELECT * FROM bank_sms_inbox
                        WHERE status = %s
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (status, int(limit)),
                    )
                else:
                    cur.execute(
                        """
                        SELECT * FROM bank_sms_inbox
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (int(limit),),
                    )
                return [_serialize_row(row) for row in cur.fetchall()]

    with _sqlite_conn() as conn:
        if status:
            rows = conn.execute(
                """
                SELECT * FROM bank_sms_inbox
                WHERE status = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (status, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM bank_sms_inbox
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [_serialize_row(row) for row in rows]


def dismiss_bank_sms_item(sms_id: int) -> bool:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE bank_sms_inbox SET status = 'dismissed' WHERE id = %s",
                    (int(sms_id),),
                )
                return cur.rowcount > 0

    with _sqlite_conn() as conn:
        cur = conn.execute(
            "UPDATE bank_sms_inbox SET status = 'dismissed' WHERE id = ?",
            (int(sms_id),),
        )
        conn.commit()
        return cur.rowcount > 0


# ============================================================
# PARTICIPANT RECORDS (APPROVED PAYMENTS + LUCKY NUMBERS)
# ============================================================

def create_participant_record(
    *,
    participant_name: str,
    participant_phone: str,
    bank_type: str,
    transaction_reference: str,
    amount_received: float,
    lucky_numbers_raw: str,
    recorded_by: str = "staff",
    source: str = "web",
    inbox_id: Optional[int] = None,
    round_id: Optional[int] = None,
    bank_sms_id: Optional[int] = None,
) -> Dict[str, Any]:
    name = str(participant_name or "").strip()
    phone = str(participant_phone or "").strip()
    bank = str(bank_type or "Other Banks").strip()
    ref = str(transaction_reference or "").strip()

    if not phone:
        raise ValueError("Phone number is required.")
    if not ref:
        raise ValueError("Transaction reference number is required.")

    try:
        amount = round(float(amount_received), 2)
    except (TypeError, ValueError):
        raise ValueError("Paid amount must be a valid number.")
    if amount <= 0:
        raise ValueError("Paid amount must be greater than 0.")

    # A known CBE payment decides its own amount and SMS, whatever the form says
    import cbe_receipt
    paid = cbe_receipt.lookup(ref)
    if paid:
        ref, amount, bank_sms_id = paid["ft"], round(float(paid["amount"]), 2), paid["sms_id"]

    lucky_nums = parse_lucky_numbers(lucky_numbers_raw)
    cfg = get_active_round(round_id)
    active_round_id = int(cfg["id"])
    active_round_name = str(cfg["round_name"])
    min_num, max_num = cfg["minimum_number"], cfg["maximum_number"]
    out_of_range = [n for n in lucky_nums if n < min_num or n > max_num]
    if out_of_range:
        raise ValueError(
            f"Number out of range for {active_round_name} ({min_num}–{max_num}): "
            + ", ".join(str(n) for n in out_of_range)
        )

    receipt_path = None
    telegram_sender = ""
    telegram_sender_id = ""
    if inbox_id is not None:
        inbox = get_inbox_item(int(inbox_id))
        if inbox:
            receipt_path = inbox.get("receipt_filename") or None
            sender_parts = [inbox.get("sender_name") or ""]
            if inbox.get("sender_username"):
                sender_parts.append(f"@{inbox['sender_username']}")
            telegram_sender = " ".join(p for p in sender_parts if p).strip()
            raw_sid = str(inbox.get("sender_id") or "")
            if raw_sid.lstrip("-").isdigit():
                telegram_sender_id = raw_sid
            if source == "web":
                source = "telegram_personal"

    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                # Duplicate transaction ref check
                cur.execute(
                    """
                    SELECT id, participant_name
                    FROM receipts
                    WHERE LOWER(TRIM(transaction_reference)) = LOWER(%s)
                      AND status = 'approved'
                    LIMIT 1
                    """,
                    (ref,),
                )
                dup_ref = cur.fetchone()
                if dup_ref:
                    raise ValueError(
                        f"Duplicate transaction reference '{ref}' "
                        f"(already recorded for {dup_ref['participant_name'] or 'ID #' + str(dup_ref['id'])})."
                    )

                if bank_sms_id is not None:
                    cur.execute(
                        """
                        SELECT message FROM bank_sms_inbox
                        WHERE id = %s AND status = 'pending' AND linked_receipt_id IS NULL
                        FOR UPDATE
                        """,
                        (int(bank_sms_id),),
                    )
                    bank_sms = cur.fetchone()
                    if not bank_sms:
                        raise ValueError("The selected bank SMS has already been used or is unavailable.")
                    allowed_refs = {
                        option["value"].strip()
                        for option in _bank_sms_reference_options(bank_sms["message"])
                    }
                    if ref not in allowed_refs:
                        raise ValueError("Choose a reference shown for the selected bank SMS.")

                # Duplicate lucky number check WITHIN THIS ROUND
                cur.execute(
                    """
                    SELECT lottery_number
                    FROM round_numbers
                    WHERE round_id = %s AND lottery_number = ANY(%s)
                    """,
                    (active_round_id, lucky_nums),
                )
                taken = [format_lucky_number(r["lottery_number"]) for r in cur.fetchall()]
                if taken:
                    raise ValueError(
                        f"Already taken in {active_round_name}: {', '.join(taken)}"
                    )

                cur.execute(
                    """
                    INSERT INTO receipts (
                        receipt_path, submitted_by_admin_id,
                        participant_name, participant_phone,
                        status, bank_type, transaction_reference,
                        amount_received, approved_by_admin_id, approved_at
                    )
                    VALUES (%s, %s, %s, %s, 'approved', %s, %s, %s, %s, NOW())
                    RETURNING *
                    """,
                    (
                        receipt_path,
                        recorded_by,
                        name,
                        phone,
                        bank,
                        ref,
                        Decimal(str(amount)),
                        recorded_by,
                    ),
                )
                receipt = _serialize_row(cur.fetchone())
                receipt_id = int(receipt["id"])

                for num in lucky_nums:
                    cur.execute(
                        """
                        INSERT INTO round_numbers (round_id, receipt_id, lottery_number)
                        VALUES (%s, %s, %s)
                        """,
                        (active_round_id, receipt_id, num),
                    )

                cur.execute(
                    """
                    INSERT INTO web_record_meta (receipt_id, source, recorded_by, telegram_sender, telegram_sender_id, round_id, round_name, sheet_synced)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, FALSE)
                    """,
                    (receipt_id, source, recorded_by, telegram_sender, telegram_sender_id, active_round_id, active_round_name),
                )

                if inbox_id is not None:
                    cur.execute(
                        """
                        UPDATE telegram_inbox
                        SET status = 'recorded', linked_receipt_id = %s
                        WHERE id = %s
                        """,
                        (receipt_id, int(inbox_id)),
                    )

                if bank_sms_id is not None:
                    cur.execute(
                        """
                        UPDATE bank_sms_inbox
                        SET status = 'recorded', linked_receipt_id = %s
                        WHERE id = %s AND status = 'pending' AND linked_receipt_id IS NULL
                        """,
                        (receipt_id, int(bank_sms_id)),
                    )
                    if cur.rowcount != 1:
                        raise ValueError("The selected bank SMS has already been used or is unavailable.")

                receipt["lucky_numbers"] = [format_lucky_number(n) for n in lucky_nums]
                receipt["recorded_by"] = recorded_by
                receipt["source"] = source
                receipt["telegram_sender"] = telegram_sender
                receipt["telegram_sender_id"] = telegram_sender_id
                receipt["round_id"] = active_round_id
                receipt["round_name"] = active_round_name
                receipt["sheet_synced"] = False
                receipt["sheet_sync_note"] = ""
                return receipt
    else:
        now = _now_iso()
        with _sqlite_conn() as conn:
            dup_ref = conn.execute(
                """
                SELECT id, participant_name
                FROM receipts
                WHERE LOWER(TRIM(transaction_reference)) = LOWER(?)
                  AND status = 'approved'
                LIMIT 1
                """,
                (ref,),
            ).fetchone()
            if dup_ref:
                raise ValueError(
                    f"Duplicate transaction reference '{ref}' "
                    f"(already recorded for {dup_ref['participant_name'] or 'ID #' + str(dup_ref['id'])})."
                )

            if bank_sms_id is not None:
                bank_sms = conn.execute(
                    """
                    SELECT message FROM bank_sms_inbox
                    WHERE id = ? AND status = 'pending' AND linked_receipt_id IS NULL
                    """,
                    (int(bank_sms_id),),
                ).fetchone()
                if not bank_sms:
                    raise ValueError("The selected bank SMS has already been used or is unavailable.")
                allowed_refs = {
                    option["value"].strip()
                    for option in _bank_sms_reference_options(bank_sms["message"])
                }
                if ref not in allowed_refs:
                    raise ValueError("Choose a reference shown for the selected bank SMS.")

            placeholders = ",".join("?" for _ in lucky_nums)
            taken_rows = conn.execute(
                f"SELECT lottery_number FROM round_numbers WHERE round_id = ? AND lottery_number IN ({placeholders})",
                (active_round_id, *lucky_nums),
            ).fetchall()
            if taken_rows:
                taken = [format_lucky_number(r["lottery_number"]) for r in taken_rows]
                raise ValueError(
                    f"Already taken in {active_round_name}: {', '.join(taken)}"
                )

            cur = conn.execute(
                """
                INSERT INTO receipts (
                    receipt_path, submitted_by_admin_id,
                    participant_name, participant_phone,
                    status, bank_type, transaction_reference,
                    amount_received, approved_by_admin_id, approved_at,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'approved', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt_path,
                    recorded_by,
                    name,
                    phone,
                    bank,
                    ref,
                    amount,
                    recorded_by,
                    now,
                    now,
                    now,
                ),
            )
            receipt_id = int(cur.lastrowid)

            for num in lucky_nums:
                conn.execute(
                    """
                    INSERT INTO round_numbers (round_id, receipt_id, lottery_number, assigned_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (active_round_id, receipt_id, num, now),
                )

            conn.execute(
                """
                INSERT INTO web_record_meta (receipt_id, source, recorded_by, telegram_sender, telegram_sender_id, round_id, round_name, sheet_synced)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (receipt_id, source, recorded_by, telegram_sender, telegram_sender_id, active_round_id, active_round_name),
            )

            if inbox_id is not None:
                conn.execute(
                    """
                    UPDATE telegram_inbox
                    SET status = 'recorded', linked_receipt_id = ?
                    WHERE id = ?
                    """,
                    (receipt_id, int(inbox_id)),
                )

            if bank_sms_id is not None:
                cur = conn.execute(
                    """
                    UPDATE bank_sms_inbox
                    SET status = 'recorded', linked_receipt_id = ?
                    WHERE id = ? AND status = 'pending' AND linked_receipt_id IS NULL
                    """,
                    (receipt_id, int(bank_sms_id)),
                )
                if cur.rowcount != 1:
                    raise ValueError("The selected bank SMS has already been used or is unavailable.")

            row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
            receipt = _serialize_row(row)
            receipt["lucky_numbers"] = [format_lucky_number(n) for n in lucky_nums]
            receipt["recorded_by"] = recorded_by
            receipt["source"] = source
            receipt["telegram_sender"] = telegram_sender
            receipt["telegram_sender_id"] = telegram_sender_id
            receipt["round_id"] = active_round_id
            receipt["round_name"] = active_round_name
            receipt["sheet_synced"] = False
            receipt["sheet_sync_note"] = ""
            return receipt


def mark_sheet_sync(receipt_id: int, synced: bool, note: str = "") -> None:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO web_record_meta (receipt_id, sheet_synced, sheet_sync_note)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (receipt_id)
                    DO UPDATE SET sheet_synced = EXCLUDED.sheet_synced,
                                  sheet_sync_note = EXCLUDED.sheet_sync_note
                    """,
                    (int(receipt_id), bool(synced), note or ""),
                )
    else:
        with _sqlite_conn() as conn:
            conn.execute(
                """
                INSERT INTO web_record_meta (receipt_id, sheet_synced, sheet_sync_note)
                VALUES (?, ?, ?)
                ON CONFLICT(receipt_id)
                DO UPDATE SET sheet_synced = excluded.sheet_synced,
                              sheet_sync_note = excluded.sheet_sync_note
                """,
                (int(receipt_id), 1 if synced else 0, note or ""),
            )


def list_participant_records(search: str = "", limit: int = 500) -> List[Dict[str, Any]]:
    search_term = str(search or "").strip().lower()

    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        r.*,
                        COALESCE(m.source, 'bot') AS source,
                        COALESCE(m.recorded_by, r.approved_by_admin_id, 'bot') AS recorded_by,
                        COALESCE(m.telegram_sender, '') AS telegram_sender,
                        COALESCE(m.telegram_sender_id, '') AS telegram_sender_id,
                        m.round_id AS round_id,
                        COALESCE(m.round_name, 'Round 1') AS round_name,
                        COALESCE(m.sheet_synced, FALSE) AS sheet_synced,
                        COALESCE(m.sheet_sync_note, '') AS sheet_sync_note,
                        COALESCE(
                            ARRAY_AGG(rn.lottery_number ORDER BY rn.lottery_number)
                            FILTER (WHERE rn.lottery_number IS NOT NULL),
                            ARRAY[]::INTEGER[]
                        ) AS lucky_nums_raw
                    FROM receipts r
                    LEFT JOIN web_record_meta m ON m.receipt_id = r.id
                    LEFT JOIN round_numbers rn ON rn.receipt_id = r.id
                    WHERE r.status = 'approved'
                    GROUP BY r.id, m.source, m.recorded_by, m.telegram_sender, m.telegram_sender_id, m.round_id, m.round_name, m.sheet_synced, m.sheet_sync_note
                    ORDER BY r.created_at DESC
                    LIMIT %s
                    """,
                    (int(limit),),
                )
                rows = []
                for r in cur.fetchall():
                    item = _serialize_row(r)
                    raw_nums = item.pop("lucky_nums_raw", []) or []
                    item["lucky_numbers"] = [format_lucky_number(n) for n in raw_nums]
                    item["sheet_synced"] = bool(item.get("sheet_synced"))
                    rows.append(item)
    else:
        with _sqlite_conn() as conn:
            base_rows = conn.execute(
                """
                SELECT
                    r.*,
                    COALESCE(m.source, 'web') AS source,
                    COALESCE(m.recorded_by, r.approved_by_admin_id, 'staff') AS recorded_by,
                    COALESCE(m.telegram_sender, '') AS telegram_sender,
                    COALESCE(m.telegram_sender_id, '') AS telegram_sender_id,
                    m.round_id AS round_id,
                    COALESCE(m.round_name, 'Round 1') AS round_name,
                    COALESCE(m.sheet_synced, 0) AS sheet_synced,
                    COALESCE(m.sheet_sync_note, '') AS sheet_sync_note
                FROM receipts r
                LEFT JOIN web_record_meta m ON m.receipt_id = r.id
                WHERE r.status = 'approved'
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()

            rows = []
            for br in base_rows:
                item = _serialize_row(br)
                num_rows = conn.execute(
                    "SELECT lottery_number FROM round_numbers WHERE receipt_id = ? ORDER BY lottery_number",
                    (item["id"],),
                ).fetchall()
                item["lucky_numbers"] = [format_lucky_number(nr["lottery_number"]) for nr in num_rows]
                item["sheet_synced"] = bool(item.get("sheet_synced"))
                rows.append(item)

    if search_term:
        filtered = []
        for item in rows:
            haystack = " ".join([
                str(item.get("participant_name") or ""),
                str(item.get("participant_phone") or ""),
                str(item.get("transaction_reference") or ""),
                str(item.get("bank_type") or ""),
                " ".join(item.get("lucky_numbers") or []),
            ]).lower()
            if search_term in haystack:
                filtered.append(item)
        return filtered

    return rows


def delete_participant_record(receipt_id: int) -> bool:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM receipts WHERE id = %s", (int(receipt_id),))
                return cur.rowcount > 0
    else:
        with _sqlite_conn() as conn:
            cur = conn.execute("DELETE FROM receipts WHERE id = ?", (int(receipt_id),))
            return cur.rowcount > 0


def get_dashboard_stats() -> Dict[str, Any]:
    if USE_POSTGRES:
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        COUNT(*) AS total_participants,
                        COALESCE(SUM(amount_received), 0) AS total_amount
                    FROM receipts
                    WHERE status = 'approved'
                    """
                )
                totals = cur.fetchone() or {}

                cur.execute("SELECT COUNT(*) AS total_numbers FROM round_numbers")
                nums = cur.fetchone() or {}

                cur.execute(
                    "SELECT COUNT(*) AS pending_inbox FROM telegram_inbox WHERE status = 'pending'"
                )
                inbox = cur.fetchone() or {}

                cur.execute(
                    """
                    SELECT
                        COALESCE(bank_type, 'Other Banks') AS bank_type,
                        COUNT(*) AS count,
                        COALESCE(SUM(amount_received), 0) AS total_amount
                    FROM receipts
                    WHERE status = 'approved'
                    GROUP BY bank_type
                    ORDER BY total_amount DESC
                    """
                )
                by_bank = [_serialize_row(r) for r in cur.fetchall()]
    else:
        with _sqlite_conn() as conn:
            totals = dict(conn.execute(
                """
                SELECT
                    COUNT(*) AS total_participants,
                    COALESCE(SUM(amount_received), 0) AS total_amount
                FROM receipts
                WHERE status = 'approved'
                """
            ).fetchone())

            nums = dict(conn.execute(
                "SELECT COUNT(*) AS total_numbers FROM round_numbers"
            ).fetchone())

            inbox = dict(conn.execute(
                "SELECT COUNT(*) AS pending_inbox FROM telegram_inbox WHERE status = 'pending'"
            ).fetchone())

            by_bank = [
                _serialize_row(r)
                for r in conn.execute(
                    """
                    SELECT
                        COALESCE(bank_type, 'Other Banks') AS bank_type,
                        COUNT(*) AS count,
                        COALESCE(SUM(amount_received), 0) AS total_amount
                    FROM receipts
                    WHERE status = 'approved'
                    GROUP BY bank_type
                    ORDER BY total_amount DESC
                    """
                ).fetchall()
            ]

    return {
        "total_participants": int(totals.get("total_participants") or 0),
        "total_amount": float(totals.get("total_amount") or 0.0),
        "total_lucky_numbers": int(nums.get("total_numbers") or 0),
        "pending_receipts": int(inbox.get("pending_inbox") or 0),
        "by_bank": by_bank,
        "database_backend": backend_name(),
    }
