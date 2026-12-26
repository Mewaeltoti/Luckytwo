import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_TELEGRAM_ID = os.getenv("OWNER_TELEGRAM_ID", "")

BASE_DIR = Path(__file__).resolve().parent

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
RECEIPTS_DIR = DATA_DIR / "receipts"
EXPORT_DIR = DATA_DIR / "exports"

for folder in (DATA_DIR, RECEIPTS_DIR, EXPORT_DIR):
    folder.mkdir(parents=True, exist_ok=True)

SUPPORTED_CURRENCIES = [
    "ETB", "USD", "EUR", "GBP", "KES", "SAR", "AED"
]

OCR_LANGUAGES = "eng+amh"

PROVIDERS = [
    "Telebirr",
    "CBE",
    "Awash",
    "Dashen",
    "Other Banks",
]

# Web App & Dashboard
WEB_HOST = os.getenv("WEB_HOST", "0.0.0.0")
WEB_PORT = int(os.getenv("PORT", os.getenv("WEB_PORT", "8000")))
WEB_ADMIN_PIN = os.getenv("WEB_ADMIN_PIN", "admin123")
WEB_STAFF_PIN = os.getenv("WEB_STAFF_PIN", "staff123")
WEB_SESSION_SECRET = os.getenv("WEB_SESSION_SECRET", "luckyone-change-this-secret-in-prod")
INTERNAL_API_SECRET = os.getenv("INTERNAL_API_SECRET", WEB_SESSION_SECRET)
BANK_SMS_HMAC_SECRET = os.getenv("BANK_SMS_HMAC_SECRET", "").strip()

# Google Sheets Integration (Service Account)
GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "").strip()
GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
GOOGLE_SHEET_TAB = os.getenv("GOOGLE_SHEET_TAB", "Participants").strip() or "Participants"

# Personal Telegram Account Listener (Telethon Userbot)
TELEGRAM_API_ID = os.getenv("TELEGRAM_API_ID", "").strip()
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH", "").strip()
TELEGRAM_SESSION_STRING = os.getenv("TELEGRAM_SESSION_STRING", "").strip()
USERBOT_ENABLED = os.getenv("USERBOT_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
WEB_INTERNAL_URL = os.getenv("WEB_INTERNAL_URL", f"http://127.0.0.1:{WEB_PORT}").rstrip("/")
