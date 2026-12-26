#!/usr/bin/env python3
# Unit tests of the Windows port's pure-Python parts (no SDK, Metal tools or game files needed): python win/tests/test_win.py
import io, lzma, os, plistlib, struct, subprocess, sys, tempfile, unittest, zlib, zipfile
from pathlib import Path
WIN = Path(__file__).resolve().parents[1]
REPO = WIN.parent
sys.path.insert(0, str(WIN)); sys.path.insert(0, str(WIN / 'sdk'))
import xcrun, build_app, extract_xip, toolchain, build_ipa_windows, merge_shader_shards
from unittest import mock


class Xcrun(unittest.TestCase):
    def test_ios_min_becomes_target(self):
        a = xcrun.metal_args('iphoneos', ['-c', '-mios-version-min=18.0', '-fmetal-math-mode=relaxed', 'x.metal', '-o', 'x.air'])
        i = a.index('-target'); self.assertEqual(a[i + 1], 'air64-apple-ios18.0')
        self.assertNotIn('-mios-version-min=18.0', a)

    def test_macos_gets_default_target(self):
        a = xcrun.metal_args('macosx', ['-c', '-fpreserve-invariance', 'x.metal', '-o', 'x.air'])
        self.assertEqual(a[0], '-target'); self.assertTrue(a[1].startswith('air64-apple-macos'))

    def test_version_query_untouched(self):
        self.assertEqual(xcrun.metal_args('iphoneos', ['--version']), ['--version'])


class WineSpeed(unittest.TestCase):
    def test_linux_oversubscribes_workers_for_wine_launches(self):
        self.assertEqual(build_ipa_windows.shader_workers(4, windows=False), 12)
        self.assertEqual(build_ipa_windows.shader_workers(4, windows=True), 12)
        self.assertEqual(build_ipa_windows.shader_workers(16, windows=False), 48)

    @unittest.skipIf(os.name == 'nt', 'Wine is the off-Windows route')
    def test_wine64_preferred_and_env_defaults(self):
        with mock.patch.object(toolchain.shutil, 'which', side_effect=lambda n: '/usr/bin/' + n), \
             mock.patch.object(toolchain, 'setting', return_value=None):
            self.assertEqual(toolchain.wine(), '/usr/bin/wine64')
            self.assertEqual(toolchain.cmd('/tools/metal.exe'), ['/usr/bin/wine64', '/tools/metal.exe'])
        env = {k: v for k, v in os.environ.items() if not k.startswith('WINE')}
        r = subprocess.run([sys.executable, '-c',
                            'import sys; sys.path.insert(0, %r); import toolchain, os;'
                            'print(os.environ.get("WINEDEBUG"), os.environ.get("WINEFSYNC"), os.environ.get("WINEDLLOVERRIDES"))' % str(WIN)],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.stdout.strip(), '-all 1 mscoree,mshtml=', r.stderr)

    def test_universal_workflow_cross_os_cache_and_persistent_wineserver(self):
        y = (REPO / '.github/workflows/universal-ipa.yml').read_text()
        self.assertIn('shader-Linux-${{ inputs.title_id }}', y)    # Windows job may restore the Linux cache
        self.assertIn('shader-Windows-${{ inputs.title_id }}', y)  # Linux job may restore the Windows cache
        self.assertIn('wineserver -p', y)
        self.assertIn('WINEFSYNC: "1"', y)


class Mcpu(unittest.TestCase):
    def test_falls_back_when_clang_rejects_apple_a18(self):
        seen = []
        def fake_run(args, **kw):
            cpu = next(a.split('=', 1)[1] for a in args if a.startswith('-mcpu='))
            seen.append(cpu)
            return subprocess.CompletedProcess(args, 0 if cpu == 'apple-a16' else 1)
        self.assertEqual(build_app.pick_mcpu('clang', 'arm64-apple-ios26.0', run=fake_run), 'apple-a16')
        self.assertEqual(seen, ['apple-a18', 'apple-a17', 'apple-a16'])

    def test_newest_accepted_wins(self):
        ok = lambda args, **kw: subprocess.CompletedProcess(args, 0)
        self.assertEqual(build_app.pick_mcpu('clang', 'arm64-apple-ios26.0', run=ok), 'apple-a18')


class TbdTargets(unittest.TestCase):
    def test_arm64e_x1_slice_renamed_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as d:
            sdk = Path(d)
            (sdk / 'Foundation.tbd').write_text('--- !tapi-tbd\ntbd-version: 4\ntargets: [ arm64e-ios, arm64e.x1-ios ]\nexports:\n  - targets: [ arm64-ios, arm64e-ios, arm64e.x1-ios ]\n    symbols: [ _x ]\n')
            (sdk / 'OnlyX1.tbd').write_text('targets: [ arm64e.x1-ios ]\n')   # renaming, not deleting, keeps the list non-empty
            (sdk / 'Plain.tbd').write_text('targets: [ arm64-ios ]\n')
            (sdk / 'notes.txt').write_text('targets: [ arm64e.x1-ios ]\n')
            self.assertEqual(toolchain.fix_tbd_targets(sdk), 2)
            self.assertIn('targets: [ arm64e-ios ]', (sdk / 'Foundation.tbd').read_text())
            self.assertIn('targets: [ arm64-ios, arm64e-ios ]', (sdk / 'Foundation.tbd').read_text())
            self.assertEqual((sdk / 'OnlyX1.tbd').read_text(), 'targets: [ arm64e-ios ]\n')
            self.assertEqual((sdk / 'Plain.tbd').read_text(), 'targets: [ arm64-ios ]\n')
            self.assertIn('arm64e.x1', (sdk / 'notes.txt').read_text())   # only stubs are rewritten
            self.assertEqual(toolchain.fix_tbd_targets(sdk), 0)   # idempotent


