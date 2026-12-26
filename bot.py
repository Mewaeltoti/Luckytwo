
import logging
import re
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path


from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from config import BOT_TOKEN, OWNER_TELEGRAM_ID, RECEIPTS_DIR

from database import (
    initialize_database,
    add_owner,
    is_admin,
    is_owner,
    add_staff,
    remove_staff,
    list_staff,
    create_receipt,
    get_receipt,
    get_pending_receipts,
    get_unassigned_approved_receipts,
    get_complaints,
    get_lottery_number_status,
    get_lottery_stats,
    get_lottery_range,
    set_lottery_range,
    assign_lottery_numbers,
    format_lottery_number,
)

from approval_manager import (
    approve_receipt,
    send_to_complaint,
    reject_receipt,
)

from excel_manager import (
    initialize_workbook,
    get_excel_path,
)


# =========================================================
# CONFIGURATION
# =========================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)

RECEIPTS_DIR = Path(RECEIPTS_DIR)
RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)


# Telegram destination groups. These IDs are the supplied group IDs with
# Telegram's required -100 supergroup prefix.
BANK_GROUPS = {
    "telebirr": -1006055995934,
    "cbe": -1005851577742,
    "awash": -1005724867115,
    "other": -1005976373233,
}
COMPLAINT_GROUP_ID = -1006089664532


def get_bank_group_id(bank_name):
    """Return the destination group for a bank name stored with a payment."""
    normalized = re.sub(r"[^a-z0-9]", "", str(bank_name or "").lower())

    if "telebirr" in normalized:
        return BANK_GROUPS["telebirr"]
    if normalized == "cbe" or "commercialbankofethiopia" in normalized:
        return BANK_GROUPS["cbe"]
    if "awash" in normalized:
        return BANK_GROUPS["awash"]
    # "Other Banks" and any unrecognized provider are routed to Other Banks.
    return BANK_GROUPS["other"]


def payment_notification_text(receipt, receipt_id, numbers=None, heading=""):
    bank = get_value(receipt, "bank_type",
                     get_value(receipt, "bank", "Not recorded"))
    reference = get_value(receipt, "transaction_reference",
                          get_value(receipt, "reference", "Not recorded"))
    amount = get_value(receipt, "amount_received",
                       get_value(receipt, "amount", "Not recorded"))
    name = get_value(receipt, "participant_name", "")
    phone = get_value(receipt, "participant_phone", "")
    admin_id = get_value(receipt, "approved_by_admin_id",
                          get_value(receipt, "reviewed_by_admin_id", "Not recorded"))

    lines = [
        heading or "🎟️ COMPLETED LOTTERY PAYMENT",
        "",
        f"Payment ID: #{receipt_id}",
        f"Bank: {bank}",
        f"Transaction reference: {reference}",
        f"Amount: {amount}",
    ]
    if name:
        lines.append(f"Participant: {name}")
    if phone:
        lines.append(f"Phone: {phone}")
    if numbers:
        lines.extend(["", f"Lucky Numbers: {', '.join(numbers)}"])
    lines.extend(["", f"Processed by admin: {admin_id}"])
    return "\n".join(lines)


async def send_group_notice(context, chat_id, receipt, receipt_id, caption):
    """Send the stored receipt image with details, or text if image is unavailable."""
    receipt_path = get_value(receipt, "receipt_path", "")
    if receipt_path and Path(receipt_path).is_file():
        with open(receipt_path, "rb") as image_file:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=image_file,
                caption=caption[:1024],
            )
    else:
        await context.bot.send_message(chat_id=chat_id, text=caption)


# =========================================================
# GENERAL HELPERS
# =========================================================

def user_is_admin(user_id):
    return is_admin(str(user_id))


def get_value(row, key, default=""):
    if row is None:
        return default

    try:
        value = row[key]
        return default if value is None else value
    except (KeyError, IndexError, TypeError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def approval_result(result):
    """
    approval_manager returns (success, message).
    This helper also safely handles a plain Boolean result.
    """
    if isinstance(result, tuple):
        return bool(result[0]), str(result[1])

    return bool(result), ""


def menu_keyboard(user_id):
    rows = [
        ["📥 Pending receipts", "⚠️ Complaints"],
        ["🔢 Check lottery numbers", "📊 Lottery status"],
        ["🎟️ Assign lottery numbers"],
        ["📄 Excel report"],
        ["📋 Menu"],
    ]

    if is_owner(user_id):
        rows.insert(3, ["⚙️ Lottery settings", "👥 Staff management"])

    return ReplyKeyboardMarkup(
        rows,
        resize_keyboard=True,
        is_persistent=True,
    )


def inline_main_menu(user_id):
    keyboard = [
        [
            InlineKeyboardButton(
                "📥 Pending receipts",
                callback_data="pending",
            ),
            InlineKeyboardButton(
                "⚠️ Complaints",
                callback_data="complaints",
            ),
        ],
        [
            InlineKeyboardButton(
                "🔢 Check lottery numbers",
                callback_data="check_numbers",
            ),
            InlineKeyboardButton(
                "📊 Lottery status",
                callback_data="lottery_stats",
            ),
        ],
        [
            InlineKeyboardButton(
                "🎟️ Assign lottery numbers",
                callback_data="unassigned",
            ),
        ],
        [
            InlineKeyboardButton(
                "📄 Excel report",
                callback_data="excel_report",
            ),
        ],
    ]

    if is_owner(user_id):
        keyboard.append([
            InlineKeyboardButton(
                "⚙️ Lottery settings",
                callback_data="lottery_settings",
            ),
            InlineKeyboardButton(
                "👥 Staff management",
                callback_data="staff_menu",
            ),
        ])

    return InlineKeyboardMarkup(keyboard)


async def show_main_menu(update, context):
    user_id = update.effective_user.id

    message = (
        "🎟️ LOTTERY PAYMENT ADMIN PANEL\n\n"
        "Choose an action using the menu."
    )

    if update.callback_query:
        await update.callback_query.edit_message_text(
            message,
            reply_markup=inline_main_menu(user_id),
        )
        await update.effective_chat.send_message(
            "📋 Admin menu:",
            reply_markup=menu_keyboard(user_id),
        )
    else:
        await update.effective_message.reply_text(
            message,
            reply_markup=menu_keyboard(user_id),
        )
        await update.effective_chat.send_message(
            "Choose an action:",
            reply_markup=inline_main_menu(user_id),
        )


# =========================================================
# START
# =========================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if str(user_id) == str(OWNER_TELEGRAM_ID):
        add_owner(str(user_id))

    if not user_is_admin(user_id):
        await update.message.reply_text(
            "⛔ You are not registered as an administrator."
        )
        return

    context.user_data.clear()
    await show_main_menu(update, context)


# =========================================================
# RECEIPT IMAGE UPLOAD
# =========================================================

async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await update.message.reply_text(
            "⛔ Only registered administrators can submit receipts."
        )
        return

    photo = None
    extension = ".jpg"

    if update.message.photo:
        photo = update.message.photo[-1]

    elif update.message.document:
        document = update.message.document

        if document.mime_type not in (
            "image/jpeg",
            "image/png",
        ):
            await update.message.reply_text(
                "Please send a receipt as a photo or PNG/JPEG image."
            )
            return

        photo = document
        extension = (
            Path(document.file_name or "receipt.jpg").suffix.lower()
            or ".jpg"
        )

        if extension not in (".jpg", ".jpeg", ".png"):
            extension = ".jpg"

    if not photo:
        return

    filename = f"{uuid.uuid4().hex}{extension}"
    file_path = RECEIPTS_DIR / filename

    try:
        telegram_file = await context.bot.get_file(photo.file_id)
        await telegram_file.download_to_drive(
            custom_path=str(file_path)
        )
    except Exception:
        logger.exception("Could not download receipt image")
        await update.message.reply_text(
            "❌ Could not save the receipt image. Please try again."
        )
        return

    old_path = context.user_data.get("draft_receipt_path")

    if old_path:
        try:
            Path(old_path).unlink(missing_ok=True)
        except Exception:
            logger.warning("Could not remove old draft image")

    context.user_data.clear()
    context.user_data["draft_receipt_path"] = str(file_path)
    context.user_data["draft_submitted_by"] = user_id

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ Enter payment details",
                callback_data="upload_approve",
            )
        ],
        [
            InlineKeyboardButton(
                "⚠️ Send to complaints",
                callback_data="upload_complaint",
            )
        ],
    ])

    await update.message.reply_text(
        "📸 Receipt image received.\n\n"
        "No payment record has been created yet.\n\n"
        "First verify the actual bank credit using your bank "
        "account or bank SMS. The receipt image alone is not "
        "proof that money was received.\n\n"
        "When verified, press Enter payment details.",
        reply_markup=keyboard,
    )


