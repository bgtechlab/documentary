"""YouTube login ke secrets padho. Poora JSON paste kiya ho ya sirf value, dono chalte hain."""
import ast
import json
import os


def _parse(raw):
    """JSON (ya python dict jaisa text) ho to saari keys ek jagah, warna khali dict."""
    raw = (raw or "").strip()
    if not raw.startswith("{"):
        return {}
    for loader in (json.loads, ast.literal_eval):
        try:
            data = loader(raw)
            break
        except (ValueError, SyntaxError):
            continue
    else:
        return {}
    flat = dict(data)
    for key in ("installed", "web"):  # client_secret.json ka dhancha
        if isinstance(data.get(key), dict):
            flat.update(data[key])
    return flat


def load(env=os.environ):
    """(client_id, client_secret, refresh_token) - jo na mile wo None."""
    token_raw = (env.get("YOUTUBE_TOKEN") or "").strip()
    secret_raw = (env.get("YT_CLIENT_SECRET") or "").strip()
    token, secret = _parse(token_raw), _parse(secret_raw)

    def plain(text):
        return None if not text or text.startswith("{") else text

    cid = token.get("client_id") or secret.get("client_id") or plain((env.get("YT_CLIENT_ID") or "").strip())
    sec = token.get("client_secret") or secret.get("client_secret") or plain(secret_raw)
    rt = (token.get("refresh_token") or secret.get("refresh_token") or plain(token_raw)
          or plain((env.get("YT_REFRESH_TOKEN") or "").strip()))
    return cid, sec, rt
