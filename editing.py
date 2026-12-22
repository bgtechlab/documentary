"""Video editing: photo chhantna, camera movement, color grade, crossfade, subtitle aur BGM."""
import re
import wave

import numpy as np

BAD_TITLE = re.compile(r"\b(map|logo|diagram|chart|flag|poster|stamp|coin|signboard|hotel|resort|airport|"
                       r"station|screenshot|certificate)\b", re.I)
GRADE = ("eq=contrast=1.08:saturation=1.12:brightness=-0.02,"
         "colorbalance=rs=0.05:bs=-0.05:rh=0.02:bh=-0.02,vignette=PI/5")
TRANSITIONS = ["fade", "dissolve", "smoothleft", "smoothright"]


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


def write_ass(scenes, durs, path):
    """ASS + complex shaping, taaki Hindi matra sahi jagah dikhe."""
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
    lines, offset = [], 0.0
    for sc, total in zip(scenes, durs):
        chunks = split_lines(re.sub(r"[{}\\]", " ", sc["narration"]))
        speech = max(0.5, total - 0.4)
        chars = sum(map(len, chunks)) or 1
        t = offset
        for c in chunks:
            d = speech * len(c) / chars
            lines.append(f"Dialogue: 0,{ass_time(t)},{ass_time(t + d)},D,,0,0,0,,{c}")
            t += d
        offset += total
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


def make_bgm(path, seconds=96, rate=44100):
    """Halka rahasyamay pad, khud banaya hua (copyright ki dikkat nahi). Video me loop hota hai."""
    t = np.arange(int(seconds * rate), dtype=np.float32) / rate
    out = np.zeros_like(t)
    chords = [(110.0, 164.81, 220.0, 261.63), (87.31, 130.81, 174.61, 220.0),
              (98.0, 146.83, 196.0, 233.08), (82.41, 123.47, 164.81, 196.0)]
    span = 6.0
    for k in range(int(seconds / span)):
        start, stop = int(k * span * rate), min(len(t), int((k * span + span + 2) * rate))
        local = t[start:stop] - k * span
        env = np.clip(local / 2, 0, 1) * np.clip((span + 2 - local) / 2, 0, 1)
        for f in chords[k % 4]:
            out[start:stop] += env * (np.sin(2 * np.pi * f * local) + 0.5 * np.sin(2 * np.pi * f * 1.004 * local))
    out *= 0.6 / np.abs(out).max()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((out * 32767).astype("<i2").tobytes())
