"""
Run this script ONCE locally on your computer to connect your normal personal
Telegram account and print a TELEGRAM_SESSION_STRING for your .env / Railway vars.

Steps:
1. Go to https://my.telegram.org -> API development tools
2. Copy your API ID and API Hash
3. Run: python generate_telegram_session.py
4. Enter your phone number (e.g. +2519...) and the OTP code Telegram sends you
5. Copy the printed TELEGRAM_SESSION_STRING into your .env or Railway Variables.
"""

import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession


async def main():
    print("=== Luckyone Personal Telegram Listener Setup ===")
    api_id_raw = input("Enter TELEGRAM_API_ID: ").strip()
    api_hash = input("Enter TELEGRAM_API_HASH: ").strip()

    if not api_id_raw.isdigit() or not api_hash:
        print("Error: valid numeric API ID and non-empty API Hash are required.")
        return

    async with TelegramClient(StringSession(), int(api_id_raw), api_hash) as client:
        session_str = client.session.save()
        me = await client.get_me()
        print("\nSuccess! Connected as:", me.first_name, f"(@{me.username})" if me.username else "")
        print("\nCopy this into your .env or Railway Variables:\n")
        print(f"TELEGRAM_API_ID={api_id_raw}")
        print(f"TELEGRAM_API_HASH={api_hash}")
        print(f"TELEGRAM_SESSION_STRING={session_str}")
        print("\nKeep TELEGRAM_SESSION_STRING secret! Never commit it to Git.")


if __name__ == "__main__":
    asyncio.run(main())
