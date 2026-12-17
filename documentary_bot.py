#!/usr/bin/env python3
"""
documentary_bot.py - Hindi Documentary Video Bot (5-10 min, faceless)

Pipeline:
  Topic -> Gemini script (scenes) -> Kokoro Hindi male voice (backup: edge-tts Madhur)
  -> Pexels images -> ffmpeg (Ken Burns + subtitles + music)
  -> Pillow thumbnail (thumbnails.py, 4 styles) -> YouTube upload (default: private)

ENV (GitHub Secrets):
  GEMINI_API_KEY
  YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN   (optional - upload skip ho jayega agar nahi hain)
ENV (workflow inputs):
  TOPIC ("auto" = Gemini khud topic chunega), MINUTES (5-10), PRIVACY (private/unlisted/public)
"""
import os, sys, json, re, math, glob, random, subprocess, time, shutil
import requests
from ddgs import DDGS
from PIL import Image
from io import BytesIO
from thumbnails import make_thumbnail
import kokoro_voice
import yt_schedule
import stock

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.6-flash"  # pehle yahi, fail ho to auto-detect
TOPIC = (os.getenv("TOPIC") or "auto").strip()
MINUTES = max(5, min(10, int(os.getenv("MINUTES") or 7)))
PRIVACY = os.getenv("PRIVACY", "private")
VOICE = os.getenv("VOICE") or "hi-IN-MadhurNeural"  # backup voice (edge-tts)
VOICE_SPEED = float(os.getenv("VOICE_SPEED") or 1.0)  # Kokoro ki speed (1.0 = normal)
W, H, FPS = 1280, 720, 25
WORK = "work"
OUT = "output"
IMG_SECONDS = 6  # ek image kitni der dikhegi


def log(*a):
    print("[bot]", *a, flush=True)


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        log("CMD FAILED:", " ".join(cmd)[:300])
        log(r.stderr[-1500:])
        raise RuntimeError("command failed")
    return r.stdout


# ------------------------------------------------------------------ Gemini
_MODELS = None
_BAD = ("lite", "image", "tts", "live", "audio", "embedding", "robotics", "computer", "thinking", "exp", "vision")


def candidate_models():
    """Account me jo Gemini flash models available hain unki list (naye pehle)."""
    global _MODELS
    if _MODELS is not None:
        return _MODELS
    names = []
    if GEMINI_MODEL:
        names.append(GEMINI_MODEL)
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         params={"key": GEMINI_KEY, "pageSize": 200}, timeout=30)
        r.raise_for_status()
        stable, preview = [], []
        for m in r.json().get("models", []):
            n = m["name"].split("/")[-1]
            if "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            if "flash" not in n or any(b in n for b in _BAD):
                continue
            (preview if "preview" in n else stable).append(n)
        names += sorted(stable, reverse=True) + sorted(preview, reverse=True)
    except Exception as e:
        log("Model list fetch failed:", e)
    names += ["gemini-flash-latest", "gemini-2.5-flash"]
    _MODELS = list(dict.fromkeys(names))
    log("Gemini models to try:", _MODELS[:6])
    return _MODELS


def _gemini_json(prompt, retries=2):
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8},
    }
    last = None
    for model in candidate_models():
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
        for i in range(retries):
            try:
                r = requests.post(url, json=body, timeout=180)
                if r.status_code in (400, 404):
                    last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
                    log("model skip:", last)
                    break  # agla model try karo
                r.raise_for_status()
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                txt = re.sub(r"^```(?:json)?|```$", "", txt.strip()).strip()
                data = json.loads(txt)
                global _MODELS
                _MODELS = [model]  # chalne wala model yaad rakho
                return data
            except Exception as e:
                last = f"{model}: {e}"
                log("Gemini retry", i + 1, last)
                time.sleep(5 * (i + 1))
    raise RuntimeError(f"Gemini failed: {last}")


