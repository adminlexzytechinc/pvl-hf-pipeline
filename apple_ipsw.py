"""
Apple firmware files (.ipsw), kept exactly as Apple made them (2026-12-30).

An IPSW is signed by Apple and looks like a zip, but it must never be opened, repacked, renamed or branded: a restore
with a changed file is refused. So it skips the normal repack. It is downloaded from Apple's own server, checked against
the SHA-256 that server publishes for it, and stored byte for byte under Apple's own name.

The id is "apl_" + sha1 of the lower-case file name (pvl_extract_apple_id() on the site).
"""

import hashlib
import os
import plistlib
import re
import time
import urllib.parse
import zipfile

import requests

HOST = re.compile(r"(?:(?:[a-z0-9-]+\.)*cdn-apple\.com|(?:secure-)?appldnld\.apple\.com)", re.I)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9,._-]*\.ipsw", re.I)
TRIES = 12
WAIT = 5


def file_name(url: str) -> str:
    """Apple's file name from its address, or '' when it is not an .ipsw on Apple's own servers."""
    # Spaces, line breaks, "\\" and "@" are read differently by different programs: no real address of Apple's has them
    if re.search(r"[^!-~]|[\\@]", url or ""):
        return ""
    try:
        p = urllib.parse.urlsplit(url or "")
        port = p.port
    except ValueError:
        return ""
    if p.scheme.lower() != "https" or p.username or port or not HOST.fullmatch(p.hostname or ""):
        return ""
    name = urllib.parse.unquote(p.path.rsplit("/", 1)[-1])
    return name if NAME.fullmatch(name) else ""


def file_id(url: str) -> str:
    name = file_name(url)
    return "apl_" + hashlib.sha1(name.lower().encode()).hexdigest() if name else ""


def is_apple(source_type: str, fid: str) -> bool:
    return (source_type or "").lower() == "apple" or (fid or "").startswith("apl_")


def describe(url: str, session=requests) -> dict:
    """{"size", "sha256"} as Apple's server states them. Older files carry no SHA-256."""
    r = session.head(url, timeout=60, allow_redirects=False)
    if r.status_code != 200:
        raise RuntimeError(f"Apple's server answered {r.status_code} for this file")
    sha = r.headers.get("x-amz-meta-digest-sha256", "").strip().lower()
    return {"size": int(r.headers.get("Content-Length") or 0), "sha256": sha if re.fullmatch(r"[0-9a-f]{64}", sha) else ""}


def download(url: str, dest: str, size: int, progress=None, session=requests) -> None:
    """Fetch the whole file. A dropped connection goes on where it stopped."""
    failed = 0
    while True:
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        if have == size:
            return
        if have > size:
            os.unlink(dest)
            have = 0
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with session.get(url, headers=headers, stream=True, timeout=60, allow_redirects=False) as r:
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"Apple's server answered {r.status_code}")
                # A 200 is the file from its first byte, whatever was asked
                with open(dest, "ab" if have and r.status_code == 206 else "wb") as f:
                    for chunk in r.iter_content(1024 * 1024):
                        f.write(chunk)
                        if progress:
                            progress(f.tell(), size)
        except Exception as e:
            print(f"  Apple transfer dropped: {str(e)[:120]}")
        now = os.path.getsize(dest) if os.path.exists(dest) else 0
        failed = 0 if now > have else failed + 1
        if now != size and failed >= TRIES:
            raise RuntimeError("The download from Apple's server kept breaking off")
        if now != size:
            time.sleep(WAIT)


def facts(read, session=requests) -> dict:
    """
    The Gold card's details, {} when the file does not say. read(name) gives a member's bytes.
    Version, build and models are written inside the file; the names of the phone and chip come from AppleDB,
    the list the site's Apple pages use, and are left out when it does not answer.
    """
    try:
        m = plistlib.loads(read("BuildManifest.plist"))
        version, build = str(m["ProductVersion"]), str(m["ProductBuildVersion"])
        ids = [i for i in m.get("SupportedProductTypes", []) if re.fullmatch(r"[A-Za-z]+\d+,\d+", str(i))]
    except Exception as e:
        print(f"  Apple file details not read: {str(e)[:120]}")
        return {}
    kind = re.sub(r"\d.*", "", ids[0]) if ids else ""
    system = {"iPhone": "iOS", "iPod": "iOS", "AppleTV": "tvOS",
              "iPad": "iPadOS" if int(re.match(r"\d*", version).group() or 0) >= 13 else "iOS"}.get(kind, "")
    names, chips = [], []
    for i in ids[:12]:
        try:
            r = session.get(f"https://api.appledb.dev/device/{i}.json", timeout=15)
            d = r.json() if r.status_code == 200 else {}
            name = re.sub(r" \((?:GSM|CDMA|Global|China)[^)]*\)$| \(?Wi-Fi.*$", "", str(d.get("name") or ""))
            chip = d.get("soc") or ""
            chip = str(chip[0] if isinstance(chip, list) else chip)
        except Exception:
            continue
        if name and name not in names:
            names.append(name)
        if chip and chip not in chips:
            chips.append(chip)

    def few(values):
        return ", ".join(values[:2]) + (f" + {len(values) - 2} more" if len(values) > 2 else "")

    out = {"os_version": f"{system} {version}".strip(), "build": build, "chipset": "Apple " + few(chips) if chips else "",
           "works_on": few(names), "identifier": few(ids)}
    return {k: v for k, v in out.items() if v}


def verify(path: str, size: int, sha256: str) -> str:
    """The file's SHA-256 when it is whole and Apple's own, else an exception."""
    if os.path.getsize(path) != size:
        raise RuntimeError("The file from Apple is not complete")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    if sha256 and h.hexdigest() != sha256:
        raise RuntimeError("The file does not match the SHA-256 Apple gives for it")
    with zipfile.ZipFile(path) as z:
        if "BuildManifest.plist" not in z.namelist():
            raise RuntimeError("This is not an Apple firmware file")
    return h.hexdigest()
