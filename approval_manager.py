
import logging

from database import (
    get_receipt,
    approve_payment,
    update_receipt_status,
)

from excel_manager import (
    save_approved_receipt,
    save_complaint,
)


logger = logging.getLogger(__name__)


# =========================================================
# HELPERS
# =========================================================

def _get_receipt_dict(receipt_id):
    row = get_receipt(int(receipt_id))

    if row is None:
        raise ValueError(
            f"Payment #{receipt_id} was not found."
        )

    return dict(row)


def _sync_approved_to_excel(receipt):
    try:
        save_approved_receipt(receipt)
        return True

    except Exception:
        logger.exception(
            "Payment #%s was approved, but Excel update failed.",
            receipt.get("id"),
        )
        return False


def _sync_complaint_to_excel(receipt, reason):
    try:
        save_complaint(receipt, reason)
        return True

    except Exception:
        logger.exception(
            "Payment #%s status was saved, but Excel update failed.",
            receipt.get("id"),
        )
        return False


# =========================================================
# APPROVE PAYMENT
# =========================================================

def approve_receipt(
    receipt_id,
    admin_id,
    bank_type,
    transaction_reference,
    amount_received,
    participant_phone=None,
    participant_name=None,
):
    """
    Approve a pending payment.

    Any registered admin can approve.

    Required:
        bank_type
        transaction_reference
        amount_received

    Optional:
        participant_name
        participant_phone

    Lottery numbers are NOT assigned here.
    They are assigned separately through the bot.
    """

    try:
        receipt_id = int(receipt_id)
        admin_id = str(admin_id).strip()

        bank_type = str(bank_type or "").strip()
        transaction_reference = str(
            transaction_reference or ""
        ).strip()

        participant_name = str(
            participant_name or ""
        ).strip()

        participant_phone = str(
            participant_phone or ""
        ).strip()

        if not admin_id:
            return False, "Administrator ID is required."

        if not bank_type:
            return False, "Bank name is required."

        if not transaction_reference:
            return False, "Transaction reference is required."

        if not amount_received:
            return False, "Payment amount is required."

        result = approve_payment(
            receipt_id=receipt_id,
            admin_id=admin_id,
            bank_type=bank_type,
            transaction_reference=transaction_reference,
            amount_received=amount_received,
            participant_phone=participant_phone or None,
            participant_name=participant_name or None,
        )

        if not result:
            return (
                False,
                "Payment could not be approved. "
                "Check that it is still pending and that "
                "the transaction reference has not been used.",
            )

        receipt = _get_receipt_dict(receipt_id)

        if _sync_approved_to_excel(receipt):
            return (
                True,
                f"Payment #{receipt_id} approved successfully. "
                "Lottery numbers have not been assigned.",
            )

        return (
            True,
            f"Payment #{receipt_id} was approved and saved "
            "in the database, but the Excel report could not "
            "be updated. The spreadsheet needs to be checked.",
        )

    except Exception as error:
        logger.exception(
            "Could not approve payment #%s.",
            receipt_id,
        )

        return (
            False,
            f"An error occurred while approving payment: {error}",
        )


# =========================================================
# SEND PAYMENT TO COMPLAINT
# =========================================================

def send_to_complaint(
    receipt_id,
    admin_id,
    reason,
):
    """
    Move a pending payment to Complaint.

    Any registered admin can perform this action.
    """

    try:
        receipt_id = int(receipt_id)
        admin_id = str(admin_id).strip()
        reason = str(reason or "").strip()

        if not admin_id:
            return False, "Administrator ID is required."

        if len(reason) < 3:
            return False, "A complaint reason is required."

        receipt = _get_receipt_dict(receipt_id)

        if receipt.get("status") != "pending":
            return (
                False,
                f"Payment #{receipt_id} is not awaiting review.",
            )

        updated = update_receipt_status(
            receipt_id=receipt_id,
            status="complaint",
            admin_id=admin_id,
            complaint_reason=reason,
        )

        if not updated:
            return (
                False,
                "The payment could not be moved to complaints. "
                "Another administrator may already have reviewed it.",
            )

        receipt = _get_receipt_dict(receipt_id)

        if _sync_complaint_to_excel(receipt, reason):
            return (
                True,
                f"Payment #{receipt_id} sent to Complaint.",
            )

        return (
            True,
            f"Payment #{receipt_id} was moved to Complaint "
            "in the database, but the Excel report could not "
            "be updated.",
        )

    except Exception as error:
        logger.exception(
            "Could not send payment #%s to complaint.",
            receipt_id,
        )

        return (
            False,
            f"An error occurred while processing the complaint: {error}",
        )


# =========================================================
# REJECT PAYMENT
# =========================================================

def reject_receipt(
    receipt_id,
    admin_id,
    reason,
):
    """
    Reject a pending payment.

    Any registered admin can perform this action.
    """

    try:
        receipt_id = int(receipt_id)
        admin_id = str(admin_id).strip()
        reason = str(reason or "").strip()

        if not admin_id:
            return False, "Administrator ID is required."

        if len(reason) < 3:
            return False, "A rejection reason is required."

        receipt = _get_receipt_dict(receipt_id)

        if receipt.get("status") != "pending":
            return (
                False,
                f"Payment #{receipt_id} is not awaiting review.",
            )

        updated = update_receipt_status(
            receipt_id=receipt_id,
            status="rejected",
            admin_id=admin_id,
            complaint_reason=reason,
        )

        if not updated:
            return (
                False,
                "The payment could not be rejected. "
                "Another administrator may already have reviewed it.",
            )

        receipt = _get_receipt_dict(receipt_id)

        if _sync_complaint_to_excel(receipt, reason):
            return (
                True,
                f"Payment #{receipt_id} rejected.",
            )

        return (
            True,
            f"Payment #{receipt_id} was rejected in the database, "
            "but the Excel report could not be updated.",
        )

    except Exception as error:
        logger.exception(
            "Could not reject payment #%s.",
            receipt_id,
        )

        return (
            False,
            f"An error occurred while rejecting the payment: {error}",
        )
