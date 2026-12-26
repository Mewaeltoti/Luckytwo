
from decimal import Decimal, InvalidOperation


def verify_payment(expected_amount, receipt_amount,
                   expected_currency, receipt_currency):

    try:
        expected = Decimal(str(expected_amount))
        received = Decimal(str(receipt_amount))
    except (InvalidOperation, ValueError):
        return {
            "status": "complaint",
            "message": "Amount could not be read correctly."
        }

    expected_currency = str(expected_currency).upper().strip()
    receipt_currency = str(receipt_currency).upper().strip()

    if expected_currency != receipt_currency:
        return {
            "status": "complaint",
            "message": "Currency does not match."
        }

    if received < expected:
        return {
            "status": "complaint",
            "message": "Underpayment detected."
        }

    if received > expected:
        return {
            "status": "pending_review",
            "message": "Overpayment detected. Admin approval required."
        }

    return {
        "status": "pending_review",
        "message": "Amount matches. Admin approval required."
    }
