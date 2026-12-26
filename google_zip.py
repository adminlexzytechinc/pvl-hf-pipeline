"""
Google's own "Download all" zip, asked for with NO sign-in (2026-12-25).

When Drive refuses a file as over quota (429), its zip service still serves
it: the service reads the file inside Google and puts the result on
storage.googleapis.com, whose link needs no login and carries no quota.

  POST /v1/exports        {"items":[{"id":<file id>}]}  -> a job, QUEUED
  GET  /v1/exports/<job>  every few seconds             -> SUCCEEDED + link

Signed IN, the same service returns a link only that login can open. That is
why the older bridge route ("GAS folder download") never worked. So no
Authorization header is ever sent here.

The file id is enough: no temp folder, no bridge, no Drive storage.

What comes back is either the file itself, byte for byte, or a zip holding
just that file. Which one is decided by size, never by the "-001" name.

This is the Drive page's internal service, not a published API. Google may
change it without notice, so every failure here only means "next method".

The link opens for anyone, and build logs may be public: never print it.
"""

import base64
import hashlib
import os
import re
import shutil
import time
import zipfile

import requests

from ranged_fetch import RangedFetcher

API = "https://takeout-pa-qw.clients6.google.com/v1/exports"
# The Drive web page's own public keys, the same for every visitor (not ours,
# not secret). Google changed the page's key between 2026-09 and 2026-12 and
# still answers both; a refused key moves on to the next.
KEYS = ("AIzaSyD_InbmSFufIEps5UAt2NmB_3LvBH3Sz_8",
        "AIzaSyC1qbk75NzWBvSaDh6KnsjjA9pIrP4lYIE")
HEADERS = {"Referer": "https://drive.google.com/", "User-Agent": "Mozilla/5.0"}

# Measured: 9 s to 21 min, nearly all of it Google's queue.
WAIT_SECONDS = 40 * 60
POLL_SECONDS = 10
MAX_BAD_POLLS = 12          # in a row, about 2 minutes
CHUNK = 32 << 20            # nothing is throttled here, so larger slices
STALL_SECONDS = 5 * 60
DOWNLOAD_SECONDS = 2 * 3600


class GoogleZipError(Exception):
    """Safe to print: never holds a link or a key."""


def _ask(method, path, key, body=None):
    try:
        r = requests.request(method, API + path, params={"key": key}, json=body,
                             headers=HEADERS, timeout=30)
    except requests.RequestException as e:
        return 0, type(e).__name__      # the text would hold the address
    if r.status_code != 200:
        return r.status_code, None
    try:
        return 200, r.json()["exportJob"]
    except (ValueError, KeyError, TypeError):
        return 200, None


def start(file_id):
    """Returns (job id, the key that was accepted)."""
    said = []
    for key in KEYS:
        code, job = _ask("POST", "", key, {"archivePrefix": "file", "items": [{"id": file_id}]})
        if code == 200 and isinstance(job, dict) and job.get("id"):
            return job["id"], key
        said.append(str(code or job))
    raise GoogleZipError("not accepted (%s)" % ", ".join(said))


