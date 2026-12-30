"""
The phone's real model from its own words (model_reader.py, 2026-10-03).
Part 1: the rules, on labels copied from the stored files' audit.
Part 2: the owner's two Spark 9 Pro archives in Downloads/Compressed (KH7n
and KH7S -- both carry preloader_kh7n_h6919.bin), when present.
"""

import gzip
import os
import struct
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import firmware_facts                  # noqa: E402
import model_reader as mr              # noqa: E402
import name_composer                   # noqa: E402
import payload_reader                  # noqa: E402

PASS = FAIL = 0


def ok(cond, label, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + label)
    else:
        FAIL += 1
        print("  FAIL " + label + ("\n       " + str(detail) if detail else ""))


print("\n== vbmeta labels ==")
for fp, want in (
        ("TECNO/KH7S-MXTC/TECNO-KH7S:12/SP1A/221012V288:user/release-keys", "KH7S"),
        ("TECNO/KH7n-OP/TECNO-KH7n:12/SP1A/221022V778:user/release-keys", "KH7n"),
        ("TECNO/LC7S-ZAVC/TECNO-LC7:10/QP1A/C-ZAVC-201124V117:user/release-keys", "LC7S"),
        ("TECNO/KL4h-OP/TECNO-KL4h:14/UP1A/x:user/release-keys", "KL4h"),
        ("Infinix/X6856-OP/Infinix-X6856:15/x/y:user/release-keys", "X6856"),
        ("Itel/P661N-GL/itel-P661N:14/x/y:user/release-keys", "P661N"),
        ("TECNO/LK6/TECNO-LK6:16/x/y:user/release-keys", "LK6"),
        ("TECNO/H571S/TECNO-AX8:7.0/NRD90M/B:user/release-keys", "AX8"),
        ("alps/hal_mgvi_64_nfc_armv82/mgvi_64_nfc_armv82:12/x/y:user/dev-keys", ""),
        ("TECNO/TSSI/FULL-64-ARMV82:14/x/y:user/release-keys", ""),
        ("Xiaomi/lavender/lavender:10/x/y:user/release-keys", ""),
        ("", "")):
    got = mr.from_fingerprint(fp)
    ok(got == want, "%-30s -> %s" % (fp.split(":")[0][:30], want or "(unknown)"), got)

ok(mr.real_model({}, None, {"vendor": "alps/hal_mgvi_64/mgvi_64:12/x", "dtbo": "TECNO/CLA6-OP/TECNO-CLA6:12/x",
                            "system": "TECNO/TSSI/FULL-64:14/x"})[0] == "CLA6",
   "newer Tecno: the generic vendor label is skipped, dtbo names the phone (CLA6)")

print("\n== Phone settings (recovery / build.prop) ==")
for props, want in (
        ({"ro.product.brand": "TECNO", "ro.product.model": "TECNO AX8S", "ro.product.device": "TECNO-AX8"}, "AX8S"),
        ({"ro.product.brand": "TECNO", "ro.product.vendor.model": "TECNO LC7S",
          "ro.product.vendor.device": "TECNO-LC7"}, "LC7S"),
        ({"ro.product.brand": "TECNO", "ro.product.model": "TECNO LA7 Pro"}, "LA7 Pro"),
        ({"ro.product.brand": "Infinix", "ro.product.model": "Infinix NOTE 3 Pro",
          "ro.product.device": "X601-LTE"}, "X601"),
        ({"ro.product.brand": "Infinix", "ro.product.model": "Infinix HOT 4 Pro",
          "ro.product.device": "Infinix-X5511-LTE"}, "X5511"),
        ({"ro.product.model": "Infinix X572"}, "X572"),
        ({"ro.product.brand": "Xiaomi", "ro.product.model": "Redmi Note 7", "ro.product.device": "lavender"}, ""),
        ({}, "")):
    ok(mr.from_props(props)[0] == want, "%-24s -> %s" % (props.get("ro.product.model") or
                                                        props.get("ro.product.vendor.model") or "(none)",
                                                        want or "(unknown)"), mr.from_props(props))


