"""7 din ka video stock (roz 2 video = 14): roz zyada se zyada 5 video, stock bharte hi band."""
import json
import os
from datetime import datetime
from pathlib import Path

import yt_schedule

PER_DAY = 2       # roz 2 video public hoti hain (YT_SCHEDULE_TIMES me 2 time)
STOCK_DAYS = 7
STOCK_VIDEOS = STOCK_DAYS * PER_DAY
DAILY_MAX = 5
HISTORY = Path("topics.json")


def load():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:
        return []


def queued(now=None):
    """Schedule hui videos jo abhi public hona baaki hain."""
    now = now or datetime.now(yt_schedule.IST)
    stamp = now.astimezone(yt_schedule.timezone.utc).strftime(yt_schedule.STAMP)
    return sum(1 for f in yt_schedule.SLOT_DIR.glob("documentary_*") if f.name.split("_", 1)[1] > stamp)


def made_today(now=None):
    today = (now or datetime.now(yt_schedule.IST)).strftime("%Y-%m-%d")
    return sum(1 for h in load() if h.get("date") == today)


def need_more(now=None):
    return queued(now) < STOCK_VIDEOS and made_today(now) < DAILY_MAX


def recent_titles(limit=150):
    return [h["title"] for h in load()[-limit:]]


def record(topic, title, video_id):
    """Upload safal hone par: itihaas me likho, aur zaroorat ho to agla run maango."""
    data = load() + [{"date": datetime.now(yt_schedule.IST).strftime("%Y-%m-%d"),
                      "topic": topic, "title": title, "id": video_id}]
    HISTORY.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    out = os.getenv("GITHUB_OUTPUT")
    if out and need_more():
        with open(out, "a", encoding="utf-8") as fh:
            fh.write("more=true\n")