def openrouter_json(prompt):
    """Backup AI: OpenRouter free model (OPENROUTER_API_KEY secret). Model: OPENROUTER_MODEL env var."""
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY missing")
    models = [m.strip() for m in (os.getenv("OPENROUTER_MODEL") or
              "meta-llama/llama-3.3-70b-instruct:free,google/gemma-3-27b-it:free").split(",") if m.strip()]
    last = None
    for model in models:
        body = {"model": model, "temperature": 0.8, "messages": [{"role": "user", "content": prompt}]}
        for i in range(2):
            try:
                r = requests.post("https://openrouter.ai/api/v1/chat/completions",
                                  headers={"Authorization": f"Bearer {key}"}, json=body, timeout=180)
                r.raise_for_status()
                txt = r.json()["choices"][0]["message"]["content"]
                txt = re.sub(r"^```(?:json)?|```$", "", txt.strip()).strip()
                try:
                    return json.loads(txt)
                except json.JSONDecodeError:
                    m = re.search(r"\{.*\}", txt, re.S)
                    return json.loads(m.group(0))
            except Exception as e:
                last = f"{model}: {e}"
                log("OpenRouter retry", i + 1, last)
                time.sleep(10 * (i + 1))
    raise RuntimeError(f"OpenRouter failed: {last}")


def gemini_json(prompt, retries=2):
    """Pehle Gemini; fail ho (ya key na ho) to OpenRouter."""
    err = "GEMINI_API_KEY missing"
    if GEMINI_KEY:
        try:
            return _gemini_json(prompt, retries)
        except Exception as e:
            err = str(e)
    if not os.getenv("OPENROUTER_API_KEY", "").strip():
        raise RuntimeError(err)
    log("Gemini fail -> OpenRouter:", err[:200])
    return openrouter_json(prompt)


def pick_topic():
    if TOPIC.lower() != "auto":
        return TOPIC
    p = (
        "Suggest ONE fascinating topic for a 5-10 minute Hindi documentary for an Indian YouTube audience. "
        "Choose from history, science, space, technology, mysteries, culture, geography or biography. "
        'Return JSON: {"topic": "<topic in Hindi (Devanagari)>"}'
    )
    done = stock.recent_titles()
    if done:
        p += " These are already made, so choose a clearly different subject: " + " | ".join(done)
    return gemini_json(p)["topic"]


HOOK_STYLES = (
    "a surprising but well-established fact about the topic",
    "a direct question that makes the viewer curious (the video must answer it later)",
    "a relatable real-life situation from an Indian viewer's daily life, connected to the topic",
)