def cpio(files):
    out = b""
    for i, (name, body) in enumerate(list(files.items()) + [("TRAILER!!!", b"")]):
        n = name.encode() + bytes(1)
        out += (b"070701" + b"%08X" % (i + 1) + b"%08X" % 0o100644 + b"0" * 32 + b"%08X" % len(body)
                + b"0" * 32 + b"%08X" % len(n) + b"0" * 8) + n
        out += bytes(-len(out) % 4) + body
        out += bytes(-len(out) % 4)
    return out


def recovery(props, mtk=False):
    rd = gzip.compress(cpio({"prop.default": props.encode()}))
    if mtk:
        rd = b"\x88\x16\x88\x58" + bytes(508) + rd
    h = bytearray(2048)
    h[:8] = b"ANDROID!"
    struct.pack_into("<III", h, 8, 3000, 0, len(rd))
    struct.pack_into("<I", h, 36, 2048)
    return bytes(h) + os.urandom(4096) + rd


img = recovery("ro.product.brand=TECNO\nro.product.model=TECNO LB7\n", mtk=True)
m, src = mr.from_recovery({"recovery.img": "fw/recovery.img"}, lambda n, lim: img[:lim])
ok(m == "LB7" and "recovery.img" in src, "recovery.img (MediaTek ramdisk header) -> LB7", (m, src))
ok(mr.from_recovery({"recovery.img": "r"}, lambda n, lim: b"junk")[0] == "", "a broken recovery gives nothing")

print("\n== The preloader name is never the model ==")
names = ["fw/preloader_kh7n_h6919.bin", "fw/MT6768_Android_scatter.txt", "fw/boot.img"]
payload = payload_reader.read_payload([{"name": n, "size": 1000} for n in names])
facts = firmware_facts.collect(names, lambda n, lim: b"", payload)
ok(payload.get("model_code") == "KH7N" and "model" not in facts,
   "preloader says KH7N, nothing else readable: the card gets NO model (unknown, not KH7N)", facts)
meta = name_composer.naming_meta({"model": {"value": "KH7S", "source": "ai"}}, {"model_code": "KH7S"})
ok("_contradiction" not in meta, "the real model KH7S on the KH7S post: no contradiction")

print("\n== Rules added 2026-10-04 (from the backfill of 150 stored files) ==")
ok(mr.from_props({"ro.product.brand": "Infinix", "ro.product.model": "Infinix S2",
                  "ro.product.device": "Infinix-X522"})[0] == "X522",
   '"Infinix S2" is a marketing name: the device code X522 names the phone')
ok(mr.from_props({"ro.product.brand": "Infinix", "ro.product.model": "Infinix X626B LTE",
                  "ro.product.device": "Infinix-X626B"})[0] == "X626B", '"X626B LTE" -> X626B')
ok(mr.from_props({"ro.product.brand": "TECNO", "ro.product.model": "TECNO LA7 Pro",
                  "ro.product.device": "TECNO-LA7-13M"})[0] == "LA7 Pro", '"LA7 Pro" still kept (Pro is part of the model)')
ok(mr.from_fingerprint("realme/RMX3933/RE6099:14/UP1A/T.R4T2:user/release-keys") == "RMX3933",
   "realme/OPPO name the model in the middle part: RMX3933")
ok(mr.from_fingerprint("UNISOC/ussi_arm64_full/ussi_arm64:16/BP2A/4483:user/release-keys") == "",
   "Unisoc's shared system label names no phone")
ok(mr.from_fingerprint("Xiaomi/lavender/lavender:10/x:user/release-keys") == "", "a codename is still not a model")


def fake_pac(version, vbmeta_props):
    """A .pac with the real layout: header, entries every 2580 bytes from
    2124, a vbmeta image inside."""
    import struct as st
    avb = b"AVB0" + bytes(60)
    for part, key, val in vbmeta_props:
        avb += ("com.android.build.%s.%s" % (part, key)).encode() + b"\0" + val.encode() + b"\0"
    avb += bytes(4096 - len(avb))
    entries = [("FDL", "fdl1-sign.bin", 1000), ("VBMETA", "vbmeta-sign.img", len(avb)), ("Super", "super.img", 5000)]
    table_end = 2124 + 2580 * len(entries)
    data_off = table_end
    head = bytearray(2124)
    head[0:48] = version.encode("utf-16-le").ljust(48, b"\0")
    blob = bytearray()
    tab = bytearray()
    for fid, name, size in entries:
        e = bytearray(2580)
        e[0:4] = st.pack("<I", 2580)
        e[4:516] = fid.encode("utf-16-le").ljust(512, b"\0")
        e[516:1028] = name.encode("utf-16-le").ljust(512, b"\0")
        e[1540:1556] = st.pack("<4I", size, 0, 0, data_off + len(blob))
        tab += e
        blob += avb if fid == "VBMETA" else bytes(size)
    return bytes(head + tab + blob)


