#!/usr/bin/env python3
"""RamDron Clip Finder (fpv-clip-finder).

Find shots in your own drone and FPV footage by describing them: "sunset over the water", "flip over a tree",
"low battery warning". Everything runs on your computer with Ollama; no frame or text leaves it.

  clip_finder.py index  FOLDER [--frames 6] [--hours H] [--limit N]   describe new or changed clips
  clip_finder.py search FOLDER "sunset over the water" [--n 15] [--no-people] [--html]
  clip_finder.py status FOLDER

How it works:
  1. index: for every video (and photo) in FOLDER it takes a few frames with ffmpeg, asks a local vision model
     (Ollama) to describe them as JSON (what happens, place, time of day, action, visible text, people), and
     turns that description into a vector with a local text-embedding model. Results go to FOLDER/.clip-finder/.
     Only new or changed files are processed, and it can be stopped at any time and resumed.
  2. search: your phrase becomes a vector too, and clips are ranked by similarity of meaning, not exact words.

Privacy: Ollama must run on this computer (127.0.0.1). Coordinates read from the image are masked before saving,
and clips with people, children, faces, recognizable places or GPS on screen are flagged so you can check them
before posting. MIT License, (c) 2026 Ramon Ramirez Calderon (RamDron). https://ramdron.com
"""
import argparse
import base64
import hashlib
import html
import io
import json
import locale
import math
import os
import re
import sqlite3
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request

__version__ = "0.1.1"

LANG = "en"
VISION_MODEL = "qwen3.5:9b"
TEXT_MODEL = "embeddinggemma-2"
OLLAMA = "http://127.0.0.1:11434"
VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".3gp", ".ts"}
PHOTO = {".jpg", ".jpeg", ".png", ".webp"}
DATA_DIR = ".clip-finder"
SKIP_DIRS = {DATA_DIR, "$recycle.bin", "system volume information", ".git", "node_modules"}
GPS_RE = re.compile(r"-?\d{1,3}[.,]\d{4,}|\d{1,3}°\s?\d{1,2}'")


def T(es, en):
    return es if LANG == "es" else en


def say(es, en=None):
    print(T(es, en if en is not None else es), flush=True)


class FinderError(Exception):
    pass


# ----------------------------------------------------------------------------- tools

def ext(p):
    return os.path.splitext(p)[1].lower()


def find_exe(name):
    """Executable from the folders in PATH only (on Windows shutil.which() also looks in the current folder)."""
    if os.name == "nt":
        name += ".exe"
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if os.path.isabs(folder) and os.path.isfile(os.path.join(folder, name)):
            return os.path.join(folder, name)
    return None


def no_window():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def ollama_url():
    """Only a local Ollama is accepted: the frames of your footage must not leave this computer."""
    url = os.environ.get("CLIP_FINDER_OLLAMA", OLLAMA).rstrip("/")
    host = urllib.parse.urlparse(url).hostname
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise FinderError(T("Ollama tiene que estar en esta computadora (127.0.0.1), no en %s" % host,
                            "Ollama must run on this computer (127.0.0.1), not on %s" % host))
    return url


