import json, math, os, random, re, subprocess, sys, traceback
from pathlib import Path
import requests
from PIL import Image, ImageDraw, ImageFont, features
from fontTools.ttLib import TTFont
from planner import chunks

env = lambda k, d="": os.getenv(k) or d
W, H, FPS, CLIP, FADE = 1080, 1920, 30, 8, 1
OUT, FONT = Path("out"), env("FONT_PATH", "fonts/AmiriQuran-Regular.ttf")
QF = "https://apis.quran.foundation/content/api/v4"
LONG = [67,36,55,56,32,44,50,75,76,78,19,20,31,35,51,52,53,54,57,68,69,70,71,72,73,74,18,25,12,14]
SHORT_MAX = float(env("SHORT_MAX", "58"))  # seconds; keeps Shorts under one minute
class TimingError(RuntimeError): pass
BLOCKED = {"woman","women","girl","man","men","people","person","bikini","model","beach","swim","dance","couple","child","portrait","yoga","body"}

def get(url, **kw):
    r = requests.get(url, timeout=120, **kw); r.raise_for_status(); return r

def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True)

def download(url, path, tries=3):
    """Streams a file and checks it is complete."""
    for i in range(tries):
        try:
            with requests.get(url, stream=True, timeout=120) as r:
                r.raise_for_status()
                expected = int(r.headers.get("content-length", 0))
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 20): f.write(chunk)
            if not expected or Path(path).stat().st_size == expected: return
            print("Incomplete download, retrying")
        except requests.RequestException as e:
            print("Download failed:", type(e).__name__)
    raise RuntimeError("Could not download the full audio file")

