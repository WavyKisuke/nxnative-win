"""NRO collection from a RomFS folder and from a DMROMFS1 image (the Windows/Linux extracted-build shape):
a loose registered NRO is found either way and listed in nro.tsv for the rewrite/gen_embed."""
import hashlib
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'dm/tools'))
import romfs_image


def fixture(root):
    src = root / 'RomFS'
    (src / 'nro').mkdir(parents=True)
    body = bytearray(0x400)
    body[0x10:0x14] = b'NRO0'
    struct.pack_into('<I', body, 0x18, len(body))
    (src / 'nro/test.nro').write_bytes(body)
    nrr = bytearray(0x400)
    nrr[:4] = b'NRR0'
    struct.pack_into('<II', nrr, 0x340, 0x380, 1)
    nrr[0x380:0x3a0] = hashlib.sha256(body).digest()
    (src / 'game.nrr').write_bytes(nrr)
    return src, bytes(body)


class NroCollect(unittest.TestCase):
    def collect(self, romfs, out):
        r = subprocess.run([sys.executable, str(REPO / 'dm/tools/nro_collect.py'), str(romfs), str(out)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return (out / 'nro.tsv').read_text()

    def test_loose_nro_from_folder_and_image(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src, body = fixture(root)
            img = root / 'RomFS.img'
            romfs_image.pack(src, img)
            for label, romfs in (('folder', src), ('image', img)):
                with self.subTest(label):
                    out = root / f'out_{label}'
                    tsv = self.collect(romfs, out)
                    self.assertIn(f"nro0\t{hashlib.sha256(body).hexdigest()}\t{len(body)}\tgame.nrr\tloose nro/test.nro", tsv)
                    self.assertEqual((out / 'nro0.nro').read_bytes(), body)


if __name__ == '__main__':
    unittest.main()
