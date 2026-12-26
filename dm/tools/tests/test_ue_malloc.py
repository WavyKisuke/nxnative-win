"""FMallocBinned3 finder (dm/tools/ue_malloc.py) on a synthetic module image, plus the
Guilty Gear wiring: profile opt-in, rewriter cut/gate/fixups, host layout install.
No game binary is involved; CI runs the same chain on the real main during the rewrite
and fails the build if it does not hold."""
import struct
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'dm/tools'))
import ue_malloc

TEXT_END, RO_OFF, DATA_OFF = 0x1000, 0x1000, 0x2000
NAME_AT, GETTER, VT, CTOR, CALL = 0x1100, 0x100, 0x2100, 0x300, 0x400


def image(slot=19, extra_name=False, tail_jump=False):
    img = bytearray(0x3000)
    img[NAME_AT:NAME_AT + 16] = 'Binned3'.encode('utf-16-le') + b'\0\0'
    if extra_name:
        img[0x1200:0x1210] = 'Binned3'.encode('utf-16-le') + b'\0\0'
    # getter: adrp x0, 0x1000; add x0, x0, #0x100; ret
    struct.pack_into('<III', img, GETTER, 0xB0000000, 0x91040000, 0xD65F03C0)
    # vtable: code pointers in every slot up to the getter's, getter in its slot
    for i in range(slot):
        struct.pack_into('<Q', img, VT + i * 8, 0x200 + i * 4)
    struct.pack_into('<Q', img, VT + slot * 8, GETTER)
    # constructor: adrp x8, 0x2000; add x8, x8, #0x100; str x8, [x0]; ret
    struct.pack_into('<IIII', img, CTOR, 0xD0000008, 0x91040108, 0xF9000008, 0xD65F03C0)
    # call site: bl CTOR (or b CTOR for the tail-jump refusal)
    off = (CTOR - CALL) // 4
    struct.pack_into('<I', img, CALL, (0x14000000 if tail_jump else 0x94000000) | (off & 0x3FFFFFF))
    return bytes(img)


class Finder(unittest.TestCase):
    def find(self, **kw):
        return ue_malloc.find(image(**kw), TEXT_END, RO_OFF, DATA_OFF)

    def test_chain_holds_ue4_27_layout(self):
        calls, vt, slot, why = self.find()
        self.assertEqual(calls, (CALL,))
        self.assertEqual((vt, slot), (VT, 19))
        self.assertIn('FMallocBinned3', why)

    def test_ue4_24_slot_17(self):
        calls, vt, slot, why = self.find(slot=17)
        self.assertEqual((calls, vt, slot), ((CALL,), VT, 17))

    def test_unknown_slot_refused(self):
        calls, vt, slot, why = self.find(slot=20)
        self.assertIsNone(calls)
        self.assertTrue(why.startswith('[RED]'), why)

    def test_duplicate_name_refused(self):
        calls, vt, slot, why = self.find(extra_name=True)
        self.assertIsNone(calls)
        self.assertTrue(why.startswith('[RED]'), why)

    def test_tail_jump_refused(self):
        calls, vt, slot, why = self.find(tail_jump=True)
        self.assertIsNone(calls)
        self.assertTrue(why.startswith('[RED]'), why)

    def test_no_name_is_not_red(self):
        calls, vt, slot, why = ue_malloc.find(bytes(0x3000), TEXT_END, RO_OFF, DATA_OFF)
        self.assertIsNone(calls)
        self.assertFalse(why.startswith('[RED]'), why)


class CutBytes(unittest.TestCase):
    def test_run27_call_bytes_are_image_order(self):
        # Run #27: constructor 0x1d22bc4, call 0x1d2e3b4, slot 19. The bl
        # word is 0x97ffd204; in the image it is bytes 04 d2 ff 97. The cut
        # original must be that byte order or patch_nso asserts
        # "cut original bytes mismatch 0x1d2e3b4: 04d2ff97".
        call, ctor = 0x1D2E3B4, 0x1D22BC4
        img = bytearray(call + 4)
        word = 0x94000000 | (((ctor - call) // 4) & 0x3FFFFFF)
        self.assertEqual(word, 0x97FFD204)
        struct.pack_into('<I', img, call, word)
        self.assertEqual(bytes(img[call:call + 4]).hex(), '04d2ff97')
        off, ob, nb = ue_malloc.cut(img, call)
        self.assertEqual((off, ob, nb), (call, '04d2ff97', '1f2003d5'))
        # patch_nso's cut application, verbatim logic:
        ob_b, nb_b = bytes.fromhex(ob), bytes.fromhex(nb)
        self.assertEqual(len(ob_b), len(nb_b))
        self.assertEqual(bytes(img[off:off + len(ob_b)]), ob_b)
        img[off:off + len(nb_b)] = nb_b
        self.assertEqual(struct.unpack_from('<I', img, off)[0], ue_malloc.NOP)


class GuiltyGearWiring(unittest.TestCase):
    def test_profile_opts_in_and_only_guilty_gear(self):
        gg = (REPO / 'dm/games/0100AB401F136000/game.tsv').read_text()
        self.assertIn('ue_malloc_cut\t1', gg)
        opted = [p.parent.name for p in (REPO / 'dm/games').glob('*/game.tsv')
                 if 'ue_malloc_cut\t1' in p.read_text()]
        self.assertEqual(opted, ['0100AB401F136000'])

    def test_rewriter_and_host_wiring(self):
        patch = (REPO / 'dm/tools/patch_nso.py').read_text()
        compile(patch, 'patch_nso.py', 'exec')  # run #29: a comment swallowed the closing paren on the UE_MALLOC_SLOT line
        self.assertIn('ue_malloc.find', patch)
        self.assertIn('ue_malloc.cut(IMG, _off)', patch)  # byte-order original, run #27
        self.assertIn('UE_MALLOC_VT', patch)
        # run #28: slot must be hex in fixups (loader.c parses %lx);
        # decimal 19 was read back as 0x19=25, an unknown layout, so the
        # host allocator never installed while the constructor was cut
        self.assertIn('UE_MALLOC_SLOT\\t{UE_MALLOC[2]:#x}', patch)
        self.assertEqual(int(f'{19:#x}', 16), 19)
        self.assertEqual(int('19', 16), 25)
        self.assertIn('21 | 1 << 8', patch)  # gate on cut call, object in x0
        self.assertIn('ue_malloc_cut is on for this profile but', patch)  # CI fails loudly
        host = (REPO / 'dm/host/hle_uemalloc.c').read_text()
        self.assertIn('DM_GAME_UE_MALLOC_CUT', host)
        self.assertIn('layout_of_slot', host)
        self.assertIn('regs[param == 1 ? 0 : 19]', host)
        self.assertIn('DM_GAME_UE_MALLOC_CUT', (REPO / 'dm/games/game.py').read_text())
        self.assertIn('ue_malloc_vt', (REPO / 'dm/host/loader.c').read_text())


if __name__ == '__main__':
    unittest.main()
