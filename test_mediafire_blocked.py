"""
MediaFire Cloudflare challenge handling (2026-12-20).

When MediaFire blocks a runner IP with a Cloudflare challenge (HTTP 403 +
cf-mitigated: challenge), mediafire_download() must fail cleanly, record
MEDIAFIRE_LAST_FAILURE = "cf_challenge", and main() must report
reason="mediafire_blocked" so WordPress backs off for 6 hours instead of
burning 3 runners in 2 minutes.

No network access, no challenge bypassing.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hf_build_worker as w  # noqa: E402

PASS = FAIL = 0


def ok(cond, label, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + label)
    else:
        FAIL += 1
        print("  FAIL " + label + ("\n       " + str(detail) if detail else ""))


class FakeResponse:
    def __init__(self, status_code, headers=None, text=""):
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text


class FakeSession:
    def __init__(self, resp):
        self._resp = resp

    def get(self, url, headers=None, timeout=None):
        return self._resp


orig_session = w.requests.Session
dest = os.path.join(tempfile.mkdtemp(), "mf_raw")

try:
    w.SOURCE_URL = "https://www.mediafire.com/file/8c8ipx4b4h3yr1k"

    print("\n== Cloudflare challenge 403 ==")
    w.requests.Session = lambda: FakeSession(FakeResponse(
        403,
        headers={"server": "cloudflare", "cf-mitigated": "challenge"},
        text="<html><title>Just a moment...</title></html>",
    ))
    got = w.mediafire_download("mf_8c8ipx4b4h3yr1k", dest)
    ok(got is False, "returns False on Cloudflare 403 challenge")
    ok(getattr(w, "MEDIAFIRE_LAST_FAILURE", None) == "cf_challenge",
       'sets MEDIAFIRE_LAST_FAILURE = "cf_challenge"',
       getattr(w, "MEDIAFIRE_LAST_FAILURE", "<missing>"))

    print("\n== Plain 403 (not Cloudflare challenge) ==")
    w.requests.Session = lambda: FakeSession(FakeResponse(
        403,
        headers={"server": "mediafire"},
        text="Forbidden",
    ))
    got = w.mediafire_download("mf_8c8ipx4b4h3yr1k", dest)
    ok(got is False, "returns False on plain 403")
    ok(getattr(w, "MEDIAFIRE_LAST_FAILURE", None) == "http_403",
       'sets MEDIAFIRE_LAST_FAILURE = "http_403"',
       getattr(w, "MEDIAFIRE_LAST_FAILURE", "<missing>"))

    print("\n== main() wiring ==")
    src = open(w.__file__, encoding="utf-8").read()
    ok('MEDIAFIRE_LAST_FAILURE == "cf_challenge"' in src and 'reason="mediafire_blocked"' in src,
       'main() reports cf_challenge with reason="mediafire_blocked"')
finally:
    w.requests.Session = orig_session

print("\n%d passed, %d failed\n" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
