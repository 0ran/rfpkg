"""Synthetic format regressions. Run python -B -m unittest discover -s tests from the project root."""
import itertools
import json
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np

from src.engine.model import Model, REVISIONS, bone_angles, bone_matrices
from src.engine.puppet import build, check
from src.engine.repair import catalog_data, load, property_bindings, recover_models, scene_entry, validate_resources
from src.engine.textures import recover_video


def pack(fmt, *values):
    return struct.pack("<" + fmt, *values)


def blob(data):
    return pack("I", len(data)) + data


def fixture(rev, flags=0, priority=None, mask=False, ik=False, morph=False, channel=False,
            material="materials/a.json"):
    version = f"MDLV{rev:04d}"
    skeleton, animation = REVISIONS[version]
    data = bytearray(version.encode() + b"\0" + pack("III", 0x1800009, 1, 2 if channel else 1))
    if morph:
        flags |= 0x1000
    data.extend(material.encode("utf-8") + b"\0" + pack("I", flags))
    if rev >= 17:
        data.extend(bytes(24))
    if rev >= 16:
        data.extend(pack("I", 0x181000E if morph else 0x180000F if rev >= 17 else 0x1800009))
    vertices = bytearray()
    for i in range(6):
        vertices.extend(pack("3f", i // 3 * 2 + i % 3, i % 3 == 1, 0))
        if morph:
            vertices.extend(pack("f", float(i == 2)))
        if rev >= 17:
            vertices.extend(pack("7f", 0, 0, 1, 1, 0, 0, 1))
        vertices.extend(pack("4I6f", i // 3, 0, 0, 0, 1, 0, 0, 0, i / 6, 0))
    data.extend(blob(vertices) + blob(pack("6H", *range(6))))
    if channel:
        data.extend(b"materials/a_channelmap.json\0" + pack("III", 2, 1, 0x800021))
        data.extend(blob(bytes(4*11*3)) + blob(pack("3H", 0, 1, 2)))
    if rev >= 21:
        data.extend(b"\0\1" + blob(pack("12I", 0, 0, 0, 3, 1, 0, 3, 0, 2, 0, 3, 3)))
    if rev >= 23:
        data.extend(pack("I", int(mask)))
        if mask:
            data.extend(pack("Q", 41) + b"masks/clipping_mask_a\0" + pack("6I", 0, 1, 2, 2, 0, 2))
    if rev == 26:
        data.extend(bytes(8))

    def section(tag, body):
        data.extend(tag.encode() + b"\0" + pack("I", len(data) + 13 + len(body)) + body)

    bones = pack("I", 3)
    for parent in (-1, 0, 1):
        bones += b"\0" + pack("IiI", 1, parent, 64) + np.eye(4, dtype="<f4").tobytes() + b"\0"
    if ik:
        bones += pack("H", 2)
        for kind in (1, 0):
            bones += b"\0" + pack("II", 2, kind) + np.eye(4, dtype="<f4").tobytes()
        bones += bytes(5) + pack("H3f", 3, 0, 1, 1)
        for child in (1, 2):
            bones += pack("HI3f", 1, child, 1, 0, 0)
        bones += pack("HHIIIHIH", 0, 1, 0, 1, 1, 1, 0, 1)
        bones += pack("IIffH3I", 2, 1, 2, 0, 3, 0, 1, 2)
    elif rev >= 14:
        bones += bytes(11)
    if rev >= 14:
        bones += b"\1" + bytes(3 * 76) + b"\1" + pack("3I", 0, 2, 1)
    if rev >= 21:
        bones += b"\1" + pack("3i", 0, 100, 50)
    section(skeleton, bones)
    clip = pack("IQ", 1, 12) + b"test\0loop\0" + pack("fIII", 30, 2, 0, 3)
    clip += (bytes(4) + blob(pack("9f", *([0]*6 + [1]*3)) * 3)) * 3
    if ik:
        for disabled in (1, 0):
            clip += pack("I", disabled) + blob(b"".join(
                pack("9f", x, 0, 0, 0, 0, .25, 1, 1, 1) for x in (0, 8, 0)))
    clip += pack("I", int(channel))
    if channel:
        clip += bytes(4) + blob(pack("3f", 0, 1, 0))
    if rev >= 16:
        clip += b"\0"
    if morph:
        clip += b"\1" + pack("IfHH", 1, 5, 1, 0) + blob(pack("3f", 0, .5, 0)) + bytes(24)
    elif rev >= 17:
        clip += bytes(1 if rev == 17 else 25)
    if rev >= 21:
        clip += bytes([int(priority is not None)])
        for values in priority or []:
            clip += bytes(4) + blob(np.asarray(values, dtype="<f4").tobytes())
    if rev >= 16:
        clip += bytes(4)
    if rev == 26:
        clip += bytes(16)
    section(animation, clip)
    if morph:
        section("MDMP0001", pack("HfIQ", 1, 5, 1, 75) + b"eye\0" +
                blob(pack("3h", 32767, 0, 0)) + blob(pack("h", 32767)))
    return bytes(data) + b"\0"


def rebuild(model):
    doc = build(model, "materials/a", 128, 128, itertools.count(100))
    doc = json.loads(json.dumps(doc, allow_nan=False))
    check(doc, model)
    return doc


class PackageTests(unittest.TestCase):
    def test_empty_binding(self):
        data = [{"user": None, "value": 1}, {"user": {"name": "mode", "condition": "2"}}]
        self.assertEqual(list(property_bindings(data)), ["mode"])
        with self.assertRaises(ValueError):
            list(property_bindings({"user": 123}))

    def test_scene_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "gifscene.pkg"
            for name in ("gifscene.json", "other.json", "project.json"):
                (root / name).touch()
            self.assertEqual(scene_entry(root, pkg, {"file": "gifscene.json"}), "gifscene.json")
            for name in ("../gifscene.json", "other.json", None, "project.json"):
                self.assertEqual(scene_entry(root, pkg, {"file": name}), "scene.json")

    def test_video_length_and_collision(self):
        data = b"\0\0\0\x10ftypisom\0\0\0\0"
        raw = (b"TEXV0005\0TEXI0001\0" + pack("7I", 0, 34, 64, 32, 64, 32, 0)
               + b"TEXB0003\0" + pack("8I", 1, 0xffffffff, 1, 64, 32, 0, 0, len(data)) + data)
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / "clip.tex"
            tex.write_bytes(raw + b"x")
            with self.assertRaises(ValueError):
                recover_video(tex)
            tex.write_bytes(raw)
            self.assertTrue(recover_video(tex))
            self.assertEqual(tex.with_suffix(".mp4").read_bytes(), data)
            self.assertTrue(load(tex.with_suffix(".tex-json"))["nomip"])
            with self.assertRaises(ValueError):
                recover_video(tex)


class ModelTests(unittest.TestCase):
    def test_ik(self):
        for rev in (16, 21, 23, 26):
            m = Model(fixture(rev, ik=True))
            doc = rebuild(m)
            controls = doc["animations"][0]["controllers"]
            self.assertEqual([(x["id"], x["type"], x["enabled"]) for x in controls],
                             [(102, 1, False), (102, 0, True)])
            self.assertEqual(doc["puppet"]["iksets"][0]["subbases"][0]["chains"][0]["joints"], [0, 1, 2])
            controls[1]["origin"]["c0"][1]["value"] += 1
            with self.assertRaisesRegex(ValueError, "控制器"):
                check(doc, m)
        data = fixture(26, ik=True)
        with self.assertRaisesRegex(ValueError, "关节链"):
            Model(data.replace(pack("IIffH3I", 2, 1, 2, 0, 3, 0, 1, 2),
                               pack("IIffH3I", 2, 1, 2, 0, 3, 0, 0, 2)))

    def test_morph_and_texture_channel(self):
        m = Model(fixture(23, morph=True))
        doc = rebuild(m)
        self.assertEqual(doc["puppet"]["blendshapes"][0]["vertices"][2]["offset"], "5 0 0")
        doc["animations"][0]["expressionchannels"][0]["animation"][1]["value"] = .3
        with self.assertRaisesRegex(ValueError, "表情采样"):
            check(doc, m)
        m = Model(fixture(16, channel=True))
        rebuild(m)
        self.assertEqual(m.channel_data()["clips"][0]["textures"][0]["samples"], [0, 1, 0])
        self.assertEqual(m.supplemental, ["纹理切换"])

    def test_static_and_rotation(self):
        data = (b"MDLV0013\0" + pack("III", 9, 1, 1) + b"materials/a.json\0" + bytes(4)
                + blob(bytes(60)) + blob(pack("3H", 0, 1, 2)) + b"\0")
        self.assertFalse(rebuild(Model(data))["skinning"])
        with self.assertRaises(ValueError):
            Model(data+b"\1")
        angles = np.array([[.01, -.02, .5], [np.pi, 0, -.5]])
        np.testing.assert_allclose(bone_angles(bone_matrices(angles)), angles, atol=1e-10)

    def test_revisions(self):
        for rev in (13, 14, 16, 17, 19, 21, 23, 26):
            with self.subTest(rev=rev):
                m = Model(fixture(rev))
                self.assertEqual(m.priority, [0, 0, 0] if rev == 13 else
                                 [0, 100, -200] if rev < 21 else [0, 0, -150])
                self.assertEqual(m.indices[:, 0].tolist(), [0, 0, 0, 1, 1, 1])
                self.assertEqual(rebuild(m)["animations"][0]["id"], 12)

    def test_priority_inheritance_and_mask(self):
        tracks = [[0, 0, 0], [133, 247.00004, 133], [133, 247.00004, 131.5]]
        for flags in (8, 12):
            m = Model(fixture(23, flags, tracks, mask=flags == 12))
            doc = rebuild(m)
            bones = doc["animations"][0]["bones"]
            self.assertEqual([k["value"] for k in bones[1]["priorityoffset"]], [133, 247, 133])
            self.assertEqual([(k["frame"], k["value"]) for k in bones[2]["priorityoffset"]],
                             [(0, 0), (2, -1.5)])
            bones[1]["priorityoffset"][1]["value"] += 1
            with self.assertRaisesRegex(ValueError, "优先级采样偏差"):
                check(doc, m)
        doc = rebuild(Model(fixture(23, mask=True)))
        self.assertEqual([i["clippingmaskid"] for i in doc["puppet"]["vertexislands"]], [0, 41])

    def test_invalid_data(self):
        for data in (fixture(23, 16), fixture(23, 8, [[0, 1]]), fixture(23)[:-1],
                     fixture(26) + bytes(1), fixture(13).ljust(1048575, b"\0") + b"x"):
            with self.assertRaises(ValueError):
                Model(data)
        rebuild(Model(fixture(13).ljust(1048576, b"\0")))

    def test_workshop_material_alias_follows_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def put(path, data):
                dest = root / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
                return dest

            mdl = "models/workshop/old/a_puppet.mdl"
            img = "models/workshop/new/a.json"
            old = "materials/workshop/old/a.json"
            new = "materials/workshop/new/a.json"
            original = fixture(23, material=old)
            model = put(mdl, original)
            put(img, {"puppet": mdl, "material": new})
            put(new, {"passes": [{"textures": ["workshop/new/a"]}]})
            put("materials/workshop/new/a.tex", bytes(26) + pack("II", 256, 128))
            output = model.with_suffix(".json")

            # Neither an unreferenced image definition nor a matching basename
            # is enough to select a material.
            warnings = []
            self.assertEqual(recover_models(root, {"objects": []}, warnings), {})
            self.assertIn(old, warnings[0])
            self.assertFalse(output.exists())

            other = "models/workshop/other/a.json"
            other_material = "materials/workshop/other/a.json"
            put(other, {"puppet": mdl, "material": other_material})
            put(other_material, {"passes": [{"textures": ["workshop/new/a"]}]})
            warnings = []
            self.assertEqual(recover_models(root, {"objects": [{"image": img}, {"image": other}]}, warnings), {})
            self.assertIn("多个材质", warnings[0])
            self.assertFalse(output.exists())

            scene = {"objects": [{"image": img}, {"image": img}]}
            self.assertIn(model, recover_models(root, scene))
            doc = load(output)
            self.assertEqual(doc["puppet"]["material"], new)
            self.assertEqual(doc["puppet"]["texture"], "materials/workshop/new/a")
            self.assertEqual((doc["editor"]["width"], doc["editor"]["height"]), (256, 128))
            self.assertEqual(model.read_bytes(), original)
            self.assertFalse((root / old).exists())

            output.unlink()
            put(old, {"passes": [{"textures": ["workshop/new/a"]}]})
            self.assertIn(model, recover_models(root, scene))
            self.assertEqual(load(output)["puppet"]["material"], old)

    def test_effect_manifest_trailing_comma(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "effects/fluidsimulation/effect.json"
            manifest.parent.mkdir(parents=True)
            source = b'{"shaders": ["keep,]", "escaped\\"quote",], "passes": [{}],}'
            manifest.write_bytes(source)
            validate_resources(root, {"objects": []}, {})
            self.assertEqual(manifest.read_bytes(), source)
            scene_path = root / "scene.json"
            scene_path.write_bytes(source)
            with self.assertRaisesRegex(ValueError, "scene.json"):
                validate_resources(root, {"objects": []}, {})
            scene_path.unlink()
            for broken in (b'{"x": [,]}', b'{"x": [1,,]}', b'{"x": [1,2}'):
                manifest.write_bytes(broken)
                with self.assertRaisesRegex(ValueError, "effects/fluidsimulation/effect.json"):
                    validate_resources(root, {"objects": []}, {})

    def test_duplicate_paths(self):
        def archive(name, second):
            return (blob(b"PKGV0025") + pack("I", 2) + blob(b"a") + pack("II", 0, 1)
                    + blob(name) + pack("II", 1, 1) + b"X" + second)
        self.assertEqual(catalog_data(archive(b"a", b"X"), False), {"a": b"X"})
        for pkg in (archive(b"A", b"X"), archive(b"a", b"Y")):
            with self.assertRaises(ValueError):
                catalog_data(pkg, False)
