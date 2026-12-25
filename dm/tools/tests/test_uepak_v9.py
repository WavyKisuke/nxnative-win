"""Unreal pak version 9 (UE 4.25, frozen index) with synthetic paks; no game files.

Version 9 is version 8's per-file index with a 222-byte footer (the frozen-index
byte between the index SHA-1 and the five compression method names), or, with
that byte set, a frozen memory-image index. Guilty Gear Strive's pak is
version 9; before this it fell through the shader split as one 15.5 GB loose
file at 0% and its inline LSLG shaders were never read.
"""
import base64
import gzip
import hashlib
import os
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


def footer(version, ioff, isz, frozen=0, methods=METHODS, enc=0, guid=bytes(16)):
    names = b''.join(m.encode().ljust(32, b'\0') for m in methods)
    b = guid + bytes([enc]) + struct.pack('<IIQQ', uepak.PAK_MAGIC, version, ioff, isz) + bytes(20)
    if version == 9:
        b += bytes([frozen])
    return b + names


def fstr(s):
    b = s.encode() + b'\0'
    return struct.pack('<i', len(b)) + b


def fstr16(s):
    return struct.pack('<i', -(len(s) + 1)) + (s + '\0').encode('utf-16-le')


def legacy_pak(root, version=9, frozen=0, key=None, mount='../../../', mount_utf16=False, guid=bytes(16)):
    uexp = struct.pack('<i', len(zlib.compress(lslg_record()))) + zlib.compress(lslg_record())
    files = [('RED/Content/Mat.uexp', uexp, 0),
             ('Engine/GlobalShaderCache-GLSL_SWITCH.bin', lslg_record() * 3, 1)]
    data, entries = data_section(files)
    index = (fstr16(mount) if mount_utf16 else fstr(mount)) + struct.pack('<i', len(entries))
    for name, off, size, raw, meth, blocks, bsz in entries:
        index += fstr(name) + entry_head(off, size, raw, meth, blocks, bsz=bsz)
    path = root / 'pakchunk0-Switch.pak'
    if key is not None:   # AES-256 ECB encrypted index, padded to a block (uepak.read_at reads the padded size, Pak slices it back)
        index = uepak._aes_ecb(key, index + bytes(-len(index) % 16), encrypt=True)
    path.write_bytes(data + index + footer(version, len(data), len(index), frozen, enc=bool(key), guid=guid))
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


def frozen_pak(root, key=None):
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
    stored = uepak._aes_ecb(key, index + bytes(-len(index) % 16), encrypt=True) if key else index
    path.write_bytes(data + stored + footer(9, len(data), len(index), frozen=1, enc=bool(key)))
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

    def test_v9_encrypted_index_key_from_main(self):
        # Guilty Gear run #3: the v9 index is AES-encrypted; the key is embedded in main (uepak.find_key), never in the repo or a secret.
        key = bytes(range(32))   # 32 distinct bytes, as find_key requires of a candidate window
        for make in (lambda: legacy_pak(self.root, version=9, key=key), lambda: frozen_pak(self.root, key=key)):
            path, files = make()
            with self.assertRaisesRegex(ValueError, 'index is encrypted and no key'):
                uepak.Pak(str(path))
            with self.assertRaisesRegex(ValueError, 'no candidate key decrypts it'):
                uepak.open_pak(str(path), [('main', bytes(4096), 0, 4096)])
            img = bytearray(4096); img[1024:1056] = key   # 4-aligned, in the read-only/data range given
            pk, source = uepak.open_pak(str(path), [('main', bytes(img), 0, len(img))])
            self.assertIn('AES key found in main', source)
            self.assertNotIn(key.hex(), source)
            self.assertEqual(sorted(pk.files), sorted(n for n, _, _ in files))
            self.assertEqual(pk.read(files[0][0]), files[0][1])
            pk.f.close()
            self.assertIn('index encrypted', uepak.pak_diagnostic(str(path)))

    def test_shader_split_jobs_carry_the_key(self):
        sys.path.insert(0, str(REPO / 'dm/tools'))
        os.environ.setdefault('DM_GAME', '0100AB401F136000')
        import shader_split
        key = bytes(range(32, 64))
        path, files = legacy_pak(self.root, version=9, key=key)
        # ue_legacy_jobs takes main NSO paths; a synthetic NSO is out of scope here, so stub the image load it uses.
        orig = uepak.nso_image
        img = bytearray(4096); img[2048:2080] = key
        uepak.nso_image = lambda main: (bytes(img), 0, len(img))
        try:
            jobs, taken = shader_split.ue_legacy_jobs([(str(path), 'RED/Content/Paks/pakchunk0-Switch.pak')], mains=['ExeFS/main'])
        finally:
            uepak.nso_image = orig
        self.assertIn(str(path), taken)
        self.assertTrue(jobs)
        self.assertTrue(all(j[2][0] == shader_split.UE_LEGACY and j[2][2] == key for j in jobs))
        seen = []
        orig_inline = shader_split.ue_inline_shaders
        shader_split.ue_inline_shaders = lambda d, label, out: seen.append((label, d))
        try:
            for j in jobs: shader_split.ue_legacy_shaders(str(path), 'RED/Content/Paks/pakchunk0-Switch.pak', j[2][1], [], j[2][2])
        finally:
            shader_split.ue_inline_shaders = orig_inline
        self.assertEqual(sorted(label.rsplit('#', 1)[1] for label, _ in seen), sorted(n for n, _, _ in files))   # every file read through the encrypted index