import io  # noqa: E402
pac = fake_pac("BP_R1.0.0", [("vendor", "fingerprint", "Itel/P662L-GL/itel-P662L:12/SP1A/V261:user/release-keys"),
                             ("system", "os_version", "13"), ("product", "os_version", "15"),
                             ("system", "security_patch", "2023-03-05"), ("product", "security_patch", "2026-05-01")])
blobs = mr.pac_vbmeta_blobs(io.BytesIO(pac))
ok(len(blobs) == 1 and blobs[0][:4] == b"AVB0", "a Unisoc .pac: its vbmeta image is found and read from the table", len(blobs))
ok(mr.pac_vbmeta_blobs(io.BytesIO(b"PK\x03\x04" + bytes(5000))) == [], "not a .pac: nothing read, nothing guessed")
f = firmware_facts.collect(["Itel_P40/P662L.pac"], lambda n, lim: pac[:lim], {}, opener=lambda n: io.BytesIO(pac))
ok(f.get("model") == "P662L" and f.get("android") == "15" and f.get("security_patch") == "2026-05-01",
   "the card gets P662L, and the NEWEST Android/patch among system/product (15, not the base 13)", f)
bp = b"ro.system.build.fingerprint=realme/RMX3933/RE6099:14/UP1A/T:user/release-keys\nro.build.version.release=14\nro.build.version.security_patch=2024-11-05\n"
f = firmware_facts.collect(["x/ums9230.pac", "x/build.prop"], lambda n, lim: bp[:lim] if n.endswith("build.prop") else b"", {})
ok(f.get("model") == "RMX3933" and f.get("android") == "14" and f.get("security_patch") == "2024-11-05",
   "a loose build.prop beside the .pac (realme): RMX3933, Android 14, patch 2024-11-05", f)

print("\n== A .pac compressed inside the zip (Tecno Pop 9, Pop 20) ==")
import os as _os, random as _rnd, tempfile as _tmp, zipfile as _zip  # noqa: E402,E401
import remote_zip as rzip  # noqa: E402


def label(*props):
    b = b"AVB0" + bytes(60) + b"".join(("com.android.build.%s.%s" % p[:2]).encode() + b"\0" + p[2].encode() + b"\0" for p in props)
    return b + bytes(4096 - len(b))


def big_pac(files):
    """R2.0.1 layout, the files in the order given."""
    import struct as st
    at, tab, data = 2124 + 2580 * len(files), bytearray(), bytearray()
    for fid, name, body in files:
        e = bytearray(2580)
        e[4:516], e[516:1028] = fid.encode("utf-16-le").ljust(512, b"\0"), name.encode("utf-16-le").ljust(512, b"\0")
        e[1532:1556] = st.pack("<6I", 0, 0, len(body), 1, 1, at + len(data))
        tab += e
        data += body
    return bytes("BP_R2.0.1".encode("utf-16-le").ljust(2124, b"\0") + tab + data)


_rnd.seed(5)
words = [_rnd.randbytes(_rnd.randint(3, 60)) for _ in range(4000)]
text = lambda mb: b"".join(_rnd.choices(words, k=mb * 33000))[:mb << 20]
FP = "TECNO/KL4-OP-S2/TECNO-KL4:%s/x:user/release-keys"
base = ("VBMETA", "vbmeta-sign.img", label(("system", "os_version", "13"), ("system", "security_patch", "2023-03-05")))
odm = ("VBMETA_ODM", "vbmeta_odm.img", label(("odm", "os_version", "13"), ("odm", "fingerprint", FP % 13)))
own = ("VBMETA_SYSTEM", "vbmeta_system.img", label(("system", "os_version", "14"), ("system", "security_patch", "2024-08-05"), ("system", "fingerprint", FP % 14)))
prod = ("VBMETA_PRODUCT", "vbmeta_product.img", label(("product", "os_version", "14"), ("product", "security_patch", "2024-08-05")))
# Behind the big part: random bytes (zip stores those uncompressed) and normal ones
PAC = big_pac([base, odm, ("Super", "super.img", text(12) + _rnd.randbytes(3 << 20) + text(5)), own, ("X", "x.img", _rnd.randbytes(3 << 20) + text(6)), prod])


