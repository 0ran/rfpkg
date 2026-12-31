"""Synthetic SceneScript inputs, with no dependency on Workshop assets."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from src.engine.dynamic import asset_paths, has_registration, recover, recovery_kind
from src.engine.bake import evaluate
from src.engine.pose import split_groups, bone_set
from src.engine.model import Model
from src.engine.puppet import check
from src.engine.worker import convert


def script():
    mesh = dict(type="mesh", uvs=[0, 0, 1, 0, 0, 1], triangles=[0, 1, 2],
                vertices=[5, 0, 0, 0, .1, 1, 0, 0, .4, 2, 0, 0, .25,
                          3, 0, 0, .2, 4, 0, 0, .05, 1, 1, 1, 0, 1, 1, 1, 0, 1, 1])
    motion = dict(bones={"wing": dict(rotate=[{}, dict(time=1, value=90)])})
    blink = dict(attachments={"default": {"iris": {"part": dict(
        deform=[{}, dict(time=.5, offset=10, vertices=[.5, .5]), dict(time=1)])}}})
    rig = dict(bones=[dict(name="base"), dict(name="wing", parent="base", x=10),
                      dict(name="b", parent="base"), dict(name="c", parent="base"),
                      dict(name="d", parent="base"), dict(name="tip", parent="wing")],
               slots=[dict(name="iris", attachment="part", bone="wing")],
               skins={"default": {"iris": {"part": mesh}}},
               constraints=[dict(type="slider", name="clock", animation="turn", mix=0)],
               animations=dict(turn=motion, blink=blink, play=dict(
                   slider={"clock": dict(time=[dict(value=0), dict(time=1, value=1)], mix=[{}])})))
    return """
