"""Editing demo (~25 sec): vaakya subtitle, crossfade, music, color grade, behtar image chayan. YouTube upload nahi."""
import base64, io, json, os, re, subprocess, sys, time, wave
import numpy as np
import requests
from PIL import Image, ImageFilter

sys.path.insert(0, ".")
import kokoro_voice

W, H, FPS, FADE = 1280, 720, 25, 0.6
UA = {"User-Agent": "BGDocumentaryBot/1.0 (github.com/bgtechlab/documentary)"}
TOPIC = "Kuldhara abandoned village, Jaisalmer, Rajasthan"
SCENES = [  # (narration, [search queries])
    ("राजस्थान के जैसलमेर के पास एक गाँव है, कुलधरा।", ["Kuldhara village Jaisalmer", "Kuldhara"]),
    ("लगभग दो सौ साल पहले यहाँ पालीवाल ब्राह्मण रहते थे।", ["Kuldhara houses ruins", "Kuldhara"]),
    ("फिर एक दिन यह पूरा गाँव वीरान हो गया।", ["Kuldhara deserted street", "Kuldhara ruins"]),
    ("लोककथा कहती है कि लोग रातों रात यहाँ से चले गए।", ["Kuldhara temple", "Kuldhara Rajasthan"]),
    ("पर इतिहासकार पानी की कमी और भारी कर को भी वजह मानते हैं।", ["Thar desert sand dunes", "Thar desert landscape"]),
]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        print(r.stderr[-2000:])
        raise RuntimeError(cmd[0] + " failed")
    return r.stdout


# ---------------------------------------------------------------- images
def get(url, **kw):
    """429 par ruk kar dobara koshish."""
    for attempt in range(5):
        r = requests.get(url, headers=UA, timeout=30, **kw)
        if r.status_code != 429:
            break
        time.sleep(8 * (attempt + 1))
    r.raise_for_status()
    return r


def search(query):
    for wait in (0, 10, 25):
        time.sleep(wait)
        r = get("https://commons.wikimedia.org/w/api.php", params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 40,
            "gsrsearch": "filetype:bitmap " + query, "prop": "imageinfo",
            "iiprop": "url|size|mime", "iiurlwidth": 1920})
        if r.json().get("query"):
            break
    data = r.json()
    if not data.get("query"):
        print("Wikimedia khali:", query, str(data)[:300])
    time.sleep(1)
    return sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))


def candidates(queries, used):
    out = []
    for q in queries:
        for p in search(q):
            i = (p.get("imageinfo") or [{}])[0]
            title = p["title"]
            if title in used or i.get("mime") != "image/jpeg" or i.get("width", 0) < 1200:
                continue
            if not 1.2 <= i["width"] / i["height"] <= 2.4 or re.search(r"map|logo|diagram|plan\b|sign|board|hotel|resort|museum|station|airport", title, re.I):
                continue
            if any(c["title"] == title for c in out):
                continue
            try:
                res = get(i.get("thumburl") or i["url"])
                img = Image.open(io.BytesIO(res.content)).convert("RGB")
            except Exception as e:
                print("download fail:", e)
                continue
            gray = img.resize((640, int(640 * img.height / img.width))).convert("L")
            sharp = float(np.asarray(gray.filter(ImageFilter.FIND_EDGES), dtype=float).var())
            out.append({"title": title, "img": img, "sharp": sharp, "rank": len(out),
                        "page": i.get("descriptionurl", "")})
            time.sleep(2)
            if len(out) >= 4:
                return out
    return out