def adrp(rd, pc, target):
    imm = ((target & ~0xFFF) - (pc & ~0xFFF)) >> 12
    return 0x90000000 | ((imm & 3) << 29) | (((imm >> 2) & 0x7FFFF) << 5) | rd


def ldr_q(rt, rn, off):
    return 0x3DC00000 | ((off // 16) << 10) | (rn << 5) | rt


def str_q(rt, rn, off):
    return 0x3D800000 | ((off // 16) << 10) | (rn << 5) | rt


def stp_q(rt, rt2, rn, off=0):
    return 0xAD000000 | (((off // 16) & 0x7F) << 15) | (rt2 << 10) | (rn << 5) | rt


def ldr_x(rt, rn, off):
    return 0xF9400000 | ((off // 8) << 10) | (rn << 5) | rt


def stp_x(rt, rt2, rn, off=0):
    return 0xA9000000 | (((off // 8) & 0x7F) << 15) | (rt2 << 10) | (rn << 5) | rt


def module_image(code, ro):
    """(image, lo, hi): 0x1000 bytes of text holding code, then read-only/data holding ro at 0x1000."""
    img = bytearray(0x1000 + len(ro))
    for i, ins in enumerate(code):
        struct.pack_into('<I', img, 4 * i, ins)
    img[0x1000:] = ro
    return bytes(img), 0x1000, len(img)


def nso_file(path, text, ro, data):
    """A minimal uncompressed NSO0 with three 0x1000 segments, as dm/tools/nso.py loads."""
    segs = [text.ljust(0x1000, b'\0')[:0x1000], ro.ljust(0x1000, b'\0')[:0x1000], data.ljust(0x1000, b'\0')[:0x1000]]
    head = bytearray(0x100)
    head[:4] = b'NSO0'
    for i, seg in enumerate(segs):
        struct.pack_into('<III', head, 0x10 + 0x10 * i, 0x100 + 0x1000 * i, 0x1000 * i, len(seg))
        struct.pack_into('<I', head, 0x60 + 4 * i, len(seg))
    Path(path).write_bytes(bytes(head) + b''.join(segs))


class EncryptedKeyForms(unittest.TestCase):
    """Run #4: main was given and no contiguous window decrypted the index, so the key's other embedded forms are searched."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_aes_provider_self_test(self):
        self.assertTrue(uepak.aes_provider())

    def test_aes_backend_is_platform_gated(self):
        # Run #11 (Linux): the provider probe tried libSystem.B.dylib first, the driver's Linux shim answered
        # with its Windows CNG CCCrypt, and the self-test died on ctypes.WinDLL. Selection is by platform now:
        # Linux never probes CommonCrypto, so no shim can hijack it away from OpenSSL.
        self.assertEqual(uepak._aes_backend('linux'), 'openssl')
        self.assertEqual(uepak._aes_backend('darwin'), 'commoncrypto')
        self.assertEqual(uepak._aes_backend('win32'), 'cng-shim')
        if sys.platform.startswith('linux'):
            self.assertIn(uepak.aes_provider(), ('OpenSSL libcrypto', 'cryptography package'))

    def test_aes_provider_under_linux_shim_has_no_windll(self):
        # The exact run #11 shape: NXW_LINUX shim on PYTHONPATH, encrypted-pak AES self-test. It must reach
        # OpenSSL (or cryptography), never ctypes.WinDLL. Skipped off Linux, where the shim is not loaded so.
        if not sys.platform.startswith('linux'):
            self.skipTest('Linux shim shape')
        import subprocess
        env = dict(os.environ, NXW_LINUX='1',
                   PYTHONPATH=os.pathsep.join([str(REPO / 'win/pyshim'), str(REPO / 'dm/gfx/tools'), str(REPO / 'dm/tools')]))
        code = ('import ctypes\n'
                'assert not hasattr(ctypes, "WinDLL")\n'
                'import uepak\n'
                'print(uepak.aes_provider())\n')
        r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(r.stdout.strip(), ('OpenSSL libcrypto', 'cryptography package'))
        self.assertNotIn('WinDLL', r.stderr)

    def test_split_q_literals(self):
        key = bytes(range(32, 64))
        ro = bytearray(0x1000); ro[0x200:0x210] = key[:16]; ro[0x800:0x810] = key[16:]
        code = [adrp(8, 0, 0x1200), ldr_q(0, 8, 0x200), adrp(9, 8, 0x1800), ldr_q(1, 9, 0x800), stp_q(0, 1, 0), 0xD65F03C0]
        img, lo, hi = module_image(code, bytes(ro))
        self.assertNotIn(key, img)   # no contiguous window holds it: run #4's shape
        for make in (lambda: legacy_pak(self.root, version=9, key=key), lambda: frozen_pak(self.root, key=key)):
            path, files = make()
            pk, source = uepak.open_pak(str(path), [('main', img, lo, hi)])
            self.assertIn('code literals', source)
            self.assertNotIn(key.hex(), source)
            self.assertEqual(sorted(pk.files), sorted(n for n, _, _ in files))
            pk.f.close()

    def test_separate_q_stores_through_alias(self):
        key = bytes(range(64, 96))
        ro = bytearray(0x1000); ro[0x100:0x110] = key[16:]; ro[0x300:0x310] = key[:16]
        mov_x19_x0 = 0xAA0003E0 | 19
        code = [mov_x19_x0, adrp(8, 4, 0x1100), ldr_q(0, 8, 0x100), str_q(0, 19, 16),
                adrp(8, 16, 0x1300), ldr_q(0, 8, 0x300), str_q(0, 19, 0), 0xD65F03C0]
        img, lo, hi = module_image(code, bytes(ro))
        path, _ = legacy_pak(self.root, version=9, key=key)
        pk, source = uepak.open_pak(str(path), [('main', img, lo, hi)])
        self.assertIn('code literals', source)
        pk.f.close()

    def test_split_x_literals(self):
        key = bytes(range(96, 128))
        ro = bytearray(0x1000)
        for i in range(4):
            ro[0x100 + 0x100 * i:0x108 + 0x100 * i] = key[8 * i:8 * i + 8]
        code = []
        for i in range(4):
            code += [adrp(8 + i, 8 * i, 0x1100 + 0x100 * i), ldr_x(12 + i, 8 + i, 0x100 + 0x100 * i)]
        code += [stp_x(12, 13, 0, 0), stp_x(14, 15, 0, 16), 0xD65F03C0]
        img, lo, hi = module_image(code, bytes(ro))
        path, _ = legacy_pak(self.root, version=9, key=key)
        pk, source = uepak.open_pak(str(path), [('main', img, lo, hi)])
        self.assertIn('code literals', source)
        pk.f.close()

    def test_encoded_copies(self):
        key = bytes(range(128, 160))
        for encoded in (base64.b64encode(key), key.hex().encode(), key.hex().encode('utf-16-le'),
                        base64.b64encode(key).decode().encode('utf-16-le')):
            ro = bytearray(0x1000); ro[0x200:0x200 + len(encoded)] = encoded
            img, lo, hi = module_image([0xD65F03C0], bytes(ro))
            self.assertNotIn(key, img)
            path, _ = legacy_pak(self.root, version=9, key=key)
            pk, source = uepak.open_pak(str(path), [('main', img, lo, hi)])
            self.assertIn('encoded copy', source)
            self.assertNotIn(key.hex(), source)
            pk.f.close()

    def test_custom_and_utf16_mount(self):
        key = bytes(range(160, 192))
        img = bytearray(4096); img[1024:1056] = key
        for kw in ({'mount': 'Game/Content/'}, {'mount': '../../../', 'mount_utf16': True}):
            path, files = legacy_pak(self.root, version=9, key=key, **kw)
            pk, source = uepak.open_pak(str(path), [('main', bytes(img), 0, len(img))])
            self.assertIn('contiguous window', source)
            self.assertEqual(sorted(pk.files), sorted(n for n, _, _ in files))
            pk.f.close()

    def test_nonzero_guid_diagnostic(self):
        path, _ = legacy_pak(self.root, version=9, key=bytes(range(32)), guid=bytes(range(1, 17)))
        self.assertIn('key GUID nonzero', uepak.pak_diagnostic(str(path)))

    def test_sibling_module_key(self):
        key = bytes(range(192, 224))
        exefs = self.root / 'ExeFS'; exefs.mkdir()
        nso_file(exefs / 'main', b'', b'', b'')
        ro = bytearray(0x1000); ro[0x200:0x220] = key
        nso_file(exefs / 'subsdk0', b'', bytes(ro), b'')
        nso_file(exefs / 'sdk', b'', b'', b'')
        path, files = legacy_pak(self.root, version=9, key=key)
        pk, source = uepak.open_pak(str(path), [str(exefs / 'main')])
        self.assertIn('AES key found in subsdk0', source)
        self.assertEqual(sorted(pk.files), sorted(n for n, _, _ in files))
        pk.f.close()

    def test_failure_diagnostic_is_decisive_and_key_free(self):
        key = bytes(range(224, 256))
        path, _ = legacy_pak(self.root, version=9, key=key)
        with self.assertRaises(ValueError) as cm:
            uepak.open_pak(str(path), [('main', bytes(8192), 4096, 8192)])
        msg = str(cm.exception)
        for want in ('pak version 9', 'index encrypted', 'key GUID zero', 'Zlib', 'AES provider', 'self-test ok',
                     'main image 8192 bytes', 'code literals 0', 'windows 0', 'encoded 0'):
            self.assertIn(want, msg)
        self.assertNotIn(key.hex(), msg)

class MethodDispatchTests(unittest.TestCase):
    """Compression method dispatch is case-insensitive: Guilty Gear Strive's footer spells it lowercase 'zstd', and a case-sensitive dispatch fed those blocks to the
    game's Oodle decoder (run #6: 51 files unreadable, zero shaders). Unknown methods are refused by name, never handed to that decoder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def pak(self, methods, files):
        """files: [(name, raw bytes, stored bytes, method index)] → an open Pak (version 9, legacy index, the given footer method names)"""
        out, entries = bytearray(), []
        for name, raw, stored, meth in files:
            off = len(out)
            blocks = [(53 + 4 + 16, 53 + 4 + 16 + len(stored))] if meth else []
            out += entry_head(off, len(stored), len(raw), meth, blocks, bsz=len(raw) if meth else 0) + stored
            entries.append((name, off, len(stored), len(raw), meth, blocks, len(raw) if meth else 0))
        index = fstr('../../../') + struct.pack('<i', len(entries))
        for name, off, size, raw, meth, blocks, bsz in entries:
            index += fstr(name) + entry_head(off, size, raw, meth, blocks, bsz=bsz)
        path = self.root / 'pakchunk0-Switch.pak'
        path.write_bytes(bytes(out) + index + footer(9, len(out), len(index), methods=(methods + [''] * 5)[:5]))
        return uepak.Pak(str(path))

    def test_lowercase_zstd_decodes_in_process(self):
        try:
            from compression import zstd
        except ImportError:
            try:
                from backports import zstd
            except ImportError:
                self.skipTest('no zstd module (pip install backports.zstd before Python 3.14)')
        raw = lslg_record() * 3
        for spelling in ('zstd', 'Zstd', 'ZStandard'):
            pk = self.pak([spelling], [('RED/Content/Mat.uexp', raw, zstd.compress(raw), 1)])
            calls = []
            self.assertEqual(pk.read('RED/Content/Mat.uexp', decode=lambda b, k: calls.append(b)), raw, spelling)
            self.assertEqual(calls, [], spelling)   # the game decoder host is never started for a zstd-only pak
            self.assertEqual(pk.entry('RED/Content/Mat.uexp')['method'], spelling)   # logged as written
            pk.f.close()

    def test_mixed_case_builtin_methods(self):
        import lz4.block
        raw = bytes(range(256)) * 4
        pk = self.pak(['ZLIB', 'gZip', 'lz4', 'Oodle', 'Brotli'],
                      [('a.uexp', raw, zlib.compress(raw), 1),
                       ('b.uexp', raw, gzip.compress(raw), 2),
                       ('c.uexp', raw, lz4.block.compress(raw, store_size=False), 3)])
        for name in ('a.uexp', 'b.uexp', 'c.uexp'):
            self.assertEqual(pk.read(name), raw, name)
        pk.f.close()

    def test_unknown_method_refused_by_name(self):
        raw = b'x' * 100
        pk = self.pak(['Brotli'], [('a.uexp', raw, raw, 1)])
        with self.assertRaises(ValueError) as cm:
            pk.read('a.uexp', decode=lambda b, k: b)   # even with a decoder given: no silent fallthrough
        self.assertIn("'Brotli'", str(cm.exception))
        self.assertIn('not read', str(cm.exception))
        pk.f.close()

    def test_decoder_methods_route_to_the_game_decoder(self):
        raw = b'y' * 100
        for spelling in ('Oodle', 'oodle', 'LZ5', 'Custom'):
            pk = self.pak([spelling], [('a.uexp', raw, raw, 1)])
            seen = []
            self.assertEqual(pk.read('a.uexp', decode=lambda b, k: seen.append((b, k)) or b), raw, spelling)
            self.assertEqual(seen, [(raw, len(raw))], spelling)
            with self.assertRaises(ValueError) as cm:
                pk.read('a.uexp')
            self.assertIn("game's own decoder", str(cm.exception), spelling)
            pk.f.close()

if __name__ == '__main__':
    unittest.main()
