"""Unreal pak version 9 (UE 4.25, frozen index) with synthetic paks; no game files.

Version 9 is version 8's per-file index with a 222-byte footer (the frozen-index
byte between the index SHA-1 and the five compression method names), or, with
that byte set, a frozen memory-image index. Guilty Gear Strive's pak is
version 9; before this it fell through the shader split as one 15.5 GB loose
file at 0% and its inline LSLG shaders were never read.
"""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'dm/gfx/tools'))
import uepak

METHODS = ['Zlib', 'Gzip', 'Oodle', 'LZ4', 'Zstd']


def lslg_record():
    """A minimal LSLG record of the layout uepak.lslg reads (pixel stage)."""
    code = bytes(range(64))
    ctl = bytearray(0x880)
    ctl[:4] = b'\x34\x12\x76\x98'
    struct.pack_into('<I', ctl, 0x704, len(code))
    return b'LSLGSP' + b'\0' * 10 + struct.pack('<I', len(code)) + code + struct.pack('<I', len(ctl)) + bytes(ctl)


def entry_head(off, size, raw, meth, blocks, flags=0, bsz=0):
    """The serialized FPakEntry repeated in front of a file's data (53 bytes + blocks)."""
    b = struct.pack('<qqqi', off, size, raw, meth) + bytes(20)
    if meth:
        b += struct.pack('<i', len(blocks)) + b''.join(struct.pack('<qq', s, e) for s, e in blocks)
    return b + struct.pack('<BI', flags, bsz)


def data_section(files):
    """files: [(name, raw bytes, method index)] → (data bytes, [(name, entry fields)]).
    Method 1 is one zlib block; method 0 is stored."""
    out, entries = bytearray(), []
    for name, raw, meth in files:
        stored = zlib.compress(raw) if meth == 1 else raw
        off = len(out)
        blocks = [(53 + 4 + 16, 53 + 4 + 16 + len(stored))] if meth else []
        head = entry_head(off, len(stored), len(raw), meth, blocks, bsz=len(raw) if meth else 0)
        out += head + stored
        entries.append((name, off, len(stored), len(raw), meth, blocks, len(raw) if meth else 0))
    return bytes(out), entries


def footer(version, ioff, isz, frozen=0, methods=METHODS):
    names = b''.join(m.encode().ljust(32, b'\0') for m in methods)
    b = bytes(16) + b'\0' + struct.pack('<IIQQ', uepak.PAK_MAGIC, version, ioff, isz) + bytes(20)
    if version == 9:
        b += bytes([frozen])
    return b + names


def fstr(s):
    b = s.encode() + b'\0'
    return struct.pack('<i', len(b)) + b


def legacy_pak(root, version=9, frozen=0):
    uexp = struct.pack('<i', len(zlib.compress(lslg_record()))) + zlib.compress(lslg_record())
    files = [('RED/Content/Mat.uexp', uexp, 0),
             ('Engine/GlobalShaderCache-GLSL_SWITCH.bin', lslg_record() * 3, 1)]
    data, entries = data_section(files)
    index = fstr('../../../') + struct.pack('<i', len(entries))
    for name, off, size, raw, meth, blocks, bsz in entries:
        index += fstr(name) + entry_head(off, size, raw, meth, blocks, bsz=bsz)
    path = root / 'pakchunk0-Switch.pak'
    path.write_bytes(data + index + footer(version, len(data), len(index), frozen))
    return path, files


class FrozenBuilder:
    """A frozen memory image: headers in place, their data appended after the root."""

    def __init__(self, root_size=88):
        self.b = bytearray(root_size)

    def alloc(self, data, align=8):
        while len(self.b) % align:
            self.b += b'\0'
        at = len(self.b)
        self.b += data
        return at

    def header(self, at, data, num, align=8):
        """A frozen string/array header at at pointing at data (appended now)."""
        data_at = self.alloc(data, align)
        struct.pack_into('<qii', self.b, at, ((data_at - at) << 1) | 1, num, num)

    def string(self, at, s):
        raw = (s + '\0').encode('utf-16-le')
        self.header(at, raw, len(s) + 1, align=2)

    def sparse(self, at, slots, stride):
        """A TSparseArray header at at; slots = [(live, slot bytes)] of stride each.
        The slot bytes may themselves hold headers pointing at appended data, so
        they are written by the caller into the returned data offset afterwards."""
        bits = 0
        for i, (live, _) in enumerate(slots):
            if live:
                bits |= 1 << i
        data_at = self.alloc(bytes(stride * len(slots)))
        struct.pack_into('<qii', self.b, at, ((data_at - at) << 1) | 1, len(slots), len(slots))
        self.header(at + 16, struct.pack('<I', bits), len(slots), align=4)
        struct.pack_into('<ii', self.b, at + 32, -1, 0)
        for i, (_, slot) in enumerate(slots):
            if slot:
                self.b[data_at + stride * i:data_at + stride * i + len(slot)] = slot
        return data_at


