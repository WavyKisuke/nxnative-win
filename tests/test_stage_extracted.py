#!/usr/bin/env python3
"""Synthetic-fixture tests for win/stage_extracted.py. No game data.

Run: python3 test_stage_extracted.py [path-to-stage_extracted.py]
"""
import importlib.util
import json
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "win" / "stage_extracted.py"
spec = importlib.util.spec_from_file_location("stage_extracted", SRC)
se = importlib.util.module_from_spec(spec)
spec.loader.exec_module(se)

TITLE = "0100AB401F136000"
VER = "v524288"
MARKER = "RED/Content/Paks/pakchunk0-Switch.pak"
FAILURES = []


def check(name, fn):
    try:
        fn()
        print(f"ok   {name}")
    except Exception as e:  # noqa: BLE001 - test harness
        FAILURES.append(name)
        print(f"FAIL {name}: {type(e).__name__}: {e}")


def make_stage(tmp):
    stage = Path(tmp) / "stage"
    build = stage / f"{TITLE}_build"
    build.mkdir(parents=True)
    return stage, build


def dmromfs_bytes(files):
    """files: {posix path: bytes} -> DMROMFS1 image bytes via the adapter."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "src.bin"
        rows, blob = [], bytearray()
        for path, data in files.items():
            rows.append((path, None, len(blob), len(data)))
            blob += data
        src.write_bytes(bytes(blob))
        out = Path(tmp) / "RomFS.img"
        se.write_dmromfs1(se._tree_from_entries(rows), src, out)
        return out.read_bytes()


def plain_romfs_bytes2(files):
    """Simpler plain RomFS builder: explicit entry lists with fixups."""
    root = {}
    for path, data in files.items():
        parts = path.split("/")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = data

    dirs = []   # dicts: name, parent(idx), children dirs/files filled later
    file_rows = []  # (name, parent dir idx, data)

    def collect(node, name, parent):
        idx = len(dirs)
        dirs.append({"name": name, "parent": parent, "dirs": [], "files": []})
        for key in sorted(node):
            value = node[key]
            if isinstance(value, dict):
                dirs[idx]["dirs"].append(collect(value, key, idx))
            else:
                dirs[idx]["files"].append(len(file_rows))
                file_rows.append((key, idx, value))
        return idx

    collect(root, "", -1)

    def dir_size(d):
        return (0x18 + len(d["name"].encode()) + 3) & ~3

    def file_size(row):
        return (0x20 + len(row[0].encode()) + 3) & ~3

    dir_offsets, at = [], 0
    for d in dirs:
        dir_offsets.append(at)
        at += dir_size(d)
    file_offsets, at = [], 0
    for row in file_rows:
        file_offsets.append(at)
        at += file_size(row)
    data_offsets, blob = [], bytearray()
    for _, _, data in file_rows:
        data_offsets.append(len(blob))
        blob += data

    dir_meta = bytearray()
    for i, d in enumerate(dirs):
        siblings = dirs[d["parent"]]["dirs"] if d["parent"] >= 0 else []
        pos = siblings.index(i) if i in siblings else -1
        sibling = dir_offsets[siblings[pos + 1]] if 0 <= pos < len(siblings) - 1 else 0xFFFFFFFF
        child_dir = dir_offsets[d["dirs"][0]] if d["dirs"] else 0xFFFFFFFF
        child_file = file_offsets[d["files"][0]] if d["files"] else 0xFFFFFFFF
        parent = dir_offsets[d["parent"]] if d["parent"] >= 0 else 0xFFFFFFFF
        entry = struct.pack("<5I", parent, sibling, child_dir, child_file, 0xFFFFFFFF)
        entry += struct.pack("<I", len(d["name"].encode())) + d["name"].encode()
        dir_meta += entry + b"\0" * (-len(entry) % 4)

    file_meta = bytearray()
    for i, (name, parent, data) in enumerate(file_rows):
        siblings = dirs[parent]["files"]
        pos = siblings.index(i)
        sibling = file_offsets[siblings[pos + 1]] if pos < len(siblings) - 1 else 0xFFFFFFFF
        entry = struct.pack("<2I2QI", dir_offsets[parent], sibling,
                            data_offsets[i], len(data), 0xFFFFFFFF)
        entry += struct.pack("<I", len(name.encode())) + name.encode()
        file_meta += entry + b"\0" * (-len(entry) % 4)

    header_size = 0x50
    dir_off = header_size
    file_off = dir_off + len(dir_meta)
    data_off = file_off + len(file_meta)
    header = struct.pack("<10Q", header_size, 0, 0, dir_off, len(dir_meta),
                         0, 0, file_off, len(file_meta), data_off)
    return header + bytes(dir_meta) + bytes(file_meta) + bytes(blob)


def t_existing_extract():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        ext = build / "extract" / VER
        (ext / "ExeFS").mkdir(parents=True)
        (ext / "ExeFS" / "main").write_bytes(b"MAIN")
        (ext / "RomFS.img").write_bytes(dmromfs_bytes({MARKER: b"PAK", "a.txt": b"hi"}))
        r = se.stage(stage, TITLE, VER, MARKER)
        assert r["LAYOUT"] == "existing-extract" and r["EXTRACTED"] == "1", r


def t_packages():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        nested = stage / f"{TITLE}_input"
        nested.mkdir()
        (nested / "game.nsp").write_bytes(b"NSP")
        r = se.stage(stage, TITLE, VER, MARKER)
        assert r["LAYOUT"] == "packages" and r["EXTRACTED"] == "0", r
        assert (stage / "game.nsp").is_file()


def t_exefs_dmromfs1():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        (build / "exefs").mkdir()
        (build / "exefs" / "main").write_bytes(b"MAIN")
        (build / "exefs" / "main.npdm").write_bytes(b"NPDM")
        (build / "romfs.romfs").write_bytes(dmromfs_bytes({MARKER: b"PAK"}))
        (build / "shader_cache.bin").write_bytes(b"CACHE")
        (build / "shader_cache.json").write_text('{"shaders": 3}')
        r = se.stage(stage, TITLE, VER, MARKER)
        assert r["LAYOUT"] == "exefs-romfs" and r["EXTRACTED"] == "1", r
        ext = build / "extract" / VER
        assert (ext / "ExeFS" / "main").read_bytes() == b"MAIN"
        assert se.validate_dmromfs1(ext / "RomFS.img", MARKER) >= 4


def t_exefs_index_ranges():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        (build / "exefs").mkdir()
        (build / "exefs" / "main").write_bytes(b"MAIN")
        blob = b"XXXX" + b"PAKDATA" + b"YY" + b"hello"
        (build / "romfs.romfs").write_bytes(blob)
        (build / "romfs_index.json").write_text(json.dumps({"files": [
            {"path": MARKER, "offset": 4, "size": 7},
            {"path": "readme.txt", "offset": 13, "size": 5},
        ]}))
        r = se.stage(stage, TITLE, VER, MARKER)
        assert r["LAYOUT"] == "exefs-romfs", r
        img = build / "extract" / VER / "RomFS.img"
        assert se.validate_dmromfs1(img, MARKER) >= 5
        assert se.validate_dmromfs1(img, "readme.txt") >= 5


def t_exefs_plain_romfs():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        (build / "exefs").mkdir()
        (build / "exefs" / "main").write_bytes(b"MAIN")
        (build / "romfs.romfs").write_bytes(plain_romfs_bytes2(
            {MARKER: b"PAKDATA", "dir/note.txt": b"note"}))
        r = se.stage(stage, TITLE, VER, MARKER)
        assert r["LAYOUT"] == "exefs-romfs", r
        img = build / "extract" / VER / "RomFS.img"
        assert se.validate_dmromfs1(img, MARKER) >= 6
        assert se.validate_dmromfs1(img, "dir/note.txt") >= 6


def t_bad_magic_fails():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        (build / "exefs").mkdir()
        (build / "exefs" / "main").write_bytes(b"MAIN")
        (build / "romfs.romfs").write_bytes(b"IVFC" + b"\0" * 200)
        try:
            se.stage(stage, TITLE, VER, MARKER)
        except se.StageError as e:
            assert "IVFC" in str(e) or "49564643" in str(e), e
            return
        raise AssertionError("expected StageError")


def t_marker_missing_fails():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        (build / "exefs").mkdir()
        (build / "exefs" / "main").write_bytes(b"MAIN")
        (build / "romfs.romfs").write_bytes(dmromfs_bytes({"other.bin": b"x"}))
        try:
            se.stage(stage, TITLE, VER, MARKER)
        except se.StageError as e:
            assert "marker" in str(e), e
            return
        raise AssertionError("expected StageError")


def t_unknown_layout_fails():
    with tempfile.TemporaryDirectory() as tmp:
        stage, build = make_stage(tmp)
        (build / "random.txt").write_text("hi")
        try:
            se.stage(stage, TITLE, VER, MARKER)
        except se.StageError as e:
            assert "unrecognised" in str(e), e
            return
        raise AssertionError("expected StageError")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("t_"):
            check(name, fn)
    print(f"{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'all tests passed'}")
    sys.exit(1 if FAILURES else 0)