def make_script(topic):
    words_total = MINUTES * 130  # Hindi narration ~130 words/min
    n_scenes = max(10, MINUTES * 3)
    per_scene = words_total // n_scenes
    hook_style = random.choice(HOOK_STYLES)
    p = f"""You are a documentary script writer for a Hindi YouTube channel.
Topic: {topic}
Target length: about {MINUTES} minutes of narration = about {words_total} Hindi words in total.

Write an engaging documentary with this structure: hook (first scene), short intro, main chapters, surprising facts, conclusion, and a final scene with the lesson (seekh) and a call to subscribe.

Tone:
- "Bhai wali" tone: like a friendly elder brother telling an interesting story to a younger one. Warm, direct, conversational, respectful. Talk to the viewer as "तुम".
- Use "भाई" naturally and only now and then (a few times in the whole video), never in every scene. No abusive words, no slang that insults anyone.
- For serious or tragic subjects (war, disaster, death, religion) stay calm and respectful.

Language:
- Very simple everyday Hindi that a school student understands. Short sentences (mostly under 15 words).
- Avoid difficult or bookish words. Say "बहुत ज़रूरी" not "अत्यंत महत्वपूर्ण", "लेकिन" not "किंतु", "शुरू" not "आरंभ". If a hard term is necessary, explain it in simple words.
- Outside the final scene, do not use English words unless it is a proper noun or a word with no common Hindi alternative.

Hook (first scene):
- Open with {hook_style}.
- The very first sentence must grab attention. Do NOT start with a greeting, channel intro or "आज हम बात करेंगे".

Honesty:
- Only well-known, verifiable facts. If unsure about a number or date, avoid it.
- No false, exaggerated or clickbait claims in the hook, title, thumbnail text or narration. Do not say things like "कोई नहीं जानता" or "100% सच" unless it is literally true.
- Never present an imagined situation as a real event; begin it with words like "सोचो अगर". Clearly call legends, theories and unproven claims what they are.

Lesson (final scene):
- The final scene gives ONE useful, practical lesson (seekh) that truly follows from this topic, then a short friendly request to subscribe.
- This final scene ONLY must be in Hinglish: everyday Hindi mixed with common English words (for example "सिंपल", "लाइफ़", "फ़ोकस", "ट्राई करो").

Rules:
- All narration, including the Hinglish words, must be written in Devanagari script ONLY (the voice engine cannot read Roman letters properly). No emojis, no markdown, no stage directions.
- Exactly {n_scenes} scenes, each narration about {per_scene} words.
- For every scene provide ONE precise English image_query (3-8 words) describing the exact visual that this scene's narration talks about (the actual place, object, person or event named in it, using its real proper name). Prefer historically accurate objects, locations, events, archival photographs or paintings.
- Also give image_query_alt: a simpler 2-3 word English fallback for the same scene (just the main subject, for example "Roopkund lake"). Never use vague words like "documentary", "mystery" or "history" alone.

Return ONLY JSON:
{{
  "title": "catchy Hindi title (Devanagari), max 90 characters",
  "topic_english": "the topic in 2-5 English words (proper names), used as a search keyword",
  "thumb": {{
    "line1": "Hindi hook, 2-3 words",
    "line2": "Hindi main phrase, 2-3 words, akele padhne par bhi poora matlab de",
    "line3": "Hindi punch phrase, 1-2 words",
    "kicker": "Hindi small heading, 2-4 words",
    "keywords": ["3 single Hindi words"]
  }},
  "description": "Hindi description 3-4 lines",
  "tags": ["tag1", "tag2", "... 10 tags, mix Hindi and English"],
  "scenes": [ {{"narration": "...", "image_query": "specific visual search phrase in English", "image_query_alt": "simple 2-3 word subject"}} ]
}}"""
    data = gemini_json(p)
    scenes = [s for s in data.get("scenes", []) if s.get("narration")]
    if len(scenes) < 5:
        raise RuntimeError("Script too short")
    data["scenes"] = scenes
    return data


# ------------------------------------------------------------------ Voice
def audio_duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def make_voices(texts):
    """Saare scenes ki awaaz. Kokoro pehle; koi bhi scene fail ho to poori video backup awaaz se."""
    try:
        paths = []
        for idx, text in enumerate(texts):
            raw = f"{WORK}/s{idx:02d}_raw.wav"
            wav = f"{WORK}/s{idx:02d}.wav"
            kokoro_voice.synthesize(text, raw, VOICE_SPEED)
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", raw, "-af",
                 "highpass=f=60,acompressor=threshold=-18dB:ratio=2.5:attack=10:release=150,"
                 "loudnorm=I=-16:LRA=11:TP=-1.5", "-ar", "44100", wav])
            paths.append(wav)
            log(f"voice {idx + 1}/{len(texts)} done (Kokoro {kokoro_voice.VOICE})")
        return paths
    except Exception as e:
        log(f"Kokoro fail, backup voice {VOICE}:", e)
        return [make_backup_voice(text, idx) for idx, text in enumerate(texts)]


def make_backup_voice(text, idx):
    txt_path = f"{WORK}/s{idx:02d}.txt"
    mp3 = f"{WORK}/s{idx:02d}.mp3"
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(text)
    for i in range(3):
        try:
            run(["edge-tts", "--voice", VOICE, "--rate=-3%", "--file", txt_path, "--write-media", mp3])
            if os.path.getsize(mp3) > 1000:
                return mp3
        except Exception as e:
            log("edge-tts retry", i + 1, e)
            time.sleep(3)
    raise RuntimeError("TTS failed for scene %d" % idx)