class Shim(unittest.TestCase):
    def run_mapped(self, code):
        env = dict(os.environ, PYTHONPATH=str(WIN / 'pyshim'), NXW_SHIM_TRACE='1')
        return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)

    @unittest.skipUnless(os.name == 'nt', 'the shim is active on Windows only')
    def test_which_python3_and_cdll(self):
        r = self.run_mapped('import subprocess, ctypes, sys\n'
                            'p = subprocess.run(["which", "python"], capture_output=True, text=True); print("which", p.returncode, bool(p.stdout.strip()))\n'
                            'p = subprocess.run(["python3", "-c", "print(42)"], capture_output=True, text=True); print("py3", p.stdout.strip())\n'
                            'print("clone", getattr(ctypes.CDLL(None), "clonefile", None))')
        self.assertIn('which 0 True', r.stdout, r.stderr); self.assertIn('py3 42', r.stdout); self.assertIn('clone None', r.stdout)

    def test_cccrypt_shim_reuses_one_cng_provider(self):
        # The CNG calls are faked (this VM is Linux): what is checked is the shim's own logic -- one provider for many candidate keys,
        # ECB mode set once, a key object per call, decrypt direction and the moved count. Real bcrypt.dll stays unproven off Windows.
        code = (
            'import ctypes, os\n'
            'os.environ["NXW_LINUX"] = "1"\n'
            'calls = []\n'
            'class Fake:\n'
            '    def __init__(self):\n'
            '        def open_provider(h, alg, impl, flags):\n'
            '            calls.append(("open", alg.value)); h._obj.value = 11; return 0\n'
            '        def set_property(h, prop, val, size, flags):\n'
            '            calls.append(("prop", h.value, prop.value, val.value)); return 0\n'
            '        def gen_key(h, hk, obj, objsize, key, keylen, flags):\n'
            '            calls.append(("key", h.value, keylen)); hk._obj.value = 22; return 0\n'
            '        def decrypt(hk, src, srclen, pad, iv, ivlen, out, outlen, res, flags):\n'
            '            calls.append(("decrypt", hk.value, srclen, outlen)); ctypes.memmove(ctypes.addressof(out), b"X" * srclen, srclen); res._obj.value = srclen; return 0\n'
            '        def encrypt(*a):\n'
            '            calls.append(("encrypt",)); return 0\n'
            '        def destroy(hk):\n'
            '            calls.append(("destroy", hk.value)); return 0\n'
            '        def close(h, flags):\n'
            '            calls.append(("close",)); return 0\n'
            '        self.BCryptOpenAlgorithmProvider = open_provider\n'
            '        self.BCryptSetProperty = set_property\n'
            '        self.BCryptGenerateSymmetricKey = gen_key\n'
            '        self.BCryptDecrypt = decrypt\n'
            '        self.BCryptEncrypt = encrypt\n'
            '        self.BCryptDestroyKey = destroy\n'
            '        self.BCryptCloseAlgorithmProvider = close\n'
            'ctypes.WinDLL = lambda name: Fake()\n'
            'import sitecustomize\n'
            'cc = ctypes.CDLL("/usr/lib/libSystem.B.dylib").CCCrypt\n'
            'for _ in range(3):\n'
            '    out = ctypes.create_string_buffer(16); moved = ctypes.c_size_t()\n'
            '    status = cc(1, 0, 2, bytes(range(32)), 32, None, bytes(16), 16, out, 16, ctypes.byref(moved))\n'
            '    assert status == 0 and moved.value == 16 and out.raw == b"X" * 16, (status, moved.value, out.raw)\n'
            'print(calls)\n'
        )
        env = dict(os.environ, PYTHONPATH=str(WIN / 'pyshim'), NXW_LINUX='1', NXW_CCCRYPT_SHIM='1')
        r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("('open'"), 1, r.stdout)
        self.assertIn("('prop', 11, 'ChainingMode', 'ChainingModeECB')", r.stdout)
        self.assertEqual(r.stdout.count("('key', 11, 32)"), 3, r.stdout)
        self.assertEqual(r.stdout.count("('decrypt', 22, 16, 16)"), 3, r.stdout)
        self.assertNotIn('encrypt', r.stdout)
        self.assertNotIn('close', r.stdout)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the Linux shim shape')
    def test_linux_shim_does_not_fake_libsystem(self):
        # Run #11: NXW_LINUX loads this shim for the subprocess mappings, but its Windows CNG CCCrypt fake
        # answered uepak.py's libSystem.B.dylib probe and died on ctypes.WinDLL. On Linux the fake stays off
        # (NXW_CCCRYPT_SHIM=1 forces it for the CNG test above), so the probe fails as absent and uepak
        # falls through to OpenSSL libcrypto.
        code = ('import ctypes\n'
                'try:\n'
                '    ctypes.CDLL("/usr/lib/libSystem.B.dylib")\n'
                '    print("faked")\n'
                'except OSError:\n'
                '    print("absent")\n')
        env = dict(os.environ, PYTHONPATH=str(WIN / 'pyshim'), NXW_LINUX='1')
        env.pop('NXW_CCCRYPT_SHIM', None)
        r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'absent')

    @unittest.skipUnless(os.name == 'nt', 'the shim is active on Windows only')
    def test_xlate_and_build_ipa_mapping(self):
        r = self.run_mapped('import sitecustomize, subprocess\n'
                            'try: subprocess.run(["C:/r/dm/gfx/tools/dmsh_xlate_bin/dmsh_xlate", "--source-sha"])\nexcept OSError: pass\n'
                            'try: subprocess.run(["bash", "C:/r/dm/ios/tools/build_ipa.sh", "out.ipa"], capture_output=True)\nexcept OSError: pass\n')
        self.assertIn("dmsh_xlate.dll', '--source-sha']", r.stderr)
        self.assertIn("build_app.py', 'out.ipa']", r.stderr)


