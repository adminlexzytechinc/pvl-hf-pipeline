"""
Single small files out of a .rar that lies uncompressed inside a stored zip,
without fetching the .rar (2026-12-30; Tecno Camon 40 CM5, whose original link
is gone, so our copy cannot be rebuilt).

The .rar lists its files one after another: a small header, then the packed
data. Only the headers are read, plus the packed bytes of a file that is asked
for. Those go into a tiny .rar of their own, which unrar unpacks to memory.
RAR 5 only. A solid, split or encrypted file gives b"", never a guess.
"""

import os
import shutil
import struct
import subprocess
import tempfile
import zlib

SIGNATURE = b"Rar!\x1a\x07\x01\x00"
MAX_FILES = 3000
MAX_PACKED = 48 << 20
MAX_OUT = 160 << 20
HEAD = 4096


def _vint(b, i):
    value = shift = 0
    while True:
        c = b[i]
        value |= (c & 127) << shift
        i += 1
        shift += 7
        if c < 128:
            return value, i
        if shift > 63:
            raise ValueError("not a RAR number")


def _block(body):
    """A header from its body (type onward)."""
    sized = bytes([len(body)]) + body
    return struct.pack("<I", zlib.crc32(sized)) + sized


def _tool():
    tool = shutil.which("unrar")
    if tool:
        return tool
    local = r"C:\Program Files\WinRAR\UnRAR.exe"
    return local if os.path.exists(local) else None


class RarInside:
    """f: seekable file over the .rar"""

    def __init__(self, f):
        self.f, self.files = f, {}
        f.seek(0)
        if f.read(8) != SIGNATURE:
            raise ValueError("not a RAR 5 archive")
        pos = 8
        for _ in range(MAX_FILES):
            f.seek(pos)
            b = f.read(HEAD)
            size, i = _vint(b, 4)
            end = i + size
            if end > len(b) or zlib.crc32(b[4:end]) != struct.unpack("<I", b[:4])[0]:
                raise ValueError("damaged RAR header")
            kind, i = _vint(b, i)
            flags, i = _vint(b, i)
            packed = 0
            if flags & 1:
                _extra, i = _vint(b, i)
            if flags & 2:
                packed, i = _vint(b, i)
            if kind == 4:
                raise ValueError("encrypted RAR")
            if kind == 5:
                return
            if kind == 2:
                self._file(b[:end], i, flags, pos + end, packed)
            pos += end + packed
        raise ValueError("too many files")

    def _file(self, head, i, flags, at, packed):
        what, i = _vint(head, i)
        size, i = _vint(head, i)
        _attributes, i = _vint(head, i)
        i += 4 * (bool(what & 2) + bool(what & 4))
        packing, i = _vint(head, i)
        _os, i = _vint(head, i)
        length, i = _vint(head, i)
        name = head[i:i + length].decode("utf-8", "replace")
        if what & 1 or what & 8:                # a folder, or its size is unknown
            return
        self.files[name] = {"name": name, "size": size, "packed": packed, "at": at, "head": head,
                            "split": bool(flags & 0x18), "solid": bool(packing & 64), "method": packing >> 7 & 7}

    def entries(self):
        return [{"name": e["name"], "size": e["size"]} for e in self.files.values()]

    def read(self, name, limit=None):
        e = self.files[name]
        want = min(e["size"], MAX_OUT if limit is None else limit)
        if e["split"] or e["solid"] or not want or e["packed"] > MAX_PACKED:
            return b""
        self.f.seek(e["at"])
        data = self.f.read(e["packed"])
        tool = _tool()
        if len(data) != e["packed"] or not tool:
            return b""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "one.rar")
            with open(path, "wb") as out:
                out.write(SIGNATURE + _block(b"\x01\x00\x00") + e["head"] + data + _block(b"\x05\x00\x00"))
            # To memory only: a name in the archive never becomes a path here.
            # -p-: an encrypted file fails instead of asking.
            p = subprocess.Popen([tool, "p", "-inul", "-p-", path], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                got = p.stdout.read(want)
            finally:
                p.stdout.close()
                p.kill()
                p.wait()
        return got if len(got) == want else b""
