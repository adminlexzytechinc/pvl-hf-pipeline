"""apple_ipsw.py and the Apple route of hf_build_worker.py, against a local stand-in for Apple's server. No network."""

import hashlib
import io
import os
import socket
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apple_ipsw as ap      # noqa: E402

PASS = FAIL = 0


def ok(cond, label, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"\n       {detail}"))


def make(names):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in names:
            z.writestr(n, os.urandom(400_000))
    return b.getvalue()


FILES = {"good": make(["BuildManifest.plist", "a.dmg"]), "other": make(["readme.txt"])}
SHA = {k: hashlib.sha256(v).hexdigest() for k, v in FILES.items()}
CUT = {"left": 2}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.do_GET(True)

    def do_GET(self, head=False):
        key = self.path.strip("/").split("/")[0]
        if key not in FILES:
            self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        data, start = FILES[key], 0
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
        self.send_response(206 if rng else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.send_header("x-amz-meta-digest-sha256", SHA[key])
        self.end_headers()
        if head:
            return
        if CUT["left"] and key == "good":
            CUT["left"] -= 1
            self.wfile.write(data[start:start + 250_000]); self.wfile.flush(); self.close_connection = True; self.connection.shutdown(socket.SHUT_RDWR); return
        self.wfile.write(data[start:])


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}/"
ap.WAIT = 0

print("addresses")
U = "https://updates.cdn-apple.com/2024FallFCS/fullrestores/072-42011/88CB/iPhone17,3_18.2_22C152_Restore.ipsw"
ok(ap.file_name(U) == "iPhone17,3_18.2_22C152_Restore.ipsw", "Apple's address")
ok(ap.file_id(U) == "apl_" + hashlib.sha1(b"iphone17,3_18.2_22c152_restore.ipsw").hexdigest(), "id from the name")
ok(ap.file_id(U.replace("updates.", "updates-http.")) == ap.file_id(U), "same file on another Apple server: same id")
ok(ap.file_id(U.replace("22C152", "22C161")) != ap.file_id(U), "another build: another id")
for bad in ("http" + U[5:], U.replace("cdn-apple.com", "cdn-apple.com.evil.com"), U.replace("updates.cdn-apple", "evilcdn-apple"),
            "https://x@updates.cdn-apple.com/a.ipsw", "https://updates.cdn-apple.com:8443/a.ipsw", "https://www.apple.com/a.ipsw",
            "https://updates.cdn-apple.com/a.zip", "https://updates.cdn-apple.com/..%2Fa.ipsw", "https://updates.cdn-apple.com:x/a.ipsw",
            "https://evil.com\tupdates.cdn-apple.com/a.ipsw", "https://updates.cdn-apple.com\n/a.ipsw", "https://evil.com\\@updates.cdn-apple.com/a.ipsw",
            "https://@updates.cdn-apple.com/a.ipsw", ""):
    ok(ap.file_name(bad) == "", "refused: " + (bad or "(empty)"))

print("download")
d = tempfile.mkdtemp()
info = ap.describe(BASE + "good/x.ipsw")
ok(info == {"size": len(FILES["good"]), "sha256": SHA["good"]}, "size and SHA-256 from the server", info)
p = os.path.join(d, "x.ipsw")
ap.download(BASE + "good/x.ipsw", p, info["size"])
ok(open(p, "rb").read() == FILES["good"] and CUT["left"] == 0, "whole after two broken connections, byte for byte")
ok(ap.verify(p, info["size"], info["sha256"]) == SHA["good"], "accepted")


def refused(fn):
    try:
        fn()
    except Exception as e:
        return str(e)
    return ""


ok("SHA-256" in refused(lambda: ap.verify(p, info["size"], "0" * 64)), "a changed file is refused")
q = os.path.join(d, "o.ipsw"); open(q, "wb").write(FILES["other"])
ok("not an Apple" in refused(lambda: ap.verify(q, len(FILES["other"]), "")), "a zip that is no firmware is refused")
ok("404" in refused(lambda: ap.describe(BASE + "gone/x.ipsw")), "a file Apple removed is refused")

print("the whole job")
os.environ.update(FILE_ID=ap.file_id(U), SOURCE_TYPE="apple", SOURCE_URL=U, FILE_NAME="download", BUILD_ID="t",
                  SERVE_TIME_BRANDING="true", EXCLUDE_PATTERNS="*.plist")
import hf_build_worker as w      # noqa: E402
sent, stored, errors = [], [], []
w.report_progress = lambda *a, **k: None
w.start_heartbeat = lambda: None
w.report_complete = lambda *a, **k: sent.append((a, k))
w.report_error = lambda m, reason="": errors.append(m)
w.upload_to_hf = lambda path, name: (stored.append((name, open(path, "rb").read())), "https://huggingface.co/datasets/o/r/resolve/main/" + name)[1]
w.dedup_client.check = lambda *a, **k: ok(False, "no look for look-alikes")
real_d, real_g = ap.describe, ap.download
ap.describe = lambda url: real_d(BASE + "good/x")
ap.download = lambda url, *a: real_g(BASE + "good/x", *a)
w.main()
ok(stored == [(ap.file_id(U) + "/iPhone17,3_18.2_22C152_Restore.ipsw", FILES["good"])], "stored unchanged under Apple's name")
ok(sent and sent[0][0][0] == sent[0][0][2] and sent[0][0][1] == len(FILES["good"]) and sent[0][1] == {"key_name": ""}, "reported once for everybody", sent)
w.FILE_ID = "apl_" + "0" * 40
ok(refused(lambda: None) == "" and not errors, "no error so far", errors)
try:
    w.main(); code = 0
except SystemExit as e:
    code = e.code
ok(code == 1 and len(errors) == 1 and len(stored) == 1, "an id that is not this file's is refused", errors)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
