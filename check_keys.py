"""Har key ko ek chhoti request se jaancho aur Telegram par result bhejo. Key ki value kabhi nahi chhapti."""
import os

import requests

import ai
import notify

lines = []
for n, key in enumerate(ai.gemini_keys(), 1):
    try:
        r = requests.post(f"{ai.GEMINI}/{ai.GEMINI_MODEL}:generateContent", headers={"x-goog-api-key": key},
                          json={"contents": [{"parts": [{"text": "Say OK"}]}]}, timeout=60)
        lines.append(f"Gemini key {n}: " + ("OK" if r.status_code == 200 else f"HTTP {r.status_code}"))
    except Exception as e:
        lines.append(f"Gemini key {n}: {type(e).__name__}")
if not ai.gemini_keys():
    lines.append("Gemini: key nahi mili")
for name, env, url in (("Groq", "GROQ_API_KEY", ai.GROQ + "/models"),
                       ("OpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/key")):
    key = os.getenv(env, "").strip()
    if not key:
        lines.append(f"{name}: key nahi mili")
        continue
    try:
        r = requests.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=60)
        lines.append(f"{name}: " + ("OK" if r.status_code == 200 else f"HTTP {r.status_code}"))
    except Exception as e:
        lines.append(f"{name}: {type(e).__name__}")
for line in lines:
    print("RESULT", line)
print("RESULT Telegram:", "OK" if notify.send("Documentary Bot key jaanch\n" + "\n".join(lines)) else "nahi gaya")
