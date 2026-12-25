#!/usr/bin/env python3
"""Find Unreal Engine 4/5's FMallocBinned3 in a module without fixed addresses.

Adapted from upstream seedds/nxnative's ue_malloc.py (MIT, same project; see
LICENSE). patch_nso.py uses this only for a profile that opts in with the
`ue_malloc_cut` game.tsv key (Guilty Gear Strive): it cuts every call of the
allocator constructor, puts observation gate OBS_UE_MALLOC on each cut call
(x0 = the already-made object there), and writes UE_MALLOC_VT /
UE_MALLOC_SLOT into fixups.tsv so the host (dm/host/hle_uemalloc.c) installs
its malloc-zone vtable in the object. The constructor would otherwise
reserve ~37 GB of pool address space, which a phone-sized alias region
cannot give.

The chain, each link unique or nothing is cut:
- the UTF-16 name "Binned3" starting a string in ro;
- its getter (GetDescriptiveName): adrp x0 + add x0 of the string, then ret;
- the one data word holding the getter (relative relocations applied), a
  vtable slot; slots run back to two zero words (offset-to-top, no RTTI).
  The getter's slot number names the FMalloc layout the host knows:
  17 = UE 4.24, 19 = UE 4.26/4.27, 22 = UE 5, 26 = UE 5.6;
- the constructor: the one function besides the vtable's two destructors
  that stores the vtable address (adrp + add, then str to [xN]);
- its call sites, each a bl and no b (a tail jump cut to nop would fall
  through into the next function, so any b stops the chain).

Usage on its own: ue_malloc.py <module>... (prints what the chain finds)
"""
import os
import re
import struct
import sys

LAYOUTS = {17: 'Unreal Engine 4.24', 19: 'Unreal Engine 4.26 / 4.27',
           22: 'Unreal Engine 5', 26: 'Unreal Engine 5.6'}
NAME = 'Binned3'.encode('utf-16-le') + b'\0\0'
RET, NOP = 0xD65F03C0, 0xD503201F


