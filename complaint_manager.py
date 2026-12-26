
from database import connect
from excel_manager import save_complaint


def send_to_complaint(receipt_id, admin_id, reason):
    with connect() as conn:
        receipt = conn.execute("""
            SELECT r.*, p.customer_name
            FROM receipts r
            JOIN payment_requests p ON p.id = r.request_id
            WHERE r.id = ?
        """, (receipt_id,)).fetchone()

        if not receipt:
            return False

        if receipt["decision"] in ("approved", "rejected"):
            return False

        conn.execute("""
            UPDATE receipts
            SET decision = 'complaint'
            WHERE id = ?
        """, (receipt_id,))

        conn.execute("""
            UPDATE payment_requests
            SET status = 'complaint'
            WHERE id = ?
        """, (receipt["request_id"],))

        conn.execute("""
            INSERT INTO audit_log (admin_id, action, details)
            VALUES (?, 'send_to_complaint', ?)
        """, (str(admin_id), f"Receipt {receipt_id}: {reason}"))

        complaint_data = dict(receipt)

    complaint_data["customer"] = complaint_data.pop("customer_name")
    complaint_data["approved_by"] = str(admin_id)

    save_complaint(complaint_data)
    return True
