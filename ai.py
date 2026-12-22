"""AI se JSON: saari Gemini keys baari-baari, phir Groq, phir OpenRouter."""
import json
import os
import re
import time

import requests

GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
GROQ = "https://api.groq.com/openai/v1"
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.6-flash"
_BAD = ("lite", "image", "tts", "live", "audio", "embedding", "robotics", "computer", "thinking", "exp", "vision")
_MODELS = None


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


def gemini_models(keys):
    global _MODELS
    if _MODELS is None:
        names = [GEMINI_MODEL]
        for key in keys:
            try:
                r = requests.get(GEMINI, headers={"x-goog-api-key": key}, params={"pageSize": 200}, timeout=30)
                r.raise_for_status()
                found = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                         if "generateContent" in m.get("supportedGenerationMethods", [])]
                found = [n for n in found if "flash" in n and not any(b in n for b in _BAD)]
                names += sorted(found, key=lambda n: ("preview" not in n, n), reverse=True)
                break
            except Exception as e:
                log("Model list fetch failed:", e)
        _MODELS = list(dict.fromkeys(names + ["gemini-flash-latest"]))[:5]
        log("Gemini models to try:", _MODELS)
    return _MODELS


def gemini(prompt, keys):
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8}}
    last = "koi key nahi"
    for model in gemini_models(keys):
        for n, key in enumerate(keys, 1):
            for attempt in (1, 2):
                try:
                    r = requests.post(f"{GEMINI}/{model}:generateContent", headers={"x-goog-api-key": key},
                                      json=body, timeout=180)
                    if r.status_code != 200:
                        last = f"{model} key{n}: HTTP {r.status_code}"
                        log("Gemini:", last)
                        if r.status_code >= 500 and attempt == 1:
                            time.sleep(8)
                            continue
                        break  # agli key
                    return parse_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                except Exception as e:
                    last = f"{model} key{n}: {type(e).__name__}"
                    log("Gemini:", last)
                    break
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
    return _chat("Groq", f"{GROQ}/chat/completions", key, groq_models(key), prompt,
                 {"response_format": {"type": "json_object"}})


def openrouter(prompt, key):
    models = [m.strip() for m in (os.getenv("OPENROUTER_MODEL") or
              "meta-llama/llama-3.3-70b-instruct:free,google/gemma-3-27b-it:free").split(",") if m.strip()]
    return _chat("OpenRouter", "https://openrouter.ai/api/v1/chat/completions", key, models, prompt, {})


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
