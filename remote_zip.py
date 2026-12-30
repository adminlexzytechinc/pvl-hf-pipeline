"""
Read individual files out of a remote ZIP, using HTTP range requests.

WHY
---
A firmware archive is 3-10 GB, but the facts that identify it live in a
handful of small members: the scatter file, Checksum.ini, version.csv, a
boot.img header, the first bytes of a .pac. Downloading gigabytes to read
kilobytes is the whole cost this avoids.

A ZIP is laid out so this is possible: the index sits at the END, and every
member records where its data begins. So:

    1. fetch the last ~64 KiB      -> end-of-central-directory
    2. fetch the central directory -> every member's name, size and offset
    3. fetch one member's bytes    -> inflate just that member

Reading the full index of a 5.24 GB archive costs about 75 KiB.

TWO THINGS THAT MATTER
----------------------
ZIP64. Any archive over 4 GiB, and any member over 4 GiB, stores its real
sizes and offsets in an extra field and leaves 0xFFFFFFFF in the normal slot.
A reader that skips this silently reports 4294967295 for a 5 GB member and
puts the wrong offset in every range request. Both are handled here.

STORED members can be read from the middle. Firmware archives usually store
their payload rather than compressing it -- measured: a Takeout folder zip
reports compressedSize == sizeOfContents == the source file's exact byte
count. When a member is stored, an arbitrary slice of it is an arbitrary
slice of the file, so `peek()` can read 4 bytes from offset 2116 of a 4 GB
.pac without touching the rest. A deflated member has to be read from its
start, so `peek()` refuses rather than quietly pulling gigabytes.
"""

import io
import re
import struct
import zlib

import requests

EOCD_SIG     = b"PK\x05\x06"
EOCD64_SIG   = b"PK\x06\x06"
CD_SIG       = b"PK\x01\x02"
LOCAL_SIG    = b"PK\x03\x04"
ZIP64_EXTRA  = 0x0001


class RemoteZipError(Exception):
    pass


