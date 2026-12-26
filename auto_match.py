"""Match Telegram receipts to bank SMS and (optionally) issue lucky numbers.

AUTO_APPROVE=false (default): only logs what it would approve.
TRUSTED_SMS_SENDERS: exact SMS sender IDs of your banks, comma separated.
"""
import logging
import os
import random
import re
import threading

import web_store

logger = logging.getLogger(__name__)
_lock = threading.Lock()  # one app instance only


def _money(s):
    return float(s.replace(",", ""))


def parse_bank_sms(message):
    """Return {bank, amount, reference} for incoming money, else None."""
    text = " ".join((message or "").split())

    m = re.search(r"was credited with ETB ([\d,]+\.\d{2})", text, re.I)
    ref = re.search(r"https://cs\.bankofabyssinia\.com/slip/\?trx=(FT[A-Z0-9]{10})\d{5}\b", text)
    if m and ref:
        return {"bank": "Bank of Abyssinia", "amount": _money(m[1]), "reference": ref[1]}

    m = re.search(r"received ETB ([\d,]+\.\d{2}) by transaction number ([A-Z0-9]{8,})", text, re.I)
    if m and "telebirr" in text.lower():
        return {"bank": "Telebirr", "amount": _money(m[1]), "reference": m[2].upper()}

    m = re.search(r"received ETB ([\d,]+\.\d{2}) from account", text, re.I)
    ref = re.search(r"https://mbreci?e?i?pt\.cbe\.com\.et/([A-Za-z0-9_-]{6,})", text)
    if m and ref:
        # SMS has only a link code; use the FT number once the link was opened
        import cbe_receipt
        return {"bank": "Commercial Bank of Ethiopia", "amount": _money(m[1]),
                "reference": cbe_receipt.ft_for_code(ref[1]) or ref[1]}
    return None


def _trusted(sender):
    allowed = {s.strip().lower() for s in os.getenv("TRUSTED_SMS_SENDERS", "").split(",") if s.strip()}
    return sender.strip().lower() in allowed


def _search_term(ref):
    import cbe_receipt
    row = cbe_receipt.lookup(ref)
    return row["code"] if row else ref


def try_approve(item):
    """Return (record_or_None, reason) for one pending inbox item."""
    with _lock:
        ref = (item.get("detected_reference") or "").strip()
        if not ref:
            return None, "no reference read from receipt"
        matches = []
        for sms in web_store.list_available_bank_sms_items(search=_search_term(ref), limit=50):
            info = parse_bank_sms(sms["message"])
            if info and info["reference"].lower() == ref.lower() and _trusted(sms["sender"]):
                matches.append((sms, info))
        if len(matches) != 1:
            return None, "no unique trusted SMS match"
        sms, info = matches[0]

        phone = (item.get("sender_phone") or "").strip()
        if not phone:
            return None, "phone number missing"
        cfg = web_store.get_active_round()
        price = round(float(cfg.get("ticket_price") or 0) * 100)
        paid = round(info["amount"] * 100)
        if price <= 0 or paid < price or paid % price:
            return None, "amount is not a multiple of the ticket price"
        count = paid // price
        taken = set(web_store.get_taken_lucky_numbers(cfg["id"]))
        free = [n for n in range(cfg["minimum_number"], cfg["maximum_number"] + 1) if n not in taken]
        if count > len(free):
            return None, "not enough free numbers"
        numbers = random.SystemRandom().sample(free, count)

        if os.getenv("AUTO_APPROVE", "false").lower() != "true":
            logger.info("WOULD approve inbox %s: ref %s, %s number(s)", item["id"], info["reference"], count)
            return None, "suggest only"

        record = web_store.create_participant_record(
            participant_name=item.get("sender_name") or "",
            participant_phone=phone,
            bank_type=info["bank"],
            transaction_reference=info["reference"],
            amount_received=info["amount"],
            lucky_numbers_raw=" ".join(map(str, numbers)),
            recorded_by="auto",
            inbox_id=item["id"],
            round_id=cfg["id"],
            bank_sms_id=sms["id"],
        )
        return record, "approved"
