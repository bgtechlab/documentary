"""Kam views wali videos ke title/thumbnail samay-samay par badalta hai.

MODE=check   : sirf token ki permission jaanchta hai.
MODE=preview : sujhav Telegram par bhejta hai, YouTube par kuch nahi badalta (default).
MODE=live    : badlav karta hai. Har video: 7 din original -> 7 din naya A -> 7 din naya B -> jo behtar.
Long video: title + thumbnail. Short (3 minute tak): sirf title.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

import ai
import notify
import yt_auth

MODE = (os.getenv("MODE") or "preview").strip().lower()
STATE = Path("optimizer_state.json")
THUMBS = Path("optimizer_thumbs")
SKIP = Path("optimizer_skip.txt")
OUT = Path("output")

PERIOD_DAYS = 7      # har title/thumbnail kitne din live rahe
MIN_AGE_DAYS = 7     # isse nayi video ko nahi chhedte
SHORT_SECONDS = 180  # itni ya kam lambai = Short
MAX_PER_RUN = 3      # ek run me zyada se zyada itne badlav (aur itni nayi videos)
MAX_ACTIVE = 15      # ek saath itni videos par prayog
ROUNDS = 2           # original ke baad kitne naye variant
WIN_RATIO = 1.2      # naya tabhi jeete jab original se 20% behtar ho...
WIN_MIN_VIEWS = 10   # ...aur us hafte kam se kam itne views aaye hon

EDIT_SCOPES = {"https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/youtube.force-ssl"}


def log(*a):
    print("[opt]", *a, flush=True)


# ------------------------------------------------------------------ login
def login():
    """(youtube client, scopes). Scopes nahi maangte, taaki token ki asli permission mile."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    cid, sec, rt = yt_auth.load()
    if not (cid and sec and rt):
        raise SystemExit("YouTube secrets adhure hain")
    creds = Credentials(None, refresh_token=rt, client_id=cid, client_secret=sec,
                        token_uri="https://oauth2.googleapis.com/token")
    creds.refresh(Request())
    r = requests.post("https://oauth2.googleapis.com/tokeninfo", data={"access_token": creds.token}, timeout=30)
    r.raise_for_status()
    return build("youtube", "v3", credentials=creds), set(r.json().get("scope", "").split())


# ------------------------------------------------------------------ videos
def seconds(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def channel_videos(yt):
    """Channel ki saari public videos."""
    ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=page).execute()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        page = r.get("nextPageToken")
        if not page:
            break
    videos = {}
    for n in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics,contentDetails,status", id=",".join(ids[n:n + 50])).execute()
        for v in r.get("items", []):
            if v["status"]["privacyStatus"] == "public" and v["snippet"].get("liveBroadcastContent", "none") == "none":
                videos[v["id"]] = v
    return videos


def views(v):
    return int(v.get("statistics", {}).get("viewCount", 0))


def is_short(v):
    return 0 < seconds(v["contentDetails"].get("duration")) <= SHORT_SECONDS


def age_days(v, now):
    return (now - parse_time(v["snippet"]["publishedAt"])).total_seconds() / 86400


def skip_ids():
    if not SKIP.exists():
        return set()
    lines = [l.strip() for l in SKIP.read_text(encoding="utf-8").splitlines()]
    return {m.group(1) for l in lines if not l.startswith("#")
            for m in [re.search(r"([A-Za-z0-9_-]{11})(?:[?&].*)?$", l)] if m}


def candidates(videos, state, now):
    """Nayi videos, sabse kam views-prati-din wali pehle."""
    skip = skip_ids()
    pool = [v for vid, v in videos.items()
            if vid not in state and vid not in skip and age_days(v, now) >= MIN_AGE_DAYS]
    return sorted(pool, key=lambda v: views(v) / age_days(v, now))


# ------------------------------------------------------------------ naya title / thumbnail
def clean_title(text):
    return " ".join(str(text or "").replace("<", "").replace(">", "").split())[:100]