async def upload_approve(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    path = context.user_data.get("draft_receipt_path")

    if not path or not Path(path).exists():
        await query.edit_message_text(
            "The uploaded receipt is missing. Please send it again."
        )
        return

    context.user_data["awaiting_approval_details"] = True

    await query.edit_message_text(
        "✅ Enter payment details in ONE message.\n\n"
        "Use exactly five comma-separated fields:\n\n"
        "Bank, Reference, Amount, Name, Phone\n\n"
        "Example:\n"
        "Telebirr, TXN123456, 500, Abebe, 0912345678\n\n"
        "If the name or phone is unavailable, enter -.\n\n"
        "Lottery numbers are NOT entered here. "
        "They will be assigned separately after payment approval."
    )


async def begin_upload_complaint(update, context):
    """Route a receipt declined at the first screen into the complaint flow."""
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id
    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    path = context.user_data.get("draft_receipt_path")
    if not path or not Path(path).is_file():
        await query.edit_message_text(
            "The receipt image is missing. Please upload it again."
        )
        context.user_data.clear()
        return

    context.user_data["awaiting_upload_complaint_reason"] = True
    context.user_data["draft_complaint_admin_id"] = str(user_id)

    await query.edit_message_text(
        "⚠️ SEND RECEIPT TO COMPLAINTS\n\n"
        "Please enter the reason this receipt is being sent to the "
        "Complaints group.\n\n"
        "After you send the reason, the bot will save a complaint record "
        "and forward the original receipt image with the reason."
    )


async def save_upload_complaint_reason(update, context):
    """Create a complaint record and forward the original draft receipt."""
    reason = (update.message.text or "").strip()
    path = context.user_data.get("draft_receipt_path")
    admin_id = context.user_data.get(
        "draft_complaint_admin_id",
        str(update.effective_user.id),
    )

    if not path or not Path(path).is_file():
        await update.message.reply_text(
            "The receipt image is missing. Please upload it again."
        )
        context.user_data.clear()
        return

    if len(reason) < 3:
        await update.message.reply_text(
            "Please provide a more detailed complaint reason."
        )
        return

    receipt_id = None
    try:
        created_receipt = create_receipt(
            submitted_by_admin_id=str(admin_id),
            receipt_path=str(path),
        )
        receipt_id = get_value(created_receipt, "id", created_receipt)
        if not receipt_id:
            raise RuntimeError("Database did not return a receipt ID.")
        receipt_id = int(receipt_id)

        result = send_to_complaint(
            receipt_id=receipt_id,
            admin_id=str(admin_id),
            reason=reason,
        )
        success, message = approval_result(result)
        if not success:
            raise RuntimeError(
                message or "Could not save the complaint record."
            )

    except Exception as error:
        logger.exception("Could not save initial-upload complaint")
        await update.message.reply_text(
            "❌ The complaint could not be saved. Your receipt image is "
            "still kept in this session. Please try sending the reason again.\n\n"
            f"Details: {error}"
        )
        return

    caption = (
        "⚠️ RECEIPT SENT TO COMPLAINTS\n\n"
        f"Receipt ID: #{receipt_id}\n"
        "Status: Complaint (before payment details were entered)\n"
        "Bank: Not provided\n"
        "Transaction reference: Not provided\n"
        "Amount: Not provided\n\n"
        f"Reason: {reason}\n"
        f"Submitted by admin: {admin_id}"
    )

    try:
        complaint_receipt = get_receipt(receipt_id)
        await send_group_notice(
            context,
            COMPLAINT_GROUP_ID,
            complaint_receipt,
            receipt_id,
            caption,
        )
        await update.message.reply_text(
            f"✅ Complaint #{receipt_id} saved and the original receipt "
            "image and reason were forwarded to the Complaints group."
        )
    except Exception:
        logger.exception(
            "Complaint #%s saved but group forwarding failed",
            receipt_id,
        )
        await update.message.reply_text(
            f"⚠️ Complaint #{receipt_id} was saved, but forwarding to the "
            "Complaints group failed. Check the bot's group permissions "
            "and the complaint group ID."
        )

    context.user_data.clear()


async def upload_cancel(update, context):
    """Discard a draft receipt when the admin cancels payment entry."""
    query = update.callback_query
    await query.answer()

    path = context.user_data.get("draft_receipt_path")
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except Exception:
            logger.warning("Could not delete cancelled receipt image")

    context.user_data.clear()
    await query.edit_message_text(
        "❌ Receipt upload cancelled. No payment record was created."
    )


# =========================================================
# PAYMENT DETAILS PARSER
# =========================================================

def parse_approval_details(text):
    parts = [part.strip() for part in text.split(",")]

    if len(parts) != 5:
        raise ValueError(
            "Enter exactly five comma-separated fields.\n\n"
            "Format:\n"
            "Bank, Reference, Amount, Name, Phone\n\n"
            "Example:\n"
            "Telebirr, TXN123456, 500, Abebe, 0912345678"
        )

    bank, reference, amount_text, name, phone = parts

    if not bank:
        raise ValueError("Bank name is required.")

    if not reference:
        raise ValueError("Transaction reference is required.")

    if not amount_text:
        raise ValueError("Amount is required.")

    if name == "-":
        name = ""

    if phone == "-":
        phone = ""

    try:
        amount = Decimal(
            amount_text.replace(" ", "").replace("_", "")
        )
    except InvalidOperation:
        raise ValueError("Amount must be a valid number.")

    if not amount.is_finite() or amount <= 0:
        raise ValueError("Amount must be greater than zero.")

    return {
        "bank": bank,
        "reference": reference,
        "amount": str(amount),
        "name": name,
        "phone": phone,
    }


# =========================================================
# PAYMENT APPROVAL CONFIRMATION
# =========================================================

async def prepare_new_approval(update, context, details):
    path = context.user_data.get("draft_receipt_path")

    if not path or not Path(path).exists():
        await update.message.reply_text(
            "Your receipt image is missing. Please upload it again."
        )
        context.user_data.clear()
        return

    context.user_data["approval_details"] = details
    context.user_data["awaiting_approval_details"] = False
    context.user_data["awaiting_approval_confirmation"] = True

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ Confirm payment approval",
                callback_data="confirm_upload_approval",
            )
        ],
        [
            InlineKeyboardButton(
                "✏️ Edit payment details",
                callback_data="edit_upload_approval",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Cancel",
                callback_data="upload_cancel",
            )
        ],
    ])

    await update.message.reply_text(
        "🔎 CHECK PAYMENT DETAILS\n\n"
        f"Bank: {details['bank']}\n"
        f"Reference: {details['reference']}\n"
        f"Amount: {details['amount']}\n"
        f"Participant name: {details['name'] or 'Not provided'}\n"
        f"Phone: {details['phone'] or 'Not provided'}\n\n"
        "Confirm only after verifying that the actual money "
        "has arrived in the bank account.\n\n"
        "No lottery numbers will be assigned at this stage.",
        reply_markup=keyboard,
    )


