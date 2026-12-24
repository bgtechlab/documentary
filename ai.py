"""AI se JSON: saari Gemini keys baari-baari, phir Groq, phir OpenRouter."""
import json
import os
import re
import time

import requests

GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
GROQ = "https://api.groq.com/openai/v1"
# Lambi script ke liye kram; GEMINI_MODELS (comma se) se badal sakte hain
GEMINI_MODELS = [m.strip() for m in (os.getenv("GEMINI_MODELS") or
                 "gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite").split(",") if m.strip()]
GEMINI_MODEL = GEMINI_MODELS[0]


def log(*a):
    print("[bot]", *a, flush=True)


def gemini_keys(env=os.environ):
    """GEMINI_API_KEY, GEMINI_API_KEY_1.._5 (ya comma se alag kai keys)."""
    names = ["GEMINI_API_KEY"] + [f"GEMINI_API_KEY{sep}{i}" for i in range(1, 6) for sep in ("_", "")]
    keys = [k.strip() for n in names for k in (env.get(n) or "").split(",")]
    return list(dict.fromkeys(k for k in keys if k))


def has_any_key():
    return bool(gemini_keys() or os.getenv("GROQ_API_KEY", "").strip() or os.getenv("OPENROUTER_API_KEY", "").strip())


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def gemini(prompt, keys, waits=(0, 30, 90)):
    """GEMINI_MODELS kram se. Server busy (503) ho to ruk kar dobara; limit khatam ho to agla model."""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8}}
    last = "koi key nahi"
    for model in GEMINI_MODELS:
        live = list(enumerate(keys, 1))
        for wait in waits:
            if not live:
                break
            time.sleep(wait)
            for n, key in list(live):
                try:
                    r = requests.post(f"{GEMINI}/{model}:generateContent", headers={"x-goog-api-key": key},
                                      json=body, timeout=180)
                    if r.status_code != 200:
                        last = f"{model} key{n}: HTTP {r.status_code}"
                        log("Gemini:", last)
                        if r.status_code < 500:  # limit khatam / galat key: is key ko chhodo
                            live.remove((n, key))
                        continue
                    return parse_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                except Exception as e:
                    last = f"{model} key{n}: {type(e).__name__}"
                    log("Gemini:", last)
    raise RuntimeError("Gemini failed: " + last)


def _chat(name, url, key, models, prompt, extra):
    last = "koi model nahi"
    for model in models:
        for attempt in (1, 2):
            try:
                r = requests.post(url, headers={"Authorization": f"Bearer {key}"}, timeout=180,
                                  json={"model": model, "temperature": 0.8,
                                        "messages": [{"role": "user", "content": prompt}], **extra})
                if r.status_code != 200:
                    last = f"{model}: HTTP {r.status_code} {r.text[:150]}"
                    log(name + ":", last)
                    if r.status_code in (429, 500, 502, 503) and attempt == 1:
                        time.sleep(30)
                        continue
                    break
                return parse_json(r.json()["choices"][0]["message"]["content"])
            except Exception as e:
                last = f"{model}: {type(e).__name__}"
                log(name + ":", last)
                break
    raise RuntimeError(f"{name} failed: {last}")


def groq_models(key):
    wanted = [m.strip() for m in (os.getenv("GROQ_MODEL") or
              "openai/gpt-oss-120b,llama-3.3-70b-versatile,openai/gpt-oss-20b").split(",") if m.strip()]
    try:
        r = requests.get(f"{GROQ}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
        live = {m["id"] for m in r.json()["data"]}
        return [m for m in wanted if m in live] or wanted
    except Exception as e:
        log("Groq model list failed:", type(e).__name__)
        return wanted


def groq(prompt, key):
    # response_format nahi: lambe Hindi jawab par Groq "Failed to validate JSON" deta tha
    last = None
    for model in groq_models(key):
        try:
            extra = {"reasoning_effort": "low"} if "gpt-oss" in model else {}
            return _chat("Groq", f"{GROQ}/chat/completions", key, [model], prompt, extra)
        except Exception as e:
            last = e
    raise last


def openrouter_models():
    """OpenRouter ke free model badalte rehte hain, isliye live list se chuno."""
    wanted = [m.strip() for m in (os.getenv("OPENROUTER_MODEL") or "").split(",") if m.strip()]
    try:
        r = requests.get("https://openrouter.ai/api/v1/models", timeout=30)
        r.raise_for_status()
        free = [m for m in r.json()["data"] if m["id"].endswith(":free") and (m.get("context_length") or 0) >= 16000]
        rank = ("gemma", "llama", "gpt-oss", "qwen", "deepseek", "mistral", "nemotron")
        free.sort(key=lambda m: next((i for i, k in enumerate(rank) if k in m["id"]), len(rank)))
        wanted += [m["id"] for m in free]
    except Exception as e:
        log("OpenRouter model list failed:", type(e).__name__)
    return list(dict.fromkeys(wanted + ["openrouter/free"]))[:6]


def openrouter(prompt, key):
    return _chat("OpenRouter", "https://openrouter.ai/api/v1/chat/completions", key, openrouter_models(), prompt, {})


def ask_json(prompt):
    errors = []
    keys = gemini_keys()
    if keys:
        try:
            return gemini(prompt, keys)
        except Exception as e:
            errors.append(str(e))
    for name, env, fn in (("Groq", "GROQ_API_KEY", groq), ("OpenRouter", "OPENROUTER_API_KEY", openrouter)):
        key = os.getenv(env, "").strip()
        if not key:
            continue
        try:
            log("Backup AI:", name)
            return fn(prompt, key)
        except Exception as e:
            errors.append(str(e))
    raise RuntimeError(" | ".join(errors) or "Koi AI key nahi mili")