def suggest(v, tried):
    s = v["snippet"]
    kind = "YouTube Short" if is_short(v) else "long YouTube video"
    prompt = f"""This {kind} is getting few views. Write a better title for an Indian audience.
Current title: {s['title']}
Description: {s.get('description', '')[:800]}
Titles already tried (write a clearly different one): {' | '.join(tried)}

Rules:
- Same language and script as the current title. Keep any hashtags the current title has.
- Curiosity or clear benefit is good, but it must be truthful to the description. No false or exaggerated claims.
- At most 90 characters.

Return ONLY JSON:
{{"title": "...",
 "image_query": "English search phrase (3-6 words) for a real photo of the video's main subject",
 "thumb": {{"line1": "Hindi hook, 2-3 words", "line2": "Hindi main phrase, 2-3 words", "line3": "1-2 words",
            "kicker": "2-4 words", "keywords": ["3 single words"]}}}}"""
    data = ai.ask_json(prompt)
    data["title"] = clean_title(data.get("title"))
    if not data["title"] or data["title"] in tried:
        raise RuntimeError("AI ne naya title nahi diya")
    return data


def new_thumbnail(vid, data, number):
    import documentary_bot as bot
    from thumbnails import make_thumbnail

    OUT.mkdir(exist_ok=True)
    bg = OUT / f"bg_{vid}.jpg"
    query = str(data.get("image_query") or data["title"])
    if not (bot._wikimedia_image(query, str(bg)) or bot._pexels_image(query, str(bg))):
        log("Thumbnail ke liye photo nahi mili:", query)
        return None
    path = OUT / f"thumb_{vid}_{number}.jpg"
    make_thumbnail(data, str(bg), str(path), number % 3)  # chautha style "documentary" likhta hai, isliye nahi
    return path


def backup_thumbnail(v):
    """Purana thumbnail sambhaal kar rakho. Na ho paye to None (tab thumbnail nahi badlenge)."""
    thumbs = v["snippet"].get("thumbnails", {})
    for size in ("maxres", "standard", "high"):
        url = thumbs.get(size, {}).get("url")
        if not url:
            continue
        r = requests.get(url, timeout=30)
        if r.status_code != 200:
            continue
        THUMBS.mkdir(exist_ok=True)
        path = THUMBS / f"{v['id']}.jpg"
        Image.open(BytesIO(r.content)).convert("RGB").save(path, "JPEG", quality=92)
        return path
    return None


# ------------------------------------------------------------------ YouTube me likhna
def set_title(yt, vid, title):
    """Taaza snippet lo aur sirf title badlo (warna description/tags mit jate hain)."""
    old = yt.videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]
    body = {k: old[k] for k in ("description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")
            if k in old}
    body["title"] = title
    yt.videos().update(part="snippet", body={"id": vid, "snippet": body}).execute()


def set_thumbnail(yt, vid, path):
    from googleapiclient.http import MediaFileUpload
    try:
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(path), mimetype="image/jpeg")).execute()
        return True
    except Exception as e:
        log(vid, "thumbnail nahi laga (channel verified hai?):", e)
        return False


# ------------------------------------------------------------------ prayog
def save(state):
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def enroll(v, now):
    """Pehla hafta: kuch nahi badalta, sirf original ki raftaar naapte hain."""
    return {"short": is_short(v), "done": False,
            "variants": [{"title": v["snippet"]["title"], "thumb": None, "start": now.isoformat(),
                          "start_views": views(v)}]}


def close_period(entry, v, now):
    cur = entry["variants"][-1]
    days = (now - parse_time(cur["start"])).total_seconds() / 86400
    cur["gain"] = views(v) - cur["start_views"]
    cur["per_day"] = round(cur["gain"] / max(days, 0.01), 2)


def winner(entry):
    base, *others = entry["variants"]
    good = [o for o in others if o["gain"] >= WIN_MIN_VIEWS and o["per_day"] >= base["per_day"] * WIN_RATIO]
    return max(good, key=lambda o: o["per_day"]) if good else base


def advance(yt, vid, v, entry, state, now):
    """Period poora hua: agla variant lagao, ya jeetne wala. Badlav ka sandesh lautata hai."""
    close_period(entry, v, now)
    last = entry["variants"][-1]
    link = f"https://youtu.be/{vid}"

    if len(entry["variants"]) <= ROUNDS:
        data = suggest(v, [x["title"] for x in entry["variants"]])
        thumb = None
        if not entry["short"]:
            if not (THUMBS / f"{vid}.jpg").exists() and not backup_thumbnail(v):
                log(vid, "purana thumbnail save nahi hua, thumbnail nahi badlenge")
            else:
                thumb = new_thumbnail(vid, data, len(entry["variants"]))
        set_title(yt, vid, data["title"])
        new = {"title": data["title"], "thumb": None, "start": now.isoformat(), "start_views": views(v)}
        entry["variants"].append(new)
        save(state)
        if thumb and set_thumbnail(yt, vid, thumb):
            THUMBS.mkdir(exist_ok=True)
            kept = THUMBS / f"{vid}_{len(entry['variants']) - 1}.jpg"
            kept.write_bytes(thumb.read_bytes())
            new["thumb"] = str(kept)
        return f"🔁 {link}\nPehle: {last['title']}\nAb: {new['title']}" + ("\n+ naya thumbnail" if new["thumb"] else "")

    best = winner(entry)
    if best["title"] != last["title"]:
        set_title(yt, vid, best["title"])
    if any(x["thumb"] for x in entry["variants"]):
        path = Path(best["thumb"]) if best["thumb"] else THUMBS / f"{vid}.jpg"
        if not set_thumbnail(yt, vid, path):
            raise RuntimeError("jeetne wala thumbnail nahi laga, agle run me dobara")
    entry["done"] = True
    entry["final"] = best["title"]
    rates = ", ".join(f"{x['per_day']}/din" for x in entry["variants"])
    return f"✅ {link}\nFinal: {best['title']}\nViews raftaar: {rates}"