async def edit_upload_approval(update, context):
    query = update.callback_query
    await query.answer()

    if not context.user_data.get("draft_receipt_path"):
        await query.edit_message_text(
            "Receipt session expired. Please upload the receipt again."
        )
        return

    context.user_data["awaiting_approval_confirmation"] = False
    context.user_data["awaiting_approval_details"] = True

    await query.edit_message_text(
        "Send the corrected payment details:\n\n"
        "Bank, Reference, Amount, Name, Phone\n\n"
        "Example:\n"
        "Telebirr, TXN123456, 500, Abebe, 0912345678"
    )


async def confirm_upload_approval(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    path = context.user_data.get("draft_receipt_path")
    details = context.user_data.get("approval_details")

    if not path or not Path(path).exists() or not details:
        await query.edit_message_text(
            "This approval session expired. Please upload the receipt again."
        )
        context.user_data.clear()
        return

    receipt_id = None

    try:
        created_receipt = create_receipt(
            submitted_by_admin_id=str(user_id),
            receipt_path=path,
            participant_name=details["name"] or None,
            participant_phone=details["phone"] or None,
        )
        # database.create_receipt may return the full row, not just its ID.
        receipt_id = get_value(created_receipt, "id", created_receipt)
        if not receipt_id:
            raise RuntimeError("Database did not return a receipt ID.")
        receipt_id = int(receipt_id)
    except Exception:
        logger.exception("Could not create receipt record")
        await query.edit_message_text(
            "❌ Could not save the receipt record. Please try again."
        )
        return

    try:
        result = approve_receipt(
            receipt_id=receipt_id,
            admin_id=str(user_id),
            bank_type=details["bank"],
            transaction_reference=details["reference"],
            amount_received=details["amount"],
            participant_phone=details["phone"] or None,
            participant_name=details["name"] or None,
        )

        success, message = approval_result(result)

        if not success:
            await query.edit_message_text(
                "❌ Payment approval failed.\n\n"
                f"{message or 'The reference may already be used, or the payment could not be approved.'}\n\n"
                f"Receipt ID: #{receipt_id}"
            )
            context.user_data.clear()
            return

    except Exception:
        logger.exception("Payment approval failed")
        await query.edit_message_text(
            "❌ Could not approve the payment. "
            "Check the transaction reference and database."
        )
        context.user_data.clear()
        return

    await query.edit_message_text(
        "✅ PAYMENT APPROVED\n\n"
        f"Receipt ID: #{receipt_id}\n"
        f"Bank: {details['bank']}\n"
        f"Reference: {details['reference']}\n"
        f"Amount: {details['amount']}\n\n"
        "The payment is saved as approved.\n"
        "No lottery numbers have been assigned.\n\n"
        "Next, assign the participant's manually selected numbers."
    ,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🎟️ Assign lottery numbers now",
                callback_data=f"assign_select_{receipt_id}",
            )]
        ]),
    )

    context.user_data.clear()


# =========================================================
# PENDING RECEIPTS
# =========================================================

async def show_pending(update, context):
    query = update.callback_query
    await query.answer()

    pending = get_pending_receipts()

    if not pending:
        await query.edit_message_text(
            "✅ There are no pending receipts.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⬅️ Main menu",
                        callback_data="home",
                    )
                ]
            ]),
        )
        return

    keyboard = []

    for receipt in pending:
        receipt_id = get_value(receipt, "id")
        submitter = get_value(
            receipt,
            "submitted_by_admin_id",
            get_value(receipt, "submitted_by", "Unknown"),
        )

        keyboard.append([
            InlineKeyboardButton(
                f"Receipt #{receipt_id} · Admin {submitter}",
                callback_data=f"review_{receipt_id}",
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "⬅️ Main menu",
            callback_data="home",
        )
    ])

    await query.edit_message_text(
        "📥 PENDING RECEIPTS\n\nSelect a receipt to review:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def review_callback(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    try:
        receipt_id = int(query.data.replace("review_", ""))
    except ValueError:
        await query.edit_message_text("Invalid receipt ID.")
        return

    receipt = get_receipt(receipt_id)

    if not receipt:
        await query.edit_message_text("Receipt not found.")
        return

    context.user_data.clear()
    context.user_data["review_receipt_id"] = receipt_id

    receipt_path = get_value(receipt, "receipt_path")
    submitted_by = get_value(
        receipt,
        "submitted_by_admin_id",
        get_value(receipt, "submitted_by", "Unknown"),
    )

    await query.edit_message_text(
        f"🧾 Receipt #{receipt_id} selected.\n"
        "Review the image and choose an action."
    )

    if receipt_path and Path(receipt_path).exists():
        with open(receipt_path, "rb") as image_file:
            await context.bot.send_photo(
                chat_id=user_id,
                photo=image_file,
                caption=f"Receipt #{receipt_id}",
            )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ Enter details and approve",
                callback_data=f"approve_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Reject / complaint",
                callback_data=f"reject_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "⬅️ Pending list",
                callback_data="pending",
            )
        ],
    ])

    await context.bot.send_message(
        chat_id=user_id,
        text=(
            f"REVIEW RECEIPT #{receipt_id}\n\n"
            f"Submitted by admin: {submitted_by}\n\n"
            "Verify actual bank credit before approving."
        ),
        reply_markup=keyboard,
    )