const resource = engine.registerAsset("materials/wing.json", true);
const table = {"part":[0,8,8,0.25,0,0.75,1]};
const list = ["play"];
const body = %s;
export function init(){
  const link = {anchor:thisLayer};
  const mesh = thisScene.createModelData();
  const obj = thisScene.createLayer({model:mesh});
  obj.visible = link.anchor.visible;
  state.setAnimation(0, list[i], true);
}""" % json.dumps(rig)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "scene.json"
        mat = self.folder / "materials"
        mat.mkdir()
        (mat / "wing.json").write_text(json.dumps(dict(passes=[dict(shader="custom", textures=["wing"])])))
        (mat / "wing.tex").write_bytes(b"TEXV0004\0" + struct.pack("<6I", 0, 0, 16, 8, 16, 8))
        self.scene = dict(objects=[dict(id=9, origin="80 60 0", angles=dict(script=script()))])
        self.path.write_text(json.dumps(self.scene))
        self.notes = []

    def test_rig_and_playback(self):
        self.assertEqual(recover(self.path, self.scene, self.notes), 1)
        self.assertIn("未启用原生木偶播放", self.notes[0])
        scene = json.loads(self.path.read_bytes())
        anchor, layer = scene["objects"]
        self.assertEqual(anchor, self.scene["objects"][0])
        self.assertEqual(layer["origin"].split()[:2], ["80", "60"])
        self.assertTrue(layer["visible"]["value"])
        self.assertIn("getLayerByID('9')", layer["visible"]["script"])
        self.assertEqual([x["name"] for x in layer["animationlayers"] if x["visible"]], ["play"])
        spec = json.loads((self.folder / layer["image"]).read_bytes())
        path = self.folder / spec["puppet"]
        model = Model(path.read_bytes())
        doc = json.loads(path.with_suffix(".json").read_bytes())
        check(doc, model)
        self.assertEqual(len(doc["puppet"]["referencepose"]), 6)
        np.testing.assert_allclose(model.weights[0], np.array([.4, .25, .2, .1])/.95)
        np.testing.assert_allclose(model.uv[:, 0], [.25, .75, .25])
        self.assertEqual(model.names[-1], "tip")
        clips = {clip.name: clip for clip in model.clips}
        self.assertAlmostEqual(clips["play"].tracks[1, -1, 5], np.pi/2, places=5)
        self.assertTrue(clips["blink"].morphs)
        self.assertEqual(json.loads(next(path.parent.glob("*.source.json")).read_bytes())["reducedWeights"], 1)
        self.assertEqual(recover(self.path, scene, self.notes), 0)
        self.assertIn(b"custom", (self.folder / "materials/wing.json").read_bytes())

    def test_native_summary_and_independent_mesh(self):
        self.scene["objects"].append(dict(id=12, angles=dict(script="""
            engine.registerAsset('materials/wing.json');
            thisScene.createLayer({model:thisScene.createModelData()});
        """)))
        info = []
        with patch("src.engine.playback.adapt", return_value="export function init() {}"):
            self.assertEqual(recover(self.path, self.scene, self.notes, info=info), 1)
        self.assertEqual(self.notes, [])
        self.assertEqual(len(info), 1)
        self.assertIn("可编辑木偶 1，简化权重的顶点 1", info[0])
        self.assertEqual(json.loads(self.path.read_bytes())["objects"][-1], self.scene["objects"][-1])

    def test_missing_atlas_still_warns(self):
        binding = self.scene["objects"][0]["angles"]
        binding["script"] = binding["script"].replace('"part":[0,8,8,0.25,0,0.75,1]', '"part":[]')
        self.assertEqual(recovery_kind(self.scene), "rig")
        self.assertEqual(recover(self.path, self.scene, self.notes), 0)
        self.assertIn("无法安全转换动态图层", self.notes[0])

    def test_moving_mask_export(self):
        from PIL import Image
        from src.engine.textures import header, page
        from src.engine.pose import clipping_pairs, batches
        square = dict(type="mesh", uvs=[0, 0, 1, 0, 1, 1, 0, 1],
                      triangles=[0, 1, 2, 2, 3, 0], vertices=[0, 0, 8, 0, 8, 8, 0, 8])
        mask = dict(type="clipping", convex=True, end="top", vertexCount=4,
                    vertices=[0, 0, 8, 0, 8, 8, 0, 8])
        motion = dict(deform=[{}, dict(time=.5, offset=5, vertices=[-6, 0, -6]), dict(time=1)])
        rig = dict(bones=[dict(name="base"), dict(name="moving", parent="base")],
                   slots=[dict(name=n, attachment=n, bone="moving" if n=="top" else "base")
                          for n in ("outline", "surface", "top")],
                   skins={"default": {"outline": {"outline": mask}, "surface": {"surface": square},
                                      "top": {"top": square}}},
                   animations={"play": {"attachments": {"default": {"outline": {"outline": motion}}}}})
        atlas = {"surface": [0, 8, 8, 0, 0, .5, 1], "top": [0, 8, 8, .5, 0, 1, 1]}
        self.scene["objects"][0]["angles"]["script"] = (
            "engine.registerAsset('materials/wing.json',true);\nconst atlas="+json.dumps(atlas)+
            ";\nconst data="+json.dumps(rig)+";\nfunction draw(){thisScene.createLayer({model:thisScene.createModelData()});}")
        self.assertEqual(recover(self.path, self.scene, self.notes), 1)
        path = next(self.folder.glob("models/*_puppet.mdl"))
        model = Model(path.read_bytes())
        doc = json.loads(path.with_suffix(".json").read_bytes())
        check(doc, model)
        [(uid, (texture, target, source))] = model.masks.items()
        self.assertEqual((target, source), (set(range(4, 8)), set(range(4))))
        self.assertEqual([v["clippingmaskid"] for v in doc["puppet"]["vertexislands"]], [0, uid])
        self.assertAlmostEqual(model.clips[0].morphs[0][15], 1)
        offsets = np.vstack([np.zeros((1, 2)), model.shapes[0][2][:, :2]])[model.shape_index]
        self.assertTrue(np.all(offsets[2:4, 1] < -5))
        np.testing.assert_allclose(offsets[4:], 0)
        tex = self.folder/"materials"/(texture+".tex")
        with tex.open("rb") as stream:
            version, fmt, flags, w, h, _, _ = header(stream)
            _, _, pixels, _ = page(stream, version, tex.stat().st_size)
        self.assertEqual((fmt, flags, w, h), (9, 2, 8, 4))
        with Image.open(tex.with_suffix(".png")) as png:
            self.assertEqual(png.convert("L").tobytes(), pixels)
        self.assertEqual(json.loads(tex.with_suffix(".tex-json").read_bytes())["format"], "r8")
        for invalid in [dict(inverse=True), dict(end="missing"), dict(convex=False)]:
            rig["skins"]["default"]["outline"]["outline"] = dict(mask, **invalid)
            groups, matrices, names, _, _ = batches(rig, atlas)
            self.assertEqual(clipping_pairs(rig, groups, matrices, names), ({}, 1))

    def test_registered_model(self):
        (self.folder / "models").mkdir()
        (self.folder / "models/item.json").write_text('{"material":"materials/wing.json"}')
        self.scene["objects"][0]["angles"]["script"] = """
