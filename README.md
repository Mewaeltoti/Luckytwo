# Luckyone — Lottery Web Portal, Google Sheets Sync & Telegram Listener

This repo now includes:
1. **`bot.py`** — Your existing Telegram bot (unchanged).
2. **`web_app.py`** — FastAPI web portal with:
   - **Staff Desk**: record participant name, phone number, bank, transaction reference, paid amount (Birr/ETB), and lucky number(s), with duplicate reference & lucky-number protection.
   - **Admin Dashboard**: live participant counter, total ETB collected, bank breakdown, searchable table, CSV export, delete action, and direct **Google Sheet** live viewer + bulk sync button.
   - **Real-time WebSocket updates**: every open staff/admin browser updates instantly.
3. **`sheets_manager.py`** — Real-time sync to Google Sheets via Service Account API.
4. **`userbot_listener.py`** — Connects to your **normal personal Telegram account** (via Telethon) and forwards every incoming private receipt (photo/PDF/payment text) straight into the staff web queue in real time.
5. **`ocr_engine.py`** — Sends receipt images to the OCR.space API to suggest labeled payer name, bank, amount, and transaction reference; staff confirm each field before filing.

## Quick Setup

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure `.env`
Copy `.env.example` to `.env` and fill in your values.
- For quick local testing, `DATABASE_URL` can be left empty (uses SQLite automatically at `DATA_DIR/luckyone_web.db`).
- On Railway / production, keep `DATABASE_URL` set so the web app shares PostgreSQL directly with `bot.py`.

### 3. Connect Google Sheets (Service Account)
1. Go to Google Cloud Console → create a project → enable **Google Sheets API** and **Google Drive API**.
2. Create a **Service Account** → generate a JSON key.
3. Open your Google Sheet → click **Share** → add the service account email (ends with `@...iam.gserviceaccount.com`) as **Editor**.
4. Copy the Sheet ID from the URL (`https://docs.google.com/spreadsheets/d/<SHEET_ID>/edit`) into `GOOGLE_SHEET_ID`.
5. Put the JSON key path in `GOOGLE_SERVICE_ACCOUNT_FILE` (local) or paste the raw JSON string into `GOOGLE_SERVICE_ACCOUNT_JSON` (Railway).

### 4. Connect Your Personal Telegram Account
Because standard Telegram bots cannot read DMs sent to your personal account, we use Telethon:
1. Go to https://my.telegram.org → **API development tools** → copy your `api_id` and `api_hash`.
2. Run once locally:
   ```bash
   python generate_telegram_session.py
   ```
3. Enter your phone number & OTP code, then copy `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, and `TELEGRAM_SESSION_STRING` into `.env` (or Railway Variables).

### 5. Run the Web Portal
```bash
python web_app.py
```
Open `http://localhost:8000` in your browser.
- When `TELEGRAM_SESSION_STRING` is configured, `web_app.py` automatically starts the personal Telegram listener in the background.
- You can also run it as a separate worker if desired: `python userbot_listener.py`.

### Forward Bank SMS to the Webhook
The web app accepts authenticated SMS-forwarder POST requests at
`https://<your-domain>/api/internal/bank-sms`. Set `BANK_SMS_HMAC_SECRET` in
your app environment to a long random secret, then enter the same secret in the
SMS forwarder’s HMAC-SHA-256 setting. Keep HMAC signing enabled and use the
forwarder’s default JSON template (`from`, `text`, `sentStamp`, `receivedStamp`,
and `sim`). The endpoint stores each message as pending and safely ignores
retries of the same request; it does not automatically approve a payment.

When an SMS is received, it appears immediately in the admin dashboard under
**Bank SMS Inbox** and also remains in that inbox after page refresh. Admin
users can dismiss a SMS after reviewing it.

When staff enter a transaction reference, the app also suggests matching
unused bank SMS. Staff can choose an explicit reference, a receipt-link code,
or the full SMS text; after the participant record is saved, that SMS is marked
as used and no longer offered. This helps avoid reusing the same SMS but does
not independently verify that a payment reached the receiving account.

Receipt screenshots are uploaded to OCR.space for reading (needs internet and
`OCR_SPACE_API_KEY`). Staff confirm the details before saving.

### Running on Railway
- Service 1 (existing bot): `python bot.py`
- Service 2 (web portal + live personal Telegram listener): `uvicorn web_app:app --host 0.0.0.0 --port $PORT`