def wait(job_id, key, budget=WAIT_SECONDS, on_wait=None):
    """Returns the finished archive's record."""
    t0 = time.time()
    bad = 0
    while time.time() - t0 < budget:
        time.sleep(POLL_SECONDS)
        code, job = _ask("GET", "/" + job_id, key)
        if code != 200 or not isinstance(job, dict):
            bad += 1
            if bad >= MAX_BAD_POLLS:
                raise GoogleZipError("the job stopped answering (%s)" % (code or job))
            continue
        bad = 0
        status = str(job.get("status") or "")
        if status == "SUCCEEDED":
            found = job.get("archives") or []
            if len(found) != 1 or not found[0].get("storagePath"):
                raise GoogleZipError("expected 1 archive, got %d" % len(found))
            return found[0]
        if re.search(r"FAIL|ERROR|CANCEL|EXPIRE|ABORT", status):
            # A deleted file answers FAILED / ITEM_NOT_FOUND within a minute.
            why = [str(i.get("cause")) for i in job.get("failedItemInfos") or []]
            raise GoogleZipError(" ".join(["Google answered", status] + why))
        if on_wait:
            on_wait(int(time.time() - t0))
    raise GoogleZipError("still queued after %d minutes" % (budget // 60))


def _stated_md5(url):
    """The MD5 Google's storage states for the archive, as hex, or ''."""
    r = requests.get(url, headers={"Range": "bytes=0-0"}, timeout=60)
    m = re.search(r"md5=([A-Za-z0-9+/=]+)", r.headers.get("x-goog-hash", ""))
    r.close()
    return base64.b64decode(m.group(1)).hex() if m else ""


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _unwrap(zip_path, dest, size):
    """Take the one file out of Google's outer zip. Returns its name."""
    with zipfile.ZipFile(zip_path) as zf:
        files = [i for i in zf.infolist() if not i.is_dir()]
        if len(files) != 1 or files[0].file_size != size:
            raise GoogleZipError("the zip does not hold exactly this file")
        with zf.open(files[0]) as src, open(dest, "wb") as out:     # checks the CRC
            shutil.copyfileobj(src, out, 8 << 20)
        return os.path.basename(files[0].filename.replace("\\", "/"))


def download(file_id, dest, size, on_wait=None, on_progress=None, make_room=None):
    """
    Fetch the file into `dest`. Returns its real name when Google states it,
    else ''. Raises on any failure and leaves nothing behind.

    size       the file's exact size, or 0 when Drive would not say; then the
               job's own figure is used
    make_room  called with the bytes about to be needed on disk
    """
    job_id, key = start(file_id)
    print("  Google zip: asked, no sign-in; waiting for Google to prepare it")
    t0 = time.time()
    archive = wait(job_id, key, on_wait=on_wait)
    url = archive["storagePath"]
    total = int(archive.get("compressedSize") or 0)
    print("  Google zip: ready after %ds, %d MB" % (time.time() - t0, total >> 20))

    contents = int(archive.get("sizeOfContents") or 0)
    size = size or contents
    if not total or contents != size:
        raise GoogleZipError("it holds a different file (%s bytes, not %d)"
                             % (archive.get("sizeOfContents"), size))
    whole = total == size
    if make_room:
        make_room(total if whole else total + size)

    work = dest + ".gzip"
    try:
        try:
            want = _stated_md5(url)
            t0 = time.time()
            fetcher = RangedFetcher(url, work, size=total, chunk=CHUNK, on_progress=on_progress,
                                    deadline=DOWNLOAD_SECONDS, stall=STALL_SECONDS)
            fetcher.run()
        except requests.RequestException as e:
            raise GoogleZipError("the link did not answer (%s)" % type(e).__name__)
        print("  Google zip: %d MB in %ds" % (total >> 20, time.time() - t0))
        if want and _md5(work) != want:
            raise GoogleZipError("the download does not match Google's checksum")
        if whole:
            os.replace(work, dest)
            # "<real name>-001.zip"; our own "file-<date>..." says nothing.
            name = os.path.basename(str(archive.get("fileName") or "").replace("\\", "/"))
            return "" if name.startswith("file-2") else re.sub(r"-\d{3}(\.\w+)$", r"\1", name)
        print("  Google zip: taking the file out of Google's outer zip")
        try:
            return _unwrap(work, dest, size)
        except (zipfile.BadZipFile, NotImplementedError) as e:
            raise GoogleZipError("the outer zip could not be read (%s)" % type(e).__name__)
    except BaseException:
        if os.path.exists(dest):
            os.unlink(dest)
        raise
    finally:
        for p in (work, work + ".parts", work + ".parts.tmp"):
            if os.path.exists(p):
                os.unlink(p)