const h = engine.registerAsset('models/item.json');
export function init(){thisScene.createLayer({image:h, origin:new Vec3(3,4,0)});}"""
        self.assertEqual(recover(self.path, self.scene, self.notes), 1)
        result = json.loads(self.path.read_bytes())["objects"][-1]
        self.assertEqual(result["image"], "models/item.json")
        self.assertEqual(list(map(float, result["origin"].split())), [3, 4, 0])

    def test_same_model_at_two_origins(self):
        (self.folder / "models").mkdir()
        (self.folder / "models/item.json").write_text('{"material":"materials/wing.json"}')
        self.scene["objects"][0]["angles"]["script"] = """
const h = engine.registerAsset('models/item.json');
export function init(){
    thisScene.createLayer({image:h, origin:new Vec3(3,4,0)});
    thisScene.createLayer({image:h, origin:new Vec3(30,40,0)});
}"""
        self.assertEqual(recover(self.path, self.scene, self.notes), 2)
        anchor, first, second = json.loads(self.path.read_bytes())["objects"]
        self.assertEqual(anchor, self.scene["objects"][0])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual([item["image"] for item in (first, second)], ["models/item.json"] * 2)
        self.assertEqual([list(map(float, item["origin"].split())) for item in (first, second)],
                         [[3, 4, 0], [30, 40, 0]])

    def test_model_placements_across_bindings(self):
        (self.folder / "models").mkdir()
        (self.folder / "models/item.json").write_text('{"material":"materials/wing.json"}')
        code = """
const h = engine.registerAsset('models/item.json');
export function init(){
    thisScene.createLayer({image:h, origin:new Vec3(3,4,0)});
}"""
        anchor = self.scene["objects"][0]
        anchor["angles"]["script"] = code
        anchor["alpha"] = dict(script=code.replace("3,4,0", "30,40,0"))
        anchor["visible"] = dict(script=code)
        self.assertEqual(recover(self.path, self.scene, self.notes), 2)
        _, first, second = json.loads(self.path.read_bytes())["objects"]
        self.assertNotEqual(first["origin"], second["origin"])

    def test_prompt_kind_and_precedence(self):
        binding = self.scene["objects"][0]["angles"]
        self.scene["objects"].insert(0, dict(id=1, alpha=dict(script="engine.registerAsset('fonts/font.ttf')")))
        self.assertEqual(recovery_kind(self.scene), "rig")
        self.scene["objects"].pop(0)
        for code in ("engine.registerAsset('sounds/ping.wav'); thisScene.createLayer({});",
                     "engine.registerAsset('models/leaf.json'); // thisScene.createLayer({})",
                     "engine['registerAsset'](path);",
                     script().replace('"animations":', '"other":')):
            binding["script"] = code
            self.assertEqual(recovery_kind(self.scene), "layers")
        binding["script"] = "/* engine.registerAsset('models/leaf.json'); */ thisScene.createLayer({})"
        self.assertIsNone(recovery_kind(self.scene))

    def test_unplaced_assets_are_deduplicated_editor_previews(self):
        self.scene["general"] = dict(orthogonalprojection=dict(width=400, height=300))
        self.scene["objects"].append(dict(id=14, image="models/sun.json", size="4 8"))
        models = self.folder / "models"
        models.mkdir()
        for name in ("sun", "moon"):
            (models/(name+".json")).write_text('{"material":"materials/wing.json"}')
        binding = self.scene["objects"][0]["angles"]
        binding["script"] = """