# =========================================================
# APPROVE AN EXISTING PENDING RECEIPT
# =========================================================

async def begin_existing_approval(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    try:
        receipt_id = int(query.data.replace("approve_", ""))
    except ValueError:
        await query.edit_message_text("Invalid receipt ID.")
        return

    receipt = get_receipt(receipt_id)

    if not receipt:
        await query.edit_message_text("Receipt not found.")
        return

    context.user_data.clear()
    context.user_data["review_receipt_id"] = receipt_id
    context.user_data["awaiting_existing_approval_details"] = True

    await query.edit_message_text(
        f"Approve receipt #{receipt_id}\n\n"
        "Send exactly five fields:\n\n"
        "Bank, Reference, Amount, Name, Phone\n\n"
        "Example:\n"
        "Telebirr, TXN123456, 500, Abebe, 0912345678\n\n"
        "Use - if the name or phone is unavailable.\n"
        "Lottery numbers will be assigned separately."
    )


async def prepare_existing_approval(update, context, details):
    receipt_id = context.user_data.get("review_receipt_id")

    if not receipt_id:
        await update.message.reply_text("Review session expired.")
        return

    receipt = get_receipt(receipt_id)

    if not receipt:
        await update.message.reply_text("Receipt not found.")
        context.user_data.clear()
        return

    context.user_data["approval_details"] = details
    context.user_data["awaiting_existing_approval_details"] = False
    context.user_data["awaiting_existing_confirmation"] = True

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ Confirm payment approval",
                callback_data=f"confirm_existing_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "✏️ Edit details",
                callback_data="edit_existing_approval",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Cancel",
                callback_data="pending",
            )
        ],
    ])

    await update.message.reply_text(
        f"🔎 CONFIRM PAYMENT APPROVAL FOR RECEIPT #{receipt_id}\n\n"
        f"Bank: {details['bank']}\n"
        f"Reference: {details['reference']}\n"
        f"Amount: {details['amount']}\n"
        f"Name: {details['name'] or 'Not provided'}\n"
        f"Phone: {details['phone'] or 'Not provided'}\n\n"
        "Verify actual bank credit before confirming.\n"
        "No lottery numbers will be assigned now.",
        reply_markup=keyboard,
    )


async def edit_existing_approval(update, context):
    query = update.callback_query
    await query.answer()

    receipt_id = context.user_data.get("review_receipt_id")

    if not receipt_id:
        await query.edit_message_text("Review session expired.")
        return

    context.user_data["awaiting_existing_confirmation"] = False
    context.user_data["awaiting_existing_approval_details"] = True

    await query.edit_message_text(
        f"Enter corrected payment details for receipt #{receipt_id}:\n\n"
        "Bank, Reference, Amount, Name, Phone\n\n"
        "Example:\n"
        "Telebirr, TXN123456, 500, Abebe, 0912345678"
    )


async def confirm_existing_approval(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    try:
        receipt_id = int(
            query.data.replace("confirm_existing_", "")
        )
    except ValueError:
        await query.edit_message_text("Invalid receipt ID.")
        return

    details = context.user_data.get("approval_details")

    if (
        not details
        or context.user_data.get("review_receipt_id") != receipt_id
    ):
        await query.edit_message_text("Approval session expired.")
        context.user_data.clear()
        return

    try:
        result = approve_receipt(
            receipt_id=receipt_id,
            admin_id=str(user_id),
            bank_type=details["bank"],
            transaction_reference=details["reference"],
            amount_received=details["amount"],
            participant_phone=details["phone"] or None,
            participant_name=details["name"] or None,
        )

        success, message = approval_result(result)

        if not success:
            await query.edit_message_text(
                "❌ Approval failed.\n\n"
                f"{message or 'The reference may already be used, or the receipt may already be reviewed.'}"
            )
            context.user_data.clear()
            return

    except Exception:
        logger.exception("Existing receipt approval failed")
        await query.edit_message_text(
            "Could not approve the payment. Check the database."
        )
        context.user_data.clear()
        return

    await query.edit_message_text(
        f"✅ Receipt #{receipt_id} approved.\n\n"
        "Payment details have been saved.\n"
        "No lottery numbers have been assigned yet.\n\n"
        "Next, assign the participant's manually selected numbers."
    ,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🎟️ Assign lottery numbers now",
                callback_data=f"assign_select_{receipt_id}",
            )]
        ]),
    )

    context.user_data.clear()


# =========================================================
# APPROVED PAYMENTS WITHOUT LOTTERY NUMBERS
# =========================================================