def web_candidates(query, used):
    """Wikimedia se kuch na mile to web image search (bot bhi yahi backup use karta hai)."""
    from ddgs import DDGS
    out = []
    try:
        with DDGS() as ddgs:
            results = list(ddgs.images(query, max_results=25))
    except Exception as e:
        print("Web search fail:", e)
        return out
    for item in results:
        url = item.get("image")
        if not url or url in used or re.search(r"alamy|shutterstock|getty|istock|dreamstime|123rf", url):
            continue
        try:
            img = Image.open(io.BytesIO(get(url).content)).convert("RGB")
        except Exception:
            continue
        if img.width < 1000 or not 1.2 <= img.width / img.height <= 2.4:
            continue
        gray = img.resize((640, int(640 * img.height / img.width))).convert("L")
        sharp = float(np.asarray(gray.filter(ImageFilter.FIND_EDGES), dtype=float).var())
        out.append({"title": url, "img": img, "sharp": sharp, "rank": len(out), "page": item.get("url", url)})
        if len(out) >= 4:
            break
    return out


def gemini_pick(narration, cands):
    """Gemini se poochho kaunsi photo vaakya se sabse zyada mel khati hai; fail ho to None."""
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return None
    parts = [{"text": f"Documentary topic: {TOPIC}. Narration: {narration}\nPick the photo that best matches and "
                      "looks good full screen (no watermark, no text, no people posing). "
                      'Reply JSON {"best": <number>}.'}]
    for n, c in enumerate(cands):
        small = c["img"].copy()
        small.thumbnail((512, 512))
        buf = io.BytesIO()
        small.save(buf, "JPEG", quality=80)
        parts += [{"text": f"Photo {n}:"},
                  {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}]
    for model in ("gemini-flash-latest", "gemini-3.6-flash"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": key}, timeout=90,
                              json={"contents": [{"parts": parts}],
                                    "generationConfig": {"responseMimeType": "application/json"}})
            r.raise_for_status()
            best = int(json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])["best"])
            if 0 <= best < len(cands):
                print("Gemini ne chuni:", best, model)
                return cands[best]
        except Exception as e:
            print("Gemini pick fail:", model, str(e)[:150])
    return None


def pick(narration, queries, used):
    cands = candidates(queries, used) or web_candidates(queries[0], used) or candidates(["Jaisalmer"], used)
    if not cands:
        raise RuntimeError("Photo nahi mili: " + str(queries))
    best = gemini_pick(narration, cands)
    if best is None:
        top = max(c["sharp"] for c in cands) or 1
        best = max(cands, key=lambda c: c["sharp"] / top - 0.15 * c["rank"])
    used.add(best["title"])
    return best


# ---------------------------------------------------------------- audio, subtitles, video
def music(path, seconds, rate=44100):
    """Khud banaya hua halka rahasyamay pad - copyright ki koi dikkat nahi."""
    t = np.arange(int(seconds * rate)) / rate
    out = np.zeros_like(t)
    chords = [(110.0, 164.81, 220.0, 261.63), (87.31, 130.81, 174.61, 220.0),
              (98.0, 146.83, 196.0, 233.08), (82.41, 123.47, 164.81, 196.0)]
    span = 6.0
    for k in range(int(seconds / span) + 1):
        local = t - k * span
        env = np.clip(local / 2, 0, 1) * np.clip((span + 2 - local) / 2, 0, 1)
        for f in chords[k % 4]:
            out += env * (np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 1.004 * t))
    out = out / np.abs(out).max() * 0.6
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((out * 32767).astype("<i2").tobytes())


