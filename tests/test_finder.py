"""Tests for clip_finder with a fake Ollama on 127.0.0.1 (no model or GPU needed).
Run: python -m unittest discover -s tests   (needs ffmpeg in PATH and Pillow)"""
import contextlib
import hashlib
import http.server
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import clip_finder as cf  # noqa: E402

WORDS = ["sunset", "water", "forest", "trees", "flip", "battery", "workshop", "city"]
ANSWERS = {  # what the fake vision model "sees", chosen by the color of the test video
    "red": {"description": "Sunset over the water at the beach, 12.345678, -98.765432", "place": "beach",
            "action": ["cruise"], "visible_text": "LAT 19.432600 LON -99.133200", "people": 0, "faces": False,
            "gps_on_screen": True},
    "green": {"description": "Flip between the trees in a forest", "place": "forest", "action": ["flip"],
              "visible_text": "", "people": 2, "faces": True, "gps_on_screen": False},
    "blue": {"description": "<img src=x onerror=alert(1)> repair in the workshop", "place": "workshop",
             "action": ["repair"], "visible_text": "LOW BATTERY", "people": 0, "faces": False, "gps_on_screen": False},
}


def vector(text):
    t = text.lower()
    v = [float(t.count(w)) for w in WORDS] + [0.1]
    return v


