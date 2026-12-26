"""Video editing: photo chhantna, camera movement, color grade, crossfade, subtitle aur BGM."""
import re
import wave

import numpy as np

BAD_TITLE = re.compile(r"\b(map|logo|diagram|chart|flag|poster|stamp|coin|signboard|hotel|resort|airport|"
                       r"station|screenshot|certificate)\b", re.I)
GRADE = ("eq=contrast=1.08:saturation=1.12:brightness=-0.02,"
         "colorbalance=rs=0.05:bs=-0.05:rh=0.02:bh=-0.02,vignette=PI/5")
TRANSITIONS = ["fade", "dissolve", "smoothleft", "circleopen", "smoothright", "fadewhite",
               "slideup", "radial"]
GRAIN = "noise=alls=5:allf=t"  # halka film grain
HIGHLIGHT = "&H00D7FF&"  # bolte shabd ka rang (peela, ASS me BGR)


def good_photo(title, width, height):
    """Bahut chhoti, khadi (portrait) ya map/logo jaisi photo nahi."""
    if BAD_TITLE.search(title.replace("_", " ")):
        return False
    return not width or not height or (width >= 800 and 1.15 <= width / height <= 2.5)


def make_clip(img, dur, out, k, w, h, fps, run):
    n = max(1, int(round(dur * fps)))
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
          f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={w}x{h}:fps={fps},{GRADE},format=yuv420p")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", img, "-vf", vf, "-frames:v", str(n),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", out])