# ------------------------------------------------------------------ Images
USED_IMAGE_URLS = set()
IMG_HEADERS = {"User-Agent": "BGDocumentaryBot/1.0 (educational video)"}


def _save_valid_image(content, path):
    try:
        img = Image.open(BytesIO(content))
        img.verify()
        img = Image.open(BytesIO(content)).convert("RGB")
        if img.width < 600 or img.height < 400:
            return False
        img.save(path, "JPEG", quality=92, optimize=True)
        return True
    except Exception as e:
        log("Image validation failed:", e)
        return False


def _wikimedia_image(query, path):
    api = "https://commons.wikimedia.org/w/api.php"
    for term in (f"filetype:bitmap {query}", query):
        try:
            params = {"action":"query","format":"json","generator":"search","gsrsearch":term,
                      "gsrnamespace":6,"gsrlimit":10,"prop":"imageinfo",
                      "iiprop":"url|size|mime","iiurlwidth":1600}
            r = requests.get(api, params=params, headers=IMG_HEADERS, timeout=25)
            r.raise_for_status()
            pages = r.json().get("query",{}).get("pages",{})
            candidates=[]
            for page in pages.values():
                infos=page.get("imageinfo") or []
                if not infos:
                    continue
                info=infos[0]
                if info.get("mime") not in ("image/jpeg", "image/png"):
                    continue
                url=info.get("thumburl") or info.get("url")
                if url and url not in USED_IMAGE_URLS and (info.get("size") or 0)>=20000:
                    # search rank (index) = relevance; pehle size se sort hota tha, isliye galat badi image aati thi
                    candidates.append((page.get("index", 999), url))
            for _,url in sorted(candidates):
                try:
                    res=requests.get(url,headers=IMG_HEADERS,timeout=25)
                    if res.status_code==200 and len(res.content)>15000 and _save_valid_image(res.content,path):
                        USED_IMAGE_URLS.add(url); log("Wikimedia image:",term); return True
                except Exception:
                    continue
        except Exception as ex:
            log("Wikimedia search failed:",ex)
    return False


def _pexels_image(query, path):
    """Optional: PEXELS_API_KEY secret ho to stock photo fallback (free key)."""
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return False
    try:
        r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": key},
                         params={"query": query, "per_page": 10, "orientation": "landscape"}, timeout=25)
        r.raise_for_status()
        for ph in r.json().get("photos", []):
            url = ph["src"].get("large2x") or ph["src"].get("large")
            if not url or url in USED_IMAGE_URLS:
                continue
            res = requests.get(url, timeout=25)
            if res.status_code == 200 and _save_valid_image(res.content, path):
                USED_IMAGE_URLS.add(url); log("Pexels image:", query); return True
    except Exception as ex:
        log("Pexels failed:", ex)
    return False


def fallback_image(tag, k):
    """Koi bhi image na mile to dark gradient (pehle yahan NameError se bot crash hota tha)."""
    from PIL import ImageDraw
    path = f"{WORK}/img_fb_{tag}_{k}.jpg"
    img = Image.new("RGB", (1920, 1080))
    d = ImageDraw.Draw(img)
    for y in range(1080):
        c = int(15 + 35 * y / 1080)
        d.line([(0, y), (1920, y)], fill=(c, c, c + 12))
    img.save(path, "JPEG", quality=90)
    return path


def _ddgs_image(query, path):
    for backend in ("bing","duckduckgo",None):
        try:
            with DDGS() as ddgs:
                opts={"max_results":15}
                if backend: opts["backend"]=backend
                results=list(ddgs.images(query,**opts))
            for item in results:
                url=item.get("image") or item.get("url")
                if not url or url in USED_IMAGE_URLS: continue
                try:
                    res=requests.get(url,headers=IMG_HEADERS,timeout=25,allow_redirects=True)
                    if res.status_code==200 and len(res.content)>18000 and _save_valid_image(res.content,path):
                        USED_IMAGE_URLS.add(url); log("DDGS image:",query); return True
                except Exception:
                    continue
        except Exception as ex:
            log("DDGS backend failed:",backend,ex)
    return False