async def show_unassigned_payments(update, context):
    query = update.callback_query
    await query.answer()

    if not user_is_admin(update.effective_user.id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    payments = get_unassigned_approved_receipts()

    if not payments:
        await query.edit_message_text(
            "✅ There are no approved payments waiting for lottery numbers.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⬅️ Main menu",
                        callback_data="home",
                    )
                ]
            ]),
        )
        return

    keyboard = []

    for payment in payments[:50]:
        receipt_id = get_value(payment, "id")
        name = get_value(payment, "participant_name", "")
        amount = get_value(payment, "amount_received", "")

        label = f"Payment #{receipt_id}"

        if name:
            label += f" · {name}"

        if amount != "":
            label += f" · {amount}"

        keyboard.append([
            InlineKeyboardButton(
                label[:60],
                callback_data=f"assign_select_{receipt_id}",
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "⬅️ Main menu",
            callback_data="home",
        )
    ])

    await query.edit_message_text(
        "🎟️ APPROVED PAYMENTS WAITING FOR NUMBERS\n\n"
        "Select a payment to assign manually chosen lottery numbers:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def select_payment_for_assignment(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    try:
        receipt_id = int(
            query.data.replace("assign_select_", "")
        )
    except ValueError:
        await query.edit_message_text("Invalid payment ID.")
        return

    receipt = get_receipt(receipt_id)

    if not receipt:
        await query.edit_message_text("Payment not found.")
        return

    status = get_value(receipt, "status", "")

    if status != "approved":
        await query.edit_message_text(
            "This payment is not approved. Only approved payments "
            "can receive lottery numbers."
        )
        return

    context.user_data.clear()
    context.user_data["assignment_receipt_id"] = receipt_id
    context.user_data["awaiting_assignment_numbers"] = True

    name = get_value(receipt, "participant_name", "")
    phone = get_value(receipt, "participant_phone", "")

    await query.edit_message_text(
        f"🎟️ ASSIGN LOTTERY NUMBERS\n\n"
        f"Payment ID: #{receipt_id}\n"
        f"Participant: {name or 'Not provided'}\n"
        f"Phone: {phone or 'Not provided'}\n\n"
        "Send the lottery numbers manually.\n\n"
        "Example:\n"
        "01 02 15 100\n\n"
        "You can separate numbers with spaces, commas, or semicolons.\n"
        "The bot will check availability before assignment."
    )


def parse_lottery_input(text):
    parts = [
        item.strip()
        for item in re.split(r"[,;\s]+", text)
        if item.strip()
    ]

    if not parts:
        raise ValueError("Enter at least one lottery number.")

    canonical = []

    for number in parts:
        if not number.isdigit():
            raise ValueError(f"Invalid lottery number: {number}")

        normalized = str(int(number))

        if normalized in canonical:
            raise ValueError(
                f"Duplicate number entered: {number}"
            )

        canonical.append(normalized)

    return canonical


async def prepare_number_assignment(update, context):
    receipt_id = context.user_data.get("assignment_receipt_id")

    if not receipt_id:
        await update.message.reply_text(
            "Assignment session expired. Open the assignment menu again."
        )
        context.user_data.clear()
        return

    receipt = get_receipt(receipt_id)

    if not receipt or get_value(receipt, "status", "") != "approved":
        await update.message.reply_text(
            "This payment is no longer available for assignment."
        )
        context.user_data.clear()
        return

    try:
        numbers = parse_lottery_input(update.message.text)
    except ValueError as error:
        await update.message.reply_text(
            f"⚠️ {error}\n\n"
            "Example: 01 02 15 100"
        )
        return

    try:
        statuses = get_lottery_number_status(numbers)
    except Exception:
        logger.exception("Could not check lottery numbers")
        await update.message.reply_text(
            "Could not check lottery numbers. Please try again."
        )
        return

    # database.get_lottery_number_status returns a summary dictionary
    # containing the per-number results under the "numbers" key.
    if isinstance(statuses, dict):
        statuses = statuses.get("numbers", [])

    unavailable = []

    for item in statuses:
        number = get_value(
            item,
            "number",
            get_value(item, "input", "?"),
        )
        status = get_value(item, "status", "INVALID")

        if status != "FREE":
            unavailable.append(f"{number}: {status}")

    if unavailable:
        await update.message.reply_text(
            "⚠️ These numbers cannot be assigned:\n\n"
            + "\n".join(unavailable)
            + "\n\nSend a corrected list of numbers."
        )
        return

    context.user_data["assignment_numbers"] = numbers
    context.user_data["awaiting_assignment_numbers"] = False
    context.user_data["awaiting_assignment_confirmation"] = True

    display_numbers = ", ".join(
        format_lottery_number(int(number))
        for number in numbers
    )

    name = get_value(receipt, "participant_name", "")
    phone = get_value(receipt, "participant_phone", "")

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ Confirm number assignment",
                callback_data=f"confirm_assign_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "✏️ Enter numbers again",
                callback_data=f"edit_assign_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Cancel",
                callback_data="unassigned",
            )
        ],
    ])

    await update.message.reply_text(
        "🔎 CONFIRM LOTTERY NUMBER ASSIGNMENT\n\n"
        f"Payment ID: #{receipt_id}\n"
        f"Participant: {name or 'Not provided'}\n"
        f"Phone: {phone or 'Not provided'}\n"
        f"Numbers: {display_numbers}\n\n"
        "The numbers will be assigned only after you confirm.",
        reply_markup=keyboard,
    )


async def edit_assignment_numbers(update, context):
    query = update.callback_query
    await query.answer()

    try:
        receipt_id = int(
            query.data.replace("edit_assign_", "")
        )
    except ValueError:
        await query.edit_message_text("Invalid payment ID.")
        return

    if context.user_data.get("assignment_receipt_id") != receipt_id:
        await query.edit_message_text(
            "Assignment session expired. Open the assignment menu again."
        )
        context.user_data.clear()
        return

    context.user_data["awaiting_assignment_confirmation"] = False
    context.user_data["awaiting_assignment_numbers"] = True

    await query.edit_message_text(
        f"Enter the corrected lottery numbers for payment #{receipt_id}.\n\n"
        "Example: 01 02 15 100"
    )


async def confirm_number_assignment(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    try:
        receipt_id = int(
            query.data.replace("confirm_assign_", "")
        )
    except ValueError:
        await query.edit_message_text("Invalid payment ID.")
        return

    if context.user_data.get("assignment_receipt_id") != receipt_id:
        await query.edit_message_text(
            "Assignment session expired. Please start again."
        )
        context.user_data.clear()
        return

    numbers = context.user_data.get("assignment_numbers")

    if not numbers:
        await query.edit_message_text(
            "No lottery numbers were entered."
        )
        context.user_data.clear()
        return

    receipt = get_receipt(receipt_id)

    if not receipt or get_value(receipt, "status", "") != "approved":
        await query.edit_message_text(
            "This payment is no longer approved or could not be found."
        )
        context.user_data.clear()
        return

    try:
        assigned_numbers = assign_lottery_numbers(
            receipt_id=receipt_id,
            admin_id=str(user_id),
            numbers=numbers,
        )
    except Exception:
        logger.exception("Lottery number assignment failed")
        await query.edit_message_text(
            "❌ Number assignment failed.\n\n"
            "The numbers may have been taken by another admin, "
            "or the payment may no longer be available.\n\n"
            "Check the payment and number status, then try again."
        )
        context.user_data.clear()
        return

    name = get_value(receipt, "participant_name", "")
    phone = get_value(receipt, "participant_phone", "")

    formatted_numbers = [
        format_lottery_number(int(number))
        for number in assigned_numbers
    ]

    admin_message = (
        "🎟️ LOTTERY NUMBERS ASSIGNED\n\n"
        f"Payment ID: #{receipt_id}\n"
        + (f"Participant: {name}\n" if name else "")
        + (f"Phone: {phone}\n" if phone else "")
        + f"\nLucky Numbers: {', '.join(formatted_numbers)}\n\n"
        "✅ Payment approved\n"
        "✅ Lottery numbers successfully assigned\n\n"
        "🍀 Good luck!"
    )
    await query.edit_message_text(admin_message)

    bank_name = get_value(
        receipt, "bank_type", get_value(receipt, "bank", "")
    )
    destination = get_bank_group_id(bank_name)
    group_caption = payment_notification_text(
        receipt,
        receipt_id,
        numbers=formatted_numbers,
        heading="🎟️ COMPLETED LOTTERY PAYMENT",
    )

    try:
        await send_group_notice(
            context, destination, receipt, receipt_id, group_caption
        )
        await context.bot.send_message(
            chat_id=user_id,
            text="📨 Receipt image and payment details sent to the bank group."
        )
    except Exception:
        logger.exception(
            "Could not send completed payment #%s to bank group %s",
            receipt_id, destination
        )
        await context.bot.send_message(
            chat_id=user_id,
            text=(
                "⚠️ Lottery numbers were assigned, but the bank-group "
                "notification could not be sent. Check that the bot is an "
                "administrator in the group and that the group ID is correct."
            )
        )

    context.user_data.clear()


# =========================================================
# REJECTION AND COMPLAINTS
# =========================================================

async def begin_rejection(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    try:
        receipt_id = int(query.data.replace("reject_", ""))
    except ValueError:
        await query.edit_message_text("Invalid receipt ID.")
        return

    context.user_data.clear()
    context.user_data["review_receipt_id"] = receipt_id
    context.user_data["awaiting_rejection_reason"] = True

    await query.edit_message_text(
        f"Reject receipt #{receipt_id}\n\n"
        "Send the reason for rejection or complaint."
    )


async def save_rejection_reason(update, context):
    receipt_id = context.user_data.get("review_receipt_id")
    reason = (update.message.text or "").strip()

    if not receipt_id:
        await update.message.reply_text("Review session expired.")
        return

    if len(reason) < 3:
        await update.message.reply_text(
            "Please provide a more detailed reason."
        )
        return

    context.user_data["rejection_reason"] = reason
    context.user_data["awaiting_rejection_reason"] = False

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "⚠️ Send to complaints",
                callback_data=f"complaint_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Reject payment",
                callback_data=f"final_reject_{receipt_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "Cancel",
                callback_data="pending",
            )
        ],
    ])

    await update.message.reply_text(
        f"Receipt #{receipt_id}\n\n"
        f"Reason:\n{reason}\n\n"
        "Choose how to record this:",
        reply_markup=keyboard,
    )


