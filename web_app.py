import asyncio
import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import parse_qsl

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from bank_detector import detect_bank
from ocr_engine import read_receipt
from receipt_parser import parse_receipt
import sheets_manager
import userbot_listener
import auto_match
import cbe_receipt
import web_store
from config import (
    BASE_DIR,
    BANK_SMS_HMAC_SECRET,
    BOT_TOKEN,
    INTERNAL_API_SECRET,
    OWNER_TELEGRAM_ID,
    RECEIPTS_DIR,
    WEB_ADMIN_PIN,
    WEB_HOST,
    WEB_PORT,
    WEB_SESSION_SECRET,
    WEB_STAFF_PIN,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

STATIC_DIR = BASE_DIR / "static"
SESSION_COOKIE = "luckyone_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7  # 7 days


# ============================================================
# LIVE WEBSOCKET BROADCASTER
# ============================================================

class ConnectionManager:
    def __init__(self) -> None:
        self.active: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast(self, event: str, data: Dict[str, Any]) -> None:
        if not self.active:
            return
        message = json.dumps({"event": event, "data": data})
        dead: List[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.active.discard(ws)


ws_manager = ConnectionManager()
_userbot_task: Optional[asyncio.Task] = None
_userbot_stop: Optional[asyncio.Event] = None


# ============================================================
# AUTH HELPERS (HMAC-SIGNED COOKIE)
# ============================================================

def _sign_token(role: str, label: str) -> str:
    exp = int(time.time()) + SESSION_MAX_AGE
    payload = f"{role}|{label}|{exp}"
    sig = hmac.new(
        WEB_SESSION_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}|{sig}"


def _verify_token(token: Optional[str]) -> Optional[Dict[str, str]]:
    if not token:
        return None
    parts = token.split("|")
    if len(parts) != 4:
        return None
    role, label, exp_str, sig = parts
    if role not in ("admin", "staff"):
        return None
    try:
        if int(exp_str) < int(time.time()):
            return None
    except ValueError:
        return None
    payload = f"{role}|{label}|{exp_str}"
    expected = hmac.new(
        WEB_SESSION_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return {"role": role, "label": label}


def get_current_user(request: Request) -> Dict[str, str]:
    token = request.cookies.get(SESSION_COOKIE)
    user = _verify_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def require_admin(user: Dict[str, str] = Depends(get_current_user)) -> Dict[str, str]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def require_staff(user: Dict[str, str] = Depends(get_current_user)) -> Dict[str, str]:
    if user["role"] != "staff":
        raise HTTPException(
            status_code=403,
            detail="Staff only. Admin can view records and configure rounds.",
        )
    return user


# ============================================================
# APP LIFESPAN (INIT STORE + PERSONAL TELEGRAM LISTENER)
# ============================================================

async def _auto_match_pending(items=None) -> None:
    if items is None:  # a new SMS arrived: retry waiting receipts
        items = await asyncio.to_thread(web_store.list_inbox_items, "pending", 500)
    for item in items:
        try:
            record, _ = await asyncio.to_thread(auto_match.try_approve, item)
            if not record:
                continue
            synced, note = await asyncio.to_thread(sheets_manager.append_participant_record, record)
            await asyncio.to_thread(web_store.mark_sheet_sync, int(record["id"]), synced, note)
            stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
            await ws_manager.broadcast(
                "record_added", {"record": record, "inbox_id": item["id"], "stats": stats_data}
            )
        except Exception:
            logger.exception("Auto-match failed for inbox item %s", item.get("id"))


_background: Set[asyncio.Task] = set()


async def _collect_then_match() -> None:
    await asyncio.to_thread(cbe_receipt.collect)
    await _auto_match_pending()


async def _handle_incoming_telegram_receipt(payload: Dict[str, Any]) -> Dict[str, Any]:
    item = await asyncio.to_thread(
        web_store.create_inbox_item,
        telegram_message_id=payload.get("telegram_message_id"),
        sender_id=payload.get("sender_id"),
        sender_name=payload.get("sender_name"),
        detected_name=payload.get("detected_name"),
        sender_username=payload.get("sender_username"),
        sender_phone=payload.get("sender_phone"),
        caption=payload.get("caption"),
        receipt_filename=payload.get("receipt_filename"),
        detected_bank=payload.get("detected_bank"),
        detected_reference=payload.get("detected_reference"),
        detected_amount=payload.get("detected_amount"),
    )
    stats = await asyncio.to_thread(web_store.get_dashboard_stats)
    await ws_manager.broadcast("new_receipt", {"item": item, "stats": stats})
    await _auto_match_pending([item])
    return item


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _userbot_task, _userbot_stop

    web_store.initialize_store()
    cbe_receipt.init()
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)

    if userbot_listener.is_configured():
        _userbot_stop = asyncio.Event()
        _userbot_task = asyncio.create_task(
            userbot_listener.run_listener(
                on_receipt=_handle_incoming_telegram_receipt,
                stop_event=_userbot_stop,
            )
        )
        logger.info("Started in-process personal Telegram account listener.")
    else:
        logger.info("Personal Telegram listener not configured yet (running web app only).")

    yield

    if _userbot_stop is not None:
        _userbot_stop.set()
    if _userbot_task is not None:
        try:
            await asyncio.wait_for(_userbot_task, timeout=5)
        except Exception:
            _userbot_task.cancel()


app = FastAPI(title="Luckyone Lottery Portal", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ============================================================
# REQUEST MODELS
# ============================================================

class LoginRequest(BaseModel):
    role: str
    pin: str
    name: str = ""


class ParticipantRecordRequest(BaseModel):
    participant_name: str = ""
    participant_phone: str
    bank_type: str = "Telebirr"
    transaction_reference: str
    amount_received: float
    lucky_numbers: str
    source: str = "web"
    inbox_id: Optional[int] = None
    round_id: Optional[int] = None
    bank_sms_id: Optional[int] = None


class LotteryConfigRequest(BaseModel):
    minimum_number: int
    maximum_number: int
    ticket_price: float
    round_number: str = "1"
    round_id: Optional[int] = None


class RoundCreateRequest(BaseModel):
    round_name: str
    minimum_number: int
    maximum_number: int
    ticket_price: float
    is_active: bool = True


class RoundUpdateRequest(BaseModel):
    round_name: Optional[str] = None
    minimum_number: int
    maximum_number: int
    ticket_price: float


class TelegramInitDataRequest(BaseModel):
    init_data: str


class RejectInboxRequest(BaseModel):
    reason: str
    note: str = ""
    notify_participant: bool = True
    custom_message: str = ""


class SendTelegramCardRequest(BaseModel):
    image_data_url: str
    caption: str = ""


class TelegramReceiptWebhook(BaseModel):
    telegram_message_id: Optional[int] = None
    sender_id: Optional[str] = None
    sender_name: Optional[str] = None
    detected_name: Optional[str] = None
    sender_username: Optional[str] = None
    sender_phone: Optional[str] = None
    caption: Optional[str] = None
    receipt_filename: Optional[str] = None
    detected_bank: Optional[str] = None
    detected_reference: Optional[str] = None
    detected_amount: Optional[float] = None


def _webhook_text(payload: Dict[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        if not isinstance(value, (str, int, float)):
            raise HTTPException(status_code=400, detail=f"Invalid {key} value.")
        return str(value)
    return None


# ============================================================
# FRONTEND ENTRY
# ============================================================

@app.get("/", response_class=HTMLResponse)
async def index():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>Luckyone Web UI missing</h1>", status_code=500)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


# ============================================================
# AUTH ROUTES
# ============================================================

@app.post("/api/login")
async def login(body: LoginRequest, response: Response):
    role = body.role.strip().lower()
    pin = body.pin.strip()

    if role == "admin":
        if not hmac.compare_digest(pin, WEB_ADMIN_PIN):
            raise HTTPException(status_code=401, detail="Invalid Admin PIN.")
        label = body.name.strip() or "Admin"
    elif role == "staff":
        if not hmac.compare_digest(pin, WEB_STAFF_PIN):
            raise HTTPException(status_code=401, detail="Invalid Staff PIN.")
        label = body.name.strip() or "Staff"
    else:
        raise HTTPException(status_code=400, detail="Role must be 'staff' or 'admin'.")

    token = _sign_token(role, label)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return {"ok": True, "role": role, "label": label}


def _verify_telegram_init_data(init_data: str) -> Optional[Dict[str, Any]]:
    """Verify Telegram Mini App initData HMAC-SHA256 using BOT_TOKEN."""
    if not BOT_TOKEN or not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", "")
    if not received_hash:
        return None
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    computed = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, received_hash):
        return None
    try:
        user_obj = json.loads(pairs.get("user", "{}"))
    except ValueError:
        return None
    return user_obj if user_obj.get("id") else None


@app.post("/api/auth/telegram")
async def auth_telegram_miniapp(body: TelegramInitDataRequest, response: Response):
    tg_user = _verify_telegram_init_data(body.init_data)
    if not tg_user:
        raise HTTPException(status_code=401, detail="Invalid Telegram Mini App authentication.")

    tg_id = str(tg_user["id"])
    name = " ".join(
        p for p in [tg_user.get("first_name", ""), tg_user.get("last_name", "")] if p
    ).strip() or tg_user.get("username") or f"TG-{tg_id}"

    role = None
    if OWNER_TELEGRAM_ID and tg_id == str(OWNER_TELEGRAM_ID).strip():
        role = "admin"
    elif web_store.USE_POSTGRES:
        try:
            import database
            if await asyncio.to_thread(database.is_owner, tg_id):
                role = "admin"
            elif await asyncio.to_thread(database.is_admin, tg_id):
                role = "staff"
        except Exception:
            pass

    if not role:
        raise HTTPException(
            status_code=403,
            detail="Only authorized Luckyone staff and admin can open this Mini App.",
        )

    token = _sign_token(role, name)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return {"ok": True, "role": role, "label": name, "via": "telegram_miniapp"}


@app.post("/api/logout")
async def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/me")
async def me(user: Dict[str, str] = Depends(get_current_user)):
    return user


# ============================================================
# STATUS & LIVE STATS
# ============================================================

@app.get("/api/stats")
async def stats(user: Dict[str, str] = Depends(get_current_user)):
    return await asyncio.to_thread(web_store.get_dashboard_stats)


@app.get("/api/rounds")
async def get_rounds(user: Dict[str, str] = Depends(get_current_user)):
    rounds = await asyncio.to_thread(web_store.list_rounds)
    active = next((r for r in rounds if r["is_active"]), rounds[0] if rounds else None)
    return {"rounds": rounds, "active": active}


@app.post("/api/rounds")
async def create_round(
    body: RoundCreateRequest,
    admin: Dict[str, str] = Depends(require_admin),
):
    try:
        rnd = await asyncio.to_thread(
            web_store.create_round,
            round_name=body.round_name,
            minimum_number=body.minimum_number,
            maximum_number=body.maximum_number,
            ticket_price=body.ticket_price,
            is_active=body.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await ws_manager.broadcast("lottery_config_updated", {"round": rnd})
    return {"ok": True, "round": rnd}


@app.put("/api/rounds/{round_id}")
async def edit_round(
    round_id: int,
    body: RoundUpdateRequest,
    admin: Dict[str, str] = Depends(require_admin),
):
    try:
        rnd = await asyncio.to_thread(
            web_store.update_round,
            round_id,
            round_name=body.round_name,
            minimum_number=body.minimum_number,
            maximum_number=body.maximum_number,
            ticket_price=body.ticket_price,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await ws_manager.broadcast("lottery_config_updated", {"round": rnd})
    return {"ok": True, "round": rnd}


@app.post("/api/rounds/{round_id}/activate")
async def set_active_round(
    round_id: int,
    admin: Dict[str, str] = Depends(require_admin),
):
    try:
        rnd = await asyncio.to_thread(web_store.activate_round, round_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    await ws_manager.broadcast("lottery_config_updated", {"round": rnd})
    return {"ok": True, "round": rnd}


@app.get("/api/lottery/config")
async def get_lottery_config(
    round_id: Optional[int] = None,
    user: Dict[str, str] = Depends(get_current_user),
):
    return await asyncio.to_thread(web_store.get_lottery_config, round_id)


@app.put("/api/lottery/config")
async def update_lottery_config(
    body: LotteryConfigRequest,
    admin: Dict[str, str] = Depends(require_admin),
):
    try:
        cfg = await asyncio.to_thread(
            web_store.update_lottery_config,
            minimum_number=body.minimum_number,
            maximum_number=body.maximum_number,
            ticket_price=body.ticket_price,
            round_number=body.round_number,
            round_id=body.round_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    await ws_manager.broadcast("lottery_config_updated", {"config": cfg})
    return {"ok": True, "config": cfg}


@app.get("/api/lottery/numbers")
async def get_lottery_numbers(
    round_id: Optional[int] = None,
    user: Dict[str, str] = Depends(get_current_user),
):
    cfg = await asyncio.to_thread(web_store.get_lottery_config, round_id)
    taken = await asyncio.to_thread(web_store.get_taken_lucky_numbers, cfg["id"])
    return {**cfg, "taken": taken}


@app.post("/api/inbox/upload")
async def upload_manual_receipt(
    file: UploadFile = File(...),
    channel: str = Form("WhatsApp"),
    sender_name: str = Form(""),
    sender_phone: str = Form(""),
    caption: str = Form(""),
    user: Dict[str, str] = Depends(get_current_user),
):
    raw_ext = Path(file.filename or "receipt.png").suffix.lower()
    if raw_ext not in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"}:
        raw_ext = ".png"
    filename = f"manual_{secrets.token_hex(8)}{raw_ext}"
    target_path = Path(RECEIPTS_DIR) / filename
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    target_path.write_bytes(data)
    ocr_text = ""
    try:
        ocr_text = await asyncio.to_thread(read_receipt, target_path)
    except Exception:
        logger.exception("Receipt OCR failed for %s; uploading without OCR hints.", filename)
    parsed = parse_receipt(ocr_text)
    detected_bank, category = detect_bank(ocr_text)

    label = f"[{channel}] {sender_name.strip()}" if sender_name.strip() else f"[{channel}] Participant"
    payload = {
        "telegram_message_id": None,
        "sender_id": channel.lower(),
        "sender_name": label,
        "detected_name": parsed.get("sender_name") or "",
        "sender_username": "",
        "sender_phone": sender_phone.strip(),
        "caption": caption.strip(),
        "receipt_filename": filename,
        "detected_bank": detected_bank if category == "identified" else "",
        "detected_reference": parsed.get("transaction_reference") or "",
        "detected_amount": float(parsed["amount"]) if parsed.get("amount") is not None else None,
    }
    item = await _handle_incoming_telegram_receipt(payload)
    return {"ok": True, "item": item}


@app.get("/api/status")
async def status(user: Dict[str, str] = Depends(get_current_user)):
    userbot_running = bool(_userbot_task and not _userbot_task.done())
    sheet_status = await asyncio.to_thread(sheets_manager.get_status)
    return {
        "database": web_store.backend_name(),
        "google_sheets": sheet_status,
        "telegram_listener": userbot_listener.get_status(running=userbot_running),
        "active_web_clients": len(ws_manager.active),
    }


# ============================================================
# TELEGRAM INBOX (PERSONAL ACCOUNT RECEIPTS)
# ============================================================

@app.get("/api/inbox")
async def get_inbox(
    status: str = "pending",
    limit: int = 100,
    user: Dict[str, str] = Depends(get_current_user),
):
    items = await asyncio.to_thread(web_store.list_inbox_items, status, limit)
    return {"items": items}


@app.post("/api/inbox/{inbox_id}/dismiss")
async def dismiss_inbox(
    inbox_id: int,
    user: Dict[str, str] = Depends(require_staff),
):
    updated = await asyncio.to_thread(web_store.update_inbox_status, inbox_id, "dismissed")
    if not updated:
        raise HTTPException(status_code=404, detail="Inbox item not found.")
    stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
    await ws_manager.broadcast("inbox_updated", {"inbox_id": inbox_id, "status": "dismissed", "stats": stats_data})
    return {"ok": True}


@app.post("/api/inbox/{inbox_id}/reject")
async def reject_inbox(
    inbox_id: int,
    body: RejectInboxRequest,
    user: Dict[str, str] = Depends(require_staff),
):
    item = await asyncio.to_thread(web_store.get_inbox_item, inbox_id)
    if not item:
        raise HTTPException(status_code=404, detail="Inbox item not found.")

    reason = body.reason.strip() or "Payment verification issue"
    note = body.note.strip()

    # Build caution message for participant
    if body.custom_message.strip():
        msg_text = body.custom_message.strip()
    else:
        detail_line = f"\nDetails: {note}" if note else ""
        msg_text = (
            "⚠️ *LUCKYONE PAYMENT CAUTION*\n\n"
            "We could not approve your payment receipt.\n"
            f"Reason: *{reason}*{detail_line}\n\n"
            "Please check your payment and send a valid, clear receipt to continue."
        )

    notified = False
    notify_note = "Participant notification skipped."
    sender_id = str(item.get("sender_id") or "")
    if body.notify_participant and sender_id.lstrip("-").isdigit():
        notified, notify_note = await userbot_listener.send_message_to_user(sender_id, msg_text)

    await asyncio.to_thread(web_store.update_inbox_status, inbox_id, "rejected")

    sheet_ok, sheet_note = await asyncio.to_thread(
        sheets_manager.append_rejected_record,
        {
            "inbox_id": inbox_id,
            "rejected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sender_name": item.get("sender_name", ""),
            "sender_username": item.get("sender_username", ""),
            "sender_phone": item.get("sender_phone", ""),
            "sender_id": sender_id,
            "reason": reason,
            "note": note,
            "detected_reference": item.get("detected_reference", ""),
            "detected_amount": item.get("detected_amount", ""),
            "rejected_by": user["label"],
            "notified": notified,
        },
    )

    stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
    await ws_manager.broadcast(
        "inbox_updated",
        {"inbox_id": inbox_id, "status": "rejected", "stats": stats_data},
    )
    return {
        "ok": True,
        "notified": notified,
        "notify_note": notify_note,
        "sheet_synced": sheet_ok,
        "sheet_note": sheet_note,
        "message_sent": msg_text,
        "stats": stats_data,
    }


@app.post("/api/records/{receipt_id}/send-telegram-card")
async def send_telegram_card(
    receipt_id: int,
    body: SendTelegramCardRequest,
    user: Dict[str, str] = Depends(require_staff),
):
    records = await asyncio.to_thread(web_store.list_participant_records, "", 5000)
    target = next((r for r in records if int(r["id"]) == int(receipt_id)), None)
    if not target:
        raise HTTPException(status_code=404, detail="Record not found.")

    sender_id = str(target.get("telegram_sender_id") or "")
    if not sender_id.lstrip("-").isdigit():
        raise HTTPException(
            status_code=400,
            detail="This record is not linked to a Telegram chat ID. Use Download PNG or WhatsApp/Copy instead.",
        )

    raw_url = body.image_data_url or ""
    if "," in raw_url:
        raw_url = raw_url.split(",", 1)[1]
    try:
        img_bytes = base64.b64decode(raw_url)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid ticket card image data.")

    ok, note = await userbot_listener.send_photo_to_user(
        sender_id=sender_id,
        image_bytes=img_bytes,
        filename=f"luckyone-ticket-{receipt_id}.png",
        caption=body.caption or f"🎟️ Your Luckyone Lottery Ticket #{receipt_id}",
    )
    if not ok:
        raise HTTPException(status_code=503, detail=note)
    return {"ok": True, "message": note}


@app.get("/api/receipt-image/{filename}")
async def serve_receipt_image(
    filename: str,
    user: Dict[str, str] = Depends(get_current_user),
):
    # Prevent path traversal
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    file_path = (Path(RECEIPTS_DIR) / safe_name).resolve()
    if not str(file_path).startswith(str(Path(RECEIPTS_DIR).resolve())) or not file_path.exists():
        raise HTTPException(status_code=404, detail="Receipt image not found.")
    media_type, _ = mimetypes.guess_type(str(file_path))
    return FileResponse(str(file_path), media_type=media_type or "application/octet-stream")


@app.post("/api/internal/telegram-receipt")
async def internal_telegram_receipt(
    body: TelegramReceiptWebhook,
    x_internal_secret: Optional[str] = Header(default=None),
):
    if not x_internal_secret or not secrets.compare_digest(x_internal_secret, INTERNAL_API_SECRET):
        raise HTTPException(status_code=401, detail="Invalid internal secret.")
    item = await _handle_incoming_telegram_receipt(body.model_dump())
    return {"ok": True, "item": item}


@app.post("/api/internal/bank-sms")
async def internal_bank_sms(request: Request):
    if not BANK_SMS_HMAC_SECRET:
        raise HTTPException(status_code=503, detail="Bank SMS webhook is not configured.")

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > 65536:
        raise HTTPException(status_code=413, detail="SMS payload is too large.")
    raw_body = await request.body()
    if len(raw_body) > 65536:
        raise HTTPException(status_code=413, detail="SMS payload is too large.")

    signature = request.headers.get("x-signature", "").strip().lower()
    expected_signature = hmac.new(
        BANK_SMS_HMAC_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Request body must be valid JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object.")

    sender = _webhook_text(payload, "from", "sender")
    message = _webhook_text(payload, "text", "message", "body")
    if not sender or not sender.strip() or not message or not message.strip():
        raise HTTPException(status_code=400, detail="SMS sender and message are required.")
    if len(sender) > 256 or len(message) > 8192:
        raise HTTPException(status_code=400, detail="SMS sender or message is too long.")

    item, created = await asyncio.to_thread(
        web_store.create_bank_sms_item,
        sender=sender.strip(),
        message=message,
        sent_stamp=_webhook_text(payload, "sentStamp", "sent_at"),
        received_stamp=_webhook_text(payload, "receivedStamp", "received_at"),
        sim=_webhook_text(payload, "sim"),
        payload_hash=hashlib.sha256(raw_body).hexdigest(),
    )
    if created:
        stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
        await ws_manager.broadcast("new_bank_sms", {"item": item, "stats": stats_data})
        task = asyncio.create_task(_collect_then_match())
        _background.add(task)
        task.add_done_callback(_background.discard)
    return {"ok": True, "id": item["id"], "duplicate": not created}


@app.get("/api/admin/bank-sms")
async def get_bank_sms(
    status: Optional[str] = None,
    limit: int = 200,
    admin: Dict[str, str] = Depends(require_admin),
):
    items = await asyncio.to_thread(web_store.list_bank_sms_items, status, min(max(limit, 1), 500))
    return {"items": items}


@app.post("/api/admin/bank-sms/{sms_id}/dismiss")
async def dismiss_bank_sms(
    sms_id: int,
    admin: Dict[str, str] = Depends(require_admin),
):
    updated = await asyncio.to_thread(web_store.dismiss_bank_sms_item, sms_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Bank SMS not found.")
    stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
    await ws_manager.broadcast(
        "bank_sms_updated",
        {"sms_id": sms_id, "status": "dismissed", "stats": stats_data},
    )
    return {"ok": True}


@app.get("/api/ft/{ft}")
async def get_ft_payment(ft: str, user: Dict[str, str] = Depends(get_current_user)):
    row = await asyncio.to_thread(cbe_receipt.lookup, ft)
    if not row:
        return {"found": False}
    sms = await asyncio.to_thread(web_store.list_bank_sms_items, "pending", 200)
    return {"found": True, "used": not any(s["id"] == row["sms_id"] for s in sms), **row}


@app.get("/api/bank-sms/available")
async def get_available_bank_sms(
    search: str = "",
    limit: int = 20,
    amount: Optional[float] = None,
    staff: Dict[str, str] = Depends(require_staff),
):
    items = await asyncio.to_thread(
        web_store.list_available_bank_sms_items,
        search[:200],
        min(max(limit, 1), 50),
        amount,
    )
    return {"items": items}


# ============================================================
# PARTICIPANT RECORDS (STAFF FORM + ADMIN TABLE + SHEET SYNC)
# ============================================================

@app.get("/api/records")
async def list_records(
    search: str = "",
    limit: int = 500,
    user: Dict[str, str] = Depends(get_current_user),
):
    records = await asyncio.to_thread(web_store.list_participant_records, search, limit)
    return {"records": records, "total": len(records)}


@app.post("/api/records")
async def create_record(
    body: ParticipantRecordRequest,
    user: Dict[str, str] = Depends(require_staff),
):
    try:
        record = await asyncio.to_thread(
            web_store.create_participant_record,
            participant_name=body.participant_name,
            participant_phone=body.participant_phone,
            bank_type=body.bank_type,
            transaction_reference=body.transaction_reference,
            amount_received=body.amount_received,
            lucky_numbers_raw=body.lucky_numbers,
            recorded_by=user["label"],
            source=body.source or "web",
            inbox_id=body.inbox_id,
            round_id=body.round_id,
            bank_sms_id=body.bank_sms_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Sync immediately to Google Sheet (non-blocking thread)
    synced, sync_note = await asyncio.to_thread(
        sheets_manager.append_participant_record,
        record,
    )
    await asyncio.to_thread(web_store.mark_sheet_sync, int(record["id"]), synced, sync_note)
    record["sheet_synced"] = synced
    record["sheet_sync_note"] = sync_note

    stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
    await ws_manager.broadcast(
        "record_added",
        {
            "record": record,
            "inbox_id": body.inbox_id,
            "stats": stats_data,
        },
    )
    if body.bank_sms_id is not None:
        await ws_manager.broadcast(
            "bank_sms_updated",
            {"sms_id": body.bank_sms_id, "status": "recorded"},
        )

    return {
        "ok": True,
        "record": record,
        "sheet_synced": synced,
        "sheet_sync_note": sync_note,
        "stats": stats_data,
    }


@app.delete("/api/records/{receipt_id}")
async def delete_record(
    receipt_id: int,
    admin: Dict[str, str] = Depends(require_admin),
):
    deleted = await asyncio.to_thread(web_store.delete_participant_record, receipt_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Record not found.")
    stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
    await ws_manager.broadcast("record_deleted", {"receipt_id": receipt_id, "stats": stats_data})
    return {"ok": True, "stats": stats_data}


# ============================================================
# GOOGLE SHEETS DIRECT VIEW & FULL SYNC (ADMIN)
# ============================================================

@app.get("/api/sheet/records")
async def get_sheet_records(admin: Dict[str, str] = Depends(require_admin)):
    return await asyncio.to_thread(sheets_manager.get_sheet_records)


@app.post("/api/sheet/sync")
async def sync_sheet(admin: Dict[str, str] = Depends(require_admin)):
    records = await asyncio.to_thread(web_store.list_participant_records, "", 10000)
    ok, message, count = await asyncio.to_thread(sheets_manager.sync_all_records, records)
    if ok:
        for r in records:
            await asyncio.to_thread(web_store.mark_sheet_sync, int(r["id"]), True, "Bulk synced")
    return {"ok": ok, "message": message, "count": count}


# ============================================================
# LIVE WEBSOCKET ENDPOINT
# ============================================================

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    token = ws.cookies.get(SESSION_COOKIE)
    user = _verify_token(token)
    if not user:
        await ws.close(code=1008)
        return

    await ws_manager.connect(ws)
    try:
        stats_data = await asyncio.to_thread(web_store.get_dashboard_stats)
        await ws.send_text(json.dumps({"event": "connected", "data": {"stats": stats_data}}))
        while True:
            # Keep connection alive; ignore client pings
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=WEB_HOST, port=WEB_PORT)
