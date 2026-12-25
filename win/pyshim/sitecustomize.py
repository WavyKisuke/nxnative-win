# Loaded by every Python the Windows driver starts (win/build_ipa_windows.py puts win/pyshim first on PYTHONPATH), including the child Pythons the pipeline spawns
# (patch_nso.py workers, dmsh_build.py through own_compilers.py, settings.py, ...). It leaves the upstream sources untouched and rewrites, at the subprocess boundary only,
# the commands that name macOS tools:
#   xcrun ...                          → python win/xcrun.py ...            (Metal Developer Tools for Windows, LLVM)
#   .../dmsh_xlate_bin/dmsh_xlate ...  → dotnet .../dmsh_xlate.dll ...      (the committed apphost is a Mach-O; the DLLs are the locked translator build)
#   which <tool>                       → shutil.which                       (dmsh_chain.py fingerprints spirv-cross through `which`)
#   bash .../dm/ios/tools/build_ipa.sh → python win/build_app.py            (the Xcode build, replaced by the LLVM build)
#   python3 ...                        → this Python
# It also makes ctypes.CDLL(None) (macOS's "the process itself", used to look up clonefile) return an empty library instead of raising, so the
# modules that probe for APFS clones import and fall back to plain copies.
import os, sys
# On Linux the driver sets NXW_LINUX: the same mappings hold there (no xcrun, no Xcode, a Mach-O translator apphost), with the Metal tools run under Wine (toolchain.cmd)
if (os.name == 'nt' or os.environ.get('NXW_LINUX')) and not os.environ.get('NXW_SHIM_OFF'):
    import ctypes, shutil, subprocess
    from pathlib import Path
    _WIN = Path(__file__).resolve().parent.parent
    _XCRUN = str(_WIN / 'xcrun.py')
    _BUILD_APP = str(_WIN / 'build_app.py')

    # Text files written as on a Mac: Python on Windows turns '\n' into '\r\n' in text mode, and the host compares lines of the pipeline's tables as they are
    # (an iPad run refused a shader library because inputs.tsv's "game\t<id>\r" did not match, and took c1_full.tsv as stale). Every text-mode open that names no newline writes '\n'.
    import builtins, io
    _open = io.open
    def _lf_open(file, mode='r', buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
        if newline is None and 'b' not in mode and any(c in mode for c in 'wax+'): newline = '\n'
        return _open(file, mode, buffering, encoding, errors, newline, closefd, opener)
    io.open = builtins.open = _lf_open

    # os.replace as on a Mac: Windows refuses to replace a file another thread has open, which POSIX rename allows. The shader build's content-addressed caches
    # (dmsh_mtlcache.py) have threads finish the same entry at once; a replace that keeps failing onto an existing file of the same size is that race, and the copy goes
    import time as _time
    _replace = os.replace
    def _win_replace(src, dst, *a, **k):
        for i in range(20):
            try: return _replace(src, dst, *a, **k)
            except PermissionError:
                if i == 19:
                    try:
                        if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src): os.remove(src); return None
                    except OSError: pass
                    raise
                _time.sleep(0.05 * (i + 1))
    os.replace = _win_replace

    class _NoLib:
        def __getattr__(self, name): raise AttributeError(f'{name} (no process-wide C library on Windows)')
    class _CCCrypt:
        """CommonCrypto's CCCrypt (uepak.py decrypts Unreal pak indexes with AES-256 ECB through it) on Windows' CNG (bcrypt.dll): AES in ECB mode, decrypt and
        encrypt, no padding. The algorithm provider is opened once and reused: a pak key search tries many candidate keys, and opening a provider (and loading
        bcrypt.dll) per candidate dominated it. Only the per-key object is created and destroyed per call"""
        restype = argtypes = None
        _bc = _provider = None
        @classmethod
        def _bcrypt(cls):
            if cls._bc is None:
                bc = ctypes.WinDLL('bcrypt')
                from ctypes import c_long, c_ulong, c_void_p, c_wchar_p, POINTER
                bc.BCryptOpenAlgorithmProvider.restype = c_long
                bc.BCryptOpenAlgorithmProvider.argtypes = [POINTER(c_void_p), c_wchar_p, c_wchar_p, c_ulong]
                bc.BCryptSetProperty.restype = c_long
                bc.BCryptSetProperty.argtypes = [c_void_p, c_wchar_p, c_void_p, c_ulong, c_ulong]
                bc.BCryptGenerateSymmetricKey.restype = c_long
                bc.BCryptGenerateSymmetricKey.argtypes = [c_void_p, POINTER(c_void_p), c_void_p, c_ulong, c_void_p, c_ulong, c_ulong]
                for fn in (bc.BCryptEncrypt, bc.BCryptDecrypt):
                    fn.restype = c_long
                    fn.argtypes = [c_void_p, c_void_p, c_ulong, c_void_p, c_void_p, c_ulong, c_void_p, c_ulong, POINTER(c_ulong), c_ulong]
                bc.BCryptDestroyKey.restype = c_long
                bc.BCryptDestroyKey.argtypes = [c_void_p]
                bc.BCryptCloseAlgorithmProvider.restype = c_long
                bc.BCryptCloseAlgorithmProvider.argtypes = [c_void_p, c_ulong]
                cls._bc = bc
            if cls._provider is None:
                from ctypes import byref, c_void_p, create_unicode_buffer
                h = c_void_p()
                if cls._bc.BCryptOpenAlgorithmProvider(byref(h), ctypes.c_wchar_p('AES'), None, 0): return None
                mode = create_unicode_buffer('ChainingModeECB')
                if cls._bc.BCryptSetProperty(h, ctypes.c_wchar_p('ChainingMode'), mode, ctypes.sizeof(mode), 0):
                    cls._bc.BCryptCloseAlgorithmProvider(h, 0); return None
                cls._provider = h
            return cls._bc
        def __call__(self, op, alg, options, key, keylen, iv, data, datalen, out, outlen, moved):
            if alg != 0 or options not in (0, 2): return -4301   # kCCUnimplemented: only AES (0) in ECB mode (2), unpadded
            bc = self._bcrypt()
            if bc is None: return -4300
            from ctypes import byref, c_ulong, c_void_p
            def as_bytes(v, n):
                if isinstance(v, (bytes, bytearray, memoryview)): return bytes(v)[:n]
                return ctypes.string_at(v, n)   # an address, when the caller's argtypes converted the buffer
            k = ctypes.create_string_buffer(as_bytes(key, keylen), keylen)
            src = ctypes.create_string_buffer(as_bytes(data, datalen), datalen)
            hk, res = c_void_p(), c_ulong()
            if bc.BCryptGenerateSymmetricKey(self._provider, byref(hk), None, 0, k, keylen, 0): return -4300
            try:
                fn = bc.BCryptDecrypt if op == 1 else bc.BCryptEncrypt
                if fn(hk, src, datalen, None, None, 0, out, outlen, byref(res), 0): return -4300
            finally:
                bc.BCryptDestroyKey(hk)
            target = getattr(moved, '_obj', None)
            if target is None: target = getattr(moved, 'contents', None)
            if target is not None: target.value = res.value
            return 0
    class _LibSystem:
        CCCrypt = _CCCrypt()
    # The CCCrypt/CNG fake and the empty process library are Windows-only: on Linux (NXW_LINUX) this shim is
    # loaded for the subprocess mappings alone, and answering libSystem.B.dylib there hijacked uepak.py's AES
    # provider probe away from OpenSSL libcrypto into _CCCrypt, which died on ctypes.WinDLL (absent on Linux;
    # Guilty Gear universal run #11). NXW_CCCRYPT_SHIM=1 forces it on, for the shim's own test on a Linux VM.
    _CCCRYPT_SHIM = os.name == 'nt' or os.environ.get('NXW_CCCRYPT_SHIM') == '1'
    _CDLL = ctypes.CDLL
    def _cdll(name, *a, **k):
        if _CCCRYPT_SHIM and name is None: return _NoLib()
        if _CCCRYPT_SHIM and isinstance(name, str) and name.endswith('libSystem.B.dylib'): return _LibSystem()
        return _CDLL(name, *a, **k)
    ctypes.CDLL = _cdll

    _XC = {}
    def _xcrun_direct(rest):
        """xcrun -sdk <sdk> metal / metallib ... straight to the Windows Metal tool, without a Python per call (a shader build makes thousands of them: about 0.1 s each).
        None for anything else, which goes through win/xcrun.py"""
        if len(rest) < 3 or rest[0] not in ('-sdk', '--sdk') or rest[2] not in ('metal', 'metallib'): return None
        if 'mod' not in _XC:
            sys.path.insert(0, str(_WIN)); import xcrun as _x, toolchain as _t; _XC['mod'] = (_x, _t)
        x, t = _XC['mod']; sdk, tool = rest[1], rest[2]
        key = (sdk, tool)
        if key not in _XC: _XC[key] = t.metal_tool(sdk, tool)
        exe = _XC[key]
        if not exe: return None
        return t.cmd(exe) + (x.metal_args(sdk, rest[3:]) if tool == 'metal' else rest[3:])

    def _map(args):
        if isinstance(args, (str, bytes)) or not args: return args
        args = [os.fspath(a) if isinstance(a, os.PathLike) else a for a in args]
        if not isinstance(args[0], str): return args
        head = args[0].replace('\\', '/'); base = head.rsplit('/', 1)[-1].lower()
        if base in ('xcrun', 'xcrun.exe'): return _xcrun_direct(args[1:]) or [sys.executable, _XCRUN] + args[1:]
        if base == 'nxw_oodle_host': return [sys.executable, str(_WIN / 'oodle_emu.py')] + args[1:]   # the Mac host's decoder tool mode, emulated
        if base == 'dmsh_xlate' and '/dmsh_xlate_bin/' in head: return [shutil.which('dotnet') or 'dotnet', args[0] + '.dll'] + args[1:]
        if base in ('python3', 'python3.exe'): return [sys.executable] + args[1:]
        if base in ('bash', 'bash.exe') and len(args) > 1 and args[1].replace('\\', '/').endswith('dm/ios/tools/build_ipa.sh'): return [sys.executable, _BUILD_APP] + args[2:]
        if base == 'which' and len(args) == 2: return [sys.executable, '-c', 'import shutil,sys; p=shutil.which(sys.argv[1]); print(p or ""); sys.exit(0 if p else 1)', args[1]]
        return args

    # NXW_AUTO_SDK_CUTS (a JSON file the Windows driver writes, win/sdk_auto_cuts.py): {sdk build ID: [[offset, old, new, reason], ...]} for sdk builds dm/tools/sdk_patches.py does not
    # register. patch_nso.py loads sdk_patches.py by its path (importlib.util.spec_from_file_location); its CUTS gain these entries, never replacing a registered build's
    # NXW_MOD_CUTS (win/mods.py through the driver): {"extend": {build ID: cuts}, "new": {build ID: cuts}}: a mod's code patches join the cuts of the patch file that registers the
    # build (extend), or sdk_patches.py's table when none does (new), so patch_nso.py's one-claim-per-build rule holds
    if os.environ.get('NXW_AUTO_SDK_CUTS') or os.environ.get('NXW_MOD_CUTS'):
        import importlib.util, json
        _sffl = importlib.util.spec_from_file_location
        def _json(var):
            try: return json.loads(Path(os.environ[var]).read_text(encoding='utf-8')) if os.environ.get(var) else {}
            except (OSError, ValueError): return {}
        def _spec_from_file_location(name, location=None, *a, **k):
            spec = _sffl(name, location, *a, **k)
            loc = os.fspath(location).replace(chr(92), '/') if location else ''
            if spec and name.startswith('patches_') and (loc.endswith('dm/tools/sdk_patches.py') or loc.endswith('/patches.py')):
                load = spec.loader.exec_module
                def exec_module(m):
                    load(m)
                    if not hasattr(m, 'CUTS'): m.CUTS = {}
                    mods = _json('NXW_MOD_CUTS')
                    if loc.endswith('dm/tools/sdk_patches.py'):
                        for bid, cuts in _json('NXW_AUTO_SDK_CUTS').items(): m.CUTS.setdefault(bid, [tuple(c) for c in cuts])
                        for bid, cuts in mods.get('new', {}).items(): m.CUTS.setdefault(bid, [tuple(c) for c in cuts])
                    for bid, cuts in mods.get('extend', {}).items():
                        if bid in m.CUTS: m.CUTS[bid] = list(m.CUTS[bid]) + [tuple(c) for c in cuts]
                spec.loader.exec_module = exec_module
            return spec
        importlib.util.spec_from_file_location = _spec_from_file_location

    # The Mac shader libraries (xcrun -sdk macosx metal / metallib … -o <file>): the iOS build never packs them, and what it reads from the Mac outputs (c1_guard.py, cb_extent.py)
    # is the MSL and the JSON beside them. An empty file is written in place of each, with no process at all (starting one costs about 0.35 s here, as much as the compile),
    # which halves the shader stage. NXW_MAC_METAL=1 compiles them for real
    _run = subprocess.run
    def _one_launch(args, a, k):
        """NXW_METAL_ONE_LAUNCH=1: ios_metal.compile's two launches per shader (metal -c msl -o air, then
        metallib air -o lib) as one: metal without -c compiles and links straight to a metallib (the man
        page's no-stage mode), parked beside the .air; the metallib call then just moves it into place.
        On Linux each launch is a Wine start, so this halves that tax. Any failure falls back to the
        original two launches. Opt-in until an A/B run proves byte-identical libraries on metal.exe"""
        if os.environ.get('NXW_METAL_ONE_LAUNCH') != '1': return None
        if not (isinstance(args, (list, tuple)) and len(args) > 4 and isinstance(args[0], str)
                and args[0].replace('\\', '/').rsplit('/', 1)[-1].lower() in ('xcrun', 'xcrun.exe')
                and args[1] in ('-sdk', '--sdk') and str(args[2]).startswith('iphone') and '-o' in args):
            return None
        args = [os.fspath(x) if isinstance(x, os.PathLike) else x for x in args]
        out = args[args.index('-o') + 1]
        if args[3] == 'metallib':
            pending = args[4] + '.one-launch.metallib' if len(args) > 4 else ''
            if pending and os.path.isfile(pending):
                os.replace(pending, out)
                return subprocess.CompletedProcess(args, 0, b'' if not k.get('text') else '', b'' if not k.get('text') else '')
            return None
        if args[3] != 'metal' or '-c' not in args: return None
        sources = [x for x in args[4:] if isinstance(x, str) and x.endswith('.metal')]
        if len(sources) != 1: return None
        pending = out + '.one-launch.metallib'
        linked = [x for x in args if x != '-c']
        linked[linked.index('-o') + 1] = pending
        try:
            r = _run(_map(linked), *a, **{**k, 'check': False})
        except OSError:
            return None
        if r.returncode == 0 and os.path.isfile(pending) and os.path.getsize(pending) > 0:
            with _open(out, 'wb'): pass   # the .air placeholder the caller may stat/delete; the library is parked beside it
            return subprocess.CompletedProcess(args, 0, r.stdout, r.stderr)
        try: os.unlink(pending)
        except OSError: pass
        return None   # fall back to metal -c + metallib, exactly as without the switch
    def _run_fast(args, *a, **k):
        one = _one_launch(args, a, k)
        if one is not None: return one
        if (not os.environ.get('NXW_MAC_METAL') and isinstance(args, (list, tuple)) and len(args) > 4 and isinstance(args[0], str)
                and args[0].replace('\\', '/').rsplit('/', 1)[-1].lower() in ('xcrun', 'xcrun.exe') and args[1] in ('-sdk', '--sdk') and str(args[2]).startswith('macosx')
                and args[3] in ('metal', 'metallib') and '-o' in args):
            out = os.fspath(args[list(args).index('-o') + 1])
            with _open(out, 'wb'): pass
            return subprocess.CompletedProcess(args, 0, b'' if not k.get('text') else '', b'' if not k.get('text') else '')
        return _run(args, *a, **k)
    subprocess.run = _run_fast

    _init = subprocess.Popen.__init__
    def _popen_init(self, args, *a, **k):
        if os.environ.get('NXW_SHIM_TRACE'): print('nxw shim:', args, '->', _map(args), file=sys.stderr)
        _init(self, _map(args), *a, **k)
    subprocess.Popen.__init__ = _popen_init