# urllib uses the proxy of the system or of HTTP_PROXY even for 127.0.0.1, and then the frames would leave this
# computer. This opener ignores every proxy.
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def post(path, body, timeout=600):
    req = urllib.request.Request(ollama_url() + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with DIRECT.open(req, timeout=timeout) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise FinderError(T("Ollama no tiene el modelo «%s»: ollama pull %s",
                                "Ollama does not have the model «%s»: ollama pull %s") % (body.get("model"), body.get("model")))
        raise
    except urllib.error.URLError:
        raise FinderError(T("Ollama no responde. Ábrelo (https://ollama.com) y vuelve a intentar.",
                            "Ollama is not answering. Start it (https://ollama.com) and try again."))


def unload_models():
    """Free RAM and GPU when a batch ends."""
    try:
        with DIRECT.open(ollama_url() + "/api/ps", timeout=5) as f:
            loaded = [m["name"] for m in json.loads(f.read()).get("models", [])]
        for m in loaded:
            post("/api/generate", {"model": m, "keep_alive": 0}, timeout=30)
    except Exception:
        pass


def mask(s):
    """Coordinates are never stored: numbers with 4+ decimals or degrees-minutes are masked."""
    return GPS_RE.sub("[coord]", s or "")


# ----------------------------------------------------------------------------- database

def data_dir(folder):
    d = os.path.join(os.path.abspath(folder), DATA_DIR)
    os.makedirs(os.path.join(d, "frames"), exist_ok=True)
    return d


def connect(folder):
    c = sqlite3.connect(os.path.join(data_dir(folder), "library.db"))
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE IF NOT EXISTS clips (id INTEGER PRIMARY KEY, path TEXT UNIQUE, size INTEGER, mtime INTEGER,
            duration REAL, width INTEGER, height INTEGER, missing INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS described (id INTEGER PRIMARY KEY, model TEXT, lang TEXT, data TEXT, flags TEXT,
            frames TEXT, at INTEGER);
        CREATE TABLE IF NOT EXISTS vectors (id INTEGER PRIMARY KEY, model TEXT, fingerprint TEXT, vec BLOB);
    """)
    return c


def scan(folder, c):
    """Add new files, mark changed ones for a new description and missing ones as missing."""
    root = os.path.abspath(folder)
    seen = set()
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS and not x.startswith(".")]
        for n in files:
            if ext(n) not in VIDEO | PHOTO or n.startswith("."):
                continue
            full = os.path.join(d, n)
            rel = os.path.relpath(full, root).replace("\\", "/")
            st = os.stat(full)
            seen.add(rel)
            row = c.execute("SELECT id, size, mtime FROM clips WHERE path=?", (rel,)).fetchone()
            if row is None:
                c.execute("INSERT INTO clips (path, size, mtime) VALUES (?,?,?)", (rel, st.st_size, int(st.st_mtime)))
            elif (row["size"], row["mtime"]) != (st.st_size, int(st.st_mtime)):
                c.execute("UPDATE clips SET size=?, mtime=?, missing=0, duration=NULL WHERE id=?",
                          (st.st_size, int(st.st_mtime), row["id"]))
                c.execute("DELETE FROM described WHERE id=?", (row["id"],))
            else:
                c.execute("UPDATE clips SET missing=0 WHERE id=?", (row["id"],))
    for row in c.execute("SELECT id, path FROM clips").fetchall():
        if row["path"] not in seen:
            c.execute("UPDATE clips SET missing=1 WHERE id=?", (row["id"],))
    c.commit()


# ----------------------------------------------------------------------------- frames

def probe(full):
    exe = find_exe("ffprobe")
    if not exe:
        raise FinderError(T("falta ffmpeg/ffprobe: instálalo y agrégalo al PATH",
                            "ffmpeg/ffprobe is missing: install it and add it to PATH"))
    r = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries", "format=duration:stream=width,height",
                        "-of", "json", full], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=no_window())
    d = json.loads(r.stdout or "{}")
    s = (d.get("streams") or [{}])[0]
    return float((d.get("format") or {}).get("duration") or 0), s.get("width") or 0, s.get("height") or 0


def grab_frames(folder, clip, n):
    """n frames spread over the clip, saved as small JPEGs in .clip-finder/frames (you can open them to look)."""
    full = os.path.join(os.path.abspath(folder), clip["path"])
    out_dir = os.path.join(data_dir(folder), "frames")
    if ext(full) in PHOTO:
        p = os.path.join(out_dir, "%d_0.jpg" % clip["id"])
        from PIL import Image, ImageOps
        with Image.open(full) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((672, 672))
            im.save(p, quality=85)
        return [(0.0, p)]
    dur = clip["duration"] or 0
    ffmpeg = find_exe("ffmpeg")
    frames = []
    for k in range(n):
        t = dur * (k + 0.5) / n if dur else 0
        p = os.path.join(out_dir, "%d_%d.jpg" % (clip["id"], k))
        subprocess.run([ffmpeg, "-v", "error", "-y", "-nostdin", "-ss", "%.2f" % t, "-i", full, "-frames:v", "1",
                        "-vf", "scale='if(gt(iw,ih),672,-2)':'if(gt(iw,ih),-2,672)'", "-q:v", "4", p],
                       capture_output=True, timeout=180, creationflags=no_window())
        if os.path.exists(p):
            frames.append((round(t, 1), p))
    return frames


def b64(p, side=512):
    from PIL import Image
    with Image.open(p) as im:
        im = im.convert("RGB")
        im.thumbnail((side, side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


# ----------------------------------------------------------------------------- describing

SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string"},
        "shot_type": {"type": "string", "enum": ["fpv flight", "camera drone flight", "goggles recording with osd",
                                                 "handheld or phone", "screen recording", "static or no image", "other"]},
        "place": {"type": "string"},
        "time_of_day": {"type": "string", "enum": ["day", "sunrise or sunset", "night", "indoors"]},
        "action": {"type": "array", "items": {"type": "string"}},
        "visible_text": {"type": "string"},
        "people": {"type": "integer"},
        "children": {"type": "boolean"},
        "faces": {"type": "boolean"},
        "recognizable_place": {"type": "boolean"},
        "gps_on_screen": {"type": "boolean"},
        "over_cars_or_houses": {"type": "boolean"},
        "interest": {"type": "integer"},
    },
    "required": ["description", "shot_type", "place", "time_of_day", "action", "visible_text", "people", "children",
                 "faces", "recognizable_place", "gps_on_screen", "over_cars_or_houses", "interest"],
}

PROMPT = """These {n} images are frames of one {kind} (in order, start to end), {dur}.
It is footage from a drone pilot: FPV flights, camera-drone flights, recordings from FPV goggles with an OSD
(letters and numbers over the image), or phone videos of repairs, builds and gear.
Answer ONLY with the requested JSON. Write description, place, action and visible_text in {language}.
- description: one short sentence (max 25 words) of what happens.
- place: the kind of place (beach, forest, field, park, city, street, lake, mountain, workshop, room...), never its name.
- action: only what really happens (flip, roll, dive, takeoff, landing, crash, cruise, proximity, chase, repair, build...).
- visible_text: copy any readable text (OSD warnings, signs, screens), or "".
- people: how many people are visible, even far away or small (0 if none). children: if any looks like a child.
- faces: true if any face is visible, even small.
- recognizable_place: true if signs, business names, plates, house numbers or a famous landmark could reveal where it is.
- gps_on_screen: true ONLY if latitude/longitude numbers can be read.
- over_cars_or_houses: true if the drone flies over cars, houses or people.
- interest: 1 to 5, how striking the shot is for a social video (5 = spectacular).
If unsure about people, children or faces, answer in favor of flagging it."""


def flags_of(v):
    f = []
    if v.get("people", 0) > 0:
        f.append(T("gente (%d)", "people (%d)") % v["people"])
    if v.get("children"):
        f.append(T("niños", "children"))
    if v.get("faces"):
        f.append(T("caras", "faces"))
    if v.get("recognizable_place"):
        f.append(T("lugar reconocible", "recognizable place"))
    tx = v.get("visible_text", "") or ""
    if GPS_RE.search(tx) or (v.get("gps_on_screen") and re.search(r"\b(lat|lon|gps)", tx, re.I)):
        f.append(T("GPS en pantalla", "GPS on screen"))
    if v.get("over_cars_or_houses"):
        f.append(T("sobre carros o casas", "over cars or houses"))
    return f


def describe(clip, frames, model):
    photo = ext(clip["path"]) in PHOTO
    prompt = PROMPT.format(n=len(frames), kind=T("foto", "photo") if photo else "video clip",
                           dur="" if photo else "%.0f s long" % (clip["duration"] or 0),
                           language="Spanish" if LANG == "es" else "English")
    body = {"model": model, "stream": False, "format": SCHEMA, "keep_alive": "2m", "think": False,
            "options": {"temperature": 0, "num_ctx": 12288, "num_predict": 1200},
            # an assistant turn already started makes "thinking" models answer the JSON directly (much faster)
            "messages": [{"role": "user", "content": prompt, "images": [b64(p) for _, p in frames]},
                         {"role": "assistant", "content": "Answer:"}]}
    txt = post("/api/chat", body)["message"]["content"]
    v = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
    for k in ("description", "place", "visible_text"):
        v[k] = mask(v.get(k, ""))
    v["action"] = [mask(a) for a in v.get("action", []) if isinstance(a, str)]
    return v


def text_for(clip, v):
    parts = [v.get("description", ""), "Type: " + v.get("shot_type", ""), "Place: " + v.get("place", ""),
             "Time: " + v.get("time_of_day", ""), "Action: " + ", ".join(v.get("action", [])),
             "Folder: " + os.path.dirname(clip["path"])]
    if v.get("visible_text"):
        parts.append("Text on screen: " + v["visible_text"])
    return ". ".join(p for p in parts if p)


def embed(texts, model, keep_alive="1m"):
    return post("/api/embed", {"model": model, "input": texts, "keep_alive": keep_alive})["embeddings"]


def pack(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return struct.pack("%df" % len(v), *[x / n for x in v])


def unpack(b):
    return struct.unpack("%df" % (len(b) // 4), b)


# ----------------------------------------------------------------------------- commands

def cmd_index(a):
    folder = a.folder
    if not os.path.isdir(folder):
        raise FinderError(T("no existe la carpeta: ", "folder not found: ") + folder)
    if not find_exe("ffmpeg"):
        raise FinderError(T("falta ffmpeg: instálalo y agrégalo al PATH", "ffmpeg is missing: install it and add it to PATH"))
    post("/api/show", {"model": a.vision_model})  # fails early, with a clear message, if Ollama or the model is missing
    post("/api/show", {"model": a.text_model})
    c = connect(folder)
    scan(folder, c)
    todo = c.execute("SELECT clips.* FROM clips LEFT JOIN described USING(id) WHERE described.id IS NULL "
                     "AND clips.missing=0 ORDER BY clips.path").fetchall()
    if a.limit:
        todo = todo[:a.limit]
    total = c.execute("SELECT COUNT(*) FROM clips WHERE missing=0").fetchone()[0]
    say("%d archivos, %d por describir" % (total, len(todo)), "%d files, %d to describe" % (total, len(todo)))
    end = time.time() + a.hours * 3600 if a.hours else None
    started = time.time()
    try:
        for i, row in enumerate(todo, 1):
            if end and time.time() > end:
                say("Se acabó el tiempo; vuelve a correr index para seguir.", "Time is up; run index again to continue.")
                break
            clip = dict(row)
            try:
                if ext(clip["path"]) in VIDEO and not clip["duration"]:
                    full = os.path.join(os.path.abspath(folder), clip["path"])
                    clip["duration"], clip["width"], clip["height"] = probe(full)
                    c.execute("UPDATE clips SET duration=?, width=?, height=? WHERE id=?",
                              (clip["duration"], clip["width"], clip["height"], clip["id"]))
                frames = grab_frames(folder, clip, a.frames)
                if not frames:
                    raise ValueError("no frames")
                v = describe(clip, frames, a.vision_model)
            except FinderError:
                raise
            except Exception as e:
                say("  [%d/%d] %s: %s %s" % (i, len(todo), clip["path"], T("falló:", "failed:"), type(e).__name__))
                continue
            c.execute("INSERT OR REPLACE INTO described VALUES (?,?,?,?,?,?,?)",
                      (clip["id"], a.vision_model, LANG, json.dumps(v, ensure_ascii=False),
                       json.dumps(flags_of(v), ensure_ascii=False), json.dumps([p for _, p in frames]), int(time.time())))
            c.commit()
            left = (time.time() - started) / i * (len(todo) - i)
            say("  [%d/%d] %s · %s (%s %d min)" % (i, len(todo), clip["path"], v.get("description", "")[:70],
                                                 T("faltan", "left"), round(left / 60)))
        index_vectors(c, a.text_model)
    finally:
        c.close()
        unload_models()


def index_vectors(c, model):
    rows = c.execute("SELECT clips.id, clips.path, described.data FROM described JOIN clips USING(id) "
                     "WHERE clips.missing=0").fetchall()
    done = {r["id"]: r["fingerprint"] for r in c.execute("SELECT id, fingerprint FROM vectors WHERE model=?", (model,))}
    todo = []
    for r in rows:
        t = text_for(dict(r), json.loads(r["data"]))
        h = hashlib.md5(t.encode()).hexdigest()
        if done.get(r["id"]) != h:
            todo.append((r["id"], h, t))
    for i in range(0, len(todo), 64):
        batch = todo[i:i + 64]
        vs = embed([t for _, _, t in batch], model)
        c.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?,?,?)",
                      [(k, model, h, pack(v)) for (k, h, _), v in zip(batch, vs)])
        c.commit()
    if todo:
        say("Buscador al día: %d descripciones nuevas." % len(todo), "Search index updated: %d new descriptions." % len(todo))


def cmd_search(a):
    c = connect(a.folder)
    n_vec = c.execute("SELECT COUNT(*) FROM vectors WHERE model=?", (a.text_model,)).fetchone()[0]
    if not n_vec:
        raise FinderError(T("esta carpeta no tiene índice todavía: corre primero «index»",
                            "this folder has no index yet: run «index» first"))
    q = unpack(pack(embed([a.phrase], a.text_model, keep_alive=0)[0]))  # free the GPU right after one search
    sql = ("SELECT vectors.vec, clips.id, clips.path, described.data, described.flags, described.frames FROM vectors "
           "JOIN clips USING(id) JOIN described USING(id) WHERE clips.missing=0 AND vectors.model=?")
    res = []
    for r in c.execute(sql, (a.text_model,)):
        v = json.loads(r["data"])
        if a.no_people and (v.get("people", 0) > 0 or v.get("faces")):
            continue
        s = sum(x * y for x, y in zip(q, unpack(r["vec"])))
        res.append((s, r, v))
    res.sort(key=lambda x: -x[0])
    res = res[:a.n]
    say("«%s»: %d %s\n" % (a.phrase, len(res), T("resultados", "results")))
    for s, r, v in res:
        say("%.3f  %s · %s %s" % (s, r["path"], T("interés", "interest"), v.get("interest", "")))
        say("       " + v.get("description", ""))
        fl = json.loads(r["flags"] or "[]")
        if fl:
            say("       ⚠ " + T("revisar: ", "check: ") + ", ".join(fl))
    c.close()
    if a.html:
        out = write_html(a.folder, a.phrase, res)
        say("\n" + T("Página con cuadros: ", "Page with frames: ") + out)


def write_html(folder, phrase, res):
    """Results page. Every text comes from a model and from file names, so everything is escaped."""
    root = os.path.abspath(folder)
    e = html.escape
    cards = []
    for s, r, v in res:
        frames = json.loads(r["frames"] or "[]")
        imgs = "".join('<img src="%s" alt="">' % e(urllib.parse.quote(os.path.relpath(p, data_dir(folder)).replace("\\", "/")))
                       for p in frames if os.path.exists(p))
        fl = json.loads(r["flags"] or "[]")
        link = "file:///" + urllib.parse.quote(os.path.join(root, r["path"]).replace("\\", "/"))
        cards.append('<section><h2><a href="%s">%s</a> <small>%.3f</small></h2><p>%s</p>%s<div class="f">%s</div></section>'
                     % (e(link), e(r["path"]), s, e(v.get("description", "")),
                        '<p class="w">⚠ %s</p>' % e(", ".join(fl)) if fl else "", imgs))
    page = ("<!doctype html><meta charset=utf-8><title>%s</title>"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'\">"
            "<style>body{font:16px system-ui,sans-serif;margin:24px;background:#111;color:#eee}a{color:#7ab8ff}"
            "section{border-top:1px solid #333;padding:12px 0}.f img{height:120px;margin:2px}.w{color:#f0b35a}"
            "small{color:#888}</style><h1>%s</h1>%s") % (e(phrase), e(phrase), "".join(cards))
    out = os.path.join(data_dir(folder), "results.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    return out


def cmd_status(a):
    c = connect(a.folder)
    scan(a.folder, c)
    total = c.execute("SELECT COUNT(*) FROM clips WHERE missing=0").fetchone()[0]
    desc = c.execute("SELECT COUNT(*) FROM described JOIN clips USING(id) WHERE missing=0").fetchone()[0]
    miss = c.execute("SELECT COUNT(*) FROM clips WHERE missing=1").fetchone()[0]
    c.close()
    say("%d archivos · %d descritos · %d por describir · %d ya no están" % (total, desc, total - desc, miss),
        "%d files · %d described · %d to describe · %d no longer there" % (total, desc, total - desc, miss))


def easy_mode(folder):
    """A folder dragged onto the .exe: describe what is new, then ask for phrases until Enter."""
    ns = argparse.Namespace(folder=folder, frames=6, hours=None, limit=None,
                            vision_model=VISION_MODEL, text_model=TEXT_MODEL)
    try:
        cmd_index(ns)
        while True:
            try:
                phrase = input("\n" + T("¿Qué toma buscas? (Enter para salir): ",
                                        "What shot are you looking for? (Enter to quit): ")).strip()
            except EOFError:
                break
            if not phrase:
                break
            ns.phrase, ns.n, ns.no_people, ns.html = phrase, 10, False, True
            cmd_search(ns)
            if os.name == "nt":
                os.startfile(os.path.join(data_dir(folder), "results.html"))
    except FinderError as e:
        print("ERROR: " + str(e), file=sys.stderr)
        input(T("\nPresiona Enter para cerrar.", "\nPress Enter to close."))
        return 2
    except KeyboardInterrupt:
        say("\nDetenido. Lo hecho quedó guardado.", "\nStopped. Work done so far is saved.")
        return 130
    return 0


def print_licenses():
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.txt"):
        with open(os.path.join(here, name), encoding="utf-8") as f:
            print(f.read())


def main(argv=None):
    global LANG
    argv = list(sys.argv[1:] if argv is None else argv)
    lang = (os.environ.get("LANG") or (locale.getlocale()[0] or "")).lower()
    LANG = "es" if lang.startswith(("es", "spanish")) else "en"
    if "--lang" in argv:
        k = argv.index("--lang")
        if k + 1 < len(argv):
            LANG = "es" if argv[k + 1].lower().startswith("es") else "en"
            del argv[k:k + 2]
    if len(argv) == 1 and os.path.isdir(argv[0]):
        return easy_mode(argv[0])
    if not argv and getattr(sys, "frozen", False):
        say("Arrastra la carpeta de tus videos encima de clip-finder.exe.\n"
            "Para más opciones, ábrelo desde una terminal: clip-finder.exe --help",
            "Drag your video folder onto clip-finder.exe.\n"
            "For more options, run it from a terminal: clip-finder.exe --help")
        input(T("\nPresiona Enter para cerrar.", "\nPress Enter to close."))
        return 0
    ap = argparse.ArgumentParser(prog="clip_finder", description=T(
        "Busca tomas en tus propios videos describiéndolas. Todo corre en tu computadora con Ollama.",
        "Find shots in your own videos by describing them. Everything runs on your computer with Ollama."))
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--licenses", action="store_true",
                    help=T("licencias de lo que trae el .exe", "licenses of the software inside the .exe"))
    if argv[:1] == ["--licenses"]:
        print_licenses()
        return 0
    ap.add_argument("--vision-model", default=VISION_MODEL)
    ap.add_argument("--text-model", default=TEXT_MODEL)
    sp = ap.add_subparsers(dest="cmd", required=True)
    i = sp.add_parser("index", help=T("describe los clips nuevos o cambiados", "describe new or changed clips"))
    i.add_argument("folder")
    i.add_argument("--frames", type=int, default=6)
    i.add_argument("--hours", type=float, help=T("parar después de H horas", "stop after H hours"))
    i.add_argument("--limit", type=int, help=T("describir solo N clips", "describe only N clips"))
    s = sp.add_parser("search", help=T("busca por frase", "search by phrase"))
    s.add_argument("folder")
    s.add_argument("phrase")
    s.add_argument("--n", type=int, default=15)
    s.add_argument("--no-people", action="store_true", help=T("sin gente ni caras", "no people or faces"))
    s.add_argument("--html", action="store_true", help=T("página con los cuadros", "page with the frames"))
    t = sp.add_parser("status")
    t.add_argument("folder")
    a = ap.parse_args(argv)
    try:
        {"index": cmd_index, "search": cmd_search, "status": cmd_status}[a.cmd](a)
    except FinderError as e:
        print("ERROR: " + str(e), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        say("\nDetenido. Lo hecho quedó guardado.", "\nStopped. Work done so far is saved.")
        return 130
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main())