class OodleEmu(unittest.TestCase):
    def module(self, name, oodle=False, exports=None):
        # A synthetic module image: MOD0 + .eh_frame_hdr (two functions) + read-only data; with oodle, the function at 0x40
        # takes the address of "OodleLZ_Decompress" (adrp x0, page 0x1000; add x0, x0, #0), as the library's profiler scope does
        import types
        img = bytearray(0x4000)
        img[0x100:0x104] = b'MOD0'; struct.pack_into('<i', img, 0x110, 0x100)   # MOD0 at 0x100, .eh_frame_hdr at 0x200
        img[0x201:0x204] = bytes([3, 3, 3])                                     # udata4 encodings, no application
        struct.pack_into('<II', img, 0x204, 0, 2)
        struct.pack_into('<IIII', img, 0x20c, 0, 0, 0x40, 0)                    # function starts 0 and 0x40
        if oodle:
            img[0x1000:0x1013] = b'OodleLZ_Decompress\0'
            struct.pack_into('<II', img, 0x40, 0xB0000000, 0x91000000)
        return types.SimpleNamespace(name=name, img=bytes(img), mod0=0x100, exports=exports or {},
                                     text_end=0x800, ro_off=0x1000, data_off=0x2000, base=0)

    def test_finder_searches_every_module_main_first(self):
        import oodle_emu   # importable without Unicorn: only Decoder needs it
        main, sub = self.module('main'), self.module('subsdk0', oodle=True)
        mod, kind, off, lzd = oodle_emu.find_decoder([main, sub])
        self.assertEqual((mod.name, kind, off, lzd), ('subsdk0', 'OodleLZ_Decompress', 0x40, None))
        mod, kind, off, _ = oodle_emu.find_decoder([self.module('main', oodle=True), sub])
        self.assertEqual((mod.name, off), ('main', 0x40))
        mod, kind, off, _ = oodle_emu.find_decoder([self.module('main', exports={'LZ5_decompress_safe': 0x1234}), sub])
        self.assertEqual((mod.name, kind, off), ('main', 'LZ5_decompress_safe', 0x1234))

    def test_windows_workflows_install_unicorn(self):
        # The emulated decoder (win/oodle_emu.py) imports Unicorn; a Windows job without it dies at the first compressed
        # pak entry and every split job reads as unreadable (Guilty Gear universal run #6, 51 files)
        for wf in ('universal-ipa.yml', 'guilty-gear-windows.yml', 'naruto-storm4-ipa.yml'):
            text = (REPO / '.github/workflows' / wf).read_text()
            for line in text.splitlines():
                if 'pip install lz4' in line: self.assertIn('unicorn', line, f'{wf}: {line.strip()}')
        self.assertIn("'unicorn'", (WIN / 'doctor.py').read_text())

    def test_workflows_pin_spirv_cross(self):
        # The chain lock hashes the shipped Mac spirv-cross binary; a Windows/Linux build passes only as the pinned source
        # (own_compilers.py SPIRV_COMMIT) with --allow-other-spirv-cross. An unpinned clone/apt package failed Guilty Gear run #7
        # at the shader-compile cache check after a 60,378-shader split
        import re
        pin = re.search(r"SPIRV_COMMIT = '([0-9a-f]{40})'", (REPO / 'dm/gfx/tools/own_compilers.py').read_text())[1]
        for wf in ('universal-ipa.yml', 'guilty-gear-windows.yml', 'naruto-storm4-ipa.yml', 'build-nxnative-ipa-linux.yml'):
            text = (REPO / '.github/workflows' / wf).read_text()
            self.assertIn(pin, text, wf)
            self.assertIn('--allow-other-spirv-cross', text, wf)
            self.assertIn('DM_SPIRV_CROSS_COMMIT', text, wf)
            self.assertNotIn('git clone --depth 1 https://github.com/KhronosGroup/SPIRV-Cross.git', text, wf)
            for line in text.splitlines():
                if 'apt-get install' in line or line.strip().endswith('\\'):
                    self.assertNotIn(' spirv-cross ', ' ' + line + ' ', f'{wf}: {line.strip()}')


class HostSources(unittest.TestCase):
    def test_matches_makefile(self):
        files, incs = build_app.host_sources(Path('gen/x'))
        names = {f.name for f in files}
        self.assertIn('main.c', names); self.assertIn('entry.S', names); self.assertNotIn('front_mac.m', names)
        self.assertTrue(any(f.parent.name == 'nvn' for f in files)); self.assertTrue(any('libvpx' in str(f) for f in files))
        self.assertTrue(all(f.exists() for f in files))
        self.assertEqual(incs[0], (REPO / 'dm/gfx/nvn/include').resolve())


class Plist(unittest.TestCase):
    def test_keys(self):
        p = build_app.info_plist('org.nxnative.x', 'Game', '1.2.1', 'public.app-category.games', False, 'en-US', '26.0', '23A1', True)
        self.assertEqual(p['CFBundleExecutable'], 'DmIOS'); self.assertEqual(p['MinimumOSVersion'], '26.0')
        self.assertEqual(p['UIApplicationSceneManifest']['UISceneConfigurations']['UIWindowSceneSessionRoleApplication'][0]['UISceneDelegateClassName'], 'SceneDelegate')
        plistlib.dumps(p, fmt=plistlib.FMT_BINARY)


