"""Pure-Python MPQ (v1-v4) reader for extracting Galaxy scripts from .SC2Map / .SC2Mod archives."""
from __future__ import annotations
import bz2
import os
import struct
import zlib
from typing import Optional


def _build_crypt_table() -> list[int]:
    table = [0] * 0x500
    seed = 0x00100001
    for i1 in range(0x100):
        idx = i1
        for _ in range(5):
            seed = (seed * 125 + 3) % 0x2AAAAB
            t1 = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            table[idx] = t1 | (seed & 0xFFFF)
            idx += 0x100
    return table


_CRYPT = _build_crypt_table()


def _mpq_hash(s: str, htype: int) -> int:
    s1, s2 = 0x7FED7FED, 0xEEEEEEEE
    for ch in s.upper().replace("/", "\\").encode("ascii", errors="replace"):
        s1 = (_CRYPT[(htype << 8) + ch] ^ ((s1 + s2) & 0xFFFFFFFF)) & 0xFFFFFFFF
        s2 = (ch + s1 + s2 + (s2 << 5) + 3) & 0xFFFFFFFF
    return s1


def _mpq_decrypt(buf: bytes, key: int) -> bytes:
    s2 = 0xEEEEEEEE
    out = bytearray(len(buf))
    for i in range(len(buf) // 4):
        s2 = (s2 + _CRYPT[0x400 + (key & 0xFF)]) & 0xFFFFFFFF
        val = (struct.unpack_from("<I", buf, i * 4)[0] ^ ((key + s2) & 0xFFFFFFFF)) & 0xFFFFFFFF
        key = ((((~key << 0x15) + 0x11111111) & 0xFFFFFFFF) | (key >> 0x0B)) & 0xFFFFFFFF
        s2 = (val + s2 + (s2 << 5) + 3) & 0xFFFFFFFF
        struct.pack_into("<I", out, i * 4, val)
    return bytes(out)


class MPQArchive:
    def __init__(self, path: str) -> None:
        self.path = path
        self._f = open(path, "rb")
        try:
            self._read_header()
        except BaseException:
            self._f.close()
            raise

    def _read_header(self):
        self._size = os.fstat(self._f.fileno()).st_size
        hdr = self._f.read(64)
        self._hdr_off = struct.unpack_from("<I", hdr, 8)[0] if hdr[:4] == b"MPQ\x1b" else 0
        self._f.seek(self._hdr_off)
        mpq = self._f.read(208)
        if mpq[:4] != b"MPQ\x1a":
            raise ValueError(f"Not a valid MPQ/SC2Map archive: {self.path}")
        _, hsz, asz, fmt, blk_shift, ht_off, bt_off, ht_cnt, bt_cnt = struct.unpack_from("<4sIIHHIIII", mpq, 0)
        self._hi_bt_off = struct.unpack_from("<Q", mpq, 32)[0] if fmt >= 1 else 0
        if fmt >= 1:
            ht_off_hi, bt_off_hi = struct.unpack_from("<HH", mpq, 40)
            ht_off |= ht_off_hi << 32
            bt_off |= bt_off_hi << 32
        self._sector_sz = 512 << blk_shift
        self._ht_cnt = ht_cnt
        if (self._hdr_off + ht_off + ht_cnt * 16 > self._size
                or self._hdr_off + bt_off + bt_cnt * 16 > self._size):
            raise ValueError("MPQ tables exceed archive size")
        self._f.seek(self._hdr_off + ht_off)
        self._ht_raw = _mpq_decrypt(self._f.read(ht_cnt * 16), _mpq_hash("(hash table)", 3))
        self._f.seek(self._hdr_off + bt_off)
        self._bt_raw = _mpq_decrypt(self._f.read(bt_cnt * 16), _mpq_hash("(block table)", 3))

    def close(self) -> None:
        self._f.close()

    def __enter__(self) -> "MPQArchive":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def read_file(self, filename: str, *, max_bytes: int | None = None) -> Optional[bytes]:
        h0 = _mpq_hash(filename, 0) & (self._ht_cnt - 1)
        ha = _mpq_hash(filename, 1)
        hb = _mpq_hash(filename, 2)
        bidx = None
        for i in range(self._ht_cnt):
            ea, eb, loc, bi = struct.unpack_from("<IIII", self._ht_raw, ((h0 + i) & (self._ht_cnt - 1)) * 16)
            if bi == 0xFFFFFFFF:
                break
            if ea == ha and eb == hb:
                bidx = bi
                break
        if bidx is None:
            return None
        foff, csz, fsz, flags = struct.unpack_from("<IIII", self._bt_raw, bidx * 16)
        if self._hi_bt_off:
            self._f.seek(self._hdr_off + self._hi_bt_off + bidx * 2)
            foff |= struct.unpack("<H", self._f.read(2))[0] << 32
        if self._hdr_off + foff + csz > self._size or (max_bytes is not None and fsz > max_bytes):
            raise ValueError(f"MPQ member exceeds size limit: {filename}")
        self._f.seek(self._hdr_off + foff)
        raw = self._f.read(csz)
        if flags & 0x00010000:  # encrypted
            base_name = filename.replace("/", "\\").split("\\")[-1]
            fkey = _mpq_hash(base_name, 3)
            if flags & 0x00020000:
                fkey = (fkey + foff) ^ fsz
            raw = _mpq_decrypt(raw, fkey)

        def decomp(buf: bytes, exp: int) -> bytes:
            if len(buf) == exp:
                return buf
            if not buf:
                raise ValueError(f"missing MPQ data: {filename}")
            ct = buf[0]
            if ct == 0x02:
                decoder = zlib.decompressobj()
            elif ct == 0x10:
                decoder = bz2.BZ2Decompressor()
            else:
                raise ValueError(f"Unsupported MPQ compression 0x{ct:02x}")
            data = decoder.decompress(buf[1:], max_length=exp + 1)
            if len(data) != exp or not decoder.eof:
                raise ValueError(f"MPQ decompressed size mismatch: {filename}")
            return data

        if not flags & (0x00000200 | 0x00000100):  # uncompressed, no sector offset table
            if len(raw) != fsz:
                raise ValueError(f"MPQ member size mismatch: {filename}")
            return raw
        if flags & 0x00000100:  # PKWARE implode
            raise ValueError(f"unsupported MPQ implode compression: {filename}")
        if flags & 0x01000000:  # single unit
            return decomp(raw, fsz)
        num_sec = (fsz + self._sector_sz - 1) // self._sector_sz
        if num_sec == 0:
            return b""
        offs = struct.unpack_from(f"<{num_sec + 1}I", raw, 0)
        out = bytearray()
        for i in range(num_sec):
            sec = raw[offs[i]:offs[i + 1]]
            exp = min(self._sector_sz, fsz - len(out))
            out.extend(decomp(sec, exp))
        return bytes(out)

    def list_files(self, *, max_bytes: int | None = None) -> list[str]:
        raw = self.read_file("(listfile)", max_bytes=max_bytes)
        if not raw:
            return []
        return [line.strip() for line in raw.decode("utf-8", errors="ignore").splitlines() if line.strip()]