def scene_images(scene, need, tag, topic_en=""):
    query=(scene.get("image_query") or "").strip()
    if not query: query=" ".join(scene.get("keywords",[]))
    if not query: query=topic_en or "historical documentary archive photograph"
    alt=(scene.get("image_query_alt") or "").strip()
    # specific -> simple -> topic ke saath: har step pichhle se zyada chauda, par topic se juda rehta hai
    terms=[query]
    if alt: terms.append(alt)
    if topic_en:
        terms += [f"{topic_en} {alt or query}".strip(), topic_en]
    terms=list(dict.fromkeys(terms))
    paths=[]
    for term in terms:
        if len(paths)>=need: break
        path=f"{WORK}/img_{tag}_{len(paths)}.jpg"
        if _wikimedia_image(term,path) or _pexels_image(term,path) or _ddgs_image(term,path):
            paths.append(path)
        time.sleep(0.4)
    return paths


# ------------------------------------------------------------------ Video
def ken_burns_clip(img, dur, out, zoom_in=True):
    frames = max(1, int(round(dur * FPS)))
    if zoom_in:
        z = "min(1+0.0012*on,1.25)"
    else:
        z = "max(1.25-0.0012*on,1.0)"
    vf = (
        "scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,"
        f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
        "format=yuv420p"
    )
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", img, "-vf", vf,
         "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", out])


def build_scene(idx, scene, mp3, dur, topic_en=""):
    total = dur + 0.4
    n = max(1, math.ceil(total / IMG_SECONDS))
    imgs = scene_images(scene, n, f"{idx:02d}", topic_en)
    while len(imgs) < n:
        imgs.append(imgs[-1] if imgs else fallback_image(f"{idx:02d}", len(imgs)))
    seg = total / n
    clips = []
    for k, im in enumerate(imgs):
        c = f"{WORK}/s{idx:02d}_c{k}.mp4"
        ken_burns_clip(im, seg, c, zoom_in=((idx + k) % 2 == 0))
        clips.append(c)
    lst = f"{WORK}/s{idx:02d}_list.txt"
    with open(lst, "w") as f:
        for c in clips:
            f.write(f"file '{os.path.abspath(c)}'\n")
    vid = f"{WORK}/s{idx:02d}_v.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", vid])
    final = f"{WORK}/scene_{idx:02d}.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", vid, "-i", mp3,
         "-af", "apad", "-t", f"{total:.3f}", "-c:v", "copy",
         "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k", final])
    return final, total