def frozen_pak(root):
    uexp = struct.pack('<i', len(zlib.compress(lslg_record()))) + zlib.compress(lslg_record())
    files = [('RED/Content/Mat.uexp', uexp, 0),
             ('Engine/GlobalShaderCache-GLSL_SWITCH.bin', lslg_record() * 3, 1)]
    data, entries = data_section(files)

    img = FrozenBuilder()
    img.string(0, '../../../')
    # Entries array header at 16; the entries themselves are appended by sparse-like alloc below.
    ent_at = img.alloc(bytes(80 * len(entries)))
    struct.pack_into('<qii', img.b, 16, ((ent_at - 16) << 1) | 1, len(entries), len(entries))
    for i, (name, off, size, raw, meth, blocks, bsz) in enumerate(entries):
        at = ent_at + 80 * i
        struct.pack_into('<qqq', img.b, at, off, size, raw)
        blk = b''.join(struct.pack('<qq', s, e) for s, e in blocks)
        img.header(at + 48, blk, len(blocks))
        struct.pack_into('<IiB', img.b, at + 64, bsz, meth, 0)
    # Directory index TMap at 32: three outer slots, the middle one dead.
    outer_at = img.sparse(32, [(True, None), (False, None), (True, None)], 80)
    for slot, item in enumerate([('RED/Content/', 'Mat.uexp', 0), None,
                                 ('Engine/', 'GlobalShaderCache-GLSL_SWITCH.bin', 1)]):
        if item is None:
            continue
        dn, fn, idx = item
        at = outer_at + 80 * slot
        img.string(at, dn)
        inner_at = img.sparse(at + 16, [(True, None)], 32)
        img.string(inner_at, fn)
        struct.pack_into('<i', img.b, inner_at + 16, idx)
    index = bytes(img.b)
    path = root / 'pakchunk0-Switch.pak'
    path.write_bytes(data + index + footer(9, len(data), len(index), frozen=1))
    return path, files


class PakV9Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def check_pak(self, path, files):
        self.assertTrue(uepak.inline_shaders(str(path)))
        pk = uepak.Pak(str(path))
        self.assertEqual(pk.version, 9)
        self.assertEqual(pk.mount, '../../../')
        self.assertEqual(sorted(pk.files), sorted(n for n, _, _ in files))
        for name, raw, meth in files:
            self.assertEqual(pk.read(name), raw, name)
            self.assertEqual(pk.entry(name)['method'], 'Zlib' if meth else '')
        # The inline shader record survives the round trip and parses as LSLG.
        uexp = pk.read('RED/Content/Mat.uexp')
        n = struct.unpack_from('<i', uexp)[0]
        rec = zlib.decompress(uexp[4:4 + n])
        self.assertEqual(uepak.lslg(rec)[0], 'SP')
        pk.f.close()
        diag = uepak.pak_diagnostic(str(path))
        self.assertIn('pak version 9', diag)
        self.assertIn('Zlib', diag)
        return diag

    def test_v9_legacy_index(self):
        path, files = legacy_pak(self.root, version=9, frozen=0)
        self.assertNotIn('frozen', self.check_pak(path, files))

    def test_v9_frozen_index(self):
        path, files = frozen_pak(self.root)
        self.assertIn('frozen', self.check_pak(path, files))

    def test_v8_legacy_index(self):
        path, files = legacy_pak(self.root, version=8)
        pk = uepak.Pak(str(path))
        self.assertEqual(pk.version, 8)
        self.assertEqual(pk.read(files[1][0]), files[1][1])
        pk.f.close()

    def test_unsupported_version_is_loud(self):
        path, _ = legacy_pak(self.root, version=10)
        with self.assertRaises(uepak.UnsupportedPak):
            uepak.inline_shaders(str(path))
        with self.assertRaises(uepak.UnsupportedPak):
            uepak.Pak(str(path))

    def test_v9_wrong_magic_place_is_loud(self):
        path, _ = legacy_pak(self.root, version=9)
        b = bytearray(path.read_bytes())
        # Move the magic one byte earlier (a version 11 footer shape): not version 9's place.
        b[-0xcd:-0xcd + 4] = b'\0' * 4
        struct.pack_into('<II', b, len(b) - 0xcc, uepak.PAK_MAGIC, 9)
        path.write_bytes(bytes(b))
        with self.assertRaises(uepak.UnsupportedPak):
            uepak.Pak(str(path))


if __name__ == '__main__':
    unittest.main()