class SeparateRomfs(unittest.TestCase):
    # --romfs separate sets DM_COPY_ROMFS=NO (scripts/build_ipa_from_nsp.py): build_app.py must leave the game files out of the IPA and pack
    # romfs.id instead, as build_ipa.sh does. It packed the whole RomFS.img anyway, so the universal workflow's separate IPA was 15.8 GB
    # with the same 15.5 GB image uploaded beside it (Guilty Gear run #16)
    def image(self, root):
        sys.path.insert(0, str(REPO / 'dm/tools')); import romfs_image
        src = root / 'romfs'; (src / 'RED').mkdir(parents=True); (src / 'RED/pak.bin').write_bytes(b'game data' * 100)
        img = root / 'RomFS.img'; romfs_image.pack(src, img)
        return romfs_image, src, img

    def test_separate_image_packs_identity_not_the_image(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); romfs_image, src, img = self.image(root); ident = root / 'out/romfs.id'
            maps = build_app.romfs_maps('NO', img, True, ident, '0100AB401F136000', '1.08', 'v524288')
            self.assertEqual(maps, [f'Payload/DmIOS.app/romfs.id={ident}'])
            self.assertTrue(romfs_image.same_identity(ident.read_text(), romfs_image.identity(img)))
            self.assertIn('title=0100AB401F136000', ident.read_text()); self.assertIn('build=v524288', ident.read_text())

    def test_bundled_image_and_separate_folder(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); _, src, img = self.image(root); ident = root / 'romfs.id'
            self.assertEqual(build_app.romfs_maps('YES', img, True, ident, 'T', '1', 'v0'), [f'Payload/DmIOS.app/romfs.img={img}'])
            self.assertEqual(build_app.romfs_maps('YES', src, False, ident, 'T', '1', 'v0'), [f'Payload/DmIOS.app/romfs={src}'])
            self.assertEqual(build_app.romfs_maps('NO', src, False, ident, 'T', '1', 'v0'), [])   # a folder has no identity yet
            self.assertFalse(ident.exists())

    def test_packed_ipa_keeps_shaders_without_game_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); _, src, img = self.image(root)
            app = root / 'DmIOS.app'; app.mkdir(); (app / 'DmIOS').write_bytes(b'exe')
            msl = root / 'b-x'; msl.mkdir(); (msl / 'a_b.metallib').write_bytes(b'shader')
            maps = [f'Payload/DmIOS.app={app}', f'Payload/DmIOS.app/msl/b-x={msl}']
            maps += build_app.romfs_maps('NO', img, True, root / 'romfs.id', 'T', '1', 'v0')
            out = root / 'out.ipa'
            r = subprocess.run([sys.executable, str(REPO / 'dm/ios/tools/pack_ipa.py'), str(out), '--exec', 'Payload/DmIOS.app/DmIOS',
                                '--skip', 'Payload/DmIOS.app/msl', '--skip', 'Payload/DmIOS.app/romfs', '--skip', 'Payload/DmIOS.app/romfs.img',
                                '--skip', 'Payload/DmIOS.app/romfs.id', *maps], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            names = zipfile.ZipFile(out).namelist()
            self.assertIn('Payload/DmIOS.app/msl/b-x/a_b.metallib', names)   # shaders stay in
            self.assertIn('Payload/DmIOS.app/romfs.id', names)
            self.assertFalse([n for n in names if n.endswith(('/romfs', '/romfs.img')) or '/romfs/' in n], names)


    def test_separate_build_import_screen_asks_for_image_not_folder(self):
        # The universal workflow artifact is IPA + "<Game>-RomFS.img": the no-data screen must ask for that image (launcher layout,
        # Import button in Play's place), not the split build's romfs/msl/aoc data folder the artifact does not contain
        pl = build_app.data_help_plist('', 'NO', Path('RomFS.img'), True, 'Guilty-Gear-Strive-USA', 15_494_563_395)
        self.assertEqual(pl, {'NXWSeparateRomFS': True, 'NXWDataSize': '14.4 GB'})
        self.assertEqual(build_app.data_help_plist('1', 'YES', Path('romfs'), False, 'Game', 3 << 30),
                         {'NXWDataFolder': 'Game-data', 'NXWDataSize': '3.0 GB'})
        self.assertEqual(build_app.data_help_plist('', 'YES', Path('romfs'), False, 'Game', 1), {})
        help_m = (REPO / 'win/ios/DataHelp.m').read_text(); main_m = (REPO / 'dm/ios/Sources/main.m').read_text()
        self.assertIn('NXWSeparateRomFS', help_m); self.assertIn('Import game data', help_m)
        self.assertIn('multiplier:2.0 / 3.0', help_m)          # launcher split: card a third, list two thirds
        self.assertIn('prominentGlassButtonConfiguration', help_m)   # Play's glass button, iOS 26
        self.assertNotIn('systemPinkColor', help_m)
        self.assertIn('romfs_image_in', main_m)                  # any .img name in Documents is accepted, no rename
        y = (REPO / '.github/workflows/universal-ipa.yml').read_text()
        self.assertEqual(y.count('INSTALL.txt'), 4)              # written and uploaded by both jobs
        self.assertIn('Import game data', y)

class NroCollection(unittest.TestCase):
    # The Windows/Linux driver inherits upstream rewrite's collect_nros; build_app verifies the manifest landed before gen_embed.
    # Guilty Gear registers only the EOS SDK NRO, which collection refuses (online SDK): 0 mapped + 1 refused is complete, while a
    # missing manifest for a RomFS with .nrr files means collection was skipped and LoadModule would fail on device.
    def fixture(self, root, manifest=None, nrr=True):
        sys.path.insert(0, str(REPO / 'dm/tools')); import romfs_image
        src = root / 'romfs'; (src / 'nro').mkdir(parents=True)
        if nrr: (src / 'game.nrr').write_bytes(b'NRR0' + bytes(0x400))
        img = root / 'RomFS.img'; romfs_image.pack(src, img)
        patched = root / 'patched'; patched.mkdir()
        if manifest is not None: (patched / 'nro.tsv').write_text(manifest)
        return patched, img

    def test_refused_only_manifest_is_complete(self):
        with tempfile.TemporaryDirectory() as d:
            patched, img = self.fixture(Path(d), '# name\tsha256\tsize\tnrr\twhere\nrefused\t' + 'ab' * 32 + '\t128\tgame.nrr\tloose nro/EOSSDK-Switch-Shipping.nro\n')
            self.assertEqual(build_app.nro_manifest(patched), (1, []))
            self.assertIn('0 mapped, 1 refused', build_app.check_nros(patched, img))

    def test_missing_manifest_with_registrations_fails(self):
        with tempfile.TemporaryDirectory() as d:
            patched, img = self.fixture(Path(d))
            self.assertIsNone(build_app.nro_manifest(patched))
            with self.assertRaises(SystemExit): build_app.check_nros(patched, img)

    def test_mapped_nro_needs_rewritten_image(self):
        with tempfile.TemporaryDirectory() as d:
            patched, img = self.fixture(Path(d), 'nro0\t' + 'cd' * 32 + '\t128\tgame.nrr\tloose nro/a.nro\n')
            with self.assertRaises(SystemExit): build_app.check_nros(patched, img)
            (patched / 'nro0.patched.bin').write_bytes(b'rewritten')
            self.assertIn('1 mapped, 0 refused', build_app.check_nros(patched, img))

    def test_no_registrations_no_manifest_ok(self):
        with tempfile.TemporaryDirectory() as d:
            patched, img = self.fixture(Path(d), nrr=False)
            self.assertIn('no .nrr registrations', build_app.check_nros(patched, img))

    def test_driver_verifies_collection(self):
        src = (WIN / 'build_ipa_windows.py').read_text()
        self.assertIn("tab = out / 'nro.tsv'", src); self.assertIn('NRO collection did not run', src)
        self.assertIn('DM_DT_INIT_WATCH', (REPO / 'dm/host/loader.c').read_text())

    def test_module_inits_run_dependencies_first(self):
        # rtld runs the last module first (upstream acd6bd0): run_module_inits must walk the load
        # list in reverse so dependencies initialize before dependents. (Guilty Gear still hangs
        # in main's DT_INIT with sdk/subsdk0 first, so order was not its cause; see the game note.)
        src = (REPO / 'dm/host/loader.c').read_text()
        body = src[src.index('void run_module_inits(void)'):]
        self.assertIn('for (int i = g_nmod - 1; i >= 0; i--)', body[:body.index('\n}')])

    def test_dt_init_hang_diagnostics_wired(self):
        # A DT_INIT hang dump must name the constructor and the SVCs before the wait: the watchdog
        # prints the init_array entry offsets once, and the thread dump prints the SVC history ring
        # that svc_dispatch records (with the lock word on entry for synchronization SVCs).
        loader = (REPO / 'dm/host/loader.c').read_text()
        self.assertIn('init_array[%llu..]', loader)
        svc = (REPO / 'dm/host/hle_svc.c').read_text()
        self.assertIn('void dm_svc_history_dump(void)', svc)
        self.assertIn('svc_hist_pre(num, regs)', svc)
        thread = (REPO / 'dm/host/hle_thread.c').read_text()
        self.assertIn('dm_svc_history_dump();', thread)

    def test_region_cap_and_symbolicated_dump_wired(self):
        # Guilty Gear run #23: legit condvar wait in init_array[13], no address region logged.
        # The profile must not cap the engine region by game_args (nninitStartup reserves it
        # only without the argument); region_cap shrinks the 62 GB request at the host gate,
        # and the hang dump names backtrace frames by nearest defined symbol.
        tsv = (REPO / 'dm/games/0100AB401F136000/game.tsv').read_text()
        self.assertIn('region_cap\t1', tsv)
        self.assertNotIn('-SwitchVirtualAddressSpaceSize', tsv.split('region_cap')[1])
        self.assertIn('DM_GAME_REGION_CAP', (REPO / 'dm/games/game.py').read_text())
        svc = (REPO / 'dm/host/hle_svc.c').read_text()
        self.assertIn('DM_GAME_REGION_CAP || getenv("DM_REGION_CAP")', svc)
        self.assertIn('address region ask', svc)
        self.assertIn('dm_module_nearest_sym', (REPO / 'dm/host/loader.c').read_text())
        self.assertIn('dm_module_nearest_sym(fmod[k]', (REPO / 'dm/host/hle_thread.c').read_text())

    def test_crash_dump_survives_stack_overflow(self):
        # Guilty Gear run #24: region_cap worked, then recursive allocation overflowed the
        # 64 MiB main-thread stack. The crash handler faulted again reading below sp
        # (direct deref, nested SIGBUS blocked while the handler runs) and the 15 s
        # safety alarm landed on the UI thread, which parked in crash_gate's pause():
        # a crash became an indefinite black screen. Stack words are read safely now,
        # a SIGALRM that finds a dump owned exits whoever receives it, and the first
        # guest OutputDebugString lines are always logged (the suppressed 91-char
        # AllocateMemoryPage message is what names the primary failure).
        crash = (REPO / 'dm/host/crash.c').read_text()
        self.assertIn('stack_word(sp, i, &v)', crash)
        self.assertNotIn('((uint64_t *)sp)[i]', crash)
        self.assertIn('if (sig == SIGALRM) _exit(128 + sig);', crash)
        svc = (REPO / 'dm/host/hle_svc.c').read_text()
        self.assertIn('atomic_fetch_add(&ndbg, 1) < 16', svc)
        # And the engine is told the capped size: the qword beside the region out
        # pointer that still holds the original ask is its size global (Pikmin's
        # adjacent base/size layout); equality-validated, logged either way.
        self.assertIn('engine region size told', svc)
        self.assertIn('v != t_rgn_asked', svc)


class IncreasedMemoryLimit(unittest.TestCase):
    # The IPA asks for com.apple.developer.kernel.increased-memory-limit in the executable's ad-hoc signature
    # (win/macho_sign.py, on by default); the signing tool keeps it only when the App ID allows it, and inside
    # LiveContainer the limit is LiveContainer's own App ID's (GetMoreRam + reinstall), which no guest IPA grants.
    def test_signature_carries_and_reads_back_the_entitlement(self):
        import macho_sign
        def seg(name, fileoff, filesize):
            return struct.pack('<II16sQQQQIIII', 0x19, 72, name.ljust(16, b'\0'), 0, 0x4000, fileoff, filesize, 7, 5, 0, 0)
        cmds = seg(b'__TEXT', 0, 0x1000) + seg(b'__LINKEDIT', 0x1000, 0x10) + struct.pack('<IIII', 0x1d, 16, 0x1000, 0x10)
        exe = struct.pack('<IiiIIIII', 0xfeedfacf, 0x0100000c, 0, 2, 3, len(cmds), 0, 0) + cmds
        exe = exe.ljust(0x1000, b'\0') + b'\0' * 0x10   # placeholder signature ld64.lld -adhoc_codesign leaves
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'DmIOS'; f.write_bytes(exe)
            self.assertIsNone(macho_sign.entitlements_of(str(f)))
            ents = {'com.apple.developer.kernel.increased-memory-limit': True}
            macho_sign.sign(str(f), 'org.nxnativewindows.0100ab401f136000', ents)
            self.assertEqual(macho_sign.entitlements_of(str(f)), ents)
            self.assertIn(b'com.apple.developer.kernel.increased-memory-limit</key>', f.read_bytes())

    def test_build_verifies_and_ships_the_entitlements(self):
        build = (WIN / 'build_app.py').read_text()
        self.assertIn("'com.apple.developer.kernel.increased-memory-limit': True", build)
        self.assertIn('macho_sign.entitlements_of', build)          # read back, die if the ask was lost
        self.assertIn("'DmIOS.entitlements'", build)                # plist copy in the bundle for signing tools
        self.assertIn("os.environ.get('NXW_ENTITLEMENTS', '1') != '0'", build)   # on unless --no-entitlements

    def test_install_text_and_launcher_name_the_livecontainer_caveat(self):
        y = (REPO / '.github/workflows/universal-ipa.yml').read_text()
        self.assertEqual(y.count('already asks for Increased Memory Limit'), 2)   # Windows and Linux INSTALL.txt
        self.assertEqual(y.count('GetMoreRam'), 2)
        self.assertIn("LiveContainer's own App ID", y)
        launcher = (WIN / 'ios/Launcher.m').read_text()
        self.assertIn('GetMoreRam', launcher)
        self.assertIn("LiveContainer's own App ID", launcher)


def odc(name, mode, data=b'', ino=1):
    n = name.encode() + b'\0'
    h = b'070707' + b'%06o' % 0 + b'%06o' % ino + b'%06o' % mode + b'%06o' % 0 * 2 + b'%06o' % 1 + b'%06o' % 0 + b'%011o' % 0 + b'%06o' % len(n) + b'%011o' % len(data)
    return h + n + data


class Xip(unittest.TestCase):
    def test_extracts_only_the_sdk(self):
        sdk = './Xcode.app/Contents/Developer/Platforms/iPhoneOS.platform/Developer/SDKs/'
        cpio = (odc('./Xcode.app/Contents/Info.plist', 0o100644, b'skip me') + odc(sdk + 'iPhoneOS.sdk', 0o040755) +
                odc(sdk + 'iPhoneOS.sdk/SDKSettings.json', 0o100644, b'{"Version": "26.0"}', ino=7) +
                odc(sdk + 'iPhoneOS.sdk/usr/lib/libz.tbd', 0o120755, b'libz.1.tbd') + odc(sdk + 'iPhoneOS.sdk/usr/lib/libz.1.tbd', 0o100644, b'targets: [ arm64e-ios, arm64e.x1-ios ]', ino=8) +
                odc(sdk + 'iPhoneOS.sdk/usr/include/canary.h', 0o100644, b'NULLcanary' + b'\0' * 6, ino=9) +   # Xcode 27: a hard link whose bytes another entry carries
                odc('./Xcode.app/Contents/Developer/Platforms/MacOSX.platform/x/canary.h', 0o100644, b'#define REAL 1\n\0', ino=9) +
                odc(sdk + 'iPhoneOS.sdk/F.framework/Versions/Current', 0o120755, b'A') + odc(sdk + 'iPhoneOS.sdk/F.framework/Headers', 0o120755, b'Versions/Current/Headers') +
                odc(sdk + 'iPhoneOS.sdk/F.framework/Versions/A/Headers/f.h', 0o100644, b'int f;', ino=10) +
                odc(sdk + 'iPhoneOS26.0.sdk', 0o120755, b'iPhoneOS.sdk') + odc('TRAILER!!!', 0))
        half = len(cpio) // 2
        body = b'pbzx' + struct.pack('>Q', 1 << 24)
        for part in (cpio[:half], cpio[half:]):
            c = lzma.compress(part, format=lzma.FORMAT_XZ); body += struct.pack('>QQ', 1 << 24, len(c)) + c
        toc = (f'<?xml version="1.0"?><xar><toc><file id="1"><name>Content</name><data><offset>0</offset><length>{len(body)}</length>'
               '<encoding style="application/octet-stream"/></data></file></toc></xar>').encode()
        tc = zlib.compress(toc)
        xip = b'xar!' + struct.pack('>HHQQI', 28, 1, len(tc), len(toc), 0) + tc + body
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'x.xip'; p.write_bytes(xip); out = Path(d) / 'out'
            sys.argv = ['extract_xip.py', str(p), str(out)]
            extract_xip.main()
            self.assertEqual((out / 'iPhoneOS.sdk/SDKSettings.json').read_bytes(), b'{"Version": "26.0"}')
            self.assertEqual((out / 'iPhoneOS.sdk/usr/lib/libz.tbd').read_bytes(), b'targets: [ arm64e-ios ]')   # arm64e.x1 rewritten at extraction
            self.assertFalse((out / 'Info.plist').exists()); self.assertFalse((out / 'iPhoneOS26.0.sdk').exists())
            self.assertEqual((out / 'iPhoneOS.sdk/usr/include/canary.h').read_bytes(), b'#define REAL 1\n\0')
            self.assertEqual((out / 'iPhoneOS.sdk/F.framework/Headers/f.h').read_bytes(), b'int f;')   # a link through a link


class BcSoft(unittest.TestCase):
    """dm/gfx/tex/bc_soft.c, built for this PC as a DLL without a C runtime, against Pillow's BCn decoder: BC1–BC5 within interpolation rounding, BC7 and unsigned BC6H exact.
    Signed BC6H is checked in its modes without deltas (9, 10, 13) only: in the delta modes Pillow does not wrap an endpoint to the endpoint precision as the format specification does"""
    @classmethod
    def setUpClass(cls):
        import ctypes, shutil
        clang = shutil.which('clang') or (r'C:\Program Files\LLVM\bin\clang.exe' if os.path.exists(r'C:\Program Files\LLVM\bin\clang.exe') else None)
        if os.name != 'nt' or not clang: raise unittest.SkipTest('needs clang on Windows')
        cls.tmp = tempfile.mkdtemp(); crt = Path(cls.tmp) / 'crt.c'; dll = Path(cls.tmp) / 'bc.dll'
        crt.write_text('#include <stddef.h>\nvoid *memcpy(void *d, const void *s, size_t n){ char *a=d; const char *b=s; while(n--) *a++=*b++; return d; }\n'
                       'void *memset(void *d, int c, size_t n){ char *a=d; while(n--) *a++=(char)c; return d; }\nint _fltused;\n')
        tex = REPO / 'dm/gfx/tex'
        r = subprocess.run([clang, '--target=x86_64-pc-windows-msvc', '-O2', '-ffreestanding', '-fno-builtin', '-nostdlib', '-shared', '-fuse-ld=lld', '-Wl,/NOENTRY',
                            '-Wl,/EXPORT:bc_soft_block', '-Wl,/EXPORT:bc_soft_out_block', f'-I{tex}', '-o', str(dll), str(tex / 'bc_soft.c'), str(crt)], capture_output=True, text=True)
        if r.returncode: raise unittest.SkipTest('could not build bc_soft.c: ' + r.stderr[-300:])
        cls.lib = ctypes.CDLL(str(dll))

    def block(self, pf, blk, bpp):
        import ctypes
        out = (ctypes.c_uint8 * (16 * bpp))()
        self.assertEqual(self.lib.bc_soft_block(pf, blk, out, 4 * bpp), 0)
        return bytes(out)

    def test_astc(self):
        """BC → ASTC 4x4 (nvn_bc_astc), decoded by texture2ddecoder: BC1 four-colour blocks keep their palette (within 2), other blocks are a close fit and never the error colour"""
        try: import texture2ddecoder
        except ImportError: raise unittest.SkipTest('pip install texture2ddecoder')
        import ctypes, random
        rnd = random.Random(11)
        def astc(pf, b):
            out = (ctypes.c_uint8 * 16)(); self.assertEqual(self.lib.bc_soft_out_block(pf, b, out, 16), 0)
            bgra = texture2ddecoder.decode_astc(bytes(out), 4, 4, 4, 4)
            return bytes(x for i in range(16) for x in (bgra[i * 4 + 2], bgra[i * 4 + 1], bgra[i * 4], bgra[i * 4 + 3]))
        worst = {}
        for pf, size in ((130, 8), (134, 16), (152, 16)):
            errs = []
            for _ in range(400):
                b = bytes(rnd.getrandbits(8) for _ in range(size))
                if pf == 130 and b[0] | b[1] << 8 <= b[2] | b[3] << 8: b = b[2:4] + b[0:2] + b[4:]
                ref, got = self.block(pf, b, 4), astc(pf, b)
                if pf == 130 and b[0] | b[1] << 8 > b[2] | b[3] << 8: self.assertLessEqual(max(abs(x - y) for x, y in zip(ref, got)), 2, 'BC1 palette')
                errs.append(sum((x - y) ** 2 for x, y in zip(ref, got)) / 64)
            mse = sum(errs) / len(errs); worst[pf] = mse
        print('ASTC mean squared error per channel: BC1 %.2f, BC3 %.1f, BC7 %.1f (random blocks)' % (worst[130], worst[134], worst[152]))
        self.assertLess(worst[130], 1.0)
        for _ in range(300):   # opaque BC3 (alpha 255): the colour part is a BC1 palette, fitted with 3-bit weights
            b = bytes([255, 255, 0, 0, 0, 0, 0, 0]) + bytes(rnd.getrandbits(8) for _ in range(8))
            ref, got = self.block(134, b, 4), astc(134, b)
            self.assertLessEqual(max(abs(x - y) for x, y in zip(ref, got)), 24, 'opaque BC3')

    def test_against_pillow(self):
        import random, struct
        from PIL import Image
        rnd = random.Random(7)
        def blk(n): return bytes(rnd.getrandbits(8) for _ in range(n))
        def pil(n, fmt, mode, b): return Image.frombytes(mode, (4, 4), b, 'bcn', (n, fmt)).tobytes()
        for pf, n, fmt, mode, size, bpp, tol in ((130, 1, 'BC1', 'RGBA', 8, 4, 2), (132, 2, 'BC2', 'RGBA', 16, 4, 2), (134, 3, 'BC3', 'RGBA', 16, 4, 2), (140, 4, 'BC4', 'L', 8, 1, 1)):
            for _ in range(300):
                b = blk(size); a, p = self.block(pf, b, bpp), pil(n, fmt, mode, b)
                self.assertLessEqual(max(abs(x - y) for x, y in zip(a, p)), tol, fmt)
        for _ in range(300):
            b = blk(16); a, p = self.block(142, b, 2), pil(5, 'BC5', 'RGB', b)
            self.assertLessEqual(max(max(abs(a[2 * i] - p[3 * i]), abs(a[2 * i + 1] - p[3 * i + 1])) for i in range(16)), 1, 'BC5')
        for m in range(8):
            for _ in range(300):
                b = bytearray(blk(16)); b[0] = (b[0] & ~((1 << (m + 1)) - 1) & 0xff) | (1 << m)
                self.assertEqual(self.block(152, bytes(b), 4), pil(7, 'BC7', 'RGBA', bytes(b)), f'BC7 mode {m}')
        def half(h):
            s = -1 if h & 0x8000 else 1; e = (h >> 10) & 31; mm = h & 1023
            return s * (mm / 1024 * 2 ** -14 if e == 0 else float('inf') if e == 31 else (1 + mm / 1024) * 2 ** (e - 15))
        modes = [0, 1, 0x02, 0x06, 0x0a, 0x0e, 0x12, 0x16, 0x1a, 0x1e, 0x03, 0x07, 0x0b, 0x0f]
        for pf, fmt, which in ((151, 'BC6H', range(14)), (150, 'BC6HS', (9, 10, 13))):
            for mi in which:
                for _ in range(200):
                    b = bytearray(blk(16)); bits = 2 if mi < 2 else 5; b[0] = (b[0] & ~((1 << bits) - 1) & 0xff) | modes[mi]
                    hs = struct.unpack('<64H', self.block(pf, bytes(b), 8)); p = pil(6, fmt, 'RGB', bytes(b))
                    f8 = [max(0, min(255, round(half(hs[4 * i + c]) * 255))) for i in range(16) for c in range(3)]
                    self.assertLessEqual(max(abs(x - y) for x, y in zip(f8, p)), 1, f'{fmt} mode {mi}')


class PackIpa(unittest.TestCase):
    def test_exec_bit_on_windows(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / 'DmIOS.app'; app.mkdir(); (app / 'DmIOS').write_bytes(b'\xcf\xfa\xed\xfe'); (app / 'Info.plist').write_bytes(b'x')
            ipa = Path(d) / 'a.ipa'
            subprocess.run([sys.executable, str(REPO / 'dm/ios/tools/pack_ipa.py'), str(ipa), '--exec', 'Payload/DmIOS.app/DmIOS', f'Payload/DmIOS.app={app}'], check=True, capture_output=True)
            with zipfile.ZipFile(ipa) as z: modes = {i.filename: i.external_attr >> 16 for i in z.infolist()}
            self.assertEqual(modes['Payload/DmIOS.app/DmIOS'] & 0o777, 0o755)
            self.assertEqual(modes['Payload/DmIOS.app/Info.plist'] & 0o777, 0o644 if os.name == 'nt' else modes['Payload/DmIOS.app/Info.plist'] & 0o777)


class MergeShards(unittest.TestCase):
    def test_merge_conflict_and_skips(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); shader = td / 'shader'
            a, b = td / 'a', td / 'b'
            (a / 'cache/b-x').mkdir(parents=True); (a / 'cache/b-x/k_b.json').write_text('{}')
            (a / 'cache/b-x/_b_build.json').write_text('[partial]')
            (b / '0100AB401F136000_build/shader/ios/b-x').mkdir(parents=True)
            (b / '0100AB401F136000_build/shader/ios/b-x/k_b.metallib').write_bytes(b'lib')
            (b / 'ios/b-x.key').parent.mkdir(parents=True); (b / 'ios/b-x.key').write_text('reuse')
            self.assertEqual(merge_shader_shards.merge(shader, [a, b]), 2)
            self.assertTrue((shader / 'cache/b-x/k_b.json').exists())
            self.assertTrue((shader / 'ios/b-x/k_b.metallib').exists())
            self.assertFalse((shader / 'cache/b-x/_b_build.json').exists())
            # a paired pixel shader duplicated into another shard (vs_pad) folds when its bytes agree,
            # and when its JSON differs only in formatting or key order
            (b / 'cache/b-x').mkdir(parents=True); (b / 'cache/b-x/k_b.json').write_text('{}')
            self.assertEqual(merge_shader_shards.merge(shader, [b]), 0)
            (a / 'cache/b-x/j_b.json').write_text('{"a": 1, "b": 2}')
            (b / 'cache/b-x/j_b.json').write_text('{\n "b": 2,\n "a": 1\n}')
            self.assertEqual(merge_shader_shards.merge(shader, [a, b]), 1)
            self.assertTrue((shader / 'cache/b-x/j_b.json').exists())

    def test_conflicting_shader_is_dropped_not_picked(self):
        # run #15: two shards disagreed on a duplicated shader's reflection JSON (compiler identity /
        # side-variant metadata), and the merge died after every shard had succeeded. The key is dropped
        # whole -- b-<chain>/, ios/, CAS index and CAS outputs, restored copies included -- so the final
        # full build recompiles that one shader; other shaders still merge.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); shader = td / 'shader'; a, b = td / 'a', td / 'b'
            key, digest = '1d4555c3e67541fc', 'ab' * 32
            for root, compiler in ((a, 'aaa'), (b, 'bbb')):
                (root / 'cache/b-x').mkdir(parents=True)
                (root / f'cache/b-x/{key}_b.json').write_text('{"chain_compiler": "%s", "bindings": []}' % compiler)
                (root / f'cache/b-x/{key}_b.metallib').write_bytes(b'lib-' + compiler.encode())
                (root / 'ios/b-x').mkdir(parents=True); (root / f'ios/b-x/{key}_b.metallib').write_bytes(b'ios')
                (root / 'cache/cas/index').mkdir(parents=True)
                (root / f'cache/cas/index/{key}.json').write_text('{"digest": "%s"}' % digest)
                (root / f'cache/cas/shader/{digest}/mac').mkdir(parents=True)
                (root / f'cache/cas/shader/{digest}/mac/{key}_b.json').write_text('{}')
            (a / 'cache/b-x/aaaaaaaaaaaaaaaa_b.json').write_text('{}')   # an unduplicated shader still merges
            (shader / 'cache/cas/index').mkdir(parents=True)             # a restored copy is dropped too
            (shader / f'cache/cas/index/{key}.json').write_text('{"digest": "%s"}' % digest)
            out = io.StringIO()
            with mock.patch('sys.stdout', out):
                self.assertEqual(merge_shader_shards.merge(shader, [a, b]), 1)
            self.assertIn(key, out.getvalue()); self.assertIn('chain_compiler', out.getvalue())
            self.assertTrue((shader / 'cache/b-x/aaaaaaaaaaaaaaaa_b.json').exists())
            self.assertEqual([p for p in shader.rglob('*') if key in p.name or digest in p.parts], [])

    def test_conflicting_cas_digest_entry_is_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); shader = td / 'shader'; a, b = td / 'a', td / 'b'
            for root, lib in ((a, b'one'), (b, b'two')):
                (root / 'cache/cas/metallib/ios/ab').mkdir(parents=True)
                (root / 'cache/cas/metallib/ios/ab/cdef.metallib').write_bytes(lib)
                (root / 'cache/b-x').mkdir(parents=True); (root / 'cache/b-x/inputs.tsv').write_text(lib.decode())
                (root / 'cache/cas/metallib/filled.json').write_text('{"%s": 1}' % root)
            self.assertEqual(merge_shader_shards.merge(shader, [a, b]), 0)
            self.assertEqual([p for p in shader.rglob('*') if p.is_file()], [])

    def test_conflicting_non_shader_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); a, b = td / 'a', td / 'b'
            for root, text in ((a, 'one'), (b, 'two')):
                (root / 'cache/b-x').mkdir(parents=True); (root / 'cache/b-x/notes.tsv').write_text(text)
            with self.assertRaises(SystemExit): merge_shader_shards.merge(td / 'shader', [a, b])

    def test_universal_workflow_sharding(self):
        y = (REPO / '.github/workflows/universal-ipa.yml').read_text()
        for want in ('shard-windows:', 'shard-linux:', 'needs: shard-windows', 'needs: shard-linux',
                     '--shader-shard', '--shaders-only', 'merge_shader_shards.py', 'shader-shard-Windows-*',
                     'shader-shard-Linux-*', 'default: "1"'):
            self.assertIn(want, y)