class FakeOllama(http.server.BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.reply({"models": []})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.calls.append(self.path)
        if self.path == "/api/show":
            return self.reply({})
        if self.path == "/api/embed":
            return self.reply({"embeddings": [vector(t) for t in body["input"]]})
        if self.path == "/api/chat":
            import base64, io
            from PIL import Image
            img = Image.open(io.BytesIO(base64.b64decode(body["messages"][0]["images"][0]))).convert("RGB")
            r, g, b = img.resize((1, 1)).getpixel((0, 0))
            color = "red" if r > max(g, b) else "green" if g > b else "blue"
            v = dict(shot_type="fpv flight", time_of_day="day", children=False, recognizable_place=False,
                     over_cars_or_houses=False, interest=4, **ANSWERS[color])
            return self.reply({"message": {"content": json.dumps(v)}})
        if self.path == "/api/generate":
            return self.reply({})
        self.send_error(404)

    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipUnless(cf.find_exe("ffmpeg") and cf.find_exe("ffprobe"), "ffmpeg not in PATH")
class TestFinder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        os.environ["CLIP_FINDER_OLLAMA"] = "http://127.0.0.1:%d" % cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        os.environ.pop("CLIP_FINDER_OLLAMA", None)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "trip"))
        for color in ("red", "green", "blue"):
            subprocess.run([cf.find_exe("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=%s:size=160x120:rate=10" % color, "-t", "2", "-c:v", "libx264",
                            os.path.join(self.tmp, "trip", color + ".mp4")], check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        return cf.main(["--lang", "en"] + list(args))

    def search(self, phrase, *extra):
        c = cf.connect(self.tmp)
        q = cf.unpack(cf.pack(vector(phrase)))
        best = []
        for r in c.execute("SELECT clips.path, vectors.vec, described.data FROM vectors JOIN clips USING(id) "
                           "JOIN described USING(id)"):
            best.append((sum(a * b for a, b in zip(q, cf.unpack(r["vec"]))), r["path"], json.loads(r["data"])))
        best.sort(key=lambda x: -x[0])
        c.close()
        return best

    def test_index_and_search(self):
        self.assertEqual(self.run_cli("index", self.tmp, "--frames", "2"), 0)
        best = self.search("sunset over the water")
        self.assertEqual(best[0][1], "trip/red.mp4")
        self.assertEqual(self.search("flip in the trees")[0][1], "trip/green.mp4")
        self.assertEqual(self.run_cli("search", self.tmp, "sunset over the water", "--n", "2", "--html"), 0)

    def test_folder_dragged_onto_exe(self):
        answers = iter(["sunset over the water", ""])
        old_start = getattr(os, "startfile", None)
        import builtins
        real = builtins.input
        builtins.input = lambda *_: next(answers)
        opened = []
        if old_start:
            os.startfile = lambda p: opened.append(p)
        try:
            self.assertEqual(self.run_cli(self.tmp), 0)
        finally:
            builtins.input = real
            if old_start:
                os.startfile = old_start
        page = os.path.join(self.tmp, ".clip-finder", "results.html")
        self.assertTrue(os.path.exists(page))
        if old_start:
            self.assertEqual(opened, [page])

    def test_coordinates_are_masked(self):
        self.run_cli("index", self.tmp, "--frames", "1")
        c = cf.connect(self.tmp)
        data = " ".join(r[0] for r in c.execute("SELECT data FROM described"))
        c.close()
        self.assertNotIn("19.4326", data)
        self.assertNotIn("12.345678", data)
        self.assertIn("[coord]", data)

    def test_flags(self):
        self.run_cli("index", self.tmp, "--frames", "1")
        c = cf.connect(self.tmp)
        flags = {r[0]: json.loads(r[1]) for r in c.execute("SELECT clips.path, flags FROM described JOIN clips USING(id)")}
        c.close()
        self.assertIn("GPS on screen", flags["trip/red.mp4"])
        self.assertIn("people (2)", flags["trip/green.mp4"])
        self.assertIn("faces", flags["trip/green.mp4"])

    def test_html_is_escaped(self):
        self.run_cli("index", self.tmp, "--frames", "1")
        self.run_cli("search", self.tmp, "workshop", "--n", "3", "--html")
        with open(os.path.join(self.tmp, cf.DATA_DIR, "results.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", page)
        self.assertIn("Content-Security-Policy", page)

    def test_only_new_or_changed_clips_are_described_again(self):
        self.run_cli("index", self.tmp, "--frames", "1")
        FakeOllama.calls.clear()
        self.run_cli("index", self.tmp, "--frames", "1")
        self.assertNotIn("/api/chat", FakeOllama.calls)
        p = os.path.join(self.tmp, "trip", "blue.mp4")
        os.utime(p, (1600000000, 1600000000))
        FakeOllama.calls.clear()
        self.run_cli("index", self.tmp, "--frames", "1")
        self.assertEqual(FakeOllama.calls.count("/api/chat"), 1)

    def test_missing_files_are_left_out(self):
        self.run_cli("index", self.tmp, "--frames", "1")
        os.remove(os.path.join(self.tmp, "trip", "red.mp4"))
        self.run_cli("status", self.tmp)
        c = cf.connect(self.tmp)
        self.assertEqual(c.execute("SELECT missing FROM clips WHERE path='trip/red.mp4'").fetchone()[0], 1)
        c.close()


class FakeProxy(http.server.BaseHTTPRequestHandler):
    """Counts every request that would have left through the proxy."""
    calls = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        FakeProxy.calls.append(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.send_response(502)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_CONNECT = do_GET


class TestProxy(TestFinder):
    """The whole suite again, with a proxy configured: no request may go through it."""
    NAMES = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "no_proxy", "NO_PROXY")

    def setUp(self):
        super().setUp()
        self.old = {k: os.environ.pop(k) for k in self.NAMES if k in os.environ}
        self.proxy = http.server.HTTPServer(("127.0.0.1", 0), FakeProxy)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d" % self.proxy.server_port
        for k in ("http_proxy", "https_proxy", "all_proxy"):
            os.environ[k] = url
        FakeProxy.calls.clear()

    def tearDown(self):
        self.proxy.shutdown()
        self.proxy.server_close()
        for k in self.NAMES:
            os.environ.pop(k, None)
        os.environ.update(self.old)
        super().tearDown()
        self.assertEqual(FakeProxy.calls, [])

    def test_the_fake_proxy_really_catches_requests(self):
        import urllib.error
        import urllib.request
        with self.assertRaises(urllib.error.HTTPError):  # a plain request does go through it
            urllib.request.urlopen(os.environ["CLIP_FINDER_OLLAMA"] + "/api/ps", timeout=5)
        self.assertEqual(len(FakeProxy.calls), 1)
        FakeProxy.calls.clear()
        cf.unload_models()


class TestPrivacy(unittest.TestCase):
    def test_licenses(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cf.main(["--licenses"]), 0)
        for name in ("Pillow", "Python", "OpenSSL", "Apache License", "SQLite", "PyInstaller", "Expat", "libmpdec", "mimalloc", "HACL",
                     "UNICODE LICENSE", "bzip2", "Mersenne"):
            self.assertIn(name, out.getvalue())

    def test_remote_ollama_is_refused(self):
        os.environ["CLIP_FINDER_OLLAMA"] = "http://example.com:11434"
        try:
            with self.assertRaises(cf.FinderError):
                cf.ollama_url()
        finally:
            os.environ.pop("CLIP_FINDER_OLLAMA", None)

    def test_mask(self):
        self.assertEqual(cf.mask("at 19.432600, -99.133200"), "at [coord], [coord]")
        self.assertEqual(cf.mask("1500 mAh, 16.8 V"), "1500 mAh, 16.8 V")


if __name__ == "__main__":
    unittest.main()