def join_scene(clips, mp3, seg, total, out, fade, scene_fade, run):
    """Scene ki photos ko crossfade se jodo aur awaaz lagao."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for c in clips:
        cmd += ["-i", c]
    cmd += ["-i", mp3]
    graph, last = [], "0:v"
    for i in range(1, len(clips)):
        kind = TRANSITIONS[(i - 1) % len(TRANSITIONS)]
        graph.append(f"[{last}][{i}:v]xfade=transition={kind}:duration={fade}:offset={seg * i:.3f}[x{i}]")
        last = f"x{i}"
    graph.append(f"[{last}]fade=t=in:d={scene_fade},fade=t=out:st={total - scene_fade:.3f}:d={scene_fade}[v]")
    graph.append(f"[{len(clips)}:a]apad[a]")
    run(cmd + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k", out])


def split_lines(text, limit=12):
    """Vaakya ke hisaab se subtitle; lamba vaakya comma par ya barabar hisso me."""
    out = []
    for sentence in re.split(r"(?<=[।.?!])\s+", text.strip()):
        words = sentence.split()
        if not words:
            continue
        parts = -(-len(words) // limit)
        while parts > 1:
            size = round(len(words) / parts)
            commas = [i + 1 for i, w in enumerate(words) if w.endswith((",", ";", ":")) and abs(i + 1 - size) <= 3]
            cut = min(commas, key=lambda c: abs(c - size)) if commas else size
            out.append(" ".join(words[:cut]))
            words, parts = words[cut:], parts - 1
        out.append(" ".join(words))
    return out


def ass_time(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_ass(scenes, durs, path, title=""):
    """ASS + complex shaping, taaki Hindi matra sahi jagah dikhe."""
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: D,Noto Sans Devanagari,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,2,110,110,60,1
Style: T,Rozha One,104,&H0000D7FF,&H0000D7FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,5,3,5,120,120,60,1
Style: C,Noto Sans Devanagari,40,&H0000D7FF,&H0000D7FF,&H96000000,&H00000000,1,0,0,0,100,100,0,0,3,10,0,7,40,40,40,1
Style: S,Noto Sans Devanagari,38,&H00FFFFFF,&H00FFFFFF,&H001E1ECC,&H00000000,1,0,0,0,100,100,0,0,3,10,0,9,40,40,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines, offset = [], 0.0
    for sc, total in zip(scenes, durs):
        chunks = split_lines(re.sub(r"[{}\\]", " ", sc["narration"]))
        speech = max(0.5, total - 0.4)
        chars = sum(map(len, chunks)) or 1
        t = offset
        for c in chunks:
            d = speech * len(c) / chars
            words = c.split()
            weight = sum(len(w) + 1 for w in words)
            for i, word in enumerate(words):
                wd = d * (len(word) + 1) / weight
                shown = words[:i] + [f"{{\\c{HIGHLIGHT}}}{word}{{\\r}}"] + words[i + 1:]
                lines.append(f"Dialogue: 0,{ass_time(t)},{ass_time(t + wd)},D,,0,0,0,,{' '.join(shown)}")
                t += wd
        offset += total
    title = re.sub(r"[{}\\\n]", " ", title).strip()
    if title:
        lines.append(f"Dialogue: 1,{ass_time(0.3)},{ass_time(4.3)},T,,0,0,0,,"
                     f"{{\\fad(500,500)\\fscx85\\fscy85\\t(0,900,\\fscx100\\fscy100)}}{title}")
    for start, name in chapter_list(scenes, durs)[1:]:
        lines.append(f"Dialogue: 1,{ass_time(start + 0.2)},{ass_time(start + 3.7)},C,,0,0,0,,"
                     f"{{\\fad(300,300)}}{name}")
    if offset > 12:
        lines.append(f"Dialogue: 1,{ass_time(offset - 7)},{ass_time(offset)},S,,0,0,0,,{{\\fad(400,400)}}सब्सक्राइब करें")
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


# mood: (chords, ek chord kitne sec, dhadkan har kitne sec (0 = nahi), upar ke sur har kitne sec (0 = nahi))
MOODS = {
    "mystery": ([(110.0, 164.81, 220.0, 261.63), (87.31, 130.81, 174.61, 220.0),
                 (98.0, 146.83, 196.0, 233.08), (82.41, 123.47, 164.81, 196.0)], 6.0, 0, 0),
    "history": ([(73.42, 110.0, 146.83, 174.61), (65.41, 98.0, 130.81, 164.81),
                 (58.27, 87.31, 116.54, 146.83), (55.0, 82.41, 110.0, 138.59)], 6.0, 1.5, 0),
    "science": ([(130.81, 196.0, 261.63, 329.63), (110.0, 164.81, 220.0, 261.63),
                 (87.31, 130.81, 174.61, 220.0), (98.0, 146.83, 196.0, 246.94)], 4.0, 0, 0.25),
    "inspiring": ([(130.81, 164.81, 196.0, 261.63), (98.0, 123.47, 146.83, 196.0),
                   (110.0, 130.81, 164.81, 220.0), (87.31, 110.0, 130.81, 174.61)], 4.0, 1.0, 0.5),
}


def make_bgm(path, mood="mystery", seconds=96, rate=44100):
    """Mood ke hisaab se background music, code se banaya hua (kisi ka gaana nahi). Video me loop hota hai."""
    chords, span, beat, note = MOODS.get(mood) or MOODS["mystery"]
    t = np.arange(int(seconds * rate), dtype=np.float32) / rate
    out = np.zeros_like(t)
    for k in range(int(seconds / span)):
        start, stop = int(k * span * rate), min(len(t), int((k * span + span + 2) * rate))
        local = t[start:stop] - k * span
        env = np.clip(local / 2, 0, 1) * np.clip((span + 2 - local) / 2, 0, 1)
        for f in chords[k % 4]:
            out[start:stop] += env * (np.sin(2 * np.pi * f * local) + 0.5 * np.sin(2 * np.pi * f * 1.004 * local))

    def hit(at, freq, dur, level, decay):
        a = int(at * rate)
        b = min(len(t), a + int(dur * rate))
        local = t[a:b] - t[a]
        out[a:b] += level * np.minimum(local * 200, 1) * np.exp(-local * decay) * np.sin(2 * np.pi * freq * local)

    if beat:
        for k in range(int(seconds / beat)):
            hit(k * beat, chords[int(k * beat / span) % 4][0] / 2, 0.6, 3.0, 8)
    if note:
        for k in range(int(seconds / note)):
            chord = chords[int(k * note / span) % 4]
            hit(k * note, chord[k % 4] * 2, note * 2, 1.2, 7)
    out *= 0.6 / np.abs(out).max()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((out * 32767).astype("<i2").tobytes())


def chapter_list(scenes, durs):
    """[(shuru hone ka sec, naam)] - pehla 0:00 par, har chapter kam se kam 10 sec ka (YouTube ka niyam)."""
    out, t, total = [], 0.0, sum(durs)
    for sc, dur in zip(scenes, durs):
        name = " ".join(re.sub(r"[{}\\<>]", " ", str(sc.get("chapter") or "")).split())[:40]
        if not out:
            out.append((0.0, name or "शुरुआत"))
        elif name and t - out[-1][0] >= 10 and total - t >= 10:
            out.append((t, name))
        t += dur
    return out if len(out) >= 3 else []


def chapter_text(chapters):
    return "\n".join(f"{int(t) // 60}:{int(t) % 60:02d} {name}" for t, name in chapters)


def make_sfx(path, times, total, rate=44100):
    """Har scene badalne par halki camera-shutter 'click' (khud bani hui)."""
    out = np.zeros(int(total * rate) + rate, dtype=np.float32)
    n = int(0.16 * rate)
    click = np.zeros(n, dtype=np.float32)
    rng = np.random.default_rng(7)
    m = int(0.035 * rate)
    env = np.exp(-np.linspace(0, 8, m, dtype=np.float32))
    for at, level in ((0.0, 1.0), (0.085, 0.7)):  # shutter khulna, phir band hona
        noise = rng.uniform(-1, 1, m).astype(np.float32)
        soft = np.convolve(noise, np.ones(4, dtype=np.float32) / 4, mode="same")
        a = int(at * rate)
        click[a:a + m] += level * soft * env
    click *= 0.7 / np.abs(click).max()
    for at in times:
        start = max(0, int((at - 0.05) * rate))
        end = min(len(out), start + n)
        out[start:end] += click[:end - start]
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
