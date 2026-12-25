#!/usr/bin/env python3
# Unreal Engine game files for the shader tools: pak files (version 11, UE 4.26 and later; Octopath Traveler 0 is UE5), shader code archives (.ushaderbytecode version 2) and the job files the Mac host decodes Oodle with
# (DM_OODLE_JOB, dm/host/hle_oodle.c). Octopath Traveler 0 keeps everything in one pak, Octopath_Traveler0/Content/Paks/pakchunk0-Switch.pak (1.5 GB, 159,757 files): its index is AES-256 encrypted,
# its files are stored or Oodle-compressed in blocks. Its two shader code archives are stored, but every shader inside is Oodle-compressed (Mermaid, block header 8C 0A), which no decoder in this
# repository can undo, so the game's own OodleLZ_Decompress decodes them in the Mac host (the NSP script's decode_ue_shaders, for any game with Unreal paks).
# Unreal Engine 4.27 (DRAGON QUEST VII Reimagined) keeps its packages in IoStore containers (.utoc / .ucas) and the rest in pakchunk0-Switch.pak (3,972 files, index not encrypted), among them
#   two stored shader code archives (ShaderArchive-Global-SF_GLSL_SWITCH, 1,764 shaders, and ShaderArchive-DOLL_Chunk0-SF_GLSL_SWITCH, 63,185): every shader in them is an LZ4 block, the
#   engine's default shader compression since 4.26, decoded here (lz4_shaders) without the host.
# Unreal Engine 5.6 (FINAL FANTASY RESONANCE) has no shader code archive in its pak (FFRS-Switch.pak holds configs only): the cooker converted both libraries into its IoStore container
#   (FFRS-Switch.utoc / .ucas, Oodle in 64 KB blocks, not encrypted) as one ShaderCodeLibrary chunk each (the tables) and one ShaderCode chunk per group of shaders, every group Oodle-compressed
#   on its own (Toc, io_archive). Both layers need the game's decoder, which runs in the Mac host's tool mode (OodleHost); the libraries come out as version 2 archives with every shader decoded.
# The AES key is in main (Unreal embeds it through UE_REGISTER_ENCRYPTION_KEY): the 32-byte window of main's read-only or data segment that decrypts the index start to its mount point
#   ("../../../"; Octopath Traveler 0: one window of 116,287 tried), or the two 16-byte literals clang split that array into and the callback loads and stores together (code_keys), or an
#   encoded copy (base64/hex) in read-only/data. If main yields none, the other ExeFS modules beside it are searched the same way. It is only kept in memory, never printed or written.
# Pak footer (version 11, the last 0xdd bytes): encryption key GUID (16), encrypted index flag (u8), magic 0x5A6F12E1, version (u32), index offset (u64), index size (u64), index SHA-1 (20),
#   5 compression method names (32 bytes each).
# Index: mount point (FString), entry count (i32), path hash seed (u64), path hash index (i32 flag, then u64 offset, u64 size, SHA-1), full directory index (the same, encrypted like the index),
#   encoded entries (i32 size + bytes), the count of unencoded entries (0 here). Directory index: i32 count, then per directory its name (FString) and its files (i32 count, then name + i32 offset into
#   the encoded entries). FString: i32 length with the NUL, UTF-8; a negative length is UTF-16.
# Encoded entry: u32 bits (0-5 compression block size >> 11, 0x3f = a u32 follows; 6-21 block count; 22 encrypted; 23-28 compression method, 1-based; 29 stored size fits 32 bits; 30 raw size fits
#   32 bits; 31 offset fits 32 bits), then offset, raw size, stored size (compressed entries only) and, for several blocks or an encrypted one, each block's u32 stored size. The data starts after
#   the FPakEntry the pak repeats in front of it (53 bytes, + 4 + 16 per block when compressed); blocks follow each other, 16-aligned when encrypted.
# Older paks (version 4, UE 4.18: DRAGON QUEST XI S, pakchunk0-Switch.pak 6.6 GB / 264,844 files and pakchunk1-Switch.pak 7.2 GB / 147,824 files, the update's *_0_P.pak beside them) keep the
#   legacy layout. Footer (the last 0x2d bytes): encrypted index flag (u8), magic, version, index offset, index size, SHA-1. Index: mount point, entry count, then per file its name (relative to the
#   mount point) and its FPakEntry: offset, stored size, raw size (i64 each), compression flags (i32), SHA-1 (20), for a compressed file the block count (i32) and each block's start and end
#   (i64, from the file start before version 5, from the entry after), the encrypted flag (u8) and the compression block size (u32). The FPakEntry is repeated in front of the data.
#   The compression flags are no names: 1 zlib, 2 gzip, 4 custom; DRAGON QUEST XI S's engine uses 3, which is LZ5 2.0 (main exports LZ5_*; every block starts with its level, 0x2d = 45), and only the
#   game's own decoder reads it (hle_oodle.c, through a decode function given to Pak.read).
# Version 9 (UE 4.25, PakFile_Version_FrozenIndex: Guilty Gear Strive, RED/Content/Paks/pakchunk0-Switch.pak, 408,330 files) is version 8's per-file index with a 222-byte footer: key GUID,
#   encrypted flag, magic 0xcd from the end, version, index offset/size, SHA-1, the frozen-index flag (one byte), then five 32-byte compression method names. With the flag clear the index is
#   version 8's (mount point, count, per file a name and an FPakEntry whose compression method is an i32 index into the names); with it set the index is a frozen memory image
#   (FPakFile::FFrozenIndex: mount point, the entries and a directory map, all FMemoryImageString / TMemoryImageArray / TMap with frozen pointers, frozen_index below).
#   Version 8 (UE 4.22-4.23) is the same without the frozen byte (221-byte footer, magic 0xcc; the first 4.22 paks have four names, a 189-byte footer, magic 0xac, and a u8 method index).
# Unreal Engine 4.27 with bShareMaterialShaderCode off (OCTOPATH TRAVELER II: Majesty/Content/Paks/Majesty-Switch.pak, version 11, 3.3 GB / 376,601 files, index not encrypted, Zlib blocks)
#   has no shader code archive at all: each material keeps its shaders in its own cooked package (.uexp) and the engine's global shaders are in Engine/GlobalShaderCache-SF_GLSL_SWITCH.bin,
#   every shader an LSLG record stored without compression, as in a legacy pak (inline_shaders; shader_split.py ue_legacy_jobs reads them). Zlib and LZ4 blocks are decoded here (Pak.read).
# Shader code archive (version 2): shader map hashes (20 bytes each), shader hashes (20 each), shader map entries {u32 first index, u32 shader count, u32 first preload, u32 preload count}, shader
#   entries {u64 offset, u32 size, u32 raw size, u8 frequency} (17 bytes, packed), preload entries (16 each), shader indices (u32): each array is a u32 count and its elements; the code follows,
#   offsets relative to its start. A shader whose size differs from its raw size is compressed.
# Usage: uepak.py list <pak> <main NSO> <out tsv>                       every file in the pak: path, raw size, stored size, compression, encrypted, blocks
#        uepak.py job <RomFS> <main NSO> <work dir> [<Mac host> <rewritten modules>]   the shader code archives of every pak, and an Oodle job of their Oodle-compressed shaders (LZ4 ones
#                                                                       decoded at once); IoStore shader libraries (UE 5.6) decoded at once through the game's Oodle in the host (OodleHost)
#        uepak.py finish <work dir> <out dir>                           after the host has run the job: the archives with every shader decoded
import base64, ctypes, json, os, re, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../tools'))
from romfs import os, open

PAK_MAGIC, ARCHIVE_VERSION = 0x5A6F12E1, 2
JOB_MAGIC, OUT_MAGIC = 0x4a4f4d44, 0x524f4d44   # "DMOJ", "DMOR" (hle_oodle.c)
FREQ = {0: 'vs', 1: 'hs', 2: 'ds', 3: 'ps', 4: 'gs', 5: 'cs'}   # EShaderFrequency (the archive's frequency census: 0 vertex, 3 pixel, 5 compute)

_cc = _evp = _cryptography = None
_aes_provider_name = None
_aes_checked = False
def _aes_backend(platform=None):
    """Which AES provider a platform uses: CommonCrypto on macOS, the Windows driver's CNG shim (which answers to
    CommonCrypto's name) on Windows, OpenSSL libcrypto everywhere else (Linux). Gated on the platform, never on
    whether libSystem.B.dylib loads: the driver's shim is also active on Linux (NXW_LINUX, for the subprocess
    mappings), and a libSystem probe there used to succeed against the shim's CNG CCCrypt, which then died on
    ctypes.WinDLL -- a name Linux ctypes does not have (Guilty Gear universal run #11)"""
    platform = sys.platform if platform is None else platform
    if platform == 'darwin': return 'commoncrypto'
    if platform == 'win32': return 'cng-shim'
    return 'openssl'
