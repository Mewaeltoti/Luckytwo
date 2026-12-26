"""Open CBE receipt links from bank SMS and save the FT number, amount and date."""
import logging
import os
import re
import threading

import web_store

logger = logging.getLogger(__name__)
_lock = threading.Lock()
LINK = re.compile(r"https://mbreci?e?i?pt\.cbe\.com\.et/([A-Za-z0-9_-]{6,})")


def _run(sql, args=()):
    if web_store.USE_POSTGRES:
        with web_store._pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql.replace("?", "%s"), args)
                return [dict(r) for r in cur.fetchall()] if cur.description else []
    with web_store._sqlite_conn() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def init():
    _run("""CREATE TABLE IF NOT EXISTS cbe_payments (
        ft TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, sms_id INTEGER NOT NULL,
        amount REAL NOT NULL, paid_at TEXT, payer TEXT)""")


def lookup(ft):
    init()
    rows = _run("SELECT * FROM cbe_payments WHERE ft = ?", (ft.strip().upper(),))
    return rows[0] if rows else None


def ft_for_code(code):
    init()
    rows = _run("SELECT ft FROM cbe_payments WHERE code = ?", (code,))
    return rows[0]["ft"] if rows else None


def parse_page(text):
    t = " ".join(text.split())
    ft = re.search(r"\bFT[A-Z0-9]{10}\b", t)
    amount = re.search(r"Transferred Amount\s*:?\s*([\d,]+\.\d{2})\s*ETB", t)
    receiver = re.search(r"Receiver\s*:?.+?Account\s*:?\s*\d\*+(\d{4})", t)
    payer = re.search(r"Payer\s*:?\s*(.+?)\s*Account", t)
    date = re.search(r"Payment Date & Time\s*:?\s*(\w{3} \d{1,2}, \d{4},? \d{1,2}:\d{2}\s*[AP]M)", t)
    if not (ft and amount and receiver):
        return None
    return {"ft": ft[0], "amount": float(amount[1].replace(",", "")), "receiver": receiver[1],
            "payer": payer[1] if payer else "", "paid_at": date[1] if date else ""}


def fetch_text(url):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(url, timeout=30000)
            page.wait_for_selector("text=Transferred Amount", timeout=30000)
            return page.inner_text("body")
        finally:
            browser.close()


def collect(limit=10):
    """Fetch links of pending trusted SMS not saved yet (failures retry next time)."""
    from auto_match import _trusted, parse_bank_sms

    mine = {a.strip() for a in os.getenv("CBE_ACCOUNT_LAST4", "").split(",") if a.strip()}
    with _lock:
        done = 0
        for sms in web_store.list_bank_sms_items(status="pending", limit=200):
            link = LINK.search(sms["message"])
            if done >= limit or not link or not _trusted(sms["sender"]) or ft_for_code(link[1]):
                continue
            done += 1
            try:
                page = parse_page(fetch_text(link[0]))
                info = parse_bank_sms(sms["message"])
                if not page or page["receiver"] not in mine or not info or info["amount"] != page["amount"]:
                    logger.warning("SMS %s: receipt page unreadable or does not match", sms["id"])
                    continue
                _run("INSERT INTO cbe_payments (ft, code, sms_id, amount, paid_at, payer) "
                     "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                     (page["ft"], link[1], sms["id"], page["amount"], page["paid_at"], page["payer"]))
            except Exception:
                logger.exception("Could not open receipt for SMS %s", sms["id"])
