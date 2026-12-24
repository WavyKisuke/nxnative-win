#!/usr/bin/env python3
"""Stage a prepared game archive for the universal IPA workflow.

Detects three layouts under a stage folder holding ``<title_id>_build``:

1. ``existing-extract``: ``<title>_build/extract/<ver>/{ExeFS/main,RomFS.img}``
   (the layout nx_extract --romfs-image produces). Used as-is.
2. ``packages``: original ``.nsp/.xci/.nsz/.xcz`` packages anywhere under the
   stage folder. They are normalised beside ``<title>_build`` and the normal
   package build path is used (EXTRACTED=0).
3. ``exefs-romfs``: ``<title>_build/exefs/*`` plus ``romfs.romfs`` (and
   usually ``romfs_index.json`` / ``shader_cache.*``). The extraction layout
   the builder expects is synthesised:
   ``<title>_build/extract/<ver>/{ExeFS/,RomFS.img}``.

``romfs.romfs`` handling, in order:
- DMROMFS1 magic: validated and copied to ``RomFS.img``.
- Otherwise, if ``romfs_index.json`` lists path/offset/size entries, a
  DMROMFS1 image is written by streaming those ranges out of
  ``romfs.romfs`` (no RomFS parser needed).
- Otherwise, a plain Nintendo RomFS filesystem image (the inner RomFS
  partition, not an IVFC-wrapped NCA section) is parsed and repacked as
  DMROMFS1. This path is best-effort: it validates every offset and fails
  loudly with the magic bytes when the image is neither form.

``shader_cache.bin`` / ``shader_cache.json`` are logged and ignored: no
reader exists for them and they do not bypass shader compilation.

Prints a diagnostic listing (files, sizes, romfs magic) and writes
GAME_INPUT / GAME_BUILD / EXTRACTED / LAYOUT to --github-env (or stdout
as KEY=VALUE lines when no env file is given). Pure Python, no game code
is executed. Exit code 0 on success, 1 on a staging error.
"""
import argparse
import json
import os
import shutil
import struct
import sys
from pathlib import Path, PurePosixPath

MAGIC = b"DMROMFS1"
HEAD = struct.Struct("<8sQQQ")
ENT = struct.Struct("<QQIHBB")
PACKAGE_EXTS = {".nsp", ".xci", ".nsz", ".xcz"}
COPY_CHUNK = 8 << 20


class StageError(Exception):
    pass


def log(msg):
    print(f"[stage] {msg}", flush=True)


# ---- DMROMFS1 writing -------------------------------------------------------
# Layout: 32-byte header (magic, index offset, index size, entry count),
# file data, then index entries (24 bytes each) + name pool. Entry 0 is the
# root; each directory's children are consecutive, sorted by name bytes;
# directories are numbered breadth-first.

class _Node:
    __slots__ = ("name", "is_dir", "children", "source", "offset", "size")

    def __init__(self, name, is_dir=True):
        self.name = name          # bytes
        self.is_dir = is_dir
        self.children = {}        # name bytes -> _Node
        self.source = None        # Path to copy from, or None for a range
        self.offset = 0           # range offset inside the range file
        self.size = 0


def _tree_from_entries(entries):
    """entries: iterable of (posix path, source Path or None, offset, size).
    Returns the root _Node. Rejects unsafe or duplicate paths."""
    root = _Node(b"")
    seen = set()
    for path, source, offset, size in entries:
        parts = PurePosixPath(path).parts
        if not parts or path.startswith("/") or any(p in ("", ".", "..") for p in parts):
            raise StageError(f"unsafe path in RomFS index: {path!r}")
        if path in seen:
            raise StageError(f"duplicate path in RomFS index: {path!r}")
        seen.add(path)
        node = root
        for part in parts[:-1]:
            key = part.encode()
            child = node.children.get(key)
            if child is None:
                child = node.children[key] = _Node(key)
            elif not child.is_dir:
                raise StageError(f"RomFS index path crosses a file: {path!r}")
            node = child
        key = parts[-1].encode()
        if key in node.children:
            raise StageError(f"duplicate RomFS entry: {path!r}")
        leaf = _Node(key, is_dir=False)
        leaf.source, leaf.offset, leaf.size = source, offset, size
        node.children[key] = leaf
    return root