engine.registerAsset('models/missing.json');
engine.registerAsset('models/sun.json');
engine.registerAsset('models/sun.json');
engine['registerAsset']('models/moon.json');
engine.registerAsset('fonts/sans.ttf');"""
        self.assertEqual(len(asset_paths(self.scene)), 4)
        self.assertEqual(recover(self.path, self.scene, self.notes, rig=False), 2)
        anchor, original, first, second = json.loads(self.path.read_bytes())["objects"]
        self.assertEqual(anchor, self.scene["objects"][0])
        self.assertEqual(first["size"], original["size"])
        self.assertNotEqual(first["origin"], second["origin"])
        self.assertTrue(first["visible"]["value"])
        self.assertIn("return false", first["visible"]["script"])

    def test_font_registration_prompts_but_adds_no_layer(self):
        self.scene["objects"][0]["angles"]["script"] = "engine.registerAsset('fonts/sans.ttf')"
        payload = json.dumps(self.scene).encode()
        pkg = self.folder / "scene.pkg"
        pkg.write_bytes(struct.pack("<I8sII10sII", 8, b"PKGV0025", 1, 10,
                                    b"scene.json", 0, len(payload))+payload)
        dest = self.folder / "out"
        with patch("src.engine.worker.ask_layers", return_value=True) as ask, \
                patch("src.engine.worker.event") as event:
            convert(pkg, dest, False, None)
        ask.assert_called_once_with("layers")
        self.assertIn("fonts/sans.ttf", event.call_args.kwargs["layer_info"])
        self.assertEqual(next(dest.glob("*/scene.json")).read_bytes(), payload)

    def test_invalid_staged_export_leaves_original(self):
        original = self.path.read_bytes()
        info = []
        with patch("src.engine.playback.adapt", return_value="export function init() {}"), \
                patch("src.engine.dynamic.check_export", side_effect=ValueError("invalid links")):
            with self.assertRaises(ValueError):
                recover(self.path, self.scene, self.notes, info=info)
        self.assertEqual(info, [])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(list(self.folder.rglob("rfpkg*")))
        self.assertEqual(self.scene, json.loads(original))

    def test_worker_falls_back_after_conversion_error(self):
        payload = self.path.read_bytes()
        pkg = self.folder / "scene.pkg"
        pkg.write_bytes(struct.pack("<I8sII10sII", 8, b"PKGV0025", 1, 10,
                                    b"scene.json", 0, len(payload))+payload)
        dest = self.folder / "out"
        with patch("src.engine.dynamic.recover", side_effect=RuntimeError), \
                patch("src.engine.worker.event") as event:
            convert(pkg, dest, False, True)
        self.assertEqual(event.call_args.args[0], 5)
        self.assertIn("已保留原脚本", event.call_args.args[3])
        self.assertEqual(next(dest.glob("*/scene.json")).read_bytes(), payload)

    def test_composite_constraint_order_and_setup(self):
        bones = [dict(name="root"), dict(name="source", parent="root", x=2),
                 dict(name="target", parent="root", y=3)]
        rig = dict(bones=bones, constraints=[
            dict(type="slider", name="offset", animation="shift", additive=True, time=.5),
            dict(type="transform", source="source", bones=["target"], properties={"x": {}}),
            dict(type="slider", name="move", animation="shift")],
            animations=dict(shift=dict(bones={"source": dict(translate=[{}, dict(time=1, x=8)])}),
                            main=dict(slider={"move": dict(time=[{}, dict(time=1, value=1)])})))
        world = evaluate(rig, "main", [b["name"] for b in bones], [-1, 0, 0])
        np.testing.assert_allclose(world[1, [0, -1], 0, 2], [6, 14])
        np.testing.assert_allclose(world[2, :, 0, 2], 6)
        np.testing.assert_allclose(world[2, :, 1, 2], 3)

    def test_split_preserves_order_and_ancestors(self):
        from types import SimpleNamespace
        slots = [SimpleNamespace(bone=i, influences=[[(i, 1)]]) for i in range(1, 101)]
        parents = [-1] + [0]*101
        groups, extras = split_groups([(2, slots)], parents, [[101]], 40)
        self.assertEqual([s for page, group in groups for s in group], slots)
        used = [bone_set(group, parents, extra) for (_, group), extra in zip(groups, extras)]
        self.assertTrue(all(0 in ids and len(ids) <= 40 for ids in used))
        self.assertEqual(set.union(*used), set(range(102)))

    def test_translation_spring_preserves_child_and_sibling(self):
        bones = [dict(name="root"), dict(name="tip", parent="root"),
                 dict(name="leaf", parent="tip", x=1), dict(name="other", parent="root")]
        motion = dict(bones={"root": dict(translate=[{}, dict(time=1, x=4, y=2)])},
                      slider={"speed": {}})
        spring = dict(type="physics", bone="tip", x=1, fps=2, strength=2, inertia=.5)
        rig = dict(skeleton=dict(fps=4), bones=bones, constraints=[spring], animations=dict(move=motion))
        pose = evaluate(rig, "move", [b["name"] for b in bones], [-1, 0, 1, 0])
        # At 0.75s the parent is at 3 and inertia contributes -1.5.
        # Half of the first spring step (+0.5) is visible.
        np.testing.assert_allclose(pose[1, :4, 0, 2], [0, .5, 1, 1.75])
        np.testing.assert_allclose(pose[2, :, 0, 2], pose[1, :, 0, 2]+1)
        np.testing.assert_allclose(pose[1, :, 1, 2], pose[0, :, 1, 2])
        np.testing.assert_allclose(pose[3], pose[0])
        spring["fps"] = 0
        with self.assertRaises(ValueError):
            evaluate(rig, "move", [b["name"] for b in bones], [-1, 0, 1, 0])

    def test_skip_ambiguous_or_invalid(self):
        original = self.path.read_bytes()
        for source in ["// "+script().replace("\n", " "), script().replace("createLayer", "other"),
                       script().replace("materials/wing", "materials/../../secret"),
                       script().replace('"triangles": [0, 1, 2]', '"triangles": [0, 1, 3]')]:
            self.scene["objects"][0]["angles"]["script"] = source
            self.assertEqual(recover(self.path, self.scene, self.notes), 0)
            self.assertEqual(self.path.read_bytes(), original)
            self.assertFalse((self.folder / "models").exists())

    def test_rollback(self):
        original = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                recover(self.path, self.scene, self.notes)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(list(self.folder.rglob("rfpkg*")))

    def test_detect_registration_only_in_script_code(self):
        call = "engine.registerAsset('models/tree.json')"
        for source in ["// "+call, "/* "+call+" */", '"'+call+'"', "`"+call+"`", "other"+call,
                       "engine.registerAssetName('file')", "engine.registerAsset"]:
            self.assertFalse(has_registration({"script": source, "name": call}))
        bracket = "engine['registerAsset'](path)"
        self.assertTrue(has_registration({"script": bracket}))
        self.assertFalse(has_registration({"script": "// "+bracket}))
        self.assertTrue(has_registration({"objects": [{"alpha": {"script":
            "const h=engine /* resource */ . registerAsset  (path);"}}]}))

    def test_off_bypasses_recovery(self):
        payload = self.path.read_bytes()
        pkg = self.folder / "scene.pkg"
        pkg.write_bytes(struct.pack("<I8sII10sII", 8, b"PKGV0025", 1, 10,
                                    b"scene.json", 0, len(payload))+payload)
        dest = self.folder / "out"
        with patch("src.engine.dynamic.recover") as call:
            convert(pkg, dest, False, False)
            call.assert_not_called()
        self.assertEqual(next(dest.glob("*/scene.json")).read_bytes(), payload)
