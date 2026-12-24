# Guilty Gear Strive (`0100AB401F136000`)

Base package v524288, display version 1.08, SDK 14.3.0. ARC SYSTEM WORKS' Unreal Engine 4 game (project RED) on NVN. Modules `main`, `subsdk0` and `sdk` are registered in [`game.tsv`](game.tsv); the extracted archive also holds `subsdk1`–`subsdk4`, which the profile does not load. Epic Online Services ships as an NRO the game loads through `nn::ro` (`nro/EOSSDK-Switch-Shipping.nro`; `main` imports 211 `EOS_*` symbols from it), so the NRO collection must find it in the RomFS.

**Status: open.** The profile was imported from WavyKisuke/WavyPorts (based on hidayat077/Polar's survey of the same USA title ID and package version) so the universal Windows + Linux workflow can build this game from an already-extracted prepared archive (`--existing-build`); it has not been brought up or tested in this repository yet, and no shader tables are committed. A build therefore materialises a shader-only working profile under `<id>_build/profile/` and the split writes this build's own tables there.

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
- The prepared archive this profile was imported for holds only an extracted build (`exefs/`, `romfs.romfs`, `romfs_index.json`, `shader_cache.*`), no original packages: `win/stage_extracted.py` stages it into `extract/v524288/{ExeFS/, RomFS.img}` and the builder's `--existing-build --title-id 0100AB401F136000` mode builds from there without prod.keys.

## Open

- First build and boot in this repository (Windows/Linux universal workflow, then device): profile keys, memory partition, EOS NRO loading and shader compilation are all unverified here.
- Whether the prepared archive's `romfs.romfs` is a DMROMFS1 image, an index-ranged image or a plain RomFS image; the staging log prints its magic bytes.
