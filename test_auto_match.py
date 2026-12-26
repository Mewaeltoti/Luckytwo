import os, tempfile
os.environ.update(DATA_DIR=tempfile.mkdtemp(), DATABASE_URL="", TRUSTED_SMS_SENDERS="127", AUTO_APPROVE="true")
import web_store
from auto_match import parse_bank_sms, try_approve

BOA = "Your account 1*****11 was credited with ETB 14,000.00 by Test Person. Available Balance: ETB 14,030.40.\nReceipt: https://cs.bankofabyssinia.com/slip/?trx=FT00000AAAA012345"
CBE = "You have received ETB 5,000.00 from account 1********1111 (Test Person) to your account 1********2222. Your current balance is ETB 5,003.45. https://mbreciept.cbe.com.et/v2-TESTcode123"
TB = "You have received  ETB 500.00 by transaction number TEST12ABCD on 2026-12-23 14:09:19 from Commercial Bank of Ethiopia to your telebirr Account."

assert parse_bank_sms(BOA) == {"bank": "Bank of Abyssinia", "amount": 14000.0, "reference": "FT00000AAAA0"}
assert parse_bank_sms(CBE)["amount"] == 5000.0 and parse_bank_sms(CBE)["reference"] == "v2-TESTcode123"
assert parse_bank_sms(TB) == {"bank": "Telebirr", "amount": 500.0, "reference": "TEST12ABCD"}

web_store.initialize_store()
web_store.create_bank_sms_item(sender="127", message=TB, sent_stamp=None, received_stamp=None, sim=None, payload_hash="a")
def receipt():
    return web_store.create_inbox_item(sender_name="Test", sender_phone="0900000000", detected_reference="TEST12ABCD")
rec, why = try_approve(receipt()); assert rec, why
rec2, why = try_approve(receipt()); assert rec2 is None  # same SMS can't be reused
print("all passed:", rec["lucky_numbers"], why)