async def finish_rejection(update, context):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.edit_message_text("⛔ Not authorized.")
        return

    data = query.data

    try:
        if data.startswith("complaint_"):
            receipt_id = int(data.replace("complaint_", ""))
            action = "complaint"
        else:
            receipt_id = int(data.replace("final_reject_", ""))
            action = "reject"
    except ValueError:
        await query.edit_message_text("Invalid receipt ID.")
        return

    reason = context.user_data.get("rejection_reason")

    if not reason:
        await query.edit_message_text(
            "The rejection reason is missing. Review the receipt again."
        )
        return

    try:
        if action == "complaint":
            result = send_to_complaint(
                receipt_id=receipt_id,
                admin_id=str(user_id),
                reason=reason,
            )
        else:
            result = reject_receipt(
                receipt_id=receipt_id,
                admin_id=str(user_id),
                reason=reason,
            )

        success, message = approval_result(result)

        if not success:
            await query.edit_message_text(
                message or "Could not update the receipt. It may already be reviewed."
            )
            context.user_data.clear()
            return

    except Exception:
        logger.exception("Could not save rejection")
        await query.edit_message_text(
            "An error occurred while saving the rejection."
        )
        context.user_data.clear()
        return

    if action == "complaint":
        message = f"⚠️ Receipt #{receipt_id} sent to complaints."
        group_heading = "⚠️ RECEIPT SENT TO COMPLAINTS"
    else:
        message = f"❌ Receipt #{receipt_id} rejected."
        group_heading = "❌ REJECTED RECEIPT — COMPLAINT REVIEW"

    # Both complaint routing and final rejection are copied to the complaint
    # group automatically, including the original receipt image where present.
    try:
        rejected_receipt = get_receipt(receipt_id)
        if not rejected_receipt:
            raise RuntimeError(f"Receipt #{receipt_id} could not be reloaded.")

        bank = get_value(
            rejected_receipt, "bank_type",
            get_value(rejected_receipt, "bank", "Not recorded")
        )
        reference = get_value(
            rejected_receipt, "transaction_reference",
            get_value(rejected_receipt, "reference", "Not recorded")
        )
        amount = get_value(
            rejected_receipt, "amount_received",
            get_value(rejected_receipt, "amount", "Not recorded")
        )
        name = get_value(rejected_receipt, "participant_name", "")
        phone = get_value(rejected_receipt, "participant_phone", "")

        complaint_lines = [
            group_heading,
            "",
            f"Receipt ID: #{receipt_id}",
            f"Bank: {bank}",
            f"Transaction reference: {reference}",
            f"Amount: {amount}",
        ]
        if name:
            complaint_lines.append(f"Participant: {name}")
        if phone:
            complaint_lines.append(f"Phone: {phone}")
        complaint_lines.extend([
            "",
            f"Reason: {reason}",
            f"Action by admin: {user_id}",
        ])
        await send_group_notice(
            context,
            COMPLAINT_GROUP_ID,
            rejected_receipt,
            receipt_id,
            "\n".join(complaint_lines),
        )
    except Exception:
        logger.exception(
            "Could not send rejected receipt #%s to complaint group",
            receipt_id
        )
        message += (
            "\n\n⚠️ It was saved in the database, but the complaint "
            "group notification failed. Check the bot's group permissions "
            "and the complaint group ID."
        )

    await query.edit_message_text(message)
    context.user_data.clear()


async def show_complaints(update, context):
    query = update.callback_query
    await query.answer()

    complaints = get_complaints()

    if not complaints:
        await query.edit_message_text(
            "✅ There are no complaint records.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⬅️ Main menu",
                        callback_data="home",
                    )
                ]
            ]),
        )
        return

    lines = ["⚠️ COMPLAINT RECORDS\n"]

    for item in complaints[:30]:
        receipt_id = get_value(item, "id")
        reason = get_value(
            item,
            "rejection_reason",
            "No reason recorded",
        )
        lines.append(f"• Receipt #{receipt_id}: {reason}")

    await query.edit_message_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "⬅️ Main menu",
                    callback_data="home",
                )
            ]
        ]),
    )


# =========================================================
# LOTTERY NUMBER CHECKING
# =========================================================

async def begin_number_check(update, context):
    query = update.callback_query
    await query.answer()

    context.user_data.clear()
    context.user_data["awaiting_number_check"] = True

    await query.edit_message_text(
        "Send lottery numbers to check.\n\n"
        "Example: 01 02 15 100\n\n"
        "The bot will show FREE, TAKEN or INVALID."
    )


async def check_numbers_message(update, context):
    numbers = [
        item.strip()
        for item in re.split(
            r"[,;\s]+",
            update.message.text or "",
        )
        if item.strip()
    ]

    if not numbers:
        await update.message.reply_text("Enter at least one number.")
        return

    try:
        statuses = get_lottery_number_status(numbers)
    except Exception:
        logger.exception("Number check failed")
        await update.message.reply_text("Could not check numbers.")
        return

    if isinstance(statuses, dict):
        statuses = statuses.get("numbers", [])

    lines = ["🔢 LOTTERY NUMBER AVAILABILITY\n"]

    for item in statuses:
        number = get_value(
            item,
            "number",
            get_value(item, "input", "?"),
        )
        status = get_value(item, "status", "INVALID")
        lines.append(f"{number} — {status}")

    await update.message.reply_text("\n".join(lines))
    context.user_data.clear()