def _aes_ecb(key, data, encrypt=False):
    """AES-256 ECB through the platform provider (_aes_backend): CommonCrypto (Mac), CNG through the shim
    (Windows), OpenSSL libcrypto (Linux, with the cryptography package as a fallback): no package needed"""
    global _cc, _evp, _cryptography, _aes_provider_name
    if len(data) % 16: raise ValueError('AES ECB data is not a whole number of blocks')
    if _cc is None and _evp is None and _cryptography is None:
        backend = _aes_backend()
        if backend in ('commoncrypto', 'cng-shim'):
            try:
                _cc = ctypes.CDLL('/usr/lib/libSystem.B.dylib').CCCrypt
            except (OSError, AttributeError) as e:
                raise ValueError(f'no AES provider: CommonCrypto is not loadable on {sys.platform} ({e})') from None
            _cc.restype = ctypes.c_int32
            _cc.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
            _aes_provider_name = 'Windows CNG through the CommonCrypto shim' if backend == 'cng-shim' else 'CommonCrypto'
        else:
            for name in ('libcrypto.so.3', 'libcrypto.so.1.1', 'libcrypto.so'):
                try: _evp = ctypes.CDLL(name); break
                except OSError: pass
            if _evp is not None:
                _aes_provider_name = 'OpenSSL libcrypto'
                _evp.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
                _evp.EVP_aes_256_ecb.restype = ctypes.c_void_p
                _evp.EVP_CipherInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
                _evp.EVP_CIPHER_CTX_set_padding.argtypes = [ctypes.c_void_p, ctypes.c_int]
                _evp.EVP_CipherUpdate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
                _evp.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
            else:
                try:
                    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                except ImportError:
                    raise ValueError('no AES provider: neither OpenSSL libcrypto nor the cryptography package is loadable') from None
                _cryptography = (Cipher, algorithms, modes)
                _aes_provider_name = 'cryptography package'
    if _cryptography is not None:
        Cipher, algorithms, modes = _cryptography
        ctx = Cipher(algorithms.AES(key), modes.ECB())
        op = ctx.encryptor() if encrypt else ctx.decryptor()
        return op.update(data) + op.finalize()
    if _cc is not None:
        out = ctypes.create_string_buffer(len(data)); moved = ctypes.c_size_t()
        status = _cc(0 if encrypt else 1, 0, 2, key, len(key), None, data, len(data), out, len(data), ctypes.byref(moved))   # AES, ECB, no padding
        if status: raise ValueError(f'CCCrypt failed with status {status}')
        if moved.value != len(data): raise ValueError(f'CCCrypt moved {moved.value} of {len(data)} bytes')
        return out.raw[:moved.value]
    ctx = _evp.EVP_CIPHER_CTX_new(); out = ctypes.create_string_buffer(len(data) + 16); n = ctypes.c_int()
    try:
        ok = _evp.EVP_CipherInit_ex(ctx, _evp.EVP_aes_256_ecb(), None, key, None, 1 if encrypt else 0)
        ok = ok and _evp.EVP_CIPHER_CTX_set_padding(ctx, 0)
        ok = ok and _evp.EVP_CipherUpdate(ctx, out, ctypes.byref(n), data, len(data))
        if not ok: raise ValueError('OpenSSL EVP AES-256 ECB failed')
        return out.raw[:n.value]
    finally: _evp.EVP_CIPHER_CTX_free(ctx)

def aes_decrypt(key, data): return _aes_ecb(key, data)

def aes_provider():
    """The AES provider's name, after a known-vector self-test (FIPS-197 AES-256): a broken provider -- the Windows CNG shim, a misrouted Linux shim -- must fail as itself, not as 'no window of main decrypts it'"""
    global _aes_checked
    if not _aes_checked:
        key, plain = bytes(range(32)), bytes.fromhex('00112233445566778899aabbccddeeff')
        cipher = bytes.fromhex('8ea2b7ca516745bfeafc49904b496089')
        try:
            ok = _aes_ecb(key, plain, encrypt=True) == cipher and aes_decrypt(key, cipher) == plain
        except Exception as e:
            raise ValueError(f'AES provider self-test failed ({_aes_provider_name or "unloaded"}): {e}') from None
        if not ok: raise ValueError(f'AES provider self-test failed ({_aes_provider_name or "unloaded"}): known AES-256 vector does not round-trip')
        _aes_checked = True
    return _aes_provider_name or 'unknown AES provider'

_M, _K0, _K1, _K2 = (1 << 64) - 1, 0xc3a5c85c97cb3127, 0xb492b66fbe98f273, 0x9ae16a3b2f90404f
def _rot(v, s): return ((v >> s) | (v << (64 - s))) & _M if s else v
def _f64(s, i): return struct.unpack_from('<Q', s, i)[0]
def _bswap(v): return int.from_bytes((v & _M).to_bytes(8, 'little'), 'big')
def _h16(u, v, mul=0x9ddfea08eb382d69):
    a = ((u ^ v) * mul) & _M; a ^= a >> 47
    b = ((v ^ a) * mul) & _M; b ^= b >> 47
    return (b * mul) & _M
def _weak(s, i, a, b):
    w, x, y, z = _f64(s, i), _f64(s, i + 8), _f64(s, i + 16), _f64(s, i + 24)
    a = (a + w) & _M; b = _rot((b + a + z) & _M, 21); c = a
    a = (a + x + y) & _M; b = (b + _rot(a, 44)) & _M
    return ((a + z) & _M, (b + c) & _M)
def city64(s):
    """CityHash64 (Google's CityHash 1.1, the one Unreal's Core links; checked against python-cityhash 0.4.10 on 1,500 random inputs of 0 to 299 bytes)"""
    n = len(s)
    if n <= 16:
        if n >= 8:
            mul = _K2 + n * 2; a = (_f64(s, 0) + _K2) & _M; b = _f64(s, n - 8)
            return _h16((_rot(b, 37) * mul + a) & _M, ((_rot(a, 25) + b) * mul) & _M, mul)
        if n >= 4:
            mul = _K2 + n * 2
            return _h16((n + (struct.unpack_from('<I', s, 0)[0] << 3)) & _M, struct.unpack_from('<I', s, n - 4)[0], mul)
        if n:
            y, z = s[0] + (s[n >> 1] << 8), n + (s[n - 1] << 2); v = ((y * _K2) ^ (z * _K0)) & _M
            return ((v ^ (v >> 47)) * _K2) & _M
        return _K2
    mul = _K2 + n * 2
    if n <= 32:
        a = (_f64(s, 0) * _K1) & _M; b = _f64(s, 8); c = (_f64(s, n - 8) * mul) & _M; d = (_f64(s, n - 16) * _K2) & _M
        return _h16((_rot((a + b) & _M, 43) + _rot(c, 30) + d) & _M, (a + _rot((b + _K2) & _M, 18) + c) & _M, mul)
    if n <= 64:
        a = (_f64(s, 0) * _K2) & _M; b = _f64(s, 8); c = _f64(s, n - 24); d = _f64(s, n - 32)
        e = (_f64(s, 16) * _K2) & _M; f = (_f64(s, 24) * 9) & _M; g = _f64(s, n - 8); h = (_f64(s, n - 16) * mul) & _M
        u = (_rot((a + g) & _M, 43) + (_rot(b, 30) + c) * 9) & _M; v = (((a + g) ^ d) + f + 1) & _M
        w = (_bswap((u + v) * mul) + h) & _M; x = (_rot((e + f) & _M, 42) + c) & _M
        y = ((_bswap((v + w) * mul) + g) * mul) & _M; z = (e + f + c) & _M
        a = (_bswap((x + z) * mul + y) + b) & _M; b = ((z + a) * mul + d + h) & _M; b = ((b ^ (b >> 47)) * mul) & _M
        return (b + x) & _M
    x = _f64(s, n - 40); y = (_f64(s, n - 16) + _f64(s, n - 56)) & _M; z = _h16((_f64(s, n - 48) + n) & _M, _f64(s, n - 24))
    v = _weak(s, n - 64, n, z); w = _weak(s, n - 32, (y + _K1) & _M, x); x = (x * _K1 + _f64(s, 0)) & _M
    left, i = (n - 1) & ~63, 0
    while left:
        x = (_rot((x + y + v[0] + _f64(s, i + 8)) & _M, 37) * _K1) & _M
        y = (_rot((y + v[1] + _f64(s, i + 48)) & _M, 42) * _K1) & _M
        x ^= w[1]; y = (y + v[0] + _f64(s, i + 40)) & _M; z = (_rot((z + w[0]) & _M, 33) * _K1) & _M
        v = _weak(s, i, (v[1] * _K1) & _M, (x + w[0]) & _M); w = _weak(s, i + 32, (z + w[1]) & _M, (y + _f64(s, i + 16)) & _M)
        z, x = x, z; i += 64; left -= 64
    return _h16((_h16(v[0], w[0]) + (y ^ (y >> 47)) * _K1 + z) & _M, (_h16(v[1], w[1]) + x) & _M)

def nso_image(path):
    """A decompressed NSO image (dm/tools/nso.py) and its (read-only start, data end); nso.Error (a ValueError) on a damaged file"""
    import nso
    with open(path, 'rb') as f: m = nso.load(f.read(), path)
    return bytes(m.image), m.segments[1][0], len(m.image)