class RemoteZip:
    def __init__(self, url, auth=None, session=None, timeout=60):
        self.url = url
        self.timeout = timeout
        self.headers = {"Authorization": auth} if auth else {}
        self.session = session or requests.Session()
        self.size = None
        self.served_name = None
        self._entries = None
        self._probe()

    # ---- transport ------------------------------------------------------

    def _get(self, start, end):
        """Fetch bytes [start, end] inclusive."""
        h = dict(self.headers)
        h["Range"] = "bytes=%d-%d" % (start, end)
        r = self.session.get(self.url, headers=h, timeout=self.timeout)
        if r.status_code not in (200, 206):
            raise RemoteZipError("range %d-%d returned %d" % (start, end, r.status_code))
        return r.content

    def _probe(self):
        """Total length, and the filename the server reports."""
        h = dict(self.headers)
        h["Range"] = "bytes=0-0"
        r = self.session.get(self.url, headers=h, timeout=self.timeout)
        if r.status_code not in (200, 206):
            raise RemoteZipError("probe returned %d" % r.status_code)

        m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
        if m:
            self.size = int(m.group(1))
        elif r.headers.get("Content-Length"):
            self.size = int(r.headers["Content-Length"])
        else:
            raise RemoteZipError("server did not report a length; "
                                 "ranged reads are not possible")

        disp = r.headers.get("Content-Disposition") or ""
        m = re.search(r"filename\*=UTF-8''([^;]+)", disp) or \
            re.search(r'filename="([^"]+)"', disp)
        if m:
            from urllib.parse import unquote
            self.served_name = unquote(m.group(1))

    # ---- index ----------------------------------------------------------

    @staticmethod
    def _zip64_extra(extra, need_usize, need_csize, need_offset):
        """Pull the fields ZIP64 moved out of the fixed header.

        Only the saturated fields are present, in this order, so they must be
        consumed positionally -- reading them by fixed offset is wrong.
        """
        out = {}
        p = 0
        while p + 4 <= len(extra):
            hid, hsize = struct.unpack("<HH", extra[p:p + 4])
            body = extra[p + 4:p + 4 + hsize]
            if hid == ZIP64_EXTRA:
                q = 0
                for want, key in ((need_usize, "usize"),
                                  (need_csize, "csize"),
                                  (need_offset, "offset")):
                    if want and q + 8 <= len(body):
                        out[key] = struct.unpack("<Q", body[q:q + 8])[0]
                        q += 8
                break
            p += 4 + hsize
        return out

    def entries(self):
        if self._entries is not None:
            return self._entries

        tail_len = min(65536 + 22, self.size)
        tail = self._get(self.size - tail_len, self.size - 1)
        base = self.size - tail_len

        i = tail.rfind(EOCD_SIG)
        if i < 0:
            raise RemoteZipError("no end-of-central-directory; "
                                 "the archive is truncated or not a ZIP")
        count, cd_size, cd_off = struct.unpack("<HII", tail[i + 10:i + 20])

        j = tail.rfind(EOCD64_SIG)
        if j >= 0 and (cd_off == 0xFFFFFFFF or count == 0xFFFF or cd_size == 0xFFFFFFFF):
            count, cd_size, cd_off = struct.unpack("<QQQ", tail[j + 32:j + 56])

        cd = (tail[cd_off - base:cd_off - base + cd_size]
              if cd_off >= base else self._get(cd_off, cd_off + cd_size - 1))

        out, p = [], 0
        while p + 46 <= len(cd) and cd[p:p + 4] == CD_SIG:
            (_sig, _ver, _need, _flag, method, _t, _d, _crc,
             csize, usize, nlen, elen, clen,
             _disk, _ia, _ea, offset) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])

            name = cd[p + 46:p + 46 + nlen].decode("utf-8", "replace")
            extra = cd[p + 46 + nlen:p + 46 + nlen + elen]

            z = self._zip64_extra(extra,
                                  usize == 0xFFFFFFFF,
                                  csize == 0xFFFFFFFF,
                                  offset == 0xFFFFFFFF)
            usize = z.get("usize", usize)
            csize = z.get("csize", csize)
            offset = z.get("offset", offset)

            out.append({
                "name": name,
                "size": usize,
                "csize": csize,
                "method": method,       # 0 = stored, 8 = deflate
                "header_offset": offset,
                "is_dir": name.endswith("/"),
            })
            p += 46 + nlen + elen + clen

        self._entries = out
        return out

    def _find(self, name):
        for e in self.entries():
            if e["name"] == name or e["name"].endswith("/" + name) \
               or e["name"].split("/")[-1] == name:
                return e
        raise RemoteZipError("no such entry: " + name)

    def _data_offset(self, e):
        """Where a member's bytes actually start.

        The local header repeats the name and carries its own extra field,
        and both are variable length, so the central directory's offset points
        at the header, not the data. The header must be read to find the data.
        """
        head = self._get(e["header_offset"], e["header_offset"] + 29)
        if head[:4] != LOCAL_SIG:
            raise RemoteZipError("bad local header for " + e["name"])
        nlen, elen = struct.unpack("<HH", head[26:30])
        return e["header_offset"] + 30 + nlen + elen

    # ---- reading --------------------------------------------------------

    def read(self, name, limit=None):
        """Return a member's decompressed bytes (optionally only the first
        `limit` of them)."""
        e = self._find(name)
        start = self._data_offset(e)

        if e["method"] == 0:
            want = e["size"] if limit is None else min(limit, e["size"])
            if want == 0:
                return b""
            return self._get(start, start + want - 1)

        if e["method"] != 8:
            raise RemoteZipError("unsupported compression method %d for %s"
                                 % (e["method"], e["name"]))

        # Deflate must be read from the start. Pull only as much compressed
        # input as could possibly be needed.
        take = e["csize"] if limit is None else min(e["csize"], max(limit * 4, 4096))
        raw = self._get(start, start + take - 1)
        data = zlib.decompressobj(-zlib.MAX_WBITS).decompress(
            raw, limit if limit else 0)
        return data

    def open_stored(self, name):
        """A seekable read-only file over a STORED member, or None when the
        member is deflated. Reads ahead 256 KB per request. Used to read
        build.prop out of super.img without downloading it (2026-10-03)."""
        try:
            e = self._find(name)
        except Exception:
            return None
        return _StoredMember(self, e["name"], e["size"]) if e["method"] == 0 else None

    def open_ends(self, name):
        """The first and last part of a DEFLATED member as a seekable file, or
        None (2026-12-30). See _DeflatedEnds."""
        try:
            e = self._find(name)
            return _DeflatedEnds(self, self._data_offset(e), e["csize"], e["size"]) if e["method"] == 8 else None
        except RemoteZipError:
            return None

    def peek(self, name, offset, length):
        """Read `length` bytes from `offset` INSIDE a member.

        Only valid for a stored member, where a slice of the archive is a
        slice of the file. For a deflated member the bytes are not addressable
        without inflating everything before them, so this refuses rather than
        quietly downloading gigabytes.
        """
        e = self._find(name)
        if e["method"] != 0:
            raise RemoteZipError(
                "%s is deflated (method %d); use read(limit=...) instead -- "
                "an arbitrary offset would require inflating everything before it"
                % (e["name"], e["method"]))
        if offset + length > e["size"]:
            length = max(0, e["size"] - offset)
        if length == 0:
            return b""
        start = self._data_offset(e) + offset
        return self._get(start, start + length - 1)


class _StoredMember:
    AHEAD = 256 * 1024

    def __init__(self, rz, name, size):
        self.rz, self.name, self.size = rz, name, size
        self.pos, self.buf_off, self.buf = 0, -1, b""

    def seek(self, pos, whence=0):
        self.pos = pos if whence == 0 else (self.pos + pos if whence == 1 else self.size + pos)
        return self.pos

    def tell(self):
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        off = self.pos
        if not (self.buf_off <= off and off + n <= self.buf_off + len(self.buf)):
            if n > self.AHEAD:
                data = self.rz.peek(self.name, off, n)
                self.pos += len(data)
                return data
            self.buf_off, self.buf = off, self.rz.peek(self.name, off, self.AHEAD)
        data = self.buf[off - self.buf_off:off - self.buf_off + n]
        self.pos += len(data)
        return data


