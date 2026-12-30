"""
A firmware stored as a .rar inside its zip (Tecno Camon 40 CM5, Pova 7 LJ7):
the details are read from small pieces of the stored copy (2026-12-30).
Real .rar files, made here with WinRAR, or with rar on Linux. No network.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backfill_facts as bf     # noqa: E402
import rar_inside               # noqa: E402
import remote_zip               # noqa: E402

RAR = shutil.which("rar") or r"C:\Program Files\WinRAR\Rar.exe"
PASS = FAIL = 0


def ok(cond, label, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else "   %s" % (detail,)))


if not os.path.exists(RAR):
    print("skip: no rar program on this machine\n0 passed, 0 failed")
    sys.exit(0)

tmp = tempfile.mkdtemp()
fw = os.path.join(tmp, "fw")
os.makedirs(os.path.join(fw, "Open"))


def label(*props):
    b = b"AVB0" + bytes(60) + b"".join(("com.android.build.%s.%s" % p[:2]).encode() + b"\0" + p[2].encode() + b"\0" for p in props)
    return b + bytes(12288 - len(b))


FP = "TECNO/CM5-OP/TECNO-CM5:15/AP3A.240905.015.A2/250422V1:user/release-keys"
VB = label(("system", "os_version", "15"), ("system", "security_patch", "2025-04-05"), ("system", "fingerprint", FP))
SUPER = os.urandom(6 << 20) + b"firmware " * 300000
for name, body in (("boot.img", os.urandom(90000)), ("super.img", SUPER), ("vbmeta.img", VB), ("tool.ini", b"x=1"), ("empty.map", b""),
                   ("MT6789_Android_scatter.txt", b"storage: HW_STORAGE_UFS\n" * 50), ("Open/logo.img", b"logo" * 5000)):
    with open(os.path.join(fw, name), "wb") as fh:
        fh.write(body)


class Local(remote_zip.RemoteZip):
    def __init__(self, path, **_k):
        self.path, self.size, self.got, self._entries = path, os.path.getsize(path), 0, None

    def _get(self, a, b):
        with open(self.path, "rb") as fh:
            fh.seek(a)
            d = fh.read(b - a + 1)
        self.got += len(d)
        return d


def stored(title, *switches, method=zipfile.ZIP_STORED, damage=None):
    """Our stored copy: a zip with that .rar. Returns (facts, reader, .rar path)."""
    rar = os.path.join(tmp, title + ".rar")
    subprocess.run([RAR, "a", "-r", "-idq", *switches, rar, "."], cwd=fw, check=True, stdin=subprocess.DEVNULL)
    if damage:
        with open(rar, "r+b") as fh:
            fh.seek(damage)
            fh.write(b"\xff\xff\xff\xff\xff\xff")
    path = os.path.join(tmp, title + ".zip")
    with zipfile.ZipFile(path, "w", method) as z:
        z.write(rar, title + ".rar")
    seen = []
    real = bf.RemoteZip
    bf.RemoteZip = lambda url, auth=None: seen.append(Local(path)) or seen[0]
    try:
        return bf.read_facts("https://x/" + title + ".zip", None), seen[0], rar
    finally:
        bf.RemoteZip = real


print("== The details ==")
for title, switches in (("normal", ()), ("best", ("-m5",)), ("uncompressed", ("-m0",)), ("quick list", ("-qo+",)), ("recovery data", ("-rr5",))):
    f, z, rar = stored(title, *switches)
    ok((f.get("model"), f.get("android"), f.get("security_patch")) == ("CM5", "15", "2025-04-05") and f.get("storage"), title + ": CM5, Android 15, 2025-04-05", f)
    ok(z.got < z.size * 0.7, title + ": the big part is not fetched", (z.got, z.size))

print("== The bytes ==")
r = rar_inside.RarInside(open(os.path.join(tmp, "best.rar"), "rb"))
ok(r.read("vbmeta.img") == VB and r.read("Open/logo.img") == b"logo" * 5000 and r.read("tool.ini") == b"x=1", "files come out exactly as they went in")
ok(r.read("vbmeta.img", 100) == VB[:100] and r.read("super.img", 64) == SUPER[:64], "only the first part, when that is asked for")
ok(r.read("empty.map") == b"" and "Open" not in r.files, "an empty file and a folder do no harm")

print("== Never a guess ==")
f, _z, rar = stored("solid", "-s")
ok("android" not in f and "model" not in f, "a solid archive (files depend on each other): nothing", f)
f, _z, _r = stored("password", "-pSECRET")
ok("android" not in f and "model" not in f, "a password on the files: nothing, and no question", f)
ok(stored("locked", "-hpSECRET")[0] == {}, "a password on the list too: nothing")
ok(stored("damaged", damage=10)[0] == {}, "a damaged list: nothing")
ok(stored("squeezed", method=zipfile.ZIP_DEFLATED)[0] == {}, "the .rar compressed again by the zip: nothing, no crash")

shutil.rmtree(tmp, ignore_errors=True)
print("\n%d passed, %d failed" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
