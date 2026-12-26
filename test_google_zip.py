"""
Google's zip asked for without a sign-in (google_zip.py, 2026-12-25).

Runs the real module and the real cascade against a pretend Google on this
machine: whole files, wrapped files, and every way it can go wrong. No
outside network.
"""

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import google_zip as g          # noqa: E402
import hf_build_worker as w     # noqa: E402

PASS = FAIL = 0


def ok(cond, label, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + label)
    else:
        FAIL += 1
        print("  FAIL " + label + ("\n       " + str(detail) if detail else ""))


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files:
            z.writestr(n, d)
    return b.getvalue()


FIRMWARE = zipped([("P661N/Firmware/super.img", os.urandom(300_000)), ("P661N/Credits.txt", b"x")])
RAR = b"Rar!\x1a\x07\x01\x00" + os.urandom(200_000)

G = {}          # what the pretend Google does
SEEN = []       # every request: (method, path, headers, body)


class Google(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=b"", **h):
        self.send_response(code)
        for k, v in h.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        SEEN.append(("POST", self.path, dict(self.headers), body))
        if any("key=" + k in self.path for k in G.get("refused_keys", [])):
            return self.send(403, b"{}")
        self.send(200, json.dumps({"exportJob": {"id": "job1", "status": "QUEUED"}}).encode())

    def do_GET(self):
        SEEN.append(("GET", self.path, dict(self.headers), b""))
        if self.path.startswith("/api/"):
            G["polls"] = G.get("polls", 0) + 1
            step = G["answers"][min(G["polls"] - 1, len(G["answers"]) - 1)]
            if isinstance(step, int):
                return self.send(step, b"oops")
            job = {"id": "job1", "status": step}
            if step == "FAILED":
                job["failedItemInfos"] = [{"cause": "ITEM_NOT_FOUND"}]
            if step == "SUCCEEDED":
                a = {"fileName": G.get("name", "Real_X6885-001.zip"), "compressedSize": str(len(G["body"])),
                     "sizeOfContents": str(G["contents"]),
                     "storagePath": "http://127.0.0.1:%d/SECRET-LINK" % PORT}
                job["archives"] = [a] * G.get("count", 1)
            return self.send(200, json.dumps({"exportJob": job}).encode())
        if G.get("link_dead"):
            return self.send(403, b"<html>no", Content_Type="text/html")
        m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        a, b = int(m[1]), int(m[2] or len(G["body"]) - 1)
        part = G["body"][a:b + 1]
        if G.get("damaged") and a == 0 and b > 0:
            part = b"\0" + part[1:]
        md5 = base64.b64encode(hashlib.md5(G["body"]).digest()).decode()
        self.send(206, part, Content_Type="application/x-zip", x_goog_hash="md5=" + md5,
                  Content_Range="bytes %d-%d/%d" % (a, b, len(G["body"])))


srv = ThreadingHTTPServer(("127.0.0.1", 0), Google)
PORT = srv.server_port
threading.Thread(target=srv.serve_forever, daemon=True).start()
g.API = "http://127.0.0.1:%d/api" % PORT
g.POLL_SECONDS = 0.01
g.CHUNK = 64 * 1024
w.CALLBACK_URL = "http://127.0.0.1:%d/progress" % PORT

tmp = tempfile.mkdtemp()
dest = os.path.join(tmp, "raw")


def run(body, size, contents=None, answers=("QUEUED", "SUCCEEDED"), budget=40 * 60, **more):
    """Through the worker's own step. Returns (worked, log)."""
    G.clear()
    SEEN.clear()
    G.update(body=body, contents=size if contents is None else contents, answers=list(answers), **more)
    if os.path.exists(dest):
        os.unlink(dest)
    w.FILE_NAME = "download.zip"
    w.get_file_metadata = lambda fid: {"size": str(size)}
    g.wait.__defaults__ = (budget, None)
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        worked = w.google_zip_download("FILEID", dest)
    return worked, log.getvalue()


def got():
    return open(dest, "rb").read() if os.path.exists(dest) else None


print("\n== It works ==")
worked, log = run(FIRMWARE, len(FIRMWARE))
ok(worked and got() == FIRMWARE, "the file itself comes back byte for byte, nothing unwrapped", log)
ok(w.FILE_NAME == "Real_X6885.zip", "its real name is read from Google's answer, without the -001", w.FILE_NAME)
ok(json.loads(SEEN[0][3])["items"] == [{"id": "FILEID"}], "the file id is sent, no folder needed")
ok(not any(h.lower() in ("authorization", "cookie") for s in SEEN for h in s[2]), "no sign-in is sent anywhere")
ok("SECRET-LINK" not in log and not any(k in log for k in g.KEYS), "the open link and the keys are not in the log", log)

outer = zipped([("Real_Name_X6885.zip", FIRMWARE)])
worked, log = run(outer, len(FIRMWARE))
ok(worked and got() == FIRMWARE, "a wrapped zip is unwrapped to the exact file", log)
ok(w.FILE_NAME == "Real_Name_X6885.zip", "and its real name is kept", w.FILE_NAME)
worked, log = run(zipped([("Fw.rar", RAR)]), len(RAR))
ok(worked and got() == RAR and w.FILE_NAME == "Fw.rar", "a RAR comes out as the RAR", log)

inner = zipped([("only.pac", os.urandom(90_000))])
worked, log = run(inner, len(inner))
ok(worked and got() == inner, "a firmware zip that holds one .pac is NOT mistaken for a wrapper", log)