class OneLaunch(unittest.TestCase):
    def test_metal_link_parks_library_metallib_moves_it(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / 'tools/bin').mkdir(parents=True)
            fake = '#!/bin/sh\necho "$0 $@" >> "$FAKE_LOG"\nwhile [ $# -gt 0 ]; do if [ "$1" = -o ]; then echo libbytes > "$2"; fi; shift; done\n'
            for tool in ('metal.exe', 'metallib.exe'):
                f = td / 'tools/bin' / tool; f.write_text(fake); f.chmod(0o755)
            wine = td / 'wine'; wine.write_text('#!/bin/sh\nexec "$@"\n'); wine.chmod(0o755)
            (td / 'x.metal').write_text('kernel void k() {}')
            code = f"""
import subprocess
subprocess.run(['xcrun', '-sdk', 'iphoneos', 'metal', '-c', '-O1', '-mios-version-min=18.0', {str(td / 'x.metal')!r}, '-o', {str(td / 'x.air')!r}], check=True)
subprocess.run(['xcrun', '-sdk', 'iphoneos', 'metallib', {str(td / 'x.air')!r}, '-o', {str(td / 'x.metallib')!r}], check=True)
"""
            env = dict(os.environ, PYTHONPATH=str(WIN / 'pyshim'), NXW_LINUX='1', NXW_METAL_ONE_LAUNCH='1',
                       NXW_METAL_TOOLS=str(td / 'tools'), NXW_WINE=str(wine), FAKE_LOG=str(td / 'log'))
            r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((td / 'x.metallib').read_text().strip(), 'libbytes')
            log = (td / 'log').read_text()
            self.assertEqual(log.count('metal.exe'), 1, log)       # one launch, not two
            self.assertNotIn('metallib.exe', log)
            self.assertNotIn(' -c ', log)                          # link mode, no -c