# ------------------------------------------------------------------ run
def run_live(yt, videos, state, now):
    messages, changes = [], 0
    for vid, entry in state.items():
        if entry["done"] or vid not in videos or vid in skip_ids():
            continue
        v = videos[vid]
        cur = entry["variants"][-1]
        if v["snippet"]["title"] != cur["title"]:
            entry["done"] = True
            messages.append(f"✋ https://youtu.be/{vid}\nTitle haath se badla gaya, ab ise nahi chhedenge.")
            continue
        if (now - parse_time(cur["start"])).total_seconds() < PERIOD_DAYS * 86400 - 3600 or changes >= MAX_PER_RUN:
            continue
        try:
            messages.append(advance(yt, vid, v, entry, state, now))
            changes += 1
        except Exception as e:
            log(vid, "fail:", e)
            messages.append(f"⚠️ https://youtu.be/{vid}\nBadlav fail: {str(e)[:200]}")

    active = sum(1 for e in state.values() if not e["done"])
    for v in candidates(videos, state, now)[:max(0, min(MAX_PER_RUN, MAX_ACTIVE - active))]:
        state[v["id"]] = enroll(v, now)
        messages.append(f"👀 https://youtu.be/{v['id']}\n{v['snippet']['title']}\n"
                        f"{PERIOD_DAYS} din original ki views naapi jayengi.")
    save(state)
    return messages


def run_preview(videos, state, now):
    messages = []
    for v in candidates(videos, state, now)[:MAX_PER_RUN]:
        data = suggest(v, [v["snippet"]["title"]])
        messages.append(f"💡 https://youtu.be/{v['id']} ({'Short' if is_short(v) else 'Long'}, {views(v)} views)\n"
                        f"Abhi: {v['snippet']['title']}\nSujhav: {data['title']}")
        if not is_short(v):
            thumb = new_thumbnail(v["id"], data, 0)
            if thumb:
                send_photo(thumb, data["title"])
    return messages


def send_photo(path, caption):
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat):
        return
    try:
        with open(path, "rb") as f:
            requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                          data={"chat_id": chat, "caption": caption[:1000]}, files={"photo": f}, timeout=60)
    except Exception as e:  # URL me token hota hai, isliye poora error nahi chhapte
        log("Telegram photo fail:", type(e).__name__)


def main():
    if MODE not in ("check", "preview", "live"):
        raise SystemExit("MODE check, preview ya live hona chahiye")
    yt, scopes = login()
    names = sorted(s.rsplit("/", 1)[-1] for s in scopes)
    log("Token permissions:", ", ".join(names))
    if not scopes & EDIT_SCOPES:
        msg = ("❌ Is token se title nahi badal sakta. Permissions: " + ", ".join(names) +
               "\nNaya refresh token 'youtube' aur 'youtube.upload' permission ke saath banana hoga.")
        log(msg)
        notify.send(msg)
        raise SystemExit(1)
    if MODE == "check":
        log("Token theek hai.")
        notify.send("✅ Token se title aur thumbnail badle ja sakte hain.")
        return
    now = datetime.now(timezone.utc)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    videos = channel_videos(yt)
    log("Public videos:", len(videos))
    messages = run_live(yt, videos, state, now) if MODE == "live" else run_preview(videos, state, now)
    for m in messages or ["Aaj koi badlav nahi."]:
        log(m)
        notify.send(m)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as e:
        reason = re.sub(r"(key=)[^&\s]+", r"\1***", str(e))[:500]
        notify.send(f"❌ Video optimizer fail\n{reason}")
        raise
