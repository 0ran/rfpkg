"""Only synthetic inputs. The local exclusion list is never used in tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zipfile import ZipFile

from scripts.preflight import check_payload, preflight


class PreflightTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name) / "checkout"
        root.mkdir()
        (root / "requirements.txt").touch()
        (root / "dist").mkdir()
        (root / "src").mkdir()
        self.code = root / "src" / "module.py"
        self.rules = root.parent / "private.txt"

    def test_normal_build_and_optional_local_rules(self):
        self.code.write_text("duration = 1.2345678901")
        (self.root / "dist/RFPKG.exe").touch()
        (self.root / "dist/RFPKG.language").write_bytes(b"zh-CN")
        preflight(self.root, self.rules)

    def test_marker_and_escaped_text_are_redacted(self):
        self.rules.write_text("SyntheticAsset\n示例甲", encoding="utf8")
        for sample in ("syntheticASSET", "示例甲", ascii("示例甲")):
            self.code.write_text(sample, encoding="utf8")
            with self.assertRaises(ValueError) as error:
                preflight(self.root, self.rules)
            self.assertNotIn(sample, str(error.exception))

    def test_nested_library_and_binary_members(self):
        self.rules.write_text("SyntheticAsset", encoding="utf8")
        archive = self.root / "engine.zip"
        stdlib = self.root / "python313.zip"
        for nested in (True, False):
            with ZipFile(stdlib, "w") as lib:
                lib.writestr("module.py", b"SyntheticAsset" if nested else b"")
            with ZipFile(archive, "w") as bundle:
                bundle.write(stdlib, stdlib.name)
                bundle.writestr("Lib/extension.pyd", b"" if nested else b"\0syntheticASSET\0")
            with self.assertRaisesRegex(ValueError, "Local exclusion"):
                check_payload(archive, self.rules)

    def test_dist_blocks_residue_without_removing_it(self):
        for name in ("logs", "export"):
            folder = self.root / "dist" / name
            folder.mkdir()
            with self.assertRaises(ValueError):
                preflight(self.root, self.rules)
            self.assertTrue(folder.is_dir())
            folder.rmdir()
        (self.root / "dist/RFPKG.language").write_bytes(b"extra")
        with self.assertRaises(ValueError):
            preflight(self.root, self.rules)

    def test_identifiers_and_unexpected_assets(self):
        for sample in ("4" * 10, "workshop/" + "content/12/34"):
            self.code.write_text(sample)
            with self.assertRaises(ValueError):
                preflight(self.root, self.rules)
        self.code.write_text("")
        (self.root / "src/cache.npz").touch()
        with self.assertRaises(ValueError):
            preflight(self.root, self.rules)

    def test_dist_rejects_unrelated_files_without_changing_them(self):
        folder = self.root / "dist"
        for name in ("session.log", "other.exe"):
            item = folder / name
            item.write_bytes(b"keep")
            with self.assertRaisesRegex(ValueError, "dist"):
                preflight(self.root, self.rules)
            self.assertEqual(item.read_bytes(), b"keep")
            item.unlink()

    def test_executable_review_rejects_utf16_and_utf8_before_publish(self):
        from scripts.preflight import check_executable
        self.rules.write_text("PrivateExample", encoding="utf-8")
        binary = self.root / "dist/RFPKG.exe"
        for encoding in ("utf-8", "utf-16-le"):
            binary.write_bytes(b"MZ\x00" + "privateEXAMPLE".encode(encoding))
            with self.assertRaisesRegex(ValueError, "Local exclusion"):
                check_executable(binary, self.rules)
