"""
Seed realistic mock lottery data for local testing.
Run: python seed_mock_data.py
Safe to re-run (skips records that already exist).
"""

import struct
import zlib
from pathlib import Path

from config import RECEIPTS_DIR
import web_store


def make_placeholder_png(path: Path, rgb=(16, 185, 129), size=240):
    """Create a tiny valid PNG file with no Pillow dependency."""
    r, g, b = rgb
    raw = b"".join(b"\x00" + bytes((r, g, b)) * size for _ in range(size))

    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack("!IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def seed():
    web_store.initialize_store()
    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)

    rounds = web_store.list_rounds()
    r1 = next((r for r in rounds if r["round_name"] == "Round 1"), rounds[0])
    r2 = next((r for r in rounds if r["round_name"] == "Round 2"), None)
    if not r2:
        r2 = web_store.create_round(
            round_name="Round 2",
            minimum_number=1,
            maximum_number=250,
            ticket_price=250,
            is_active=True,
        )

    mock_records = [
        dict(participant_name="Abebe Bekele", participant_phone="0911223344", bank_type="Telebirr",
             transaction_reference="FT24010AB11", amount_received=100, lucky_numbers_raw="07", round_id=r1["id"]),
        dict(participant_name="Sara Tadesse", participant_phone="0922334455", bank_type="Commercial Bank of Ethiopia",
             transaction_reference="FT24010CB22", amount_received=200, lucky_numbers_raw="12, 13", round_id=r1["id"]),
        dict(participant_name="", participant_phone="0933445566", bank_type="Awash Bank",
             transaction_reference="FT24010AW33", amount_received=100, lucky_numbers_raw="45", round_id=r1["id"]),
        dict(participant_name="Dawit Hailu", participant_phone="0944556677", bank_type="Telebirr",
             transaction_reference="FT24020TB44", amount_received=500, lucky_numbers_raw="07, 88", round_id=r2["id"]),
        dict(participant_name="Hana Mekonnen", participant_phone="0955667788", bank_type="Commercial Bank of Ethiopia",
             transaction_reference="FT24020CB55", amount_received=250, lucky_numbers_raw="105", round_id=r2["id"]),
        dict(participant_name="Yonas Girma", participant_phone="0966778899", bank_type="Dashen Bank",
             transaction_reference="FT24020DS66", amount_received=250, lucky_numbers_raw="200", round_id=r2["id"]),
    ]

    added_records = 0
    for rec in mock_records:
        try:
            web_store.create_participant_record(recorded_by="MockAdmin", source="telegram_personal", **rec)
            added_records += 1
        except ValueError:
            pass

    existing_inbox = web_store.list_inbox_items(status="pending")
    added_inbox = 0
    if len(existing_inbox) < 3:
        mock_receipts = [
            ("mock_telebirr.png", (16, 185, 129), "100100", "Kebede Alemu", "kebede_a", "0912345678",
             "Telebirr paid 250 ETB Ref: FT998811", "Telebirr", "FT998811", 250.0),
            ("mock_cbe.png", (99, 102, 241), "100200", "Meron Desta", "meron_d", "0923456789",
             "CBE transfer 500 ETB Ref: FT776622", "Commercial Bank of Ethiopia", "FT776622", 500.0),
            ("mock_awash.png", (245, 158, 11), "100300", "Biniam Tesfaye", "biniam_t", "0934567890",
             "Awash sent 250 ETB please give #19", "Awash Bank", "FT554433", 250.0),
        ]
        for fname, color, sid, sname, suname, sphone, cap, bank, ref, amt in mock_receipts:
            make_placeholder_png(Path(RECEIPTS_DIR) / fname, rgb=color)
            web_store.create_inbox_item(
                sender_id=sid,
                sender_name=sname,
                sender_username=suname,
                sender_phone=sphone,
                caption=cap,
                receipt_filename=fname,
                detected_bank=bank,
                detected_reference=ref,
                detected_amount=amt,
            )
            added_inbox += 1

    print(f"Seeded OK: {added_records} new records, {added_inbox} waiting receipts across {len(web_store.list_rounds())} rounds.")


if __name__ == "__main__":
    seed()
