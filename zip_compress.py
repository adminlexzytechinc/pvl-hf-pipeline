"""
Write a normal, compressed ZIP using every CPU core (2026-12-24).

A .7z, .rar or single .pac used to be stored with no compression at all: a
9.6 GB .7z became a 12.8 GB zip on Hugging Face, and every visitor downloaded
the extra 3 GB. ZIPs already keep their size (zip_passthrough.py); this is for
everything that has to be written afresh.

Each file is cut into blocks that are compressed side by side and joined into
one ordinary deflate stream (the way pigz does it), so any zip program opens
the result. zlib releases Python's lock, so threads really run in parallel.
A file that does not get smaller (already compressed) is stored as it is.
Memory stays at a few blocks per core whatever the file size.
"""

import collections
import os
import struct
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor

import zip_passthrough

BLOCK = 4 * 1024 * 1024
WINDOW = 32 * 1024          # how far back deflate may refer
LEVEL = 1                   # level 6 saved 1% more on real firmware, for 35% more time
SAMPLES = 8                 # blocks tried before deciding to compress a big file
MIN_SAVING = 0.03           # below this a file is stored
U32 = 0xFFFFFFFF


def _deflate(block, before, last):
    c = zlib.compressobj(LEVEL, zlib.DEFLATED, -15, 8, zlib.Z_DEFAULT_STRATEGY, before) \
        if before else zlib.compressobj(LEVEL, zlib.DEFLATED, -15, 8)
    # A sync flush ends on a byte boundary, so the blocks can simply be joined.
    return c.compress(block) + c.flush(zlib.Z_FINISH if last else zlib.Z_SYNC_FLUSH)


def _worth_compressing(fh, size, pool):
    if size == 0:
        return False
    if size <= BLOCK * SAMPLES:
        spots = range(0, size, BLOCK)
    else:
        spots = [int(i * (size - BLOCK) / (SAMPLES - 1)) for i in range(SAMPLES)]
    blocks = []
    for at in spots:
        fh.seek(at)
        blocks.append(fh.read(BLOCK))
    fh.seek(0)
    out = sum(pool.map(lambda b: len(_deflate(b, b"", True)), blocks))
    return out < sum(map(len, blocks)) * (1 - MIN_SAVING)


class CompressedZip:
    """with CompressedZip(path) as z: z.add_file(disk_path, name); z.add_bytes(name, data)"""

    def __init__(self, path, workers=None):
        self.workers = workers or os.cpu_count() or 2
        self.fh = open(path, "wb")
        self.raw = zip_passthrough._RawZipWriter(self.fh)
        self.pool = ThreadPoolExecutor(self.workers)

    def __enter__(self):
        return self

    def __exit__(self, kind, value, tb):
        self.pool.shutdown(wait=True, cancel_futures=True)
        try:
            if kind is None:
                self.raw.close()
        finally:
            self.fh.close()

    def add_bytes(self, name, data):
        self.raw.add_stored(name, data, time.localtime()[:6])

    def add_file(self, path, name):
        size = os.path.getsize(path)
        when = time.localtime(os.path.getmtime(path))[:6]
        with open(path, "rb") as src:
            method = zipfile.ZIP_DEFLATED if _worth_compressing(src, size, self.pool) else zipfile.ZIP_STORED
            name_b, flags = self.raw._name(name)
            # The sizes are known only at the end, so the header is written
            # twice. A file near 4 GB gets the large form both times, so that
            # the second one has exactly the length of the first.
            big = size >= U32 - (64 << 20)
            start = self.fh.tell()
            self._header(name_b, flags, method, when, 0, 0, 0, big)
            data_at = self.fh.tell()
            crc, read = self._copy(src, method)
            end = self.fh.tell()
        if read != size:
            raise OSError("%s changed while it was being packed (%d of %d bytes)" % (name, read, size))
        self.fh.seek(start)
        self._header(name_b, flags, method, when, crc, end - data_at, size, big)
        if self.fh.tell() != data_at:
            raise RuntimeError("zip header length changed for %s" % name)
        self.fh.seek(end)
        self.raw._record(name_b, flags, method, when, crc, end - data_at, size, start, 0o100644 << 16)

    def _header(self, name_b, flags, method, when, crc, csize, usize, big):
        extra = struct.pack("<HHQQ", 1, 16, usize, csize) if big else b""
        t, d = zip_passthrough._dos(when)
        self.fh.write(struct.pack("<IHHHHHIIIHH", 0x04034B50, 45 if big else 20, flags, method, t, d, crc,
                                  U32 if big else csize, U32 if big else usize, len(name_b), len(extra)))
        self.fh.write(name_b)
        self.fh.write(extra)

    def _copy(self, src, method):
        crc = read = 0
        if method == zipfile.ZIP_STORED:
            while True:
                block = src.read(BLOCK)
                if not block:
                    return crc & U32, read
                crc = zlib.crc32(block, crc)
                read += len(block)
                self.fh.write(block)
        waiting = collections.deque()
        before, block = b"", src.read(BLOCK)
        while block:
            following = src.read(BLOCK)
            crc = zlib.crc32(block, crc)
            read += len(block)
            waiting.append(self.pool.submit(_deflate, block, before, not following))
            before, block = block[-WINDOW:], following
            while len(waiting) > self.workers * 2:
                self.fh.write(waiting.popleft().result())
        while waiting:
            self.fh.write(waiting.popleft().result())
        return crc & U32, read
