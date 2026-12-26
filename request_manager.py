
from database import connect


def create_payment_request(
    customer_name,
    expected_amount,
    currency,
    created_by,
    description=""
):
    from decimal import Decimal, InvalidOperation

    try:
        amount = Decimal(str(expected_amount))
        if not amount.is_finite() or amount <= 0:
            return None
    except (InvalidOperation, ValueError):
        return None

    currency = str(currency).upper().strip()

    allowed = ["ETB", "USD", "EUR", "GBP", "KES", "SAR", "AED"]

    if currency not in allowed:
        return None

    with connect() as conn:
        cursor = conn.execute("""
            INSERT INTO payment_requests (
                customer_name,
                expected_amount,
                currency,
                description,
                created_by
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            customer_name.strip(),
            str(amount),
            currency,
            description,
            str(created_by)
        ))

        return cursor.lastrowid


def get_pending_requests():
    with connect() as conn:
        return conn.execute("""
            SELECT *
            FROM payment_requests
            WHERE status = 'pending_receipt'
            ORDER BY id DESC
        """).fetchall()
