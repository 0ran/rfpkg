"""Small binary fixtures for the independent PKG and TEX readers."""
from io import BytesIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from lz4.block import compress
from PIL import Image

from src.engine.repair import catalog_data, unpack
from src.engine.textures import atlas, decode, repair_textures


def ints(*values):
    return struct.pack("<%dI" % len(values), *values)


def package(name, offset=0):
    return ints(8) + b"PKGV0025" + ints(1, len(name)) + name + ints(offset, 3) + b"abc"


def texture(fmt, flags=0, count=1):
    return (b"TEXV0005\0TEXI0001\0" + ints(fmt, flags, 2, 1, 2, 1, 0)
            + b"TEXB0003\0" + ints(count, 0xffffffff))


def level(w, h, data):
    encoded = compress(data, store_size=False)
    return ints(1, w, h, 1, len(data), len(encoded)) + encoded


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_extract_and_no_overwrite(self):
        pkg = self.root / "a.pkg"
        pkg.write_bytes(package("dir/文件".encode()))
        folder = self.root / "out"
        folder.mkdir()
        self.assertEqual(unpack(pkg, folder, False), 1)
        with self.assertRaises(ValueError):
            unpack(pkg, folder, False)
        self.assertEqual((folder / "dir/文件").read_bytes(), b"abc")

    def test_invalid_paths_and_offsets(self):
        for name in (b"../out", b"C:/other", b"\\\\host\\folder", b"x:data", b"a/CON"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                catalog_data(package(name), False)
        for data in (package(b"a", 1), package(b"a")[:-1], package(b"a")+b"x"):
            with self.assertRaises(ValueError):
                catalog_data(data, False)

    def test_raw_and_dxt(self):
        self.assertEqual(decode(9, 2, 1, b"\x05\x08").tobytes(), b"\x05\x08")
        red = struct.pack("<HHI", 0xf800, 0, 0)
        for fmt, alpha in ((7, b""), (6, b"\xff"*8), (4, b"\xff"+bytes(7))):
            image = decode(fmt, 4, 4, alpha+red)
            self.assertEqual(image.tobytes(), b"\xff\0\0\xff"*16)
            with self.assertRaises(ValueError):
                decode(fmt, 4, 4, alpha+red[:-1])

    def test_lz4_rg_and_normal(self):
        for name in ("flow", "a_normal"):
            (self.root / (name+".tex")).write_bytes(texture(8) + level(2, 1, bytes([128,128,5,6])))
        self.assertEqual(repair_textures(self.root), (2,2,4))
        for name, blue in (("flow",0), ("a_normal",255)):
            with Image.open(self.root / (name+".png")) as im:
                self.assertEqual(im.getpixel((0,0)), (128,128,blue))
                self.assertEqual(im.getpixel((1,0))[:2], (5,6))

    def test_multi_page_rotation(self):
        raw = texture(0, 4, 2) + level(2, 1, bytes(range(8))) + level(1, 2, bytes(range(8,16)))
        raw += b"TEXS0003\0" + ints(2,2,1)
        raw += struct.pack("<I7f", 0,.25,0,0,2,0,0,1)
        raw += struct.pack("<I7f", 1,.25,0,2,0,-2,1,0)
        (self.root / "sheet.tex").write_bytes(raw)
        self.assertEqual(repair_textures(self.root), (1,0,0))
        with Image.open(self.root / "sheet.png") as image:
            self.assertEqual(image.size, (2,2))
            self.assertEqual(image.tobytes(), bytes(range(8))+bytes(range(12,16))+bytes(range(8,12)))
        config = json.loads((self.root / "sheet.tex-json").read_bytes())
        self.assertEqual(config["spritesheetsequences"][0]["duration"], .5)

    def test_large_sheet_reflow(self):
        table = b"TEXS0003\0" + ints(12,4509,3145)
        table += b"".join(struct.pack("<I7f", i//2,.04,0,(i%2)*3145,4509,0,0,3145) for i in range(12))
        self.assertEqual(atlas(BytesIO(table), [(4509,6290)]*6, {})[1], 2)

    def test_truncation_and_collision_preserve_originals(self):
        raw = texture(9)+level(2,1,b"ab")
        (self.root / "bad.tex").write_bytes(raw[:-1])
        (self.root / "keep.tex").write_bytes(raw)
        (self.root / "keep.png").write_bytes(b"original")
        warnings = []
        self.assertEqual(repair_textures(self.root, warnings), (0,0,0))
        self.assertEqual(len(warnings), 2)
        self.assertEqual((self.root / "keep.png").read_bytes(), b"original")
        self.assertEqual((self.root / "bad.tex").read_bytes(), raw[:-1])
        self.assertFalse(list(self.root.glob("*.tex-json")))
