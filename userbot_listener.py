"""
Personal Telegram Account Listener (Telethon Userbot).

Why Telethon?
A standard Telegram BotFather bot CANNOT read messages sent to your normal
personal Telegram account. Telethon connects as your personal Telegram account
(after you generate a session string ONCE using generate_telegram_session.py)
and listens for every incoming private chat receipt (photo, image/PDF document,
or message with payment info), downloads it, runs receipt text parsing, and
forwards it immediately to the Luckyone web app queue so staff see it live!
"""

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Dict, Optional, Any

from config import (
    INTERNAL_API_SECRET,
    RECEIPTS_DIR,
    TELEGRAM_API_HASH,
    TELEGRAM_API_ID,
    TELEGRAM_SESSION_STRING,
    USERBOT_ENABLED,
    WEB_INTERNAL_URL,
)
from bank_detector import detect_bank
from receipt_parser import parse_receipt
from ocr_engine import read_receipt

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"}

# Reference to the active in-process Telethon client (set when run_listener connects)
_active_client = None


def is_client_connected() -> bool:
    return _active_client is not None and _active_client.is_connected()


async def send_message_to_user(sender_id: str, text: str) -> tuple[bool, str]:
    """Send a text message directly to a participant via the connected personal Telegram account."""
    if not is_client_connected():
        return False, "Personal Telegram account is not connected."
    if not sender_id or not str(sender_id).lstrip("-").isdigit():
        return False, "No valid Telegram sender ID on this receipt."
    try:
        await _active_client.send_message(int(sender_id), text)
        return True, "Sent to participant on Telegram."
    except Exception as exc:
        logger.exception("Failed to send Telegram message to %s", sender_id)
        return False, str(exc)


async def send_photo_to_user(
    sender_id: str,
    image_bytes: bytes,
    filename: str = "luckyone-ticket.png",
    caption: str = "",
) -> tuple[bool, str]:
    """Send a lottery ticket card PNG directly to a participant via the connected personal Telegram account."""
    if not is_client_connected():
        return False, "Personal Telegram account is not connected."
    if not sender_id or not str(sender_id).lstrip("-").isdigit():
        return False, "No valid Telegram sender ID on this receipt."
    try:
        import io
        buf = io.BytesIO(image_bytes)
        buf.name = filename
        await _active_client.send_file(int(sender_id), buf, caption=caption)
        return True, "Ticket card sent directly to participant on Telegram!"
    except Exception as exc:
        logger.exception("Failed to send Telegram ticket card to %s", sender_id)
        return False, str(exc)


def is_configured() -> bool:
    return bool(
        USERBOT_ENABLED
        and TELEGRAM_API_ID
        and TELEGRAM_API_HASH
        and TELEGRAM_SESSION_STRING
    )


def get_status(running: bool = False) -> Dict[str, Any]:
    return {
        "enabled": USERBOT_ENABLED,
        "configured": is_configured(),
        "running": running,
        "message": (
            "Listening to your personal Telegram account for incoming receipts."
            if running
            else (
                "Ready (not started)."
                if is_configured()
                else "Set TELEGRAM_API_ID, TELEGRAM_API_HASH, and TELEGRAM_SESSION_STRING "
                     "(run generate_telegram_session.py once)."
            )
        ),
    }


def _extract_hints(text: str) -> Dict[str, Any]:
    if not text:
        return {"bank": "", "reference": "", "amount": None}
    parsed = parse_receipt(text)
    bank_name, category = detect_bank(text)
    amount = parsed.get("amount")
    return {
        "bank": bank_name if category == "identified" else "",
        "reference": parsed.get("transaction_reference") or "",
        "amount": float(amount) if amount is not None else None,
    }


def _is_receipt_media(message) -> bool:
    if message.photo:
        return True
    if message.document:
        mime = (getattr(message.document, "mime_type", "") or "").lower()
        if mime.startswith("image/") or mime == "application/pdf":
            return True
        for attr in getattr(message.document, "attributes", []) or []:
            file_name = getattr(attr, "file_name", "") or ""
            if Path(file_name).suffix.lower() in IMAGE_EXTENSIONS:
                return True
    return False


async def _forward_via_http(payload: Dict[str, Any]) -> None:
    import httpx

    url = f"{WEB_INTERNAL_URL}/api/internal/telegram-receipt"
    headers = {"X-Internal-Secret": INTERNAL_API_SECRET}
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()