async def show_lottery_stats(update, context):
    query = update.callback_query
    await query.answer()

    stats = get_lottery_stats()

    minimum = get_value(stats, "minimum", "01")
    maximum = get_value(stats, "maximum", "30000")
    total = get_value(stats, "total", 0)
    assigned = get_value(stats, "assigned", 0)
    remaining = get_value(stats, "free", get_value(stats, "remaining", 0))

    await query.edit_message_text(
        "📊 LOTTERY STATUS\n\n"
        f"Minimum: {minimum}\n"
        f"Maximum: {maximum}\n"
        f"Total numbers: {total}\n"
        f"Assigned: {assigned}\n"
        f"Remaining: {remaining}",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "⬅️ Main menu",
                    callback_data="home",
                )
            ]
        ]),
    )


# =========================================================
# OWNER LOTTERY SETTINGS
# =========================================================

async def lottery_settings(update, context):
    query = update.callback_query
    await query.answer()

    if not is_owner(update.effective_user.id):
        await query.edit_message_text("⛔ Owner only.")
        return

    minimum, maximum = get_lottery_range()

    await query.edit_message_text(
        "⚙️ LOTTERY RANGE SETTINGS\n\n"
        f"Current minimum: {minimum}\n"
        f"Current maximum: {maximum}\n\n"
        "Send the new minimum and maximum in one message:\n"
        "01 30000\n\n"
        "Existing number assignments will not be deleted."
    )

    context.user_data.clear()
    context.user_data["awaiting_lottery_range"] = True


async def save_lottery_range_message(update, context):
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Owner only.")
        return

    parts = (update.message.text or "").split()

    if (
        len(parts) != 2
        or not all(part.isdigit() for part in parts)
    ):
        await update.message.reply_text(
            "Send two numbers, for example: 01 30000"
        )
        return

    minimum, maximum = map(int, parts)

    if minimum < 0 or maximum < minimum:
        await update.message.reply_text("Invalid lottery range.")
        return

    try:
        success = set_lottery_range(minimum, maximum)
    except Exception:
        logger.exception("Could not change lottery range")
        success = False

    if success:
        await update.message.reply_text(
            f"✅ Lottery range updated: {minimum:02d} – {maximum:02d}"
        )
    else:
        await update.message.reply_text(
            "❌ Could not update the range. Existing assigned numbers "
            "may be outside the requested range."
        )

    context.user_data.clear()


# =========================================================
# EXCEL REPORT
# =========================================================

async def excel_report(update, context):
    query = update.callback_query
    await query.answer()

    try:
        path = get_excel_path()

        if not path or not Path(path).exists():
            await query.message.reply_text(
                "Excel report is not available."
            )
            return

        with open(path, "rb") as file:
            await context.bot.send_document(
                chat_id=update.effective_user.id,
                document=file,
                filename="lottery_payment_records.xlsx",
            )

    except Exception:
        logger.exception("Excel report error")
        await query.message.reply_text(
            "Could not send the Excel report."
        )


# =========================================================
# STAFF MANAGEMENT
# =========================================================

async def staff_menu(update, context):
    query = update.callback_query
    await query.answer()

    if not is_owner(update.effective_user.id):
        await query.edit_message_text("⛔ Owner only.")
        return

    keyboard = [
        [
            InlineKeyboardButton(
                "➕ Add staff",
                callback_data="add_staff",
            )
        ],
        [
            InlineKeyboardButton(
                "➖ Remove staff",
                callback_data="remove_staff",
            )
        ],
        [
            InlineKeyboardButton(
                "📋 List staff",
                callback_data="list_staff",
            )
        ],
        [
            InlineKeyboardButton(
                "⬅️ Main menu",
                callback_data="home",
            )
        ],
    ]

    await query.edit_message_text(
        "👥 STAFF MANAGEMENT",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def staff_action(update, context):
    query = update.callback_query
    await query.answer()

    if not is_owner(update.effective_user.id):
        await query.edit_message_text("⛔ Owner only.")
        return

    action = query.data

    if action == "list_staff":
        staff = list_staff()
        lines = ["👥 REGISTERED STAFF\n"]

        for member in staff:
            telegram_id = get_value(
                member,
                "telegram_id",
                "Unknown",
            )
            lines.append(f"• {telegram_id}")

        await query.edit_message_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⬅️ Staff menu",
                        callback_data="staff_menu",
                    )
                ]
            ]),
        )
        return

    context.user_data.clear()

    if action == "add_staff":
        context.user_data["awaiting_add_staff"] = True
        await query.edit_message_text(
            "Send the numeric Telegram ID of the person to add."
        )

    elif action == "remove_staff":
        context.user_data["awaiting_remove_staff"] = True
        await query.edit_message_text(
            "Send the numeric Telegram ID of the staff member to remove."
        )


async def staff_id_message(update, context):
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Owner only.")
        return

    text = (update.message.text or "").strip()

    if not text.isdigit():
        await update.message.reply_text(
            "Please send a numeric Telegram ID."
        )
        return

    telegram_id = int(text)

    try:
        if context.user_data.get("awaiting_add_staff"):
            success = add_staff(telegram_id)
            message = (
                "✅ Staff member added."
                if success
                else "Could not add staff member."
            )

        elif context.user_data.get("awaiting_remove_staff"):
            success = remove_staff(telegram_id)
            message = (
                "✅ Staff member removed."
                if success
                else "Could not remove staff member."
            )

        else:
            return

        await update.message.reply_text(message)

    except Exception:
        logger.exception("Staff update failed")
        await update.message.reply_text("Staff update failed.")

    context.user_data.clear()


