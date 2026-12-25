#!/usr/bin/env python3
# Merge shader-shard artifacts into a staged build's shader folder (universal-ipa.yml matrix sharding).
# Each shard job uploads its <title>_build/shader/{cache,ios} as one artifact; the final job downloads them
# side by side and runs this to fold them into its own shader/{cache,ios} before the full build, which then
# restores every shader from the merged CAS, stamps the libraries and packs.
# Files are content-addressed (CAS digests, MSL-keyed metallibs, per-key index/outputs), so shards should
# never disagree on a path's bytes: a conflict is an error, not a coin flip. The exceptions are the partial
# build report (_b_build.json, one per shard) and the reuse keys (b-<chain>.key), which a shard does not
# write and the final build rewrites; both are skipped.
# Usage: merge_shader_shards.py <shader dir> <shard artifact dir>...
import shutil
import sys
from pathlib import Path

SKIP_NAMES = {'_b_build.json'}
SKIP_SUFFIXES = ('.key',)


def merge(shader_dir, shard_dirs):
    """Fold every shard artifact (each holding cache/ and/or ios/) into shader_dir; returns files copied"""
    shader_dir = Path(shader_dir)
    copied = 0
    for shard in shard_dirs:
        shard = Path(shard)
        for src in sorted(p for p in shard.rglob('*') if p.is_file()):
            rel = src.relative_to(shard)
            # upload-artifact's common-ancestor stripping may keep <title>_build/shader/ above cache/ios
            if 'shader' in rel.parts:
                rel = Path(*rel.parts[rel.parts.index('shader') + 1:])
            if not rel.parts or rel.parts[0] not in ('cache', 'ios') or src.name in SKIP_NAMES or src.name.endswith(SKIP_SUFFIXES):
                continue
            dst = shader_dir / rel
            if dst.exists():
                if dst.read_bytes() != src.read_bytes():
                    raise SystemExit(f'[merge] conflicting shard file {rel}: shards disagree on its bytes, refusing to pick one')
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            copied += 1
    return copied


def main(argv):
    if len(argv) < 3:
        raise SystemExit('usage: merge_shader_shards.py <shader dir> <shard artifact dir>...')
    copied = merge(argv[1], argv[2:])
    if not copied:
        raise SystemExit('[merge] no shard files merged: the shard artifacts hold no shader/cache or shader/ios files')
    print(f'[merge] {copied} shard file(s) merged into {argv[1]}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