def write_dmromfs1(root, range_file, dst):
    """Write root's tree as DMROMFS1 to dst (via dst.part + rename).
    File bytes come from node.source when set, else from range_file at
    node.offset. Returns the entry count."""
    ents = [root]
    i = 0
    while i < len(ents):  # breadth-first numbering
        node = ents[i]
        if node.is_dir:
            kids = [node.children[k] for k in sorted(node.children)]
            node.offset, node.size = len(ents), len(kids)  # a, b for dirs
            ents.extend(kids)
        i += 1
    part = Path(str(dst) + ".part")
    range_fh = open(range_file, "rb") if range_file else None
    try:
        with open(part, "wb") as out:
            out.write(b"\0" * HEAD.size)
            off = HEAD.size
            data_at = {}
            for node in ents:
                if node.is_dir:
                    continue
                data_at[id(node)] = off
                remaining = node.size
                if node.source is not None:
                    src = open(node.source, "rb")
                else:
                    if range_fh is None:
                        raise StageError("internal: range entry without a range file")
                    range_fh.seek(node.offset)
                    src = range_fh
                try:
                    while remaining:
                        chunk = src.read(min(COPY_CHUNK, remaining))
                        if not chunk:
                            raise StageError(
                                f"short read staging {node.name.decode(errors='replace')}: "
                                f"wanted {node.size} bytes")
                        out.write(chunk)
                        remaining -= len(chunk)
                finally:
                    if node.source is not None:
                        src.close()
                off += node.size
            pool, idx = bytearray(), bytearray()
            for node in ents:
                if node.is_dir:
                    a, b, typ = node.offset, node.size, 0
                else:
                    a, b, typ = data_at[id(node)], node.size, 1
                idx += ENT.pack(a, b, len(pool), len(node.name), typ, 0)
                pool += node.name
            out.write(idx)
            out.write(pool)
            out.seek(0)
            out.write(HEAD.pack(MAGIC, off, len(idx) + len(pool), len(ents)))
    finally:
        if range_fh is not None:
            range_fh.close()
    os.replace(part, dst)
    return len(ents)