# =========================================================
# TEXT MESSAGE ROUTER
# =========================================================

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        return

    text = (update.message.text or "").strip()

    # Persistent menu
    if text == "📋 Menu":
        context.user_data.clear()
        await show_main_menu(update, context)
        return

    if text == "📥 Pending receipts":
        await update.message.reply_text(
            "Open pending receipts:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "📥 Open pending receipts",
                        callback_data="pending",
                    )
                ]
            ]),
        )
        return

    if text == "⚠️ Complaints":
        await update.message.reply_text(
            "Open complaints:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⚠️ Open complaints",
                        callback_data="complaints",
                    )
                ]
            ]),
        )
        return

    if text == "🔢 Check lottery numbers":
        context.user_data.clear()
        context.user_data["awaiting_number_check"] = True
        await update.message.reply_text(
            "Send lottery numbers to check.\n"
            "Example: 01 02 15"
        )
        return

    if text == "📊 Lottery status":
        await update.message.reply_text(
            "Open lottery status:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "📊 Show status",
                        callback_data="lottery_stats",
                    )
                ]
            ]),
        )
        return

    if text == "🎟️ Assign lottery numbers":
        await show_unassigned_payments_from_message(
            update,
            context,
        )
        return

    if text == "📄 Excel report":
        await update.message.reply_text(
            "Get Excel report:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "📄 Download Excel",
                        callback_data="excel_report",
                    )
                ]
            ]),
        )
        return

    if text == "⚙️ Lottery settings":
        if not is_owner(user_id):
            await update.message.reply_text("⛔ Owner only.")
            return

        context.user_data.clear()
        context.user_data["awaiting_lottery_range"] = True
        minimum, maximum = get_lottery_range()

        await update.message.reply_text(
            f"Current range: {minimum} – {maximum}\n\n"
            "Send the new minimum and maximum, for example:\n"
            "01 30000"
        )
        return

    if text == "👥 Staff management":
        if not is_owner(user_id):
            await update.message.reply_text("⛔ Owner only.")
            return

        await update.message.reply_text(
            "Staff management:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "👥 Open staff management",
                        callback_data="staff_menu",
                    )
                ]
            ]),
        )
        return

    # Complaint reason for a receipt cancelled at the first upload screen.
    if context.user_data.get("awaiting_upload_complaint_reason"):
        await save_upload_complaint_reason(update, context)
        return

    # New receipt payment approval
    if context.user_data.get("awaiting_approval_details"):
        try:
            details = parse_approval_details(text)
        except ValueError as error:
            await update.message.reply_text(
                f"⚠️ {error}"
            )
            return

        await prepare_new_approval(update, context, details)
        return

    # Existing pending receipt approval
    if context.user_data.get("awaiting_existing_approval_details"):
        try:
            details = parse_approval_details(text)
        except ValueError as error:
            await update.message.reply_text(f"⚠️ {error}")
            return

        await prepare_existing_approval(update, context, details)
        return

    # Lottery number assignment
    if context.user_data.get("awaiting_assignment_numbers"):
        await prepare_number_assignment(update, context)
        return

    # Rejection or complaint reason
    if context.user_data.get("awaiting_rejection_reason"):
        await save_rejection_reason(update, context)
        return

    # Number availability check
    if context.user_data.get("awaiting_number_check"):
        await check_numbers_message(update, context)
        return

    # Owner lottery range
    if context.user_data.get("awaiting_lottery_range"):
        await save_lottery_range_message(update, context)
        return

    # Staff management
    if (
        context.user_data.get("awaiting_add_staff")
        or context.user_data.get("awaiting_remove_staff")
    ):
        await staff_id_message(update, context)
        return

    await update.message.reply_text(
        "Send a receipt image to begin, or choose an option from the menu."
    )


async def show_unassigned_payments_from_message(update, context):
    payments = get_unassigned_approved_receipts()

    if not payments:
        await update.message.reply_text(
            "✅ There are no approved payments waiting for lottery numbers."
        )
        return

    keyboard = []

    for payment in payments[:50]:
        receipt_id = get_value(payment, "id")
        name = get_value(payment, "participant_name", "")
        amount = get_value(payment, "amount_received", "")

        label = f"Payment #{receipt_id}"

        if name:
            label += f" · {name}"

        if amount != "":
            label += f" · {amount}"

        keyboard.append([
            InlineKeyboardButton(
                label[:60],
                callback_data=f"assign_select_{receipt_id}",
            )
        ])

    await update.message.reply_text(
        "🎟️ APPROVED PAYMENTS WAITING FOR NUMBERS\n\n"
        "Select a payment:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# =========================================================
# CALLBACK ROUTER
# =========================================================

async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data or ""

    user_id = update.effective_user.id

    if not user_is_admin(user_id):
        await query.answer(
            "You are not registered as an administrator.",
            show_alert=True,
        )
        return

    if data == "home":
        await query.answer()
        context.user_data.clear()
        await show_main_menu(update, context)
        return

    if data == "upload_approve":
        await upload_approve(update, context)
        return

    if data == "upload_complaint":
        await begin_upload_complaint(update, context)
        return

    if data == "upload_cancel":
        await upload_cancel(update, context)
        return

    if data == "confirm_upload_approval":
        await confirm_upload_approval(update, context)
        return

    if data == "edit_upload_approval":
        await edit_upload_approval(update, context)
        return

    if data == "pending":
        await show_pending(update, context)
        return

    if data == "complaints":
        await show_complaints(update, context)
        return

    if data == "check_numbers":
        await begin_number_check(update, context)
        return

    if data == "lottery_stats":
        await show_lottery_stats(update, context)
        return

    if data == "lottery_settings":
        await lottery_settings(update, context)
        return

    if data == "excel_report":
        await excel_report(update, context)
        return

    if data == "staff_menu":
        await staff_menu(update, context)
        return

    if data in ("add_staff", "remove_staff", "list_staff"):
        await staff_action(update, context)
        return

    if data == "unassigned":
        await show_unassigned_payments(update, context)
        return

    if data == "edit_existing_approval":
        await edit_existing_approval(update, context)
        return

    if data.startswith("assign_select_"):
        await select_payment_for_assignment(update, context)
        return

    if data.startswith("confirm_assign_"):
        await confirm_number_assignment(update, context)
        return

    if data.startswith("edit_assign_"):
        await edit_assignment_numbers(update, context)
        return

    if data.startswith("review_"):
        await review_callback(update, context)
        return

    if data.startswith("approve_"):
        await begin_existing_approval(update, context)
        return

    if data.startswith("confirm_existing_"):
        await confirm_existing_approval(update, context)
        return

    if data.startswith("reject_"):
        await begin_rejection(update, context)
        return

    if (
        data.startswith("complaint_")
        or data.startswith("final_reject_")
    ):
        await finish_rejection(update, context)
        return

    await query.answer("Unknown action.")


# =========================================================
# ERROR HANDLER
# =========================================================

async def error_handler(update, context):
    logger.error(
        "Telegram bot error",
        exc_info=context.error,
    )


# =========================================================
# MAIN
# =========================================================

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing.")

    if not OWNER_TELEGRAM_ID:
        raise RuntimeError("OWNER_TELEGRAM_ID is missing.")

    initialize_database()
    add_owner(str(OWNER_TELEGRAM_ID))
    initialize_workbook()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        MessageHandler(
            filters.PHOTO | filters.Document.IMAGE,
            photo_handler,
        )
    )

    application.add_handler(
        CallbackQueryHandler(callback_router)
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_handler,
        )
    )

    application.add_error_handler(error_handler)

    logger.info("Lottery payment bot started.")

    application.run_polling()


if __name__ == "__main__":
    main()