def srt_time(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(scenes, durs, path):
    lines, n, offset = [], 1, 0.0
    for sc, total in zip(scenes, durs):
        words = sc["narration"].split()
        chunks = [" ".join(words[i:i + 6]) for i in range(0, len(words), 6)]
        speech = max(0.5, total - 0.4)
        weights = [max(1, len(c)) for c in chunks]
        tw = sum(weights)
        t = offset
        for c, w in zip(chunks, weights):
            d = speech * w / tw
            lines += [str(n), f"{srt_time(t)} --> {srt_time(t + d)}", c, ""]
            n += 1
            t += d
        offset += total
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def final_render(scene_files, srt_path, out_path):
    lst = f"{WORK}/all.txt"
    with open(lst, "w") as f:
        for s in scene_files:
            f.write(f"file '{os.path.abspath(s)}'\n")
    joined = f"{WORK}/joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])

    style = ("FontName=Noto Sans Devanagari,FontSize=27,Bold=1,PrimaryColour=&H00FFFFFF,"
             "OutlineColour=&H00000000,BorderStyle=1,Outline=3,Shadow=0,MarginV=34,MarginL=40,MarginR=40")
    sub = f"subtitles={os.path.basename(srt_path)}:force_style='{style}'"
    music = sorted(glob.glob("assets/music/*.mp3"))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", os.path.abspath(joined)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", os.path.abspath(random.choice(music)),
                "-filter_complex",
                f"[0:v]{sub}[v];[1:a]volume=0.07[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0[a]",
                "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-vf", sub, "-map", "0:v", "-map", "0:a"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", os.path.abspath(out_path)]
    run(cmd, cwd=WORK)  # cwd=WORK taaki subtitles path simple rahe


# ------------------------------------------------------------------ YouTube
def upload_youtube(video, thumb, meta):
    cid, sec, rt = os.getenv("YT_CLIENT_ID"), os.getenv("YT_CLIENT_SECRET"), os.getenv("YT_REFRESH_TOKEN")
    if not (cid and sec and rt):
        log("YouTube secrets nahi mile - upload skip.")
        return None
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(None, refresh_token=rt, client_id=cid, client_secret=sec,
                        token_uri="https://oauth2.googleapis.com/token",
                        scopes=["https://www.googleapis.com/auth/youtube.upload"])
    yt = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"][:4900],
            "tags": meta.get("tags", [])[:15],
            "categoryId": "27",  # Education
            "defaultLanguage": "hi",
            "defaultAudioLanguage": "hi",
        },
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": True},
    }
    # YT_SCHEDULE_TIMES set ho aur privacy private ho to agle khali time par apne aap public
    slot = yt_schedule.next_slot("documentary") if PRIVACY == "private" else None
    if slot:
        body["status"]["publishAt"] = yt_schedule.rfc3339(slot)
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(video, chunksize=8 * 1024 * 1024, resumable=True))
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status:
            log("upload %d%%" % int(status.progress() * 100))
    vid = resp["id"]
    log("Uploaded: https://youtu.be/" + vid)
    if slot:
        yt_schedule.mark_used("documentary", slot)
        log("Public hogi:", yt_schedule.label(slot))
    try:
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(thumb)).execute()
    except Exception as e:
        log("Thumbnail set failed (channel verified hai?):", e)
    return vid


# ------------------------------------------------------------------ main
def main():
    if not GEMINI_KEY and not os.getenv("OPENROUTER_API_KEY", "").strip():
        sys.exit("GEMINI_API_KEY (ya OPENROUTER_API_KEY) missing")
    log("Image search: Wikimedia Commons first, DDGS/Bing fallback; no API key required.")
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    os.makedirs(OUT, exist_ok=True)

    if TOPIC.lower() == "auto" and PRIVACY == "private" and not stock.need_more():
        log("Stock poora hai (ya aaj ke 5 ho chuke) - nayi video nahi.")
        return

    topic = pick_topic()
    log("Topic:", topic)
    data = make_script(topic)
    scenes = data["scenes"]
    log("Title:", data["title"], "| scenes:", len(scenes))
    with open(f"{OUT}/script.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    scene_files, durs = [], []
    voices = make_voices([sc["narration"] for sc in scenes])
    for i, (sc, mp3) in enumerate(zip(scenes, voices)):
        dur = audio_duration(mp3)
        sf, total = build_scene(i, sc, mp3, dur, data.get("topic_english", ""))
        scene_files.append(sf)
        durs.append(total)
        log(f"scene {i + 1}/{len(scenes)} done ({total:.1f}s)")

    log("Total length: %.1f min" % (sum(durs) / 60))
    srt = f"{WORK}/subs.srt"
    write_srt(scenes, durs, srt)

    video = f"{OUT}/documentary.mp4"
    final_render(scene_files, srt, video)

    bg = next(iter(sorted(glob.glob(f"{WORK}/img_*.jpg"))), None)
    thumb = f"{OUT}/thumbnail.jpg"
    if bg:
        style = make_thumbnail(data, bg, thumb, int(os.getenv("GITHUB_RUN_NUMBER") or random.randrange(4)))
        log("Thumbnail style:", style)

    data["description"] = (data["description"] +
                           "\n\nVisual sources: Wikimedia Commons and web image search. Licenses/attribution vary by source; verify reuse rights. Voice: AI generated.\n"
                           "इस वीडियो में AI वॉइस और स्टॉक फुटेज का उपयोग हुआ है।")
    vid = upload_youtube(video, thumb, data)
    if vid and PRIVACY == "private":
        stock.record(topic, data["title"], vid)
    log("DONE")


if __name__ == "__main__":
    main()