class OodleHost:
    """The game's own OodleLZ_Decompress in the Mac host's tool mode (DM_OODLE_SERVE, dm/host/hle_oodle.c: served before the SDK starts, so no boot), called as decode(compressed, raw length).
    host = the Mac host built for the game, modules = its rewritten modules, env = the host's environment (default: this process's)"""
    def __init__(self, host, modules, env=None):
        import subprocess, tempfile
        self.err = tempfile.TemporaryFile()
        self.p = subprocess.Popen([str(host), str(modules)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, env=dict(env or os.environ, DM_OODLE_SERVE='1'))
        self.n = 0
    def __call__(self, comp, n):
        try:
            self.p.stdin.write(struct.pack('<QQ', len(comp), n)); self.p.stdin.write(comp); self.p.stdin.flush()
            got = struct.unpack('<Q', self.p.stdout.read(8))[0]
        except (BrokenPipeError, struct.error): got = None
        if got != n:
            self.err.seek(0)
            host = ' | '.join(self.err.read().decode(errors='replace')[-1500:].splitlines()) or '(no host output: the decoder host died before logging)'
            raise ValueError(f'the game\'s Oodle in the Mac host failed on a {len(comp)} → {n} byte stream (head {comp[:8].hex()}); host output: {host}')
        self.n += 1
        return self.p.stdout.read(n)
    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            try: self.p.wait(10)
            except Exception: self.p.kill()

class R:
    def __init__(self, b, o=0): self.b, self.o = b, o
    def take(self, fmt):
        v = struct.unpack_from(fmt, self.b, self.o); self.o += struct.calcsize(fmt); return v if len(v) > 1 else v[0]
    def raw(self, n): v = self.b[self.o:self.o + n]; self.o += n; return v
    def fstr(self):
        n = self.take('<i')
        if n < 0: return self.raw(-2 * n).decode('utf-16-le')[:-1]
        return self.raw(n)[:-1].decode('utf-8', 'replace') if n else ''

LEGACY = (4, 8, 9)   # legacy pak versions read (the per-file index); 11 has the encoded one. 8 and 9 name their compression methods in the footer, 4 flags them
LEGACY_METHODS = {1: 'Zlib', 2: 'Gzip', 3: 'LZ5', 4: 'Custom'}   # compression flags of a version 4 pak (3: DRAGON QUEST XI S's engine, see the header)
SUPPORTED = LEGACY + (11,)
DECODER_METHODS = ('oodle', 'lz5', 'custom')   # the methods only the game's own decoder undoes; every other name is decoded here or refused by name

def method_key(name):
    """A pak compression method name as dispatch sees it. UE writers preserve the project's own spelling in the footer (Guilty Gear Strive's is lowercase 'zstd', where other
    games write 'Zstd'), so dispatch is case-insensitive and 'zstandard' is zstd; logs keep the name as written"""
    k = name.strip().casefold()
    return 'zstd' if k == 'zstandard' else k

def _zstd_decode(b, k):
    """One zstd frame decoded to its k raw bytes: compression.zstd (Python 3.14+), its backport before (the workflows install backports.zstd), else the zstandard package"""
    try:
        try: from compression import zstd
        except ImportError: from backports import zstd
        out = zstd.decompress(b)
    except ImportError:
        try: import zstandard
        except ImportError: raise ValueError('zstd-compressed in the pak and no zstd module is installed (pip install backports.zstd before Python 3.14)') from None
        out = zstandard.ZstdDecompressor().decompress(b, max_output_size=k)
    if len(out) != k: raise ValueError(f'zstd block decoded to {len(out)} bytes, the pak entry says {k}')
    return out

def _builtin_decode(name):
    """decode(block bytes, raw length) for a method decoded in Python, or None when the method needs the game's own decoder (DECODER_METHODS) or is not read at all"""
    k = method_key(name)
    if k == 'zlib': import zlib; return lambda b, n: zlib.decompress(b)
    if k == 'gzip': import gzip; return lambda b, n: gzip.decompress(b)
    if k == 'lz4': import lz4.block; return lambda b, n: lz4.block.decompress(b, uncompressed_size=n)
    if k == 'zstd': return _zstd_decode
    return None

class UnsupportedPak(ValueError):
    """An Unreal pak (its magic is in the footer) of a version or layout this reader does not read: callers must not fall through to scanning the pak as a loose file"""

def magic_back(f):
    """(how far from the end the footer's magic is, the pak version): a version 4 footer is the last 0x2d bytes (magic 0x2c from the end); version 11's magic is 0xc8 from the end in
    Octopath Traveler 0 (UE5) and 0xcc in Unreal Engine 4.27 (five whole 32-byte compression method names after the SHA-1); version 9's is 0xcd (the frozen-index byte before the
    names) and the first version 8 paks' 0xac (four names)"""
    size = f.seek(0, 2)
    for back in (0x2c, 0xac, 0xc8, 0xcc, 0xcd):
        if size < back: continue
        f.seek(-back, 2); m, ver = struct.unpack('<II', f.read(8))
        if m == PAK_MAGIC: return back, ver
    raise ValueError('no pak footer')

def pak_version(f):
    return magic_back(f)[1]

def _footer(f):
    """(encrypted index, index offset, index size, compression method names by number from 1, version, frozen index, footer hex for diagnostics, encryption key GUID)"""
    back, ver = magic_back(f)
    want = {4: (0x2c,), 8: (0xac, 0xcc), 9: (0xcd,), 11: (0xc8, 0xcc)}.get(ver, ())
    if back not in want:
        f.seek(-min(back + 21, f.seek(0, 2)), 2); raw = f.read(back + 21)
        why = f'pak version {ver} is not read (only {", ".join(map(str, SUPPORTED))} are)' if ver not in SUPPORTED else f'pak version {ver} with its magic {back:#x} bytes from the end, where that version has none'
        raise UnsupportedPak(f'{why}; footer tail {raw.hex()}')
    if ver == 4:
        f.seek(-0x2d, 2); ft = f.read(0x2d); ioff, isz = struct.unpack_from('<QQ', ft, 9)
        return ft[0], ioff, isz, [LEGACY_METHODS.get(i, f'flags {i}') for i in range(1, 8)], ver, 0, ft.hex(), bytes(16)
    f.seek(-(back + 21), 2); ft = f.read(back + 21); k = 21   # key GUID (16) and the encrypted flag precede the magic, at ft[k - 1]
    ioff, isz = struct.unpack_from('<QQ', ft, k + 8)
    frozen = ft[k + 44] if ver == 9 else 0   # version 9's frozen-index byte sits between the index SHA-1 and the method names
    n0 = k + 44 + (ver == 9); names = 4 if back in (0xac, 0xc8) else 5
    methods = [ft[n0 + 32 * i:n0 + 32 + 32 * i].rstrip(b'\0').decode('latin1') for i in range(names)]
    if ioff + isz > f.seek(0, 2): raise UnsupportedPak(f'pak version {ver}: the index ({isz:#x} bytes at {ioff:#x}) runs past the end of the pak; footer {ft.hex()}')
    return ft[k - 1], ioff, isz, methods, ver, frozen, ft.hex(), ft[k - 17:k - 1]

def footer(f):
    """(encrypted index, index offset, index size, compression method names by number from 1, version)"""
    return _footer(f)[:5]

def pak_diagnostic(path):
    """One line naming a pak's version, frozen flag, index place, key GUID kind and compression method names, for a build log: the first real run of a new pak version shows what it holds.
    A zero GUID is Unreal's default embedded key; a nonzero one names a secondary registered key, which may live in another module"""
    with open(path, 'rb') as f: enc, ioff, isz, methods, ver, frozen, _, guid = _footer(f)
    return (f'pak version {ver}, index {"encrypted, " if enc else ""}{isz} bytes at {ioff:#x}{", frozen" if frozen else ""}, '
            f'key GUID {"nonzero" if any(guid) else "zero"}, compression methods {[m for m in methods if m]}')

def _index_head(pak):
    """(footer tuple, first encrypted index bytes): 64 bytes where the index holds them, so a candidate key is checked against the mount point and what follows it,
    not one block alone. The stored index is padded to a block, so a short index still reads whole blocks"""
    with open(pak, 'rb') as f:
        info = _footer(f); ioff, isz = info[1], info[2]
        f.seek(ioff); blk = f.read(min(64, (isz + 15) & ~15))
    return info, blk

def _mount_ok(d, isz):
    """Whether decrypted index bytes start with a plausible legacy mount point: an FString (UTF-8 or UTF-16) holding a path, then a plausible entry count.
    Unreal's usual mount is '../../../', but a project can mount elsewhere, so the path's shape is checked, not its prefix"""
    if len(d) < 16: return False
    n = struct.unpack_from('<i', d)[0]
    if n > 0:
        if n > 512: return False
        raw = d[4:4 + n]
        if len(raw) == n and raw[-1:] != b'\0': return False
        try: mount = (raw[:-1] if len(raw) == n else raw).decode('utf-8')
        except UnicodeDecodeError: return False
        at = 4 + n
    elif n < 0:
        chars = -n
        if chars > 512: return False
        raw = d[4:4 + 2 * chars]
        try: mount = raw.decode('utf-16-le')
        except UnicodeDecodeError: return False
        if len(raw) == 2 * chars:
            if not mount.endswith('\0'): return False
            mount = mount[:-1]
        at = 4 + 2 * chars
    else:
        return False
    if not mount or any(ord(c) < 32 or ord(c) == 127 for c in mount): return False
    if '/' not in mount and '\\' not in mount and mount not in ('.', '..'): return False
    if at + 4 <= len(d):
        count = struct.unpack_from('<i', d, at)[0]
        if not 0 < count < 5000000: return False
    return True

def _frozen_head_ok(d, isz):
    """Whether decrypted index bytes start with a plausible frozen root: mount-point string header, entries array header and directory sparse-array headers,
    each a frozen pointer into the index with sane Num/Max (frozen_index parses the whole image once a key is accepted)"""
    if len(d) < 64: return False
    def header(at, most):
        packed, num, mx = struct.unpack_from('<qii', d, at)
        target = at + (packed >> 1)
        return bool(packed & 1) and 0 < num <= most and num <= mx <= most and 0 <= target < isz
    return (header(0, 512) and header(16, 5000000) and header(32, 5000000) and header(48, 5000000)
            and struct.unpack_from('<i', d, 48 + 8)[0] >= struct.unpack_from('<i', d, 32 + 8)[0])

def _key_accepts(key, blk, isz, frozen):
    d = aes_decrypt(key, blk)
    return _frozen_head_ok(d, isz) if frozen else _mount_ok(d, isz)

def _sign(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v

def code_keys(img, lo, hi):
    """Candidate keys the UE_REGISTER_ENCRYPTION_KEY callback assembles in code: clang can split the 32-byte array into two 16-byte NEON literals (or four 8-byte
    literals), load them from adrp pages and store them together to OutKey (x0), so no contiguous 32-byte window of the module holds the key. This reads the
    text segment ([0, lo)) for that shape: adrp/add address materialisation, ldr q/x from a literal, then stp/str of the loaded registers to [x0] (or a copy of x0).
    → [candidate key bytes], deduplicated, in code order. Candidates are only ever tested against the pak index; none is printed"""
    out, seen = [], set()
    def take(key):
        if len(key) == 32 and key not in seen: seen.add(key); out.append(key)
    xval, qload, xload, alias = {}, {}, {}, {0}
    qstore, xstore = {}, {}
    text_end = lo if 0 < lo <= len(img) else len(img)
    for pc in range(0, text_end - 3, 4):
        ins = struct.unpack_from('<I', img, pc)[0]
        if ins == 0xD65F03C0:   # ret: a new function starts with no register state worth keeping
            xval, qload, xload, alias, qstore, xstore = {}, {}, {}, {0}, {}, {}
            continue
        if ins & 0x9F000000 == 0x90000000:   # adrp Xd, page
            rd = ins & 31; imm = _sign(((ins >> 5) & 0x7FFFF) << 2 | (ins >> 29) & 3, 21) << 12
            xval[rd] = (pc & ~0xFFF) + imm; xload.pop(rd, None); alias.discard(rd); continue
        if ins & 0xFF800000 == 0x91000000:   # add Xd, Xn, #imm12 (optionally shifted)
            rd, rn = ins & 31, (ins >> 5) & 31; imm = ((ins >> 10) & 0xFFF) << (12 if ins >> 22 & 1 else 0)
            if rn in xval: xval[rd] = xval[rn] + imm
            else: xval.pop(rd, None)
            xload.pop(rd, None); alias.discard(rd); continue
        if ins & 0xFFE0FFE0 == 0xAA0003E0:   # mov Xd, Xm (orr Xd, xzr, Xm): an OutKey alias
            rd, rm = ins & 31, (ins >> 16) & 31
            if rm in alias: alias.add(rd)
            else: alias.discard(rd)
            if rm in xval: xval[rd] = xval[rm]
            continue
        if ins & 0xFFC00000 == 0x3DC00000:   # ldr Qt, [Xn, #imm12 scaled by 16]
            rt, rn, imm = ins & 31, (ins >> 5) & 31, ((ins >> 10) & 0xFFF) * 16
            if rn in xval and 0 <= xval[rn] + imm <= len(img) - 16: qload[rt] = xval[rn] + imm
            else: qload.pop(rt, None)
            continue
        if ins & 0xFF000000 == 0x9C000000:   # ldr Qt, literal
            rt, target = ins & 31, pc + _sign((ins >> 5) & 0x7FFFF, 19) * 4
            if 0 <= target <= len(img) - 16: qload[rt] = target
            else: qload.pop(rt, None)
            continue
        if ins & 0xFFC00000 == 0xF9400000:   # ldr Xt, [Xn, #imm12 scaled by 8]
            rt, rn, imm = ins & 31, (ins >> 5) & 31, ((ins >> 10) & 0xFFF) * 8
            if rn in xval and 0 <= xval[rn] + imm <= len(img) - 8: xload[rt] = xval[rn] + imm
            else: xload.pop(rt, None)
            continue
        if ins & 0xFF000000 == 0x58000000:   # ldr Xt, literal
            rt, target = ins & 31, pc + _sign((ins >> 5) & 0x7FFFF, 19) * 4
            if 0 <= target <= len(img) - 8: xload[rt] = target
            else: xload.pop(rt, None)
            continue
        if ins & 0xFF800000 == 0xAD000000:   # stp Qt1, Qt2, [Xn, #imm7 scaled by 16]
            rt, rn, rt2 = ins & 31, (ins >> 5) & 31, (ins >> 10) & 31
            off = _sign((ins >> 15) & 0x7F, 7) * 16
            if rn in alias and off == 0 and rt in qload and rt2 in qload:
                take(img[qload[rt]:qload[rt] + 16] + img[qload[rt2]:qload[rt2] + 16])
            continue
        if ins & 0xFFC00000 == 0x3D800000:   # str Qt, [Xn, #imm12 scaled by 16]
            rt, rn, imm = ins & 31, (ins >> 5) & 31, ((ins >> 10) & 0xFFF) * 16
            if rn in alias and imm in (0, 16) and rt in qload:
                qstore[imm] = qload[rt]
                if 0 in qstore and 16 in qstore:
                    take(img[qstore[0]:qstore[0] + 16] + img[qstore[16]:qstore[16] + 16]); qstore = {}
            continue
        if ins & 0xFF800000 == 0xA9000000:   # stp Xt1, Xt2, [Xn, #imm7 scaled by 8]
            rt, rn, rt2 = ins & 31, (ins >> 5) & 31, (ins >> 10) & 31
            off = _sign((ins >> 15) & 0x7F, 7) * 8
            if rn in alias and off in (0, 16) and rt in xload and rt2 in xload:
                xstore[off] = xload[rt]; xstore[off + 8] = xload[rt2]
                if all(k in xstore for k in (0, 8, 16, 24)):
                    take(b''.join(img[xstore[k]:xstore[k] + 8] for k in (0, 8, 16, 24))); xstore = {}
            continue
        if ins & 0xFFC00000 == 0xF9000000:   # str Xt, [Xn, #imm12 scaled by 8]
            rt, rn, imm = ins & 31, (ins >> 5) & 31, ((ins >> 10) & 0xFFF) * 8
            if rn in alias and imm in (0, 8, 16, 24) and rt in xload:
                xstore[imm] = xload[rt]
                if all(k in xstore for k in (0, 8, 16, 24)):
                    take(b''.join(img[xstore[k]:xstore[k] + 8] for k in (0, 8, 16, 24))); xstore = {}
            continue
    return out

_B64 = re.compile(rb'(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{43}=(?![A-Za-z0-9+/=])')
_HEX = re.compile(rb'(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])')
_B64_16 = re.compile(rb'(?<![A-Za-z0-9+/]\0)(?:[A-Za-z0-9+/]\0){43}=\0(?![A-Za-z0-9+/=]\0)')
_HEX_16 = re.compile(rb'(?<![0-9a-fA-F]\0)(?:[0-9a-fA-F]\0){64}(?![0-9a-fA-F]\0)')
def encoded_keys(img, lo, hi):
    """Candidate keys stored as text in read-only/data: base64 (44 characters, as DefaultCrypto.ini holds EncryptionKey) or hex (64), plain or UTF-16.
    The compiled-in key is normally a byte array, so this is a later stage; candidates are deduplicated and only tested against the pak index"""
    blob = img[lo:hi]; out, seen = [], set()
    def take(key):
        if len(key) == 32 and key not in seen: seen.add(key); out.append(key)
    for m in _B64.finditer(blob):
        try: take(base64.b64decode(m.group(), validate=True))
        except Exception: pass
    for m in _HEX.finditer(blob):
        try: take(bytes.fromhex(m.group().decode()))
        except Exception: pass
    for m in _B64_16.finditer(blob):
        try: take(base64.b64decode(m.group().decode('utf-16-le'), validate=True))
        except Exception: pass
    for m in _HEX_16.finditer(blob):
        try: take(bytes.fromhex(m.group().decode('utf-16-le')))
        except Exception: pass
    return out

def find_key_info(img, lo, hi, pak):
    """(key, how, [stage counts]) for one module image, or (None, '', counts): code-assembled literals first (cheap, and the shape a contiguous window
    cannot see), then the contiguous 32-byte windows of read-only/data (4-aligned, at least 20 distinct bytes), then encoded copies. The key is only
    kept in memory, never printed; the counts name no candidate"""
    aes_provider()
    (_, ioff, isz, _, ver, frozen, _, guid), blk = _index_head(pak)
    counts = []
    for how, cands in (('code literals', code_keys(img, lo, hi)),):
        counts.append(f'{how} {len(cands)}')
        for key in cands:
            if _key_accepts(key, blk, isz, frozen): return key, how, counts
    tried = 0
    for a in range(lo, hi - 31, 4):
        w = img[a:a + 32]
        if len(set(w)) < 20: continue
        tried += 1
        if _key_accepts(w, blk, isz, frozen):
            counts.append(f'windows {tried}')
            return w, 'contiguous window', counts
    counts.append(f'windows {tried}')
    cands = encoded_keys(img, lo, hi)
    counts.append(f'encoded {len(cands)}')
    for key in cands:
        if _key_accepts(key, blk, isz, frozen): return key, 'encoded copy', counts
    return None, '', counts

def find_key(img, lo, hi, pak):
    """The AES key embedded in one module image (find_key_info), or None. The key is only kept in memory, never printed"""
    return find_key_info(img, lo, hi, pak)[0]

_MODULE_CACHE = {}
def _load_module(path):
    if path not in _MODULE_CACHE:
        _MODULE_CACHE[path] = (os.path.basename(path), *nso_image(path))
    return _MODULE_CACHE[path]

def _module_paths(mains):
    """The given mains, then the other ExeFS modules beside each (subsdk*, sdk, rtld): a secondary key, or a callback clang placed in another module,
    is searched only after every given main, so a game whose key is in main behaves exactly as before"""
    out, seen = [], set()
    for main in mains:
        key = main if isinstance(main, tuple) else os.path.abspath(main)
        if key not in seen: seen.add(key); out.append(main)
    for main in list(out):
        if isinstance(main, tuple): continue
        folder = os.path.dirname(os.path.abspath(main))
        try: names = sorted(os.listdir(folder))
        except OSError: continue
        for name in names:
            if name == os.path.basename(main) or not re.fullmatch(r'(?:rtld|sdk|subsdk\d+)', name): continue
            path = os.path.join(folder, name)
            if os.path.isfile(path) and path not in seen: seen.add(path); out.append(path)
    return out

def open_pak(path, mains=()):
    """(Pak, key source): an encrypted index's AES key is found in one of mains (main NSO paths, or (label, image, lo, hi) tuples as nso_image returns)
    or in an ExeFS module beside a given main, where Unreal embeds it; it is never printed or written. A pak no module yields the key for fails loudly
    with the pak diagnostic, the AES provider and every module/stage searched, so the next run shows which assumption broke (Guilty Gear Strive's
    version 9 pak: run #4 gave main, and no contiguous window of it decrypted the index)"""
    with open(path, 'rb') as f: enc = _footer(f)[0]
    if not enc: return Pak(path), 'index not encrypted'
    provider = aes_provider()
    searched = []
    for main in _module_paths(mains):
        if isinstance(main, tuple):
            label, img, lo, hi = main
        else:
            try: label, img, lo, hi = _load_module(main)
            except Exception as e:
                if main in mains: raise
                searched.append(f'{os.path.basename(main)} (skipped: {type(e).__name__})'); continue
        key, how, counts = find_key_info(img, lo, hi, path)
        searched.append(f'{label} image {len(img)} bytes, read-only/data {lo:#x}..{hi:#x}, {", ".join(counts)}')
        if key is not None:
            return Pak(path, key), f'AES key found in {label} ({how}; kept in memory, not printed)'
    raise ValueError(f'{path}: the pak index is encrypted and no candidate key decrypts it; {pak_diagnostic(path)}; AES provider {provider} (self-test ok); '
                     f'searched {"; ".join(searched) or "no module given"}; the key is the one Unreal embeds in the game modules, '
                     'so the extracted ExeFS of the same build must be given to the shader split')


def frozen_index(b, methods):
    """A version 9 frozen index (FPakFile::FFrozenIndex) → (mount point, {name: entry}): the index bytes are a memory image whose root is the mount point
    (FMemoryImageString), the entries (TMemoryImageArray<FPakEntry>) and the directory index (TMap<FMemoryImageString, TMap<FMemoryImageString, int32>>).
    A frozen pointer is a u64 whose low bit marks it frozen and whose rest is the signed offset from the pointer itself to its data (pre-UE5 packing);
    a string or array header is that pointer and i32 Num, i32 Max, the data elsewhere in the image (a string's characters are UTF-16, NUL included in Num).
    A TMap is a TSparseArray of its pairs (each pair padded to 8, then HashNextId and HashIndex i32s) plus a hash pointer and size; the sparse array header
    is its data pointer, Num, Max, the allocation bit array (the same header shape, one bit per slot) and FirstFreeIndex/NumFreeIndices i32s, and only the
    slots whose allocation bit is set are live. A frozen FPakEntry is offset, stored size, raw size (i64 each), the SHA-1 and 4 pad bytes, the compression
    blocks as a TMemoryImageArray of (start, end) i64 pairs (relative to the entry, as in the serialized index from version 5), the compression block size
    (u32), the compression method index (i32, 0 = stored, else into the footer's names) and the flags byte (1 encrypted, 2 deleted); 73 bytes, 80 with the
    array's 8-byte alignment. The entry repeated in front of a file's data keeps the serialized 53-byte form, as in version 8."""
    def fail(why): raise UnsupportedPak(f'frozen pak index: {why} (index {len(b)} bytes, head {b[:64].hex()})')
    def u(at, fmt):
        if at < 0 or at + struct.calcsize(fmt) > len(b): fail(f'read of {fmt} at {at:#x} is outside the index')
        return struct.unpack_from(fmt, b, at)
    def header(at):
        """(data offset, Num) of a frozen string/array/bit-array header at at"""
        packed, num, mx = u(at, '<qii')[0], *u(at + 8, '<ii')
        if num < 0 or mx < num or num > len(b): fail(f'array header at {at:#x} has Num {num}, Max {mx}')
        return at + (packed >> 1), num
    def fstring(at):
        data, num = header(at)
        if num <= 1: return ''
        if data < 0 or data + 2 * num > len(b): fail(f'string at {at:#x} ({num} characters at {data:#x}) is outside the index')
        return b[data:data + 2 * (num - 1)].decode('utf-16-le', 'replace')
    def sparse(at, stride, get):
        """The live elements of a TSparseArray whose header is at at, each stride bytes in its data array"""
        data, num = header(at)
        bits_at, nbits = header(at + 16)
        if nbits < num: fail(f'sparse array at {at:#x} has {num} slots but {nbits} allocation bits')
        words = [u(bits_at + 4 * i, '<I')[0] for i in range((nbits + 31) // 32)] if num else []
        return [get(data + stride * i) for i in range(num) if words[i >> 5] >> (i & 31) & 1]
    def tmap(at, key_size, val_size, get):
        """A TMap's live (key, value) pairs, read by get(slot) → pair; its header is the sparse array's 40 bytes and the hash pointer and size (12)"""
        return sparse(at, (key_size + val_size + 7) // 8 * 8 + 8, get)
    if len(b) < 88: fail('shorter than the frozen root (mount point, entries, directory index)')
    mount = fstring(0)
    data, count = header(16)
    entries = []
    for i in range(count):
        at = data + 80 * i
        off, size, raw = u(at, '<qqq')
        bdata, nblk = header(at + 48)
        blocks = [(st, en - st) for st, en in (u(bdata + 16 * k, '<qq') for k in range(nblk))]
        bsz, meth, flags = u(at + 64, '<IiB')
        if off < 0 or size < 0 or raw < 0 or meth < 0 or meth > len(methods): fail(f'entry {i} has offset {off}, stored {size}, raw {raw}, compression method index {meth} of {len(methods)} names')
        head = 53 + (4 + 16 * nblk if meth else 0)
        entries.append(dict(off=off, raw=raw, size=size, method=methods[meth - 1] if meth else '', encrypted=flags & 1, deleted=flags >> 1 & 1,
                            block_size=bsz, blocks=blocks or [(head, size)], head=head))
    files = {}
    for dn, inner in tmap(32, 16, 56, lambda at: (fstring(at), tmap(at + 16, 16, 4, lambda s: (fstring(s), u(s + 16, '<i')[0])))):
        for fn, idx in inner:
            if not 0 <= idx < count: fail(f'directory index names entry {idx} of {count} for {dn}{fn}')
            files[(dn + fn).lstrip('/')] = entries[idx]
    return mount, files, count

class Pak:
    def __init__(self, path, key=None):
        self.path, self.key = path, key; self.f = open(path, 'rb')
        try: self._open()
        except Exception: self.f.close(); raise

    def _open(self):
        path, key = self.path, self.key
        enc, ioff, isz, self.methods, self.version, self.frozen, self.footer_hex, self.key_guid = _footer(self.f)
        if enc and not key: raise ValueError(f'{path}: the index is encrypted and no key was given')
        index = self.read_at(ioff, isz, enc)
        if self.frozen:
            self.mount, self.files, self.count = frozen_index(index, self.methods)
            return
        r = R(index)
        self.mount = r.fstr(); self.count = r.take('<i')
        if self.version in LEGACY:   # one FPakEntry per file, kept as parsed
            self.files = {}
            narrow = self.version == 8 and len(self.methods) == 4   # the first version 8 paks: four method names and a u8 method index (50-byte entry head)
            for _ in range(self.count):
                name = r.fstr(); off, size, raw = r.take('<qqq'); meth = r.take('<B' if narrow else '<i'); r.raw(20)
                if meth < 0 or meth > len(self.methods): raise UnsupportedPak(f'{path}: {name} has compression method index {meth} of {len(self.methods)} names {self.methods}; footer {self.footer_hex}')
                blocks = [r.take('<qq') for _ in range(r.take('<i'))] if meth else []
                e, bsz = r.take('<BI'); head = (50 if narrow else 53) + (4 + 16 * len(blocks) if meth else 0)
                if self.version < 5: blocks = [(s - off, t - s) for s, t in blocks]   # before version 5 the block starts are from the file start, after it from the entry
                else: blocks = [(s, t - s) for s, t in blocks]
                self.files[name] = dict(off=off, raw=raw, size=size, method=self.methods[meth - 1] if meth else '', encrypted=e & 1, deleted=e >> 1 & 1,
                                        block_size=bsz, blocks=blocks or [(head, size)], head=head)
            return
        r.take('<Q')
        if r.take('<i'): r.take('<QQ'); r.raw(20)   # path hash index (not needed with the full directory index)
        if not r.take('<i'): raise ValueError(f'{path}: no full directory index')
        doff, dsz = r.take('<QQ'); r.raw(20)
        self.enc = r.raw(r.take('<i'))
        if r.take('<i'): raise ValueError(f'{path}: unencoded entries are not read')
        d = R(self.read_at(doff, dsz, enc)); self.files = {}
        for _ in range(d.take('<i')):
            dn = d.fstr()
            for _ in range(d.take('<i')): fn = d.fstr(); self.files[(dn + fn).lstrip('/')] = d.take('<i')
    def read_at(self, off, n, enc):
        self.f.seek(off); b = self.f.read((n + 15) & ~15 if enc else n)
        return aes_decrypt(self.key, b)[:n] if enc else b
    def entry(self, path):
        if self.version in LEGACY: return self.files[path]
        r = R(self.enc, self.files[path]); v = r.take('<I')
        bsz = (v & 0x3f) << 11
        if v & 0x3f == 0x3f: bsz = r.take('<I')
        nblk, enc, meth = v >> 6 & 0xffff, v >> 22 & 1, v >> 23 & 0x3f
        off = r.take('<I' if v >> 31 & 1 else '<Q'); raw = r.take('<I' if v >> 30 & 1 else '<Q')
        size = r.take('<I' if v >> 29 & 1 else '<Q') if meth else raw
        cur, blocks = 53 + (4 + 16 * nblk if meth else 0), []
        if nblk == 1 and not bsz: bsz = raw   # FINAL FANTASY RESONANCE's pak (UE 5.6) stores block size 0 for a file of one block
        if nblk == 1 and not enc: blocks = [(cur, size)]
        else:
            for _ in range(nblk): s = r.take('<I'); blocks.append((cur, s)); cur += (s + 15) & ~15 if enc else s
        return dict(off=off, raw=raw, size=size, method=self.methods[meth - 1] if meth else '', encrypted=enc, deleted=0, block_size=bsz, blocks=blocks, head=53 + (4 + 16 * nblk if meth else 0))
    def read(self, path, decode=None):
        """A file's bytes, block by block (each block holds block_size raw bytes, the last one the rest). Zlib, Gzip, LZ4 and zstd blocks are decoded here, whatever case the
        footer spells the method in (Guilty Gear Strive: lowercase 'zstd'; a case-sensitive dispatch fed its zstd blocks to the game's decoder, which refused them);
        Oodle/LZ5/Custom need decode(block bytes, raw length) → bytes: the game's own decoder in the Mac host (shader_split.py oodle). Any other method is refused by name
        rather than handed to that decoder. Octopath Traveler 0's archives go through the Oodle job instead"""
        e = self.entry(path)
        if not e['method']: return self.read_at(e['off'] + e.get('head', 53), e['size'], e['encrypted'])
        builtin = _builtin_decode(e['method'])
        if builtin: decode = builtin
        elif method_key(e['method']) not in DECODER_METHODS:
            raise ValueError(f'{path} is {e["method"]!r}-compressed in the pak (version {self.version}, methods {self.methods}): that compression method is not read')
        elif not decode: raise ValueError(f'{path} is {e["method"]}-compressed in the pak (version {self.version}, methods {self.methods}): it needs the game\'s own decoder (decode), which no caller gave')
        out, left = [], e['raw']
        for s, n in e['blocks']:
            k = min(left, e['block_size']); out.append(decode(self.read_at(e['off'] + s, n, e['encrypted']), k)); left -= k
        return b''.join(out)

def archive(b):
    """A shader code archive's tables: {'maps': [(first index, count)], 'shaders': [(offset, size, raw size, frequency)], 'indices': [...], 'code': start of the code}"""
    r = R(b)
    if r.take('<I') != ARCHIVE_VERSION: raise ValueError('not a version 2 shader code archive')
    nmap = r.take('<I'); r.raw(20 * nmap); nsh = r.take('<I'); r.raw(20 * nsh)
    maps = [r.take('<IIII')[:2] for _ in range(r.take('<I'))]
    shaders = [r.take('<QIIB') for _ in range(r.take('<I'))]
    r.raw(16 * r.take('<I'))
    n = r.take('<I'); indices = list(struct.unpack_from(f'<{n}I', b, r.o)); r.o += 4 * n
    return dict(maps=maps, shaders=shaders, indices=indices, code=r.o)

def decoded_archive(b, raws):
    """The archive with every shader replaced by its decoded bytes (raws, in entry order): the same tables, each entry's size = its raw size, the code laid out again
    (the preload entries keep their old file ranges; only the shader tools read these copies)"""
    a = archive(b); r = R(b); r.take('<I')
    for elem in (20, 20, 16): r.raw(elem * r.take('<I'))
    head, ents_at = b[:r.o + 4], r.o + 4; n = len(a['shaders']); tail_at = ents_at + 17 * n
    ents, off = bytearray(), 0
    for (_, _, raw, fr), d in zip(a['shaders'], raws):
        if len(d) != raw: raise ValueError(f'decoded shader of {len(d)} bytes, the archive says {raw}')
        ents += struct.pack('<QIIB', off, raw, raw, fr); off += raw
    return head + bytes(ents) + b[tail_at:a['code']] + b''.join(raws)

def lz4_shaders(b, a):
    """Every shader of an archive decoded as an LZ4 block (Unreal Engine 4.26 and later compress shaders with LZ4 unless the project picks another format: DRAGON QUEST VII Reimagined's
    64,949), or None when one of the compressed ones is no LZ4 block that decodes to its raw size as an LSLG record (Octopath Traveler 0's Oodle: the game's own decoder is needed)"""
    import lz4.block
    out = []
    for off, size, raw, _ in a['shaders']:
        c = b[a['code'] + off:a['code'] + off + size]
        if size == raw: out.append(c); continue
        try: d = lz4.block.decompress(c, uncompressed_size=raw)
        except Exception: return None
        if len(d) != raw or d[:4] != b'LSLG': return None
        out.append(d)
    return out

TOC_MAGIC, IO_SHADER_LIBRARY, IO_SHADER_CODE = b'-==--==--==--==-', 8, 9   # EIoChunkType in Unreal Engine 5 (TOC version 4 and later; 4.27 numbers its chunk types otherwise)

class Toc:
    """An IoStore container: the .utoc's chunk table and compression blocks, the data in the .ucas beside it (<name>_s<n>.ucas for partitions after the first). A chunk is a range of the
    container's uncompressed stream, which is cut into blocks of one size, each stored or compressed on its own (method index 0 = stored, else the TOC's method names from 1).
    Header (FIoStoreTocHeader, 144 bytes): magic, u8 version, u8, u16, u32 header size, entry count, block count, block entry size (12), method count, method name length, block size,
    directory index size, partition count, u64 container ID, encryption key GUID (16), u8 flags (1 compressed, 2 encrypted, 4 signed, 8 indexed), u8, u16, u32 perfect hash seed count,
    u64 partition size, u32 count of chunks without a perfect hash, then reserved words. After it: chunk IDs (12 bytes: u64 hash, u16 index, u8, u8 type), offsets and lengths
    (5 + 5 bytes, big-endian), the perfect hash seeds and overflow list (u32 each), the blocks (5-byte offset, 3-byte stored size, 3-byte raw size, u8 method; little-endian), the method names"""
    def __init__(self, path, key=None):
        b = open(path, 'rb').read()
        if b[:16] != TOC_MAGIC: raise ValueError(f'{path}: not an IoStore TOC')
        self.path, self.key, self.version = path, key, b[16]
        hsz, n, nblk, bsz, nmeth, mlen, self.block_size, _, nparts = struct.unpack_from('<9I', b, 20)
        if bsz != 12: raise ValueError(f'{path}: compression block entries of {bsz} bytes')
        self.encrypted = b[80] >> 1 & 1
        nseeds = struct.unpack_from('<I', b, 84)[0] if self.version >= 4 else 0
        self.part_size = struct.unpack_from('<Q', b, 88)[0] if self.version >= 3 and nparts > 1 else 1 << 64
        nover = struct.unpack_from('<I', b, 96)[0] if self.version >= 5 else 0
        o = hsz; self.ids = [b[o + 12 * i:o + 12 * i + 12] for i in range(n)]; o += 12 * n
        self.ranges = [(int.from_bytes(b[o + 10 * i:o + 10 * i + 5], 'big'), int.from_bytes(b[o + 10 * i + 5:o + 10 * i + 10], 'big')) for i in range(n)]; o += 10 * n + 4 * nseeds + 4 * nover
        self.blocks = []
        for i in range(nblk):
            e = b[o + 12 * i:o + 12 * i + 12]
            self.blocks.append((int.from_bytes(e[:5], 'little'), int.from_bytes(e[5:8], 'little'), int.from_bytes(e[8:11], 'little'), e[11]))
        o += 12 * nblk
        self.methods = [b[o + mlen * i:o + mlen * (i + 1)].rstrip(b'\0').decode('latin1') for i in range(nmeth)]
        self.index = {c: i for i, c in enumerate(self.ids)}; self.files = {}
    def of_type(self, t):
        """Indices of the chunks of one EIoChunkType (Unreal Engine 5 numbering: TOC version 4 and later)"""
        return [i for i, c in enumerate(self.ids) if c[11] == t] if self.version >= 4 else []
    def ucas(self, part):
        if part not in self.files: self.files[part] = open(self.path[:-5] + ('.ucas' if not part else f'_s{part}.ucas'), 'rb')
        return self.files[part]
    def read(self, i, decode=None):
        """Chunk i's bytes; Oodle blocks need decode(block bytes, raw length) → bytes (the game's own decoder, OodleHost)"""
        # TOC metadata is unencrypted. Check the selected chunk here: a patch can replace an encrypted library or refer to an encrypted group-only container.
        if self.encrypted and not self.key: raise ValueError(f'{self.path}: the container is encrypted and no key was given')
        off, ln = self.ranges[i]; first = off // self.block_size; out = []
        for k in range(first, (off + ln - 1) // self.block_size + 1 if ln else first):
            at, size, raw, m = self.blocks[k]; f = self.ucas(at // self.part_size); f.seek(at % self.part_size)
            d = f.read((size + 15) & ~15 if self.encrypted else size)
            if self.encrypted: d = aes_decrypt(self.key, d)[:size]
            meth = self.methods[m - 1] if m else ''
            if not meth: out.append(d[:raw])
            elif _builtin_decode(meth): out.append(_builtin_decode(meth)(d, raw))
            elif method_key(meth) in DECODER_METHODS:
                if not decode: raise ValueError(f'{self.path}: chunk {i} is {meth}-compressed and no decoder was given')
                out.append(decode(d, raw))
            else: raise ValueError(f'{self.path}: compression method {meth!r} is not read')
        s = off - first * self.block_size
        return b''.join(out)[s:s + ln]

def io_library_name(toc, i, names):
    """A shader library chunk's archive name: Unreal makes its chunk ID from CityHash64 of "<library>-<format>" lowercased, in UTF-16 (FINAL FANTASY RESONANCE: global-sf_glsl_switch-sp_glsl_switch
    → be76feab0415c156, the hash's bytes in memory order), names = the candidate "ShaderArchive-<library>-<format>" names (the RomFS manifests list them); a chunk none matches is named by its ID"""
    h = toc.ids[i][:8]
    for n in names:
        if city64(n[len('ShaderArchive-'):].lower().encode('utf-16-le')).to_bytes(8, 'little') == h: return n
    return f'ShaderArchive-IoStore-{h.hex()}'

def io_archive(toc, i, decode, chunk=None):
    """An IoStore shader library (Unreal Engine 5: FIoStoreShaderCodeArchive) as a version 2 shader code archive with every shader decoded, the form the shader tools read.
    The library chunk: u32 version (1), shader map hashes (20 bytes each), shader hashes (20 each), the shader groups' chunk IDs (12 each), shader map entries {u32 first index, u32 shader count},
    shader entries (u64: frequency in bits 0-3, group in 4-33, offset in the group's decoded bytes from bit 34), group entries {u32 first index, u32 shader count, u32 raw size, u32 stored size},
    shader indices (u32): each a u32 count and its elements. Each group is one ShaderCode chunk holding its shaders end to end, Oodle-compressed as a whole when its stored size is below its raw
    size (FINAL FANTASY RESONANCE: 5,919 groups of 74,244 shaders); a shader runs to the next shader's offset in its group, or to the group's end. chunk(chunk ID) → (container, index) looks a
    group up in every container under the RomFS: a patch container's library lists the groups it did not change from the base container's"""
    r = R(toc.read(i, decode))
    if r.take('<I') != 1: raise ValueError(f'{toc.path}: shader library chunk {i} is not version 1')
    maph = r.raw(20 * r.take('<I')); nsh = r.take('<I'); shh = r.raw(20 * nsh)
    gids = [r.raw(12) for _ in range(r.take('<I'))]
    maps = [r.take('<II') for _ in range(r.take('<I'))]
    n = r.take('<I'); ents = struct.unpack_from(f'<{n}Q', r.b, r.o); r.o += 8 * n
    groups = [r.take('<IIII') for _ in range(r.take('<I'))]
    k = r.take('<I'); idx = struct.unpack_from(f'<{k}I', r.b, r.o); r.o += 4 * k
    if r.o != len(r.b) or n != nsh or len(gids) != len(groups): raise ValueError(f'{toc.path}: shader library chunk {i} does not parse')
    code = [None] * n
    for g, (gid, (first, cnt, raw, stored)) in enumerate(zip(gids, groups)):
        owner = chunk(gid) if chunk else (toc, toc.index.get(gid))
        if not owner or owner[1] is None: raise ValueError(f'{toc.path}: shader group {g} ({gid.hex()}) is in no container under the RomFS')
        d = owner[0].read(owner[1], decode)
        if len(d) != stored: raise ValueError(f'{toc.path}: shader group {g} is {len(d)} bytes, its entry says {stored}')
        if stored < raw: d = decode(d, raw)
        mine = sorted(((ents[s] >> 34, s) for s in idx[first:first + cnt]))
        for (at, s), (nxt, _) in zip(mine, mine[1:] + [(raw, None)]):
            if (ents[s] >> 4) & 0x3FFFFFFF != g: raise ValueError(f'{toc.path}: shader {s} is listed in group {g} but names another')
            code[s] = d[at:nxt]
    if any(c is None for c in code): raise ValueError(f'{toc.path}: {sum(c is None for c in code)} shaders in no group')
    out, off = bytearray(struct.pack('<II', ARCHIVE_VERSION, len(maph) // 20) + maph + struct.pack('<I', n) + shh + struct.pack('<I', len(maps))), 0
    for a, c in maps: out += struct.pack('<IIII', a, c, 0, 0)
    out += struct.pack('<I', n)
    for e, c in zip(ents, code): out += struct.pack('<QIIB', off, len(c), len(c), e & 0xF); off += len(c)
    out += struct.pack('<I', 0) + struct.pack(f'<I{len(idx)}I', len(idx), *idx)
    return bytes(out) + b''.join(code)

def mount_order(path):
    """A container's place in the mount stack: the game's container first, then the numbered patch chunks in order. A chunk ID that two containers both have resolves to the later container, as in
    the engine: the update's Glow-Switch_0_P.utoc (LEGO Horizon Adventures) carries the shader libraries' full tables with the base container's Glow-Switch.utoc, and lists the groups it did not
    change with that container's chunk IDs"""
    m = re.search(r'(?:_(\d+))?_P\.utoc$', os.path.basename(path), re.IGNORECASE)
    return (1, int(m.group(1) or 0), path) if m else (0, 0, path)

def io_tocs(romfs):
    """Every IoStore container under the RomFS, in mount order (mount_order): the base game's, then its patch chunks. A shader library's groups may live in any of them. TOC metadata needs no
    key; Toc.read refuses encrypted data when a selected library or group would have to be read"""
    out = []
    for dp, _, fs in os.walk(romfs):
        for f in fs:
            if not f.endswith('.utoc'): continue
            try: out.append(Toc(os.path.join(dp, f)))
            except (OSError, ValueError, struct.error): pass
    return sorted(out, key=lambda t: mount_order(t.path))

def io_shader_tocs(romfs):
    """The IoStore containers under the RomFS that hold Unreal Engine 5 shader libraries"""
    return [t.path for t in io_tocs(romfs) if t.of_type(IO_SHADER_LIBRARY)]

def archive_names(romfs):
    """The shader code archive names ("ShaderArchive-<library>-<format>") the RomFS's manifests list (Unreal's Manifest_UFSFiles_<platform>.txt)"""
    import re
    names = set()
    for f in os.listdir(romfs):
        if f.startswith('Manifest_') and f.endswith('.txt'):
            names |= set(re.findall(r'(ShaderArchive-[\w-]+?)\.ushaderbytecode', open(os.path.join(romfs, f), encoding='utf-8', errors='replace').read()))
    return sorted(names)

def paks(romfs):
    """Every pak under the RomFS"""
    return sorted(os.path.join(dp, f) for dp, _, fs in os.walk(romfs) for f in fs if f.endswith('.pak'))

def inline_shaders(path):
    """Whether a pak keeps its shaders inline in its cooked packages rather than in shader code archives: a legacy pak (version 4, 8 or 9) or a version 11 pak whose index
    names cooked packages (.uexp) and no .ushaderbytecode (OCTOPATH TRAVELER II: bShareMaterialShaderCode off; Guilty Gear Strive: version 9, frozen or not). FINAL FANTASY
    RESONANCE's pak holds configs only (its shaders are in its IoStore container) and Octopath Traveler 0's index is encrypted (reading it takes main's key; it holds the
    archives): neither counts. An encrypted legacy index cannot be named without the key, so it counts as inline, as version 4 always did. Raises UnsupportedPak for an
    Unreal pak this reader does not read, so no caller scans it as a loose file by mistake"""
    with open(path, 'rb') as f: enc, ioff, isz, _, ver, frozen, _, _guid = _footer(f)
    if ver in LEGACY and enc: return True
    if ver in LEGACY:
        pk = Pak(path); names = [n for n, e in pk.files.items() if not e.get('deleted')]; pk.f.close()
        return not any(n.endswith('.ushaderbytecode') for n in names) and any(n.endswith('.uexp') or 'GlobalShaderCache' in n for n in names)
    if enc: return False
    with open(path, 'rb') as f:
        f.seek(ioff); r = R(f.read(isz)); r.fstr(); r.take('<iQ')
        if r.take('<i'): r.take('<QQ'); r.raw(20)
        if not r.take('<i'): return False
        doff, dsz = r.take('<QQ'); f.seek(doff); d = f.read(dsz)
    return b'.ushaderbytecode\0' not in d and b'.uexp\0' in d

def unreal_paks(romfs, inline=None):
    """The paks under the RomFS that Unreal wrote (its magic in the footer; inline None = any, True = those whose shaders are inline in the cooked packages, False = the others, inline_shaders):
    the NSP script decodes the shader code archives of the others (decode_ue_shaders); shader_split.py reads the inline ones file by file (ue_legacy_jobs)"""
    out = []
    for p in paks(romfs):
        try: inl = inline_shaders(p)
        except UnsupportedPak as e: print(f'[RED] {p}: {e}', flush=True); continue
        except (OSError, ValueError, struct.error): continue   # shorter than a footer, or no Unreal pak
        if inline is None or inl == inline: out.append(p)
    return out

def job(romfs, main_nso, work, decode=None):
    """The shader code archives of every pak under the RomFS into <work>/archives, and one Oodle job (<work>/oodle.job) of every compressed shader in them; <work>/job.json lists them.
    The shader libraries of IoStore containers (Unreal Engine 5.6, FINAL FANTASY RESONANCE: no archive in the pak) go there already decoded: their container blocks and shader groups are
    Oodle-compressed, two layers, so they need decode (OodleHost: the game's decoder over a pipe) rather than the job"""
    os.makedirs(os.path.join(work, 'archives'), exist_ok=True)
    img, lo, hi = nso_image(main_nso); key = None; listing, recs = [], []
    tocs = io_tocs(romfs)
    libs = [t for t in tocs if t.of_type(IO_SHADER_LIBRARY)]
    if libs and not decode: raise ValueError(f'{libs[0].path}: IoStore shader libraries need the game\'s decoder (decode)')
    names = archive_names(romfs)
    # Chunk ID → (container, index), newest container first: a patch container's library lists the shader groups it did not change with the base container's chunk IDs
    chunk = {}
    for t in reversed(tocs):
        for k, c in enumerate(t.ids): chunk.setdefault(c, (t, k))
    seen = set()
    for t in reversed(tocs):
        for i in t.of_type(IO_SHADER_LIBRARY):
            if t.ids[i] in seen: continue   # a library the patch container replaces: its chunk ID is the same, and its tables are the current ones
            seen.add(t.ids[i])
            name = io_library_name(t, i, names) + '.ushaderbytecode'; b = io_archive(t, i, decode, chunk.get)
            open(os.path.join(work, 'archives', name), 'wb').write(b)
            listing.append(dict(name=name, pak=os.path.relpath(t.path, romfs), path=f'chunk {t.ids[i].hex()}', shaders=len(archive(b)['shaders']), compressed=0, compression='IoStore, decoded'))
    for pak in unreal_paks(romfs, inline=False):
        with open(pak, 'rb') as f: enc = footer(f)[0]
        if enc and key is None:
            key = find_key(img, lo, hi, pak)
            if key is None: raise ValueError(f'{pak}: the index is encrypted and no window of main decrypts it')
        p = Pak(pak, key)
        for path in sorted(x for x in p.files if x.endswith('.ushaderbytecode')):
            b = p.read(path); a = archive(b); name = os.path.basename(path)
            comp = [i for i, (_, size, raw, _) in enumerate(a['shaders']) if size != raw]
            raws = lz4_shaders(b, a)
            if comp and raws: b = decoded_archive(b, raws); comp, how = [], 'LZ4'   # decoded here: the Oodle job gets none of them
            else: how = 'Oodle' if comp else ''
            open(os.path.join(work, 'archives', name), 'wb').write(b)
            for i in comp:
                off, size, raw, _ = a['shaders'][i]; recs.append((name, i, b[a['code'] + off:a['code'] + off + size], raw))
            listing.append(dict(name=name, pak=os.path.relpath(pak, romfs), path=path, shaders=len(a['shaders']), compressed=len(comp), compression=how))
    with open(os.path.join(work, 'oodle.job'), 'wb') as f:
        f.write(struct.pack('<II', JOB_MAGIC, len(recs)))
        for _, _, c, raw in recs: f.write(struct.pack('<II', len(c), raw)); f.write(c)
    json.dump(dict(archives=listing, records=[(n, i) for n, i, _, _ in recs]), open(os.path.join(work, 'job.json'), 'w'), indent=1)
    return listing, len(recs)

def finish(work, out):
    """The decoded archives into out, from <work>/oodle.job.out (the host's results, in job order)"""
    meta = json.load(open(os.path.join(work, 'job.json')))
    b = open(os.path.join(work, 'oodle.job.out'), 'rb').read() if meta['records'] else struct.pack('<II', OUT_MAGIC, 0)   # no Oodle shader: no host run
    magic, n = struct.unpack_from('<II', b)
    if magic != OUT_MAGIC or n != len(meta['records']): raise ValueError('the job output does not match the job')
    o, dec = 8, {}
    for name, i in meta['records']:
        l = struct.unpack_from('<I', b, o)[0]; o += 4
        if not l: raise ValueError(f'{name}: shader {i} was not decoded')
        dec[(name, i)] = b[o:o + l]; o += l
    os.makedirs(out, exist_ok=True)
    for x in meta['archives']:
        src = open(os.path.join(work, 'archives', x['name']), 'rb').read(); a = archive(src)
        raws = [dec.get((x['name'], i)) or src[a['code'] + off:a['code'] + off + size] for i, (off, size, _, _) in enumerate(a['shaders'])]
        tmp = os.path.join(out, x['name'] + '.partial'); open(tmp, 'wb').write(decoded_archive(src, raws)); os.replace(tmp, os.path.join(out, x['name']))
    return [x['name'] for x in meta['archives']]

def lslg(s):
    """A decoded Switch shader (LSLG): 'LSLG', a stage tag (SV vertex, SP pixel, SC compute, ...), a header with the shader's source name, then u32 code length, the code area,
    u32 control length and the control section (0x880 bytes), and a short tail (24 or 29 bytes). → (tag, control section, code area), or None if the layout differs"""
    if s[:4] != b'LSLG': return None
    k = s.find(b'\x34\x12\x76\x98')
    if k < 8: return None
    nctl, ncode = struct.unpack_from('<I', s, k - 4)[0], struct.unpack_from('<I', s, k + 0x704)[0]
    c = k - 4 - ncode
    if c < 4 or struct.unpack_from('<I', s, c - 4)[0] != ncode or k + nctl > len(s): return None
    return s[4:6].decode('latin1'), s[k:k + nctl], s[c:c + ncode]

if __name__ == '__main__':
    import nso
    try:
        cmd = sys.argv[1] if len(sys.argv) > 1 else ''
        if cmd == 'list':
            img, lo, hi = nso_image(sys.argv[3])
            with open(sys.argv[2], 'rb') as f: enc = footer(f)[0]
            p = Pak(sys.argv[2], find_key(img, lo, hi, sys.argv[2]) if enc else None)
            with open(sys.argv[4], 'w') as f:
                f.write('path\traw\tstored\tmethod\tencrypted\tblocks\n')
                for path in sorted(p.files):
                    e = p.entry(path); f.write(f"{path}\t{e['raw']}\t{e['size']}\t{e['method'] or 'none'}\t{e['encrypted']}\t{len(e['blocks'])}\n")
            used = sorted({p.entry(x)['method'] for x in p.files} - {''})
            print(f'pak version {p.version}, mount {p.mount}, {len(p.files)} files, compression {used}')
        elif cmd == 'job':
            dec = OodleHost(*sys.argv[5:7]) if len(sys.argv) > 6 else None
            try: listing, n = job(*sys.argv[2:5], decode=dec)
            finally:
                if dec: dec.close()
            for x in listing: print(f"{x['name']}: {x['shaders']} shaders, {x['compressed']} compressed")
            print(f'{n} records in {os.path.join(sys.argv[4], "oodle.job")}')
        elif cmd == 'finish':
            print('decoded:', ', '.join(finish(*sys.argv[2:4])))
        else: sys.exit(__doc__ or 'usage: uepak.py list | job | finish (see the header)')
    except nso.Error as e: sys.exit(f'[RED] {e}')   # a damaged main