def srt_time(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def chunks(sentence, limit=12):
    """Poora vaakya; lamba ho to do barabar hisso me."""
    words = sentence.split()
    if len(words) <= limit + 2:
        return [sentence]
    half = (len(words) + 1) // 2
    return [" ".join(words[:half]), " ".join(words[half:])]


def write_ass(srt_path, ass_path):
    """Hindi matra sahi jagah dikhe isliye ASS + complex shaping."""
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: D,Noto Sans Devanagari,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,2,110,110,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for block in open(srt_path, encoding="utf-8").read().strip().split("\n\n"):
        _, times, *text = block.split("\n")
        start, end = (x.strip().replace(",", ".")[1:-1] for x in times.split("-->"))
        lines.append(f"Dialogue: 0,{start},{end},D,,0,0,0,,{' '.join(text)}")
    open(ass_path, "w", encoding="utf-8").write(head + "\n".join(lines) + "\n")


def clip(img_path, dur, out, k):
    n = int(round(dur * FPS))
    p = f"on/{n}"
    moves = [
        (f"1+0.15*{p}", "iw/2-iw/zoom/2", "ih/2-ih/zoom/2"),
        ("1.15", f"(iw-iw/zoom)*{p}", "ih/2-ih/zoom/2"),
        (f"1.15-0.15*{p}", "iw/2-iw/zoom/2", "ih/2-ih/zoom/2"),
        ("1.15", f"(iw-iw/zoom)*(1-{p})", "ih/2-ih/zoom/2"),
        ("1.15", "iw/2-iw/zoom/2", f"(ih-ih/zoom)*(1-{p})"),
    ]
    z, x, y = moves[k % len(moves)]
    vf = ("scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,"
          f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={W}x{H}:fps={FPS},"
          "eq=contrast=1.08:saturation=1.12:brightness=-0.02,colorbalance=rs=0.05:bs=-0.05:rh=0.02:bh=-0.02,"
          "vignette=PI/5,format=yuv420p")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", img_path, "-vf", vf, "-frames:v", str(n),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", out])


def main():
    os.makedirs("output", exist_ok=True)
    os.makedirs("work", exist_ok=True)
    used, credits, durs, srt, t, n = set(), [], [], [], 0.0, 1
    wavs, clips = [], []
    for i, (text, queries) in enumerate(SCENES):
        wav = f"work/v{i}.wav"
        kokoro_voice.synthesize(text, wav, 1.0)
        with wave.open(wav) as w:
            d = w.getnframes() / w.getframerate()
        wavs.append(wav)
        durs.append(d)
        parts = chunks(text)
        total = sum(map(len, parts))
        start, speech = t, d - 0.3
        for part in parts:
            span = speech * len(part) / total
            srt += [str(n), f"{srt_time(start)} --> {srt_time(start + span)}", part, ""]
            start += span
            n += 1
        t += d
        best = pick(text, queries, used)
        credits.append(f"{i + 1}. {best['title']} - {best['page']}")
        print(credits[-1])
        best["img"].save(f"work/i{i}.jpg", quality=95)
    for i, d in enumerate(durs):
        clips.append(f"work/c{i}.mp4")
        clip(f"work/i{i}.jpg", d + (FADE if i < len(durs) - 1 else 0), clips[-1], i)
    open("work/subs.srt", "w", encoding="utf-8").write("\n".join(srt))
    open("output/credits.txt", "w", encoding="utf-8").write("\n".join(credits) + "\n")
    music("work/music.wav", t)

    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for f in clips + wavs + ["work/music.wav"]:
        cmd += ["-i", f]
    k = len(clips)
    graph, last, offset = [], "0:v", 0.0
    for i in range(1, k):
        offset += durs[i - 1]
        kind = ["fade", "dissolve", "fadeblack", "smoothleft"][(i - 1) % 4]
        graph.append(f"[{last}][{i}:v]xfade=transition={kind}:duration={FADE}:offset={offset:.3f}[x{i}]")
        last = f"x{i}"
    write_ass("work/subs.srt", "work/subs.ass")
    graph.append(f"[{last}]ass=work/subs.ass:shaping=complex,"
                 f"fade=t=in:d=0.6,fade=t=out:st={t - 0.8:.3f}:d=0.8[v]")
    graph.append("".join(f"[{k + i}:a]" for i in range(k)) + f"concat=n={k}:v=0:a=1,aresample=44100,asplit=2[voice][key]")
    graph.append(f"[{2 * k}:a]volume=0.22,afade=t=in:d=1.5,afade=t=out:st={t - 2:.3f}:d=2[m]")
    graph.append("[m][key]sidechaincompress=threshold=0.03:ratio=4:attack=40:release=500[duck]")
    graph.append("[voice][duck]amix=inputs=2:duration=first:normalize=0[a]")
    run(cmd + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
               "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
               "-movflags", "+faststart", "output/demo.mp4"])
    print("length", round(t, 1))


if __name__ == "__main__":
    main()