class Local(rzip.RemoteZip):
    def __init__(self, path):
        self.f, self.size, self.got, self._entries = open(path, "rb"), _os.path.getsize(path), 0, None

    def _get(self, a, b):
        self.f.seek(a)
        d = self.f.read(b - a + 1)
        self.got += len(d)
        return d


def zipped(level):
    p = _os.path.join(_tmp.mkdtemp(), "t.zip")
    with _zip.ZipFile(p, "w", _zip.ZIP_DEFLATED, compresslevel=level) as z:
        z.writestr("KL4.pac", PAC)
    return p


def small(cls, **k):
    return type("Small", (cls,), k)


real = rzip._DeflatedEnds
for level in (1, 6, 9):
    p = zipped(level)
    rzip._DeflatedEnds = small(real, FRONT=2 << 20, TAIL=(1 << 20, 15 << 20), STEP=1 << 18)
    z = Local(p)
    f = firmware_facts.collect(["KL4.pac"], lambda n, lim: b"", {}, opener=z.open_ends)
    ok((f.get("model"), f.get("android"), f.get("security_patch")) == ("KL4", "14", "2024-08-05") and z.got < z.size * 0.85,
       "level %d: front and end read, the middle left alone" % level, (f, z.got, z.size))
    x = z.open_ends("KL4.pac")
    same = True
    for at in (0, 5000, 1 << 20, len(PAC) - 4096, len(PAC) - (5 << 20), len(PAC) - (9 << 20)):
        x.seek(at)
        same &= x.read(4096) == PAC[at:at + 4096]
    ok(same, "level %d: every byte read is the file's own" % level)
rzip._DeflatedEnds = small(real, FRONT=2 << 20, TAIL=(1 << 20,), STEP=1 << 18, BEHIND=1 << 10)
f = firmware_facts.collect(["KL4.pac"], lambda n, lim: b"", {}, opener=Local(p).open_ends)
ok(f.get("model") == "KL4" and "android" not in f and "security_patch" not in f, "the end not reached: the model only, never the old base's Android 13", f)


def broken(self, want):
    raise rzip.RemoteZipError("no")


rzip._DeflatedEnds = small(real, FRONT=2 << 20, _load_tail=broken)
f = firmware_facts.collect(["KL4.pac"], lambda n, lim: b"", {}, opener=Local(p).open_ends)
ok(f.get("model") == "KL4" and "android" not in f, "a part the server refuses costs only that part", f)
rzip._DeflatedEnds = real
import hf_build_worker as _w  # noqa: E402
f = _w.archive_facts(p, [{"name": "KL4.pac", "size": len(PAC)}], {})
ok((f.get("model"), f.get("android"), f.get("security_patch")) == ("KL4", "14", "2024-08-05"), "a new build reads the same from its own copy", f)

print("\n== Your two Spark 9 Pro archives ==")
D = "C:/Users/lexzy/Downloads/Compressed"
for fn, want in (("[Hovatek]_Tecno_Spark_9_Pro_(KH7S-H6919F-S-MXTC-221012V288).zip", "KH7S"),
                 ("[Hovatek]_Tecno_Spark_9_Pro_(KH7n-H6919D-S-RU-221022V1024).zip", "KH7n")):
    path = os.path.join(D, fn)
    if not os.path.exists(path):
        print("  skip " + fn + " (not on this machine)")
        continue
    z = zipfile.ZipFile(path)
    nm = z.namelist()
    pl = payload_reader.read_payload([{"name": i.filename, "size": i.file_size} for i in z.infolist()])

    def rd(n, lim):
        with z.open(n) as fh:
            return fh.read(lim)
    f = firmware_facts.collect(nm, rd, pl, opener=z.open)
    ok(f.get("model") == want and "vbmeta" in f.get("model_source", ""),
       "%s: model %s from the vbmeta label (preloader file says kh7n)" % (want, want), f.get("model"))

print("\n%d passed, %d failed\n" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