def _paddings():
    """For each bit 0-7: deflate blocks that end exactly there, as (bits, length)."""
    empty = (0b010, 10)                                          # an empty block
    one = (0b010 | int(format(0b110010000, "09b")[::-1], 2) << 3, 19)     # a block of one byte
    out = []
    for bit in range(8):
        value = length = 0
        for v, n in [one] * (bit % 2) + [empty] * 8:
            if length % 8 == bit and length % 2 == bit % 2:
                break
            value, length = value | v << length, length + n
        out.append((value, length))
    return out


class _DeflatedEnds:
    """
    Reads near the start and near the end of a deflated member, and returns b""
    in between. A Unisoc .pac keeps its labels before and behind a super.img of
    gigabytes; this fetches 1-4% of the file.

    The end: deflate can only be unpacked from its start, but the data comes in
    blocks. The start of a block is found by trying (a wrong one fails within a few
    bytes), unpacking runs from there to the end of the member, and positions are
    counted back from the known size. What a block copies from before that point is
    unknown (zeros), so the first part of the result is not used.
    """
    FRONT = 300 << 20               # unpacked
    TAIL = (32 << 20, 96 << 20, 224 << 20)       # compressed, tried in turn
    BEHIND = 700 << 20              # unpacked: farther from the end is not tried
    STEP = 8 << 20
    UNSURE = 1 << 20
    WINDOW = bytes(32768)
    PAD = _paddings()

    def __init__(self, rz, start, csize, size):
        self.rz, self.start, self.csize, self.size = rz, start, csize, size
        self.pos = 0
        self.front, self.fed, self.inflate = bytearray(), 0, zlib.decompressobj(-15)
        self.raw, self.tail, self.tail_at, self.tries = b"", b"", size, list(self.TAIL)

    def seek(self, pos, whence=0):
        self.pos = pos if whence == 0 else (self.pos + pos if whence == 1 else self.size + pos)
        return self.pos

    def tell(self):
        return self.pos

    def read(self, n=-1):
        a = self.pos
        b = self.size if n is None or n < 0 else min(self.size, a + n)
        data = b""
        if a < b <= self.FRONT:
            while len(self.front) < b and self.fed < self.csize:
                chunk = self._fetch(self.fed, min(self.csize, self.fed + self.STEP))
                self.fed += len(chunk)
                self.front += self.inflate.decompress(chunk)
            data = bytes(self.front[a:b])
        elif a < b and self.size - a <= self.BEHIND:
            while a < self.tail_at and self.tries:
                self._load_tail(min(self.tries.pop(0), self.csize))
            if a >= self.tail_at:
                data = self.tail[a - self.tail_at:b - self.tail_at]
        self.pos = a + len(data)
        return data

    def _fetch(self, a, b):
        chunk = self.rz._get(self.start + a, self.start + b - 1)
        if len(chunk) != b - a:
            raise RemoteZipError("the server sent %d bytes instead of %d" % (len(chunk), b - a))
        return chunk

    def _load_tail(self, want):
        first, have = self.csize - want, self.csize - len(self.raw)
        if first >= have:
            return
        self.raw = b"".join(self._fetch(p, min(have, p + self.STEP)) for p in range(first, have, self.STEP)) + self.raw
        for at, bit in self._starts():
            try:
                self._unpack(at, bit, 400)
                if len(self._unpack(at, bit, 1 << 20)) < 1 << 18:
                    continue
                data = self._unpack(at, bit, None)
            except zlib.error:
                continue
            if data is not None and len(data) > self.UNSURE:
                self.tail = data[self.UNSURE:]
                self.tail_at = self.size - len(self.tail)
                return

    def _starts(self):
        """Places where a block can start, as (byte, bit). Bit None: the length
        of a stored block, which always begins a byte."""
        raw = self.raw
        for at in range(min(2 << 20, len(raw) - 3)):
            if raw[at] ^ raw[at + 2] == 255 and raw[at + 1] ^ raw[at + 3] == 255 and raw[at + 1] > 3:
                yield at, None
            word = raw[at] | raw[at + 1] << 8 | raw[at + 2] << 16
            for bit in range(8):
                head = word >> bit
                # Not the last block, own code tables, table sizes that exist
                if head & 7 == 4 and head >> 3 & 31 < 30 and head >> 8 & 31 < 30:
                    yield at, bit

    def _unpack(self, at, bit, length):
        """From one bit on. The bytes keep their places (a stored block needs
        that), so empty blocks fill the bits before it. length None: to the end,
        None when that is not the member's end."""
        value, n = self.PAD[bit or 0]
        lead = bytearray(value.to_bytes(n // 8 + 1, "little"))
        if bit is None:
            lead.append(self.raw[at])           # a stored block's own header is the zero before it
        else:
            lead[-1] |= self.raw[at] & (0xFF << bit)
        d = zlib.decompressobj(-15, zdict=self.WINDOW)
        out = d.decompress(bytes(lead) + self.raw[at + 1:at + 1 + length if length else None])
        return out if length or d.eof else None