class HleForceSymbols(unittest.TestCase):
    # load_modules aborts on a duplicate forced-takeover entry (run #31: hle_net.c and
    # hle_offline.c both registered nn::socket::SendTo MsgFlag/SockAddr). Catch it here, in CI,
    # not on device: every HLE_FORCE symbol in dm/host must be registered exactly once,
    # including through wrapper macros (SKF/SSF/PALMA_FAIL/IKB_IGNORE and any future #define
    # whose body is an HLE_FORCE call).
    @staticmethod
    def duplicates(texts):
        import re
        macros = {'HLE_FORCE', 'HLE_FORCE_BIG'}
        for text in texts.values():
            macros.update(re.findall(r'#define\s+(\w+)\([^)]*\)\s+HLE_FORCE(?:_BIG)?\s*\(', text))
        pat = re.compile(r'\b(?:' + '|'.join(sorted(macros)) + r')\s*\(\s*"([^"]+)"')
        seen, dup = {}, {}
        for name, text in texts.items():
            for sym in pat.findall(text):
                if sym in seen: dup.setdefault(sym, [seen[sym]]).append(name)
                else: seen[sym] = name
        return dup

    def test_no_duplicate_forced_takeover_symbols(self):
        host = REPO / 'dm/host'
        texts = {f.name: f.read_text(errors='replace')
                 for f in sorted(host.glob('*.c')) + sorted(host.glob('*.m'))}
        self.assertGreater(len(texts), 10)
        self.assertEqual(self.duplicates(texts), {})

    def test_duplicate_check_catches_a_planted_duplicate(self):
        texts = {'a.c': 'HLE_FORCE("_ZN2nn6socket6SendToEiPKvmNS0_7MsgFlagEPKNS0_8SockAddrEj", "x", long, h_a, int s) { return -1; }',
                 'b.c': '#define SKF(m, cname, ...) HLE_FORCE(m, "y", int, cname, __VA_ARGS__)\n'
                        'SKF("_ZN2nn6socket6SendToEiPKvmNS0_7MsgFlagEPKNS0_8SockAddrEj", h_b, int s) { return -1; }'}
        self.assertEqual(list(self.duplicates(texts)),
                         ['_ZN2nn6socket6SendToEiPKvmNS0_7MsgFlagEPKNS0_8SockAddrEj'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
