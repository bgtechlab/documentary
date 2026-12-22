"""Telegram suchna. TELEGRAM_BOT_TOKEN aur TELEGRAM_CHAT_ID na ho to chup-chaap kuch nahi karta."""
import os

import requests


def send(text):
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat):
        print("[bot] Telegram secrets nahi - suchna skip. bot_token=%s chat_id=%s" % (bool(token), bool(chat)))
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": text[:4000]}, timeout=30)
        if r.status_code == 200:
            return True
        print("[bot] Telegram fail: HTTP", r.status_code, r.json().get("description", ""))
    except Exception as e:  # URL me token hota hai, isliye poora error nahi chhapte
        print("[bot] Telegram fail:", type(e).__name__)
    return False
