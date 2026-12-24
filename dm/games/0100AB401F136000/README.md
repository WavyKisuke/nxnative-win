# Guilty Gear Strive (`0100AB401F136000`)

Base package v524288, display version 1.08, SDK 14.3.0. ARC SYSTEM WORKS' Unreal Engine 4 game (project RED) on NVN. Modules `main`, `subsdk0` and `sdk` are registered in [`game.tsv`](game.tsv); the extracted archive also holds `subsdk1`–`subsdk4`, which the profile does not load. Epic Online Services ships as an NRO the game loads through `nn::ro` (`nro/EOSSDK-Switch-Shipping.nro`; `main` imports 211 `EOS_*` symbols from it), so the NRO collection must find it in the RomFS.

**Status: open.** The profile was imported from WavyKisuke/WavyPorts (based on hidayat077/Polar's survey of the same USA title ID and package version) so the universal Windows + Linux workflow can build this game from an already-extracted prepared archive (`--existing-build`); it has not been brought up or tested in this repository yet, and no shader tables are committed. A build therefore materialises a shader-only working profile under `<id>_build/profile/` and the split writes this build's own tables there. The first extracted-build run (universal workflow run #2, Windows, 2026-12-24) passed staging and the rewrite, then sat at 0% in the shader split: `uepak.py` read only pak versions 4 and 11, so this game's version-9 pak was silently scanned as one 15.5 GB loose file and its inline shaders were never read. Pak version 9 (and 8) support — the legacy per-file index and the frozen memory-image index — is now in `uepak.py` with synthetic tests (`dm/tools/tests/test_uepak_v9.py`); Run #3 then failed at once in the split: the pak index is AES-encrypted and the split opened the pak with no key. The key is the one Unreal embeds in `main` (as for Octopath Traveler 0); `uepak.open_pak` now finds it in the extracted `ExeFS/main` the builder already passes to the split, keeps it in memory only, and logs the source, never the key. Run #4 (Windows, 2026-12-24) then passed staging and the rewrite and failed in the split after 35 s: `main` was given, but no contiguous 32-byte window of it decrypted the index. The likeliest cause is that clang split the `UE_REGISTER_ENCRYPTION_KEY` callback's array into two 16-byte literals it loads and stores together, so no window holds the key; `uepak.code_keys` now reads that shape (and 8-byte chunks, encoded copies, and the other ExeFS modules beside `main` if `main` yields none), the split logs the pak diagnostic before the key search, and a failure names the AES provider, its self-test and every module/stage searched, never the key. This is unverified until the re-run. Whether the index is frozen and which compression methods its entries use is printed by the split's first log line for the pak and is likewise unverified.

## What it needs

| Setting | Where | Why |
|---|---|---|
| `modules main subsdk0 sdk` | [`game.tsv`](game.tsv) | The registered builds of v524288 (1.08); other modules in the archive are not loaded |
| `romfs_marker RED/Content/Paks/pakchunk0-Switch.pak` | `game.tsv` | The one version-9 pak that holds the game (408,330 entries); also the staging check for an extracted archive |
| `mem_reserve 0x1028000000`, `mem_alias 0x1000000000`, `mem_stack 0x10000000`, `app_pool 0xCD500000`, `sys_resource 0x5000000` | `game.tsv` | Memory partition from the imported survey profile; not yet verified by a boot in this repository |
| `pad_layout full` | `game.tsv` | From the imported profile |

## Files and shaders

- One Unreal Engine 4 pak, `RED/Content/Paks/pakchunk0-Switch.pak` (version 9). The shaders are inline in its cooked `.uexp` packages and in `Engine/GlobalShaderCache-GLSL_SWITCH.bin`; `shader_groups` names the global cache, `Engine/` and `RED/` groups.
- No committed `shader_map.tsv` / `shader_facts.tsv` / `shader_pairs.tsv`: the first build's split writes them into the working profile (see Status). Shader compilation still runs in full (NVN → SPIR-V → MSL → metallib); a prepared archive's `shader_cache.*`, when present, is not read.
- The prepared archive this profile was imported for holds only an extracted build, no original packages (run #2's staging log: `extract/v524288/{ExeFS/, RomFS.img, control.nacp, icon.jpg}` plus `aoc/*.img`, layout `existing-extract`): `win/stage_extracted.py` stages it and the builder's `--existing-build --title-id 0100AB401F136000` mode builds from there without prod.keys.

## Open

- First completed build and boot in this repository (Windows/Linux universal workflow, then device): profile keys, memory partition, EOS NRO loading and shader compilation are all unverified here.
- The real pak's frozen flag and entry compression methods (the split logs them; Zlib/Gzip/LZ4/Zstd decode in-process, Oodle/LZ5/Custom need the game's own decoder through the Mac host, unproven on Windows/Linux).
