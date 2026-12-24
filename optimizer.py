"""Public hone ke baad views kam hon to title badalta hai (zyada se zyada 3 baar). Thumbnail nahi badalta.

1 ghante baad 50 se kam, 24 ghante baad 100 se kam, 48 ghante baad 200 se kam views -> naya title.
Aakhri badlav ke 48 ghante baad nateeja Telegram par (200+ = safal).
MODE=live (default) : badlav karta hai.
MODE=preview        : sirf sujhav.  MODE=check : sirf token ki permission.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

import ai
import notify
import titles
import yt_auth

MODE = (os.getenv("MODE") or "live").strip().lower()
STATE = Path("optimizer_state.json")
SKIP = Path("optimizer_skip.txt")

# (public hone ke itne ghante baad, isse kam views par title badlo)
STAGES = ((1, 50), (24, 100), (48, 200))
MAX_AGE_HOURS = 72       # isse purani video ko nahi chhedte
CHECK_AFTER_HOURS = 48   # aakhri badlav ke itne ghante baad nateeja
GOOD_VIEWS = 200
SHORT_SECONDS = 180
MAX_PER_RUN = 5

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


def age_hours(v, now):
    return (now - parse_time(v["snippet"]["publishedAt"])).total_seconds() / 3600


def skip_ids():
    if not SKIP.exists():
        return set()
    lines = [l.strip() for l in SKIP.read_text(encoding="utf-8").splitlines()]
    return {m.group(1) for l in lines if not l.startswith("#")
            for m in [re.search(r"([A-Za-z0-9_-]{11})(?:[?&].*)?$", l)] if m}


def stage_of(hours):
    """Umar ke hisab se kaunsi jaanch (0, 1, 2); 1 ghante se pehle ya 72 ghante baad None."""
    if hours >= MAX_AGE_HOURS:
        return None
    passed = [n for n, (after, _) in enumerate(STAGES) if hours >= after]
    return passed[-1] if passed else None


def candidates(videos, state, now):
    skip = skip_ids()
    pool = []
    for vid, v in videos.items():
        stage = stage_of(age_hours(v, now))
        done = state.get(vid, {}).get("stages", [])
        if vid in skip or stage is None or views(v) >= STAGES[stage][1] or (done and stage <= max(done)):
            continue
        pool.append(v)
    return sorted(pool, key=lambda v: age_hours(v, now))


# ------------------------------------------------------------------ naya title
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

Return ONLY JSON: {{"title": "..."}}"""
    data = ai.ask_json(prompt)
    data["title"] = titles.tidy(data.get("title"))
    if not data["title"] or data["title"] in tried:
        raise RuntimeError("AI ne naya title nahi diya")
    return data


# ------------------------------------------------------------------ YouTube me likhna
def set_title(yt, vid, title):
    """Taaza snippet lo aur sirf title badlo (warna description/tags mit jate hain)."""
    old = yt.videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]
    body = {k: old[k] for k in ("description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")
            if k in old}
    body["title"] = title
    yt.videos().update(part="snippet", body={"id": vid, "snippet": body}).execute()


# ------------------------------------------------------------------ prayog
def save(state):
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def change(yt, v, state, now):
    vid = v["id"]
    old = v["snippet"]["title"]
    entry = state.get(vid) or {"old_title": old, "views_before": views(v), "stages": [], "history": [old]}
    title = suggest(v, entry["history"] + [old])["title"]
    set_title(yt, vid, title)
    entry["stages"].append(stage_of(age_hours(v, now)))
    entry["history"].append(title)
    entry.update(done=False, new_title=title, changed_at=now.isoformat(), views_at_change=views(v))
    state[vid] = entry
    save(state)
    return (f"🔁 Title badla ({len(entry['stages'])}/3) https://youtu.be/{vid}\n{views(v)} views\n"
            f"Pehle: {old}\nAb: {title}")


def result(v, entry):
    total = views(v)
    mark = "✅ Safal" if total >= GOOD_VIEWS else "📉 Lakshya poora nahi hua"
    return (f"{mark}: https://youtu.be/{v['id']}\n{v['snippet']['title']}\n"
            f"Badlav ke time {entry['views_at_change']} views, ab {total}")


# ------------------------------------------------------------------ run
def run_live(yt, videos, state, now):
    messages = []
    for vid, entry in state.items():
        if entry["done"] or vid not in videos:
            continue
        if (now - parse_time(entry["changed_at"])).total_seconds() >= CHECK_AFTER_HOURS * 3600:
            entry["done"] = True
            entry["final_views"] = views(videos[vid])
            messages.append(result(videos[vid], entry))

    for v in candidates(videos, state, now)[:MAX_PER_RUN]:
        try:
            messages.append(change(yt, v, state, now))
        except Exception as e:
            log(v["id"], "fail:", e)
            messages.append(f"⚠️ https://youtu.be/{v['id']}\nBadlav fail: {str(e)[:200]}")
    save(state)
    return messages


def run_preview(videos, state, now):
    """Niyam me aane wali videos; koi na ho to namune ke liye sabse nayi video."""
    picked = candidates(videos, state, now)[:MAX_PER_RUN]
    messages = []
    if not picked and videos:
        picked = [max(videos.values(), key=lambda v: parse_time(v["snippet"]["publishedAt"]))]
        messages.append("Abhi koi video niyam me nahi aati. Namune ke liye sabse nayi video:")
    for v in picked:
        data = suggest(v, [v["snippet"]["title"]])
        messages.append(f"💡 https://youtu.be/{v['id']} ({views(v)} views)\n"
                        f"Abhi: {v['snippet']['title']}\nSujhav: {data['title']}")
    return messages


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
        notify.send("✅ Token se title badla ja sakta hai.")
        return
    now = datetime.now(timezone.utc)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    videos = channel_videos(yt)
    log("Public videos:", len(videos))
    messages = run_live(yt, videos, state, now) if MODE == "live" else run_preview(videos, state, now)
    for m in messages:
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
