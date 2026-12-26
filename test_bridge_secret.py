"""gas_call(): the bridge's secret travels in the request body, never in the address or the log."""
import contextlib
import io
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
SECRET = "test-only-bridge-secret"
seen, mode = [], {"old": False, "broken": False}


class Bridge(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, code, kind, text, **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(text)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(text.encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(("POST", self.path, body))
        if mode["broken"]:
            return self.answer(500, "text/html", "Internal error")
        if mode["old"]:
            return self.answer(200, "text/html; charset=utf-8", "Script function not found: doPost")
        self.answer(302, "text/html", "", Location="/echo")       # Apps Script hands its answer over by a redirect

    def do_GET(self):
        seen.append(("GET", self.path, None))
        self.answer(200, "application/json", '{"success": true}')


srv = HTTPServer(("127.0.0.1", 0), Bridge)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.setdefault("CALLBACK_URL", "")
import hf_build_worker as w                                # noqa: E402
w.GAS_BRIDGE_URL, w.GAS_BRIDGE_SECRET = "http://127.0.0.1:%d/exec" % srv.server_port, SECRET
fails = 0


def ok(cond, label, detail=""):
    global fails
    fails += not cond
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else "  %s" % (detail,)))


r = w.gas_call({"action": "ping"}, 10)
ok(r.json() == {"success": True} and seen[0][2] == {"action": "ping", "secret": SECRET}, "the secret is in the body, the answer is read", seen)
ok(not any(SECRET in path for _m, path, _b in seen), "and in no address", seen)
seen.clear()
mode["broken"] = True
w.gas_call({"action": "ping"}, 10)
ok(len(seen) == 1 and SECRET not in seen[0][1], "a failing bridge is never asked again with the secret in the address", seen)
mode.update(broken=False, old=True)
seen.clear()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    worked = w.gas_try_copy("file", "never-written")
ok(worked is False and len(seen) == 1 and SECRET not in seen[0][1] and "older than v6.2" in out.getvalue(),
   "a bridge without doPost is refused, says what to do, and the build moves on", (seen, out.getvalue()))
srv.shutdown()
srv.server_close()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    w.gas_try_copy("file", os.path.join(os.path.dirname(os.path.abspath(__file__)), "never-written"))
ok("GAS copy error" in out.getvalue() and SECRET not in out.getvalue(), "a connection error prints no secret", out.getvalue())
src = io.open(w.__file__, encoding="utf-8").read()
ok(src.count("(GAS_BRIDGE_URL") == 1, "every bridge call goes through gas_call")
print("\n%d failed" % fails)
sys.exit(1 if fails else 0)