def validate_dmromfs1(path, marker=""):
    """Header/index sanity + optional marker lookup. Returns entry count."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(HEAD.size)
        if len(head) != HEAD.size:
            raise StageError(f"RomFS image too small: {path} ({size} bytes)")
        magic, ioff, isz, count = HEAD.unpack(head)
        if magic != MAGIC:
            raise StageError(f"not a DMROMFS1 image: {path} (magic {magic!r})")
        if ioff < HEAD.size or ioff > size or isz != size - ioff or not 0 < count <= isz // ENT.size:
            raise StageError(f"invalid DMROMFS1 header in {path}: index at {ioff}, size {isz}, {count} entries, file {size} bytes")
        f.seek(ioff)
        index = f.read(isz)
    pool_at = count * ENT.size

    def entry(k):
        return ENT.unpack_from(index, k * ENT.size)

    def name(k):
        _, _, no, nl, _, _ = entry(k)
        if pool_at + no + nl > isz:
            raise StageError(f"DMROMFS1 name out of bounds (entry {k}) in {path}")
        return index[pool_at + no:pool_at + no + nl]

    next_child = 1
    for k in range(count):
        a, b, _, nl, typ, pad = entry(k)
        if typ > 1 or pad or (k == 0 and (typ or nl)):
            raise StageError(f"invalid DMROMFS1 entry {k} in {path}")
        if typ:
            if a < HEAD.size or a > ioff or b > ioff - a:
                raise StageError(f"DMROMFS1 file range out of bounds (entry {k}) in {path}")
        else:
            if a != next_child or a <= k or a > count or b > count - a:
                raise StageError(f"invalid DMROMFS1 tree (entry {k}) in {path}")
            next_child += b
    if next_child != count:
        raise StageError(f"unreachable DMROMFS1 entries in {path}")
    if marker:
        k = 0
        for part in marker.split("/"):
            if not part or part == ".":
                continue
            a, b, _, _, typ, _ = entry(k)
            if typ:
                raise StageError(f"RomFS marker {marker!r} crosses a file in {path}")
            wanted = part.encode()
            hit = next((j for j in range(a, a + b) if name(j) == wanted), None)
            if hit is None:
                raise StageError(f"RomFS marker {marker!r} not found in {path}")
            k = hit
    return count


# ---- romfs_index.json -------------------------------------------------------

def _index_entries(index_path, romfs_path):
    """Normalise romfs_index.json to [(path, None, offset, size)] or None
    when the JSON shape is not recognised. Accepted shapes:
    [ {path|name, offset, size|length}, ... ],
    {"files"|"entries": [...]}, {path: {offset, size}, ...},
    {path: [offset, size], ...}."""
    try:
        data = json.loads(index_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as e:
        log(f"romfs_index.json unreadable ({e}); ignoring it")
        return None
    if isinstance(data, dict):
        log(f"romfs_index.json top-level keys: {sorted(data)[:20]}")
        for key in ("files", "entries", "index"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    rows = []
    if isinstance(data, list):
        for row in data:
            if not isinstance(row, dict):
                return None
            path = row.get("path") or row.get("name")
            offset = row.get("offset")
            size = row.get("size", row.get("length"))
            if row.get("is_dir") or row.get("type") in ("dir", "directory"):
                continue
            if not isinstance(path, str) or not isinstance(offset, int) or not isinstance(size, int):
                return None
            rows.append((path.replace("\\", "/").lstrip("/"), None, offset, size))
    elif isinstance(data, dict):
        for path, row in data.items():
            if isinstance(row, dict):
                offset, size = row.get("offset"), row.get("size", row.get("length"))
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                offset, size = row[0], row[1]
            else:
                continue
            if not isinstance(offset, int) or not isinstance(size, int):
                continue
            rows.append((str(path).replace("\\", "/").lstrip("/"), None, offset, size))
    else:
        return None
    if not rows:
        return None
    total = romfs_path.stat().st_size
    for path, _, offset, size in rows:
        if offset < 0 or size < 0 or offset + size > total:
            raise StageError(
                f"romfs_index.json entry {path!r} range {offset}+{size} is outside "
                f"romfs.romfs ({total} bytes); the index does not describe this image")
    return rows


# ---- plain Nintendo RomFS parsing (best-effort fallback) --------------------
# Inner RomFS filesystem image layout (all little-endian u64):
#   header 0x50 bytes: header_size, dir_hash_off, dir_hash_size,
#   dir_meta_off, dir_meta_size, file_hash_off, file_hash_size,
#   file_meta_off, file_meta_size, file_data_off
#   directory entry (0x18 + name): parent, sibling, child_dir, child_file,
#   hash_next, name_len u32, name
#   file entry (0x20 + name): parent, sibling, data_offset, size,
#   hash_next, name_len u32, name   (data_offset is relative to file_data_off)
# 0xFFFFFFFF marks "none". Entries are 4-byte aligned. This does NOT handle
# an IVFC-wrapped image; that fails the header sanity checks below.

_NONE = 0xFFFFFFFF


def _romfs_entries(path):
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(0x50)
    if len(head) < 0x50:
        return None
    fields = struct.unpack("<10Q", head)
    (header_size, _dh_off, _dh_size, dir_off, dir_size,
     _fh_off, _fh_size, file_off, file_size, data_off) = fields
    if header_size != 0x50 or not (0 < dir_off < size) or not (0 < file_off < size) \
            or data_off > size or dir_off + dir_size > size or file_off + file_size > size:
        return None
    with open(path, "rb") as f:
        f.seek(dir_off)
        dirs = f.read(dir_size)
        f.seek(file_off)
        files = f.read(file_size)

    def dir_entry(at):
        if at == _NONE or at + 0x18 > len(dirs):
            return None
        parent, sibling, child_dir, child_file, _hash = struct.unpack_from("<5I", dirs, at)
        (name_len,) = struct.unpack_from("<I", dirs, at + 0x14)
        if at + 0x18 + name_len > len(dirs):
            raise StageError("RomFS directory name out of bounds; not a plain RomFS image?")
        name = dirs[at + 0x18:at + 0x18 + name_len].decode("utf-8", errors="strict")
        return parent, sibling, child_dir, child_file, name

    def file_entry(at):
        if at == _NONE or at + 0x20 > len(files):
            return None
        parent, sibling = struct.unpack_from("<2I", files, at)
        offset, fsize = struct.unpack_from("<2Q", files, at + 8)
        (name_len,) = struct.unpack_from("<I", files, at + 0x1C)
        if at + 0x20 + name_len > len(files):
            raise StageError("RomFS file name out of bounds; not a plain RomFS image?")
        name = files[at + 0x20:at + 0x20 + name_len].decode("utf-8", errors="strict")
        return parent, sibling, offset, fsize, name

    rows, seen_dirs = [], set()

    def walk(dir_at, prefix):
        if dir_at in seen_dirs:
            raise StageError("RomFS directory tree has a cycle; not a plain RomFS image?")
        seen_dirs.add(dir_at)
        entry = dir_entry(dir_at)
        if entry is None:
            raise StageError("RomFS directory entry out of bounds; not a plain RomFS image?")
        _, _, child_dir, child_file, _ = entry
        at = child_file
        while at != _NONE:
            f = file_entry(at)
            if f is None:
                raise StageError("RomFS file entry out of bounds; not a plain RomFS image?")
            _, sibling, offset, fsize, name = f
            if data_off + offset + fsize > size:
                raise StageError(f"RomFS file {prefix + name!r} range is outside the image")
            rows.append((prefix + name, None, data_off + offset, fsize))
            at = sibling
        at = child_dir
        while at != _NONE:
            d = dir_entry(at)
            if d is None:
                raise StageError("RomFS directory entry out of bounds; not a plain RomFS image?")
            walk(at, prefix + d[4] + "/")
            at = d[1]

    try:
        walk(0, "")
    except (UnicodeDecodeError, struct.error) as e:
        raise StageError(f"plain RomFS parse failed ({e}); the image may be IVFC-wrapped") from e
    return rows or None


# ---- layout detection / staging ---------------------------------------------

def _listing(stage, build):
    files = sorted(p for p in build.rglob("*") if p.is_file()) if build.is_dir() else []
    log(f"archive listing: {len(files)} file(s) under {build.name}/")
    for p in files[:250]:
        log(f"  {p.relative_to(stage).as_posix()} ({p.stat().st_size} bytes)")
    if len(files) > 250:
        log(f"  ... and {len(files) - 250} more")
    return files


def _find_build(stage, title_id):
    want = f"{title_id}_build".lower()
    hits = [p for p in stage.rglob("*") if p.is_dir() and p.name.lower() == want]
    if len(hits) != 1:
        raise StageError(f"expected exactly one {title_id}_build folder under {stage}, found {len(hits)}")
    return hits[0]


def _copy_tree(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    for p in sorted(src.iterdir()):
        if p.is_file():
            shutil.copyfile(p, dst / p.name)
        elif p.is_dir():
            _copy_tree(p, dst / p.name)


def stage(stage_dir, title_id, package_version, marker=""):
    """Returns dict(GAME_INPUT, GAME_BUILD, EXTRACTED, LAYOUT)."""
    stage_dir = Path(stage_dir).resolve()
    if not stage_dir.is_dir():
        raise StageError(f"stage folder does not exist: {stage_dir}")
    build = _find_build(stage_dir, title_id)
    _listing(stage_dir, build)

    for name in ("shader_cache.bin", "shader_cache.json"):
        p = build / name
        if p.is_file():
            extra = ""
            if name.endswith(".json"):
                try:
                    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(data, dict):
                        extra = f", top-level keys {sorted(data)[:20]}"
                    elif isinstance(data, list):
                        extra = f", {len(data)} entries"
                except ValueError:
                    extra = ", not valid JSON"
            log(f"{name}: {p.stat().st_size} bytes{extra}; ignored "
                "(no reader exists; shaders still compile during the build)")

    extract_dir = build / "extract" / package_version

    # 1. existing-extract layout
    if (extract_dir / "ExeFS" / "main").is_file() and (extract_dir / "RomFS.img").is_file():
        count = validate_dmromfs1(extract_dir / "RomFS.img", marker)
        log(f"layout=existing-extract: {extract_dir} (RomFS.img {count} entries)")
        return _result(stage_dir, build, True, "existing-extract")

    # 2. original packages
    packages = sorted(p for p in stage_dir.rglob("*")
                      if p.is_file() and p.suffix.lower() in PACKAGE_EXTS)
    if packages:
        for package in packages:
            if package.parent == stage_dir:
                continue
            target = stage_dir / package.name
            if target.exists():
                raise StageError(f"package staging collision, refusing to overwrite: {target} (source: {package})")
            shutil.move(str(package), str(target))
            log(f"staged package beside {build.name}: {package.name}")
        log(f"layout=packages: {len(packages)} package(s); normal package build path")
        return _result(stage_dir, build, False, "packages")

    # 3. exefs + romfs.romfs layout
    exefs = next((build / n for n in ("exefs", "ExeFS") if (build / n).is_dir()), None)
    romfs = build / "romfs.romfs"
    if exefs is not None and (exefs / "main").is_file() and romfs.is_file():
        with open(romfs, "rb") as f:
            magic = f.read(16)
        log(f"romfs.romfs: {romfs.stat().st_size} bytes, first 16 bytes hex: {magic.hex()}")
        (extract_dir / "ExeFS").mkdir(parents=True, exist_ok=True)
        _copy_tree(exefs, extract_dir / "ExeFS")
        for extra in ("control.nacp", "icon.jpg"):
            for src in (build / extra, exefs / extra):
                if src.is_file() and not (extract_dir / extra).exists():
                    shutil.copyfile(src, extract_dir / extra)
                    log(f"staged {extra} from {src.relative_to(stage_dir).as_posix()}")
        dst = extract_dir / "RomFS.img"
        if magic[:8] == MAGIC:
            shutil.copyfile(romfs, dst)
            how = "DMROMFS1 image renamed to RomFS.img"
        else:
            rows = None
            index = build / "romfs_index.json"
            if index.is_file():
                rows = _index_entries(index, romfs)
                if rows:
                    how = f"DMROMFS1 written from romfs_index.json ranges ({len(rows)} files)"
            if rows is None:
                rows = _romfs_entries(romfs)
                if rows:
                    how = f"DMROMFS1 written by parsing plain RomFS image ({len(rows)} files)"
            if rows is None:
                raise StageError(
                    f"romfs.romfs is neither DMROMFS1 nor a plain RomFS image and "
                    f"romfs_index.json gave no usable ranges (magic {magic.hex()}, "
                    f"{romfs.stat().st_size} bytes). It may be IVFC-wrapped; "
                    "a converter for that form is still needed.")
            write_dmromfs1(_tree_from_entries(rows), romfs, dst)
        count = validate_dmromfs1(dst, marker)
        log(f"layout=exefs-romfs: synthesised {extract_dir} ({how}; RomFS.img {count} entries)")
        if not (extract_dir / "control.nacp").exists():
            log("no control.nacp in the archive: app name/version fall back to the profile")
        if not (extract_dir / "icon.jpg").exists():
            log("no icon.jpg in the archive: the app icon will be blank")
        return _result(stage_dir, build, True, "exefs-romfs")

    raise StageError(
        f"unrecognised prepared archive layout under {build}: no "
        f"extract/{package_version}/{{ExeFS/main,RomFS.img}}, no original "
        "packages, and no exefs/main + romfs.romfs (see archive listing above)")


def _result(stage_dir, build, extracted, layout):
    return {
        "GAME_INPUT": str(stage_dir),
        "GAME_BUILD": str(build),
        "EXTRACTED": "1" if extracted else "0",
        "LAYOUT": layout,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage a prepared game archive (layout detection + extracted-build synthesis)")
    ap.add_argument("--stage", required=True, help="folder the prepared archive was extracted into")
    ap.add_argument("--title-id", required=True, help="game title ID (16 hex characters)")
    ap.add_argument("--package-version", required=True, help="package version, e.g. v524288")
    ap.add_argument("--marker", default="", help="RomFS marker path to verify, e.g. RED/Content/Paks/pakchunk0-Switch.pak")
    ap.add_argument("--github-env", default="", help="append KEY=VALUE lines to this file (GITHUB_ENV)")
    args = ap.parse_args(argv)
    try:
        result = stage(args.stage, args.title_id, args.package_version, args.marker)
    except StageError as e:
        print(f"[stage] ERROR: {e}", file=sys.stderr, flush=True)
        return 1
    lines = [f"{k}={v}" for k, v in result.items()]
    for line in lines:
        log(line)
    if args.github_env:
        with open(args.github_env, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