worked, log = run(FIRMWARE, len(FIRMWARE), refused_keys=[g.KEYS[0]])
ok(worked and got() == FIRMWARE, "when Google refuses one page key the other is used", log)
worked, log = run(FIRMWARE, len(FIRMWARE), answers=["QUEUED", 500, 503, "IN_PROGRESS", 0 or 500, "SUCCEEDED"])
ok(worked, "short errors while waiting are waited out", log)

worked, log = run(FIRMWARE, len(FIRMWARE), name="file-20261225T213128Z-1-001.zip")
ok(worked and w.FILE_NAME == "download.zip", "a name made up from our own request is not used", w.FILE_NAME)

worked, log = run(FIRMWARE, len(FIRMWARE), name="../../evil/Real_X6885-001.zip")
ok(worked and w.FILE_NAME == "Real_X6885.zip", "a name cannot carry a path", w.FILE_NAME)
ok(w.safe_name("../../a\\b/Fw.zip") == "a_b_Fw.zip" and w.safe_name("..") == "", "nor can one from any other route",
   w.safe_name("../../a\\b/Fw.zip"))
ok(w.safe_name("[site.com]_Fw V1 (2).zip") == "[site.com]_Fw V1 (2).zip", "ordinary names are left exactly as they are")

print("\n== It fails safely ==")
F, N = FIRMWARE, len(FIRMWARE)
cases = [
    ("both keys refused", dict(refused_keys=list(g.KEYS)), "not accepted"),
    ("the file was deleted", dict(answers=["QUEUED", "FAILED"]), "FAILED ITEM_NOT_FOUND"),
    ("the job stops answering", dict(answers=[404]), "stopped answering"),
    ("still queued when time is up", dict(answers=["QUEUED"], budget=0.3), "still queued"),
    ("split into several archives", dict(count=2), "expected 1 archive"),
    ("a different file inside", dict(contents=N - 5), "different file"),
    ("damaged on the way", dict(damaged=True), "checksum"),
]
for label, more, why in cases:
    worked, log = run(F, N, **more)
    ok(not worked and why in log and os.listdir(tmp) == [] and "SECRET-LINK" not in log, label
       + ": says why, leaves nothing behind", (worked, log, os.listdir(tmp)))

worked, log = run(zipped([("a", F[:N // 2]), ("b", F[N // 2:])]), N)
ok(not worked and "exactly this file" in log and os.listdir(tmp) == [], "an outer zip with two files is refused", log)

g_tries = g.RangedFetcher
g.RangedFetcher = lambda *a, **k: g_tries(*a, **{**k, "backoff": lambda n: 0, "cooldown": lambda n: 0})
worked, log = run(F, N, link_dead=True)
ok(not worked and os.listdir(tmp) == [] and "SECRET-LINK" not in log, "a link that does not serve", log)
g.RangedFetcher = g_tries

room = w.disk_plan.ensure_space
w.disk_plan.ensure_space = lambda *a: "no room"
worked, log = run(F, N)
ok(not worked and "no room" in log, "a full disk stops it before the download", log)
w.disk_plan.ensure_space = room


def dead(*a, **k):
    raise RuntimeError("404")


for label, body in (("the file itself", FIRMWARE), ("a wrapped file", outer)):
    run(body, len(FIRMWARE))
    G["polls"] = 0
    os.unlink(dest)
    w.get_file_metadata = dead
    with contextlib.redirect_stdout(io.StringIO()):
        worked = w.google_zip_download("BLOCKED", dest)
    ok(worked and got() == FIRMWARE, "a file whose size Drive does not say still works: " + label)
os.unlink(dest)

print("\n== The order in the build ==")
calls = []


def route(name, status=0, works=False):
    def f(fid, d):
        calls.append(name)
        w.LAST_HTTP_STATUS = status
        if name == "zip":
            w.GOOGLE_ZIP_TRIED = True
        if works:
            open(d, "wb").write(b"x")
        return works
    return f


w.time.sleep = lambda s: None
w.report_progress = lambda *a, **k: None
w.verify_archive_integrity = lambda p, n: (True, "test")
w.SOURCE_TYPE, w.SOURCE_URL = "gdrive", ""


def cascade(status, works=""):
    calls.clear()
    w.GOOGLE_ZIP_TRIED = w.RANGED_REFUSED = False
    for name, fn in (("signed", "signed_url_download"), ("ranged", "ranged_download"), ("copy", "gas_try_copy"),
                     ("zip", "google_zip_download"), ("folder", "gas_try_folder_download"),
                     ("web", "web_download"), ("api", "api_download")):
        setattr(w, fn, route(name, status if name == "signed" else 0, works == name))
    with contextlib.redirect_stdout(io.StringIO()):
        return w.download_file("f", dest)


ok(cascade(429, "zip") and calls == ["signed", "copy", "zip"], "after a refusal: copy, then Google's zip, before slices", calls)
ok(cascade(429, "ranged") and calls == ["signed", "copy", "zip", "ranged"], "if the zip fails, slices still run", calls)
ok(cascade(0, "ranged") and calls == ["signed", "ranged"], "no refusal: the order is as before", calls)
cascade(429)
ok(calls.count("zip") == 1 and calls.count("copy") == 2 and calls.count("ranged") == 2,
   "Google's zip is asked once per build, the rest on both passes", calls)

srv.shutdown()
print("\n%d passed, %d failed\n" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
