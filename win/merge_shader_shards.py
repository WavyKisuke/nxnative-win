#!/usr/bin/env python3
# Merge shader-shard artifacts into a staged build's shader folder (universal-ipa.yml matrix sharding).
# Each shard job uploads its <title>_build/shader/{cache,ios} as one artifact; the final job downloads them
# side by side and runs this to fold them into its own shader/{cache,ios} before the full build, which then
# restores every shader from the merged CAS, stamps the libraries and packs.
# Most files are content-addressed (CAS digests, MSL-keyed metallibs, per-key index/outputs), and a shader
# duplicated into another shard (a paired pixel shader, for vs_pad) should compile byte-identically, so
# duplicates normally fold. They do not always: Guilty Gear universal run #15 (Linux shards=4) had all four
# shards succeed, then the merge died on cache/b-<chain>/1d4555c3e67541fc_b.json, whose bytes two shards
# disagreed on. A reflection JSON is not pure content: beside the bindings it carries the compiler identity
# (chain_metal / chain_compiler, dmsh_mtlcache.with_compiler) and the side-variant metadata (fetch / vin /
# pull) that a shard only writes when that variant's compile succeeded there, so two honest shards can
# disagree without either being wrong -- and picking one could pair a reflection with the other shard's
# metallib. So a conflict never picks a side: the whole shader key is dropped from the merge (its b-<chain>/
# and ios/ outputs, its CAS index and CAS outputs, and any copy the final job already had restored), and
# the final full build recompiles that one shader from its record, which costs seconds. The same applies to
# a conflicted CAS entry keyed by digest alone (metallib / variant caches): drop it, the final build remakes
# it. A conflict anywhere else is still an error. JSON that differs only in formatting or key order folds.
# Skipped outright: the partial build report (_b_build.json, one per shard), the reuse keys (b-<chain>.key),
# the library stamp (inputs.tsv) and the Metal-cache fill stamp (filled.json, whose keys name the shard
# runner's own paths) -- a shard does not write the first two, and the final full build rewrites all four.
# Usage: merge_shader_shards.py <shader dir> <shard artifact dir>...
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

SKIP_NAMES = {'_b_build.json', 'inputs.tsv', 'filled.json'}
SKIP_SUFFIXES = ('.key',)
_KEY = re.compile(r'([0-9a-f]{16})_')          # a shader key at the start of an output file name
_KEY_GENERIC = re.compile(r'([^_]+)_b(?:[._]|$)')   # the same, for synthetic names in tests


def _rel(shard, src):
    rel = src.relative_to(shard)
    # upload-artifact's common-ancestor stripping may keep <title>_build/shader/ above cache/ios
    if 'shader' in rel.parts:
        rel = Path(*rel.parts[rel.parts.index('shader') + 1:])
    return rel


def _key_of(rel):
    """The shader key a merged file belongs to, or None (a CAS digest entry, a stamp, ...)"""
    if len(rel.parts) >= 4 and rel.parts[1:3] == ('cas', 'index'):
        return rel.stem
    m = _KEY.match(rel.name) or _KEY_GENERIC.match(rel.name)
    return m.group(1) if m else None


def _digest_of(rel):
    """The CAS digest folder a merged file sits in (cache/cas/shader/<digest>/...), or None"""
    if len(rel.parts) >= 5 and rel.parts[1:3] == ('cas', 'shader'):
        return rel.parts[3]
    return None


def _same_json(a, b):
    try:
        return json.loads(a) == json.loads(b)
    except ValueError:
        return False


def _diff_note(rel, copies):
    """What differed, for the log: differing top-level JSON fields by name (never values), else sizes"""
    if rel.suffix == '.json':
        try:
            dicts = [json.loads(c) for c in copies]
        except ValueError:
            dicts = []
        if dicts and all(isinstance(d, dict) for d in dicts):
            fields = sorted({k for d in dicts for k in d if any(d.get(k) != dicts[0].get(k) for d in dicts)})
            if fields:
                return 'differing fields: ' + ', '.join(fields)
    return 'sizes: ' + ', '.join(str(len(c)) for c in copies)


def merge(shader_dir, shard_dirs):
    """Fold every shard artifact (each holding cache/ and/or ios/) into shader_dir; returns files copied"""
    shader_dir = Path(shader_dir)
    entries = {}   # rel -> [src, ...] in shard order
    for shard in shard_dirs:
        shard = Path(shard)
        for src in sorted(p for p in shard.rglob('*') if p.is_file()):
            rel = _rel(shard, src)
            if not rel.parts or rel.parts[0] not in ('cache', 'ios') or src.name in SKIP_NAMES or src.name.endswith(SKIP_SUFFIXES):
                continue
            entries.setdefault(rel, []).append(src)

    # A rel only needs its bytes read when a duplicate or an already-restored copy could disagree with it;
    # the rest copy straight over. Conflicted shader keys (and digest-only CAS entries) are dropped whole.
    dropped_keys, dropped_rels, notes = set(), set(), []
    for rel, srcs in sorted(entries.items()):
        dst = shader_dir / rel
        if len(srcs) == 1 and not dst.exists():
            continue
        copies = ([dst.read_bytes()] if dst.exists() else []) + [s.read_bytes() for s in srcs]
        if len({hashlib.sha256(c).digest() for c in copies}) == 1:
            continue
        if rel.suffix == '.json' and all(_same_json(copies[0], c) for c in copies[1:]):
            continue
        key = _key_of(rel)
        if key is not None:
            if key not in dropped_keys:
                notes.append(f'[merge] conflicting shard file {rel} ({_diff_note(rel, copies)}): '
                             f'dropping shader {key} from the merge, the final build recompiles it')
            dropped_keys.add(key)
        elif len(rel.parts) >= 3 and rel.parts[1] == 'cas':
            dropped_rels.add(rel)
            notes.append(f'[merge] conflicting shard file {rel} ({_diff_note(rel, copies)}): '
                         'dropping it from the merge, the final build remakes it')
        else:
            raise SystemExit(f'[merge] conflicting shard file {rel}: shards disagree on its bytes, refusing to pick one')
    for note in notes:
        print(note)

    # The CAS digest folders of dropped keys go too, or a restore could still find half a shader. The index
    # copies name the digest; a restored index in shader_dir may be the only copy left to read it from.
    dropped_digests = set()
    for key in dropped_keys:
        index = Path('cache/cas/index') / f'{key}.json'
        for src in entries.get(index, []) + ([shader_dir / index] if (shader_dir / index).exists() else []):
            try:
                dropped_digests.add(json.loads(src.read_bytes())['digest'])
            except (ValueError, KeyError, TypeError):
                pass
    for rel in entries:
        if _digest_of(rel) in dropped_digests and _key_of(rel) is not None:
            dropped_keys.add(_key_of(rel))

    def dropped(rel):
        return rel in dropped_rels or _key_of(rel) in dropped_keys or _digest_of(rel) in dropped_digests

    # Remove already-restored copies of dropped files, so the final build cannot restore a conflicted shader.
    if shader_dir.is_dir():
        for dst in sorted(p for p in shader_dir.rglob('*') if p.is_file()):
            if dropped(dst.relative_to(shader_dir)):
                dst.unlink()

    copied = 0
    for rel, srcs in sorted(entries.items()):
        if dropped(rel):
            continue
        dst = shader_dir / rel
        if dst.exists():
            continue   # identical, or JSON-equal, to a shard copy (checked above)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(srcs[0], dst)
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