async def run_listener(
    on_receipt: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    stop_event: Optional[asyncio.Event] = None,
) -> None:
    """
    Runs the Telethon personal account listener.
    - If `on_receipt` is provided (in-process mode inside web_app.py), calls it directly.
    - Otherwise, posts incoming receipts to WEB_INTERNAL_URL/api/internal/telegram-receipt.
    """
    if not is_configured():
        logger.info(
            "Telegram personal listener not started (missing TELEGRAM_API_ID / "
            "TELEGRAM_API_HASH / TELEGRAM_SESSION_STRING)."
        )
        return

    from telethon import TelegramClient, events
    from telethon.sessions import StringSession

    api_id = int(TELEGRAM_API_ID)
    client = TelegramClient(
        StringSession(TELEGRAM_SESSION_STRING),
        api_id,
        TELEGRAM_API_HASH,
    )

    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)

    @client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
    async def handle_private_message(event):
        try:
            sender = await event.get_sender()
            sender_label = getattr(sender, "username", None) or getattr(sender, "first_name", None) or str(event.sender_id)
            if sender and getattr(sender, "bot", False):
                logger.info("Ignored message from bot account: %s", sender_label)
                return

            has_media = _is_receipt_media(event.message)
            if not has_media:
                logger.info("Ignored text-only message from %s", sender_label)
                return

            caption = (event.raw_text or "").strip()

            ext = ".jpg"
            if event.message.document:
                for attr in getattr(event.message.document, "attributes", []) or []:
                    fn = getattr(attr, "file_name", "") or ""
                    if fn and Path(fn).suffix:
                        ext = Path(fn).suffix.lower()
                        break
            filename = f"tg_{uuid.uuid4().hex}{ext}"
            target_path = Path(RECEIPTS_DIR) / filename
            await event.message.download_media(file=str(target_path))

            sender_name = " ".join(
                p for p in [
                    getattr(sender, "first_name", "") or "",
                    getattr(sender, "last_name", "") or "",
                ] if p
            ).strip() or "Telegram User"

            ocr_text = ""
            try:
                ocr_text = await asyncio.to_thread(read_receipt, target_path)
            except Exception:
                logger.exception("Receipt OCR failed for %s; forwarding without OCR hints.", filename)
            combined_text = "\n".join(part for part in (caption, ocr_text) if part)
            hints = _extract_hints(combined_text)
            parsed = parse_receipt(ocr_text)
            payload = {
                "telegram_message_id": int(event.message.id),
                "sender_id": str(getattr(sender, "id", "") or event.sender_id or ""),
                "sender_name": sender_name,
                "detected_name": parsed.get("sender_name") or "",
                "sender_username": getattr(sender, "username", "") or "",
                "sender_phone": getattr(sender, "phone", "") or "",
                "caption": caption,
                "receipt_filename": filename,
                "detected_bank": hints["bank"],
                "detected_reference": hints["reference"],
                "detected_amount": hints["amount"],
            }

            if on_receipt is not None:
                await on_receipt(payload)
            else:
                await _forward_via_http(payload)

            logger.info(
                "Forwarded Telegram receipt from %s (file=%s, msg_id=%s)",
                sender_name,
                filename or "text-only",
                event.message.id,
            )
        except Exception:
            logger.exception("Error handling incoming personal Telegram message")

    await client.connect()
    if not await client.is_user_authorized():
        logger.error(
            "TELEGRAM_SESSION_STRING is invalid or expired. "
            "Re-run generate_telegram_session.py to create a new one."
        )
        await client.disconnect()
        return

    global _active_client
    me = await client.get_me()
    _active_client = client
    logger.info(
        "Personal Telegram listener ACTIVE as %s (@%s)",
        getattr(me, "first_name", ""),
        getattr(me, "username", ""),
    )

    try:
        if stop_event is None:
            await client.run_until_disconnected()
        else:
            disconnect_task = asyncio.create_task(client.run_until_disconnected())
            stop_task = asyncio.create_task(stop_event.wait())
            done, pending = await asyncio.wait(
                {disconnect_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
    finally:
        _active_client = None
        await client.disconnect()
        logger.info("Personal Telegram listener stopped.")


if __name__ == "__main__":
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO,
    )
    asyncio.run(run_listener())