def probe(path, *args):
    return subprocess.run(["ffprobe", "-v", "error", *args, "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()

def check_audio(path, expected):
    """Never publish a video whose sound is missing, short or silent."""
    got = float(probe(path, "-select_streams", "a:0", "-show_entries", "stream=duration") or 0)
    if got < expected - 1: raise RuntimeError(f"Audio is {got:.0f}s but {expected:.0f}s were expected")
    out = subprocess.run(["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.search(r"mean_volume: (-?[\d.]+) dB", out)
    if not m or float(m.group(1)) < -55: raise RuntimeError("Audio is silent")

def telegram(text, video=None):
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    if not (token and chat): return
    try:
        base = f"https://api.telegram.org/bot{token}/"
        if video:
            with open(video, "rb") as f:
                r = requests.post(base+"sendVideo", data={"chat_id": chat, "caption": text}, files={"video": f}, timeout=300)
        else:
            r = requests.post(base+"sendMessage", data={"chat_id": chat, "text": text}, timeout=60)
        r.raise_for_status()
    except Exception as e:
        print("Telegram failed:", type(e).__name__)

def qf_headers():
    global QF
    cid = env("QF_CLIENT_ID")
    if not (cid and env("QF_CLIENT_SECRET")):
        QF = "https://api.quran.com/api/v4"  # public API, no keys needed
        return {}
    r = requests.post("https://oauth2.quran.foundation/oauth2/token", auth=(cid, os.environ["QF_CLIENT_SECRET"]),
                      data={"grant_type": "client_credentials", "scope": "content"}, timeout=60)
    r.raise_for_status()
    return {"x-auth-token": r.json()["access_token"], "x-client-id": cid}

def fetch(p, h):
    ch, a, b = p["chapter"], p["from"], p["to"]
    keys = [f"{ch}:{n}" for n in range(a, b+1)]
    verses, page = {}, 1
    while page:
        j = get(f"{QF}/verses/by_chapter/{ch}", headers=h, params={"words": "true", "word_fields": "text_uthmani", "per_page": 50, "page": page}).json()
        for v in j["verses"]:
            verses[v["verse_key"]] = [w["text_uthmani"] for w in v["words"] if w["char_type_name"] == "word"]
        page = j["pagination"]["next_page"]
    audio = get(f"{QF}/chapter_recitations/{env('RECITER_ID','7')}/{ch}", headers=h, params={"segments": "true"}).json()["audio_file"]
    times = {t["verse_key"]: t for t in audio["timestamps"]}
    name = get(f"{QF}/chapters/{ch}", headers=h).json()["chapter"]["name_arabic"]
    return name, {k: verses[k] for k in keys}, {k: times[k] for k in keys}, audio["audio_url"]

def timeline(verses, times, start, size=6):
    """List of (start_ms, words, active_index, verse_key)."""
    events = []
    for key, words in verses.items():
        seg = {}
        for s in times[key].get("segments", []):
            if len(s) == 3: seg.setdefault(s[0], s[1])
        missing = [i for i in range(1, len(words)+1) if i not in seg]
        if missing: raise TimingError(f"No word timing for {key}: {missing}")
        for i in range(len(words)):
            first = i - i % size
            events.append((max(0, seg[i+1]-start), words[first:first+size], i-first, key))
    events[0] = (0, *events[0][1:])
    return events

def check_font(texts):
    cmap = TTFont(FONT).getBestCmap()
    bad = {hex(ord(c)) for t in texts for c in t if not c.isspace() and ord(c) not in cmap}
    if bad: raise RuntimeError(f"Font is missing characters: {bad}")

def layer(surah, words, active, key):
    """Transparent image with the verse text, the surah name and the verse number."""
    if not features.check("raqm"): raise RuntimeError("Pillow has no Arabic shaping (raqm)")
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    big, small = ImageFont.truetype(FONT, 82), ImageFont.truetype(FONT, 46)
    ar = dict(direction="rtl", language="ar")
    gap, lines, line = 28, [], []
    width = lambda ws: sum(d.textlength(w, font=big, **ar) for w in ws) + gap*(len(ws)-1)
    for i, w in enumerate(words):
        if line and width([words[x] for x in line]+[w]) > W-160:
            lines.append(line); line = []
        line.append(i)
    lines.append(line)
    y = H//2 - len(lines)*95
    for line in lines:
        x = (W + width([words[i] for i in line]))/2
        for i in line:
            d.text((x, y+110), words[i], font=big, anchor="rs", fill="#FFD66B" if i == active else "white",
                   stroke_width=3, stroke_fill=(0, 0, 0, 210), **ar)
            x -= d.textlength(words[i], font=big, **ar) + gap
        y += 190
    num = key.split(":")[1].translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
    d.text((W/2, H*0.16), f"سورة {surah}", font=small, anchor="ms", fill="white", **ar)
    d.text((W/2, H*0.80), f"الآية {num}", font=small, anchor="ms", fill="white", **ar)
    return img

def frame(path, layers):
    """layers: [(image, opacity)] drawn over a light dimming veil."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 70))
    for im, a in layers:
        if a < 1: im = im.copy(); im.putalpha(im.getchannel("A").point(lambda v: int(v*a)))
        img = Image.alpha_composite(img, im)
    img.save(path)

def render(surah, events, clips, audio, duration):
    OUT.mkdir(exist_ok=True)
    listing, TRANS, STEPS = [], 0.24, 6
    def add(path, seconds): listing.extend([f"file '{path.name}'", f"duration {max(seconds, 0.034):.3f}"])
    cache = {}
    def get_layer(n, act):
        if (n, act) not in cache:
            cache.clear(); cache[(n, act)] = layer(surah, events[n][1], act, events[n][3])
        return cache[(n, act)]
    for n, (start, words, active, key) in enumerate(events):
        end = events[n+1][0] if n+1 < len(events) else duration*1000
        dur = (end-start)/1000
        change = n+1 < len(events) and events[n+1][1] != words
        fade = TRANS if change and dur >= 0.6 else 0
        path = OUT/f"t{n}.png"
        frame(path, [(get_layer(n, active), 1)]); add(path, dur-fade)
        for k in range(1, STEPS):  # fade out, then fade in the next group of words
            if not fade: break
            a = k/STEPS; p = OUT/f"t{n}_{k}.png"
            frame(p, [(layer(surah, words, active, key), max(0, 1-2*a)), (layer(surah, events[n+1][1], -1, events[n+1][3]), max(0, 2*a-1))])
            add(p, fade/(STEPS-1))
    listing.append(f"file '{path.name}'")
    (OUT/"text.txt").write_text("\n".join(listing))
    loop = background_loop(clips)
    final = OUT/"video.mp4"
    graph = "[1:v]fps=30,format=rgba[txt];[0:v][txt]overlay=0:0:eof_action=repeat,format=yuv420p[out]"
    ff("-stream_loop", "-1", "-i", loop, "-f", "concat", "-safe", "0", "-i", OUT/"text.txt", "-i", audio,
       "-filter_complex", graph, "-map", "[out]", "-map", "2:a", "-t", f"{duration:.3f}", "-c:v", "libx264",
       "-preset", "veryfast", "-crf", "23", "-maxrate", "4M", "-bufsize", "8M", "-c:a", "aac", "-b:a", "160k",
       "-movflags", "+faststart", final)
    return final

def background_loop(clips):
    """Crossfaded background whose end flows back into its start."""
    seq = list(clips) + [clips[0]]
    inputs, graph = [], []
    for i, c in enumerate(seq):
        inputs += ["-stream_loop", "-1", "-t", CLIP, "-i", c]
        graph.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[v{i}]")
    last = "v0"
    for i in range(1, len(seq)):
        graph.append(f"[{last}][v{i}]xfade=transition=fade:duration={FADE}:offset={i*(CLIP-FADE)}[x{i}]"); last = f"x{i}"
    end = len(clips)*(CLIP-FADE) + FADE
    graph.append(f"[{last}]trim={FADE}:{end},setpts=PTS-STARTPTS[out]")
    path = OUT/"loop.mp4"
    ff(*inputs, "-filter_complex", ";".join(graph), "-map", "[out]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", path)
    return path

def pixabay(**params):
    return get("https://pixabay.com/api/videos/", params={"key": os.environ["PIXABAY_API_KEY"], **params}).json()["hits"]

TOPICS = ["mountains", "clouds sky", "forest", "waterfall", "galaxy stars", "space nebula", "desert dunes", "snow mountains", "river nature"]
SCENERY = {"mountain","mountains","clouds","sky","forest","trees","waterfall","river","galaxy","stars","space","nebula","universe","desert","dunes","snow","nature","landscape"}
UNSAFE = BLOCKED | {"human","female","male","lady","boy","kid","baby","face","hiker","tourist","travel","camping","surf","surfer","swimming","swimsuit","sexy","fashion","wedding","love","family","friends","astronaut","dancer","music","church","statue"}

def safe(hit):
    tags = set(re.findall(r"\w+", hit["tags"].lower()))
    return bool(tags & SCENERY) and not tags & UNSAFE and hit.get("type", "film") == "film"

def automatic_hits():
    found = {}
    for topic in random.sample(TOPICS, 4):
        hits = [h for h in pixabay(q=topic, safesearch="true", video_type="film", per_page=50) if safe(h)]
        for h in random.sample(hits, min(3, len(hits))): found[h["id"]] = h
    return list(found.values())

def backgrounds():
    ids = [i.strip() for i in env("BG_IDS").split(",") if i.strip()]
    if ids: hits = [pixabay(id=i)[0] for i in random.sample(ids, min(len(ids), 8))]
    else: hits = automatic_hits()
    if not hits: raise RuntimeError("Pixabay returned no suitable backgrounds")
    random.shuffle(hits)
    OUT.mkdir(exist_ok=True)
    files = []
    for hit in hits[:8]:
        v = hit["videos"]
        path = OUT/f"bg{hit['id']}.mp4"
        path.write_bytes(get((v.get("large") or {}).get("url") or v["medium"]["url"]).content)
        files.append(path)
    print("Backgrounds:", [h["pageURL"] for h in hits[:8]])
    return files

def candidates():
    hits = pixabay(q=random.choice(["mountains","clouds","forest","waterfall","stars sky","desert dunes"]), category="nature", safesearch="true", per_page=40)
    ok = [h for h in hits if not BLOCKED & set(re.findall(r"\w+", h["tags"].lower()))][:12]
    telegram("Watch each clip fully, then add approved IDs to BG_IDS:\n\n" + "\n".join(f"{h['id']}: {h['pageURL']}" for h in ok))

def hashtags(surah):
    tags = ["#القرآن_الكريم", "#تلاوة", "#Quran", "#Shorts"]
    try:
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{env('GEMINI_MODEL','gemini-flash-latest')}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, timeout=60,
            json={"contents": [{"parts": [{"text": f"Return only 6 respectful YouTube hashtags, Arabic and English, for a Quran recitation of Surah {surah}."}]}]})
        r.raise_for_status()
        tags += re.findall(r"#\w+", r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except Exception as e:
        print("Gemini failed, using defaults:", type(e).__name__)
    return list(dict.fromkeys(tags))[:10]

def upload(path, title, description):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"], client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"], token_uri="https://oauth2.googleapis.com/token")
    body = {"snippet": {"title": title[:100], "description": description, "categoryId": "22"},
            "status": {"privacyStatus": env("PRIVACY", "public"), "selfDeclaredMadeForKids": False}}
    req = build("youtube", "v3", credentials=creds).videos().insert(part="snippet,status", body=body,
        media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True))
    response = None
    while response is None: _, response = req.next_chunk(num_retries=5)
    return response["id"]

def chapter_info(ch, h):
    """Verse durations (seconds) and ruku numbers of a chapter."""
    audio = get(f"{QF}/chapter_recitations/{env('RECITER_ID','7')}/{ch}", headers=h, params={"segments": "true"}).json()["audio_file"]
    durations = {int(t["verse_key"].split(":")[1]): (t["timestamp_to"]-t["timestamp_from"])/1000 for t in audio["timestamps"]}
    rukus, page = {}, 1
    while page:
        j = get(f"{QF}/verses/by_chapter/{ch}", headers=h, params={"per_page": 50, "page": page}).json()
        rukus.update({v["verse_number"]: v.get("ruku_number") for v in j["verses"]})
        page = j["pagination"]["next_page"]
    if set(rukus) - set(durations): raise RuntimeError(f"Chapter {ch}: audio timings are incomplete")
    return durations, rukus

def queue(kind, state, h):
    if kind == "short":
        curated = json.loads(Path("passages.json").read_text())
        for p in curated:
            if "{chapter}:{from}-{to}".format(**p) in state: continue
            durations, rukus = chapter_info(p["chapter"], h)
            part = range(p["from"], p["to"]+1)
            for a, b in chunks({n: durations[n] for n in part if n in durations}, rukus, target=SHORT_MAX/2, limit=SHORT_MAX):
                pid = f"{p['chapter']}:{a}-{b}"
                if pid not in state: yield pid, {"chapter": p["chapter"], "from": a, "to": b}
        # then the rest of the Quran in order, skipping the curated verses
        for ch in range(state.get("short_chapter", 1), 115):
            state["short_chapter"] = ch
            covered = {n for p in curated if p["chapter"] == ch for n in range(p["from"], p["to"]+1)}
            durations, rukus = chapter_info(ch, h)
            if len(covered) == len(durations): continue
            for a, b in chunks(durations, rukus, covered, target=SHORT_MAX/2, limit=SHORT_MAX):
                pid = f"{ch}:{a}-{b}"
                if pid not in state: yield pid, {"chapter": ch, "from": a, "to": b}
    else:
        for ch in LONG:
            if f"video:{ch}" not in state:
                n = get(f"{QF}/chapters/{ch}", headers=h).json()["chapter"]["verses_count"]
                yield f"video:{ch}", {"chapter": ch, "from": 1, "to": n}
        for ch in range(state.get("video_chapter", 1), 115):
            if ch in LONG: continue
            state["video_chapter"] = ch
            durations, rukus = chapter_info(ch, h)
            if sum(durations.values()) <= 180: continue  # already covered by Shorts
            parts = chunks(durations, rukus, target=900, limit=1500)
            for a, b in parts:
                pid = f"video:{ch}:{a}-{b}"
                if pid not in state:
                    yield pid, {"chapter": ch, "from": a, "to": b, "part": len(parts) > 1}

def main():
    global W, H
    mode, kind = env("MODE", "preview"), env("KIND", "short")
    if mode == "candidates": return candidates()
    if kind == "video": W, H = 1920, 1080
    state_file = Path("state.json")
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    h = qf_headers()
    for pid, p in queue(kind, state, h):
        surah, verses, times, url = fetch(p, h)
        start = times[f"{p['chapter']}:{p['from']}"]["timestamp_from"]
        duration = (times[f"{p['chapter']}:{p['to']}"]["timestamp_to"] - start)/1000
        try:
            if kind == "short" and duration > SHORT_MAX: raise TimingError(f"{duration:.0f}s is longer than {SHORT_MAX:.0f}s")
            events = timeline(verses, times, start)
        except TimingError as e:
            telegram(f"Skipped {pid}: {e}")
            state[pid] = "skipped"
            state_file.write_text(json.dumps(state, indent=1))
            continue
        break
    else:
        return telegram(f"No {kind} items left. Add more to the list")
    check_font([w for ws in verses.values() for w in ws] + [surah])
    OUT.mkdir(exist_ok=True)
    download(url, OUT/"full.mp3")
    full = float(probe(OUT/"full.mp3", "-show_entries", "format=duration") or 0)
    print(f"{pid}: file {full:.0f}s, cut from {start/1000:.0f}s for {duration:.0f}s")
    if start/1000 + duration > full + 1:
        raise RuntimeError(f"{pid}: timings reach {start/1000+duration:.0f}s but the audio file lasts {full:.0f}s")
    fade = f"afade=t=in:d=0.04,afade=t=out:st={duration-0.15:.3f}:d=0.15"
    for seek in (["-i", OUT/"full.mp3", "-ss", start/1000], ["-ss", start/1000, "-i", OUT/"full.mp3"]):
        ff(*seek, "-t", duration, OUT/"cut.wav")       # cut first, then fade the clean clip
        ff("-i", OUT/"cut.wav", "-af", fade, OUT/"audio.wav")
        try: check_audio(OUT/"audio.wav", duration); break
        except RuntimeError as e: print("Audio check failed:", e)
    else:
        raise RuntimeError(f"{pid}: audio is silent or short (file {full:.0f}s, start {start/1000:.0f}s)")
    video = render(surah, events, backgrounds(), OUT/"audio.wav", duration)
    if not probe(video, "-select_streams", "a", "-show_entries", "stream=codec_type"):
        raise RuntimeError("The rendered video has no audio track")
    check_audio(video, duration)
    if mode != "publish":
        if video.stat().st_size < 49_000_000: return telegram(f"Preview {pid} (not uploaded)", video)
        return telegram(f"Preview {pid} is large: download it from the Actions run artifacts")
    if kind == "short": title = f"سورة {surah} | الآيات {p['from']}-{p['to']} #Shorts"
    else: title = f"سورة {surah} كاملة | مشاري العفاسي" if env("RECITER_ID", "7") == "7" else f"سورة {surah} كاملة"
    if p.get("part"): title = f"سورة {surah} | الآيات {p['from']}-{p['to']}"
    vid = upload(video, title, f"{title}\nReciter audio and text: Quran Foundation\n\n{' '.join(hashtags(surah))}")
    state[pid] = vid
    state_file.write_text(json.dumps(state, indent=1))
    telegram(f"Uploaded ({env('PRIVACY','public')}): https://youtu.be/{vid}")

if __name__ == "__main__":
    try: main()
    except Exception as e:
        traceback.print_exc()
        msg = str(e)
        for k, v in os.environ.items():
            if v and any(s in k for s in ("KEY","TOKEN","SECRET")): msg = msg.replace(v, "***")
        telegram(f"Failed: {type(e).__name__}: {msg[:500]}")
        sys.exit(1)