def _relocated(img):
    """{offset: value} of the image's relative relocations."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from loader_census import got_values
    return got_values(img)


def _adrp_page(w, pc):
    imm = ((((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)) << 12
    if imm & (1 << 32):
        imm -= 1 << 33
    return (pc & ~0xFFF) + imm


def _is_adrp(w, rd=None):
    return (w & 0x9F000000) == 0x90000000 and (rd is None or w & 31 == rd)


def cut(img, off):
    """The patch_nso cut tuple for one constructor call: (offset, original, new).

    Cut original/new are image byte-order hex (as in every patches.py CUTS
    row, e.g. nop is '1f2003d5'), not instruction-word hex: a bl encoded
    0x97ffd204 sits in the image as bytes 04 d2 ff 97, so its original is
    '04d2ff97'. Formatting the unpacked word ('97ffd204') fails patch_nso's
    original-bytes assertion (Guilty Gear run #27)."""
    return off, bytes(img[off:off + 4]).hex(), struct.pack('<I', NOP).hex()


def find(img, text_end, ro_off, data_off):
    """(call sites, vtable, getter slot, reason) when the chain holds;
    (None, None, None, why not) otherwise. A why starting '[RED] ' means the
    allocator is there but cannot be replaced safely."""
    word = lambda a: struct.unpack_from('<I', img, a)[0]

    names, s = [], -1
    while True:
        s = img.find(NAME, s + 1, data_off)
        if s < 0:
            break
        if s >= ro_off and s % 2 == 0 and (s == ro_off or img[s - 2:s] == b'\0\0'):
            names.append(s)
    if not names:
        return None, None, None, 'no FMallocBinned3 name'
    if len(names) > 1:
        return None, None, None, '[RED] %d FMallocBinned3 names: %s' % (
            len(names), ', '.join('%#x' % x for x in names))
    s = names[0]

    tail = struct.pack('<II', 0x91000000 | (s & 0xFFF) << 10, RET)  # add x0,x0,#lo; ret
    getters, a = [], -1
    while True:
        a = img.find(tail, a + 1, text_end)
        if a < 0:
            break
        if a % 4 == 0 and a >= 4 and _is_adrp(word(a - 4), 0) \
                and _adrp_page(word(a - 4), a - 4) == s & ~0xFFF:
            getters.append(a - 4)
    if len(getters) != 1:
        return None, None, None, '[RED] FMallocBinned3 name at %#x: %d getters' % (s, len(getters))
    g = getters[0]

    rel = _relocated(img)
    value = lambda a: rel.get(a, struct.unpack_from('<Q', img, a)[0])
    slots = [o for o, v in rel.items() if v == g and o >= data_off]
    a = data_off - 8
    while True:  # values in place (no relative relocations, or RELR)
        a = img.find(struct.pack('<Q', g), a + 8)
        if a < 0:
            break
        if a % 8 == 0 and a not in slots:
            slots.append(a)
    if len(slots) != 1:
        return None, None, None, '[RED] FMallocBinned3 getter at %#x: %d vtable slots' % (g, len(slots))

    is_code = lambda v: 0 < v < text_end and v % 4 == 0
    vt = slots[0]
    while vt - 8 >= data_off and is_code(value(vt - 8)):
        vt -= 8
    slot = (slots[0] - vt) // 8
    if vt < 16 or (value(vt - 16), value(vt - 8)) != (0, 0):
        return None, None, None, '[RED] FMallocBinned3 vtable at %#x: no zero offset-to-top/RTTI words before it' % vt
    if slot not in LAYOUTS:
        return None, None, None, '[RED] FMallocBinned3 vtable at %#x: name getter is slot %d, a layout the host does not know' % (vt, slot)
    dtors = {value(vt), value(vt + 8)}

    bl, b = {}, {}
    for m in re.finditer(rb'[\x94-\x97\x14-\x17]', img[:text_end]):
        a = m.start() - 3
        if a % 4:
            continue
        w = word(a)
        t = a + (((w & 0x3FFFFFF) ^ 0x2000000) - 0x2000000) * 4
        (bl if w >> 26 == 0x25 else b).setdefault(t, []).append(a)

    lo = vt & 0xFFF
    pat = re.compile(rb'(?=(?s:..)' + re.escape(bytes([lo >> 6])) + rb'\x91)')
    ctors = set()
    for m in pat.finditer(img[:text_end]):
        a = m.start()
        if a % 4:
            continue
        w = word(a)
        if (w >> 10) & 0xFFF != lo:
            continue
        n, d = (w >> 5) & 31, w & 31
        if not any(_is_adrp(word(p), n) and _adrp_page(word(p), p) == vt & ~0xFFF
                   for p in range(max(0, a - 32), a, 4)):
            continue
        if not any((word(q) & 0xFFFFFC1F) == 0xF9000000 | d
                   for q in range(a + 4, min(text_end, a + 48), 4)):  # str xD, [xM]
            continue
        start = max((t for t in list(bl) + list(b) + list(dtors) if t <= a), default=None)
        if start is None or any(word(q) == RET for q in range(start, a, 4)):
            return None, None, None, '[RED] FMallocBinned3 vtable at %#x: no function start for its store at %#x' % (vt, a)
        if start not in dtors:
            ctors.add(start)
    if len(ctors) != 1:
        return None, None, None, '[RED] FMallocBinned3 vtable at %#x: %d constructors (%s)' % (
            vt, len(ctors), ', '.join('%#x' % x for x in sorted(ctors)))
    c = ctors.pop()
    calls = sorted(bl.get(c, []))
    if not calls or b.get(c):
        return None, None, None, '[RED] FMallocBinned3 constructor at %#x: %d calls and %d jumps, not calls alone' % (
            c, len(calls), len(b.get(c, [])))
    return tuple(calls), vt, slot, 'FMallocBinned3 (%s): constructor at %#x, called at %s; vtable %#x, name getter slot %d' % (
        LAYOUTS[slot], c, ', '.join('%#x' % x for x in calls), vt, slot)


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import nso
    for path in sys.argv[1:]:
        try:
            m = nso.read(path)
        except nso.Error as e:
            print('%s\t-\t%s' % (path, e))
            continue
        call, vt, slot, why = find(bytes(m.image), m.text_end, m.segments[1][0], m.segments[2][0])
        print('%s\t%s\t%s' % (path, m.build_id[:16].hex(), why))
