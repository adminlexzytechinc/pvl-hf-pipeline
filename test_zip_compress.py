"""
zip_compress.py: what it writes is an ordinary zip holding exactly the same
files, smaller when the content allows it, whatever the size.

    python test_zip_compress.py          quick
    python test_zip_compress.py --big    also a file over 4 GB (needs 10 GB free)
"""

import hashlib
import os
import random
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import zip_compress as zc                              # noqa: E402

PASS = FAIL = 0


def ok(cond, label, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + label)
    else:
        FAIL += 1
        print("  FAIL " + label + ("\n       " + str(detail) if detail else ""))


def sha(fh):
    h = hashlib.sha256()
    for b in iter(lambda: fh.read(1 << 22), b""):
        h.update(b)
    return h.hexdigest()


def seven_zip():
    return shutil.which("7z") or next((p for p in [r"C:\Program Files\7-Zip\7z.exe"] if os.path.exists(p)), "")


def opens_elsewhere(path):
    exe = seven_zip()
    if exe:
        r = subprocess.run([exe, "t", path], capture_output=True, text=True, errors="replace")
        ok(r.returncode == 0 and "Everything is Ok" in r.stdout, "7-Zip: Everything is Ok", r.stdout[-300:])
    if shutil.which("unzip"):
        r = subprocess.run(["unzip", "-tqq", path], capture_output=True, text=True, errors="replace")
        ok(r.returncode == 0, "unzip accepts it", (r.stdout + r.stderr)[-300:])


tmp = tempfile.mkdtemp(prefix="zc_")
try:
    rnd = random.Random(5)
    words = [rnd.randbytes(12) for _ in range(300)]
    texty = b"".join(rnd.choice(words) for _ in range(1_200_000))          # 14 MB, several blocks
    B = zc.BLOCK
    contents = {
        "empty.txt": b"",
        "one.bin": b"x",
        "scatter.txt": b"partition_index: SYS0\n" * 5000,
        "exactly one block.img": texty[:B],
        "block plus one.img": texty[:B + 1],
        "exactly two blocks.img": texty[:2 * B],
        "super.img": texty,
        "locked.zip": rnd.randbytes(9_000_000),
        "caf\u00e9 \u4e2d\u6587.img": texty[:100_000],
    }
    src = os.path.join(tmp, "src")
    os.mkdir(src)
    out = os.path.join(tmp, "out.zip")
    with zc.CompressedZip(out) as z:
        for name, data in contents.items():
            p = os.path.join(src, "f")
            with open(p, "wb") as f:
                f.write(data)
            z.add_file(p, "Tecno_X/firmware/" + name)
        z.add_bytes("Tecno_X/README.txt", b"hello")

    print("\n== Same files, byte for byte ==")
    with zipfile.ZipFile(out) as z:
        ok(z.testzip() is None, "every checksum is right")
        ok(len(z.namelist()) == len(contents) + 1, "nothing missing, nothing extra")
        for name, data in contents.items():
            ok(z.read("Tecno_X/firmware/" + name) == data, name)
        ok(z.read("Tecno_X/README.txt") == b"hello", "small text files")
        info = {i.filename.rsplit("/", 1)[1]: i for i in z.infolist()}
    ok(info["super.img"].compress_size < info["super.img"].file_size * 0.6, "a compressible image gets smaller")
    ok(info["locked.zip"].compress_type == zipfile.ZIP_STORED
       and info["locked.zip"].compress_size == info["locked.zip"].file_size, "a file that cannot shrink is stored, never grown")
    ok(all(i.external_attr >> 16 == 0o100644 for i in info.values()), "Linux gives the files normal permissions")
    opens_elsewhere(out)

    print("\n== A failure is an error, never a silent bad zip ==")
    try:
        with zc.CompressedZip(os.path.join(tmp, "bad.zip")) as z:
            z.add_file(os.path.join(tmp, "missing"), "a")
        ok(False, "a missing file raises")
    except OSError:
        ok(True, "a missing file raises")
    ok(not zipfile.is_zipfile(os.path.join(tmp, "bad.zip")), "and what is left behind is not a valid zip")

    print("\n== The real worker: a .7z and a single file ==")
    import hf_build_worker as w                        # noqa: E402
    w.report_progress = lambda *a, **k: None
    seen = {}
    w.firmware_facts.collect = lambda names, read, payload, opener=None: (
        seen.update(names=sorted(names), tail=(lambda f: (f.seek(-5, 2), f.read(), f.close())[1])(opener("super.img"))),
        {"model": "CN6c", "model_source": "test"})[1]
    fw = os.path.join(tmp, "fw")
    os.mkdir(fw)
    for n in ("super.img", "scatter.txt"):
        with open(os.path.join(fw, n), "wb") as f:
            f.write(contents[n])
    if seven_zip():
        os.environ["PATH"] = os.path.dirname(seven_zip()) + os.pathsep + os.environ["PATH"]
        a7 = os.path.join(tmp, "a.7z")
        subprocess.run([seven_zip(), "a", "-mx=1", a7, os.path.join(fw, "*")], stdout=subprocess.DEVNULL, check=True)
        facts, o7 = {}, os.path.join(tmp, "o7.zip")
        w.process_archive(a7, o7, "a.7z", root_folder="R", add_branding=False, consume_source=True, facts_out=facts)
        with zipfile.ZipFile(o7) as z:
            ok({n: z.read("R/firmware/" + n) for n in ("super.img", "scatter.txt")}
               == {n: contents[n] for n in ("super.img", "scatter.txt")}, "a .7z keeps every file")
        ok(os.path.getsize(o7) < len(contents["super.img"]) * 0.6, "and is stored compressed")
        ok(facts.get("model") == "CN6c" and seen["tail"] == contents["super.img"][-5:],
           "the phone's details are read from the unpacked files, anywhere in super.img", (facts, seen))
    op = os.path.join(tmp, "op.zip")
    w.package_standalone_file(os.path.join(fw, "super.img"), op, "phone.pac", root_folder="R", add_branding=True)
    with zipfile.ZipFile(op) as z:
        ok(z.read("R/firmware/phone.pac") == contents["super.img"] and len(z.namelist()) == 4, "a single .pac, with the brand files")
        ok(z.getinfo("R/firmware/phone.pac").compress_type == zipfile.ZIP_DEFLATED, "is compressed too")

    if "--big" in sys.argv:
        print("\n== Over 4 GB, and files placed beyond 4 GB ==")
        big = os.path.join(src, "big")
        with open(big, "wb") as f:
            chunk = rnd.randbytes(3 << 20) + bytes(1 << 20)
            for i in range(1500):                                         # 5.9 GB
                f.write(i.to_bytes(8, "little") + chunk[8:])
        with open(big, "rb") as f:
            want = sha(f)
        out = os.path.join(tmp, "big.zip")
        with zc.CompressedZip(out) as z:
            z.add_file(big, "T/firmware/super.img")
            z.add_file(p, "T/firmware/after.img")
        size = os.path.getsize(big)
        os.remove(big)
        with zipfile.ZipFile(out) as z:
            i = z.getinfo("T/firmware/super.img")
            ok(i.file_size == size and i.compress_size > 0xFFFFFFFF, "both sizes are over 4 GB")
            ok(z.getinfo("T/firmware/after.img").header_offset > 0xFFFFFFFF, "the next file starts beyond 4 GB")
            with z.open(i) as f:
                ok(sha(f) == want, "super.img comes back byte for byte")
            ok(z.read("T/firmware/after.img") == contents["caf\u00e9 \u4e2d\u6587.img"], "so does the file after it")
        opens_elsewhere(out)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d passed, %d failed\n" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
