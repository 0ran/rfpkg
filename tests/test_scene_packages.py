"""End-to-end conversion of small synthetic scenes. No external files or script execution."""
from contextlib import redirect_stdout
from io import StringIO
from itertools import product
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest

from src.engine.worker import convert


def skeleton():
    return dict(bones=[dict(name="root"), dict(name="arm", parent="root", x=2)],
                slots=[dict(name="hand", bone="arm", attachment="tile")],
                skins={"default": {"hand": {"tile": dict(type="region", width=4, height=4)}}},
                animations={"wave": dict(bones={"arm": dict(rotate=[{}, dict(time=1, value=45)])})})


def controller(rig, extra=""):
    return """
const paint = engine.registerAsset('materials/grid.json', true);
const atlas = {"tile":[0,4,4,0,0,1,1]};
const body = %s;
%s
export function init(){
    const mesh = thisScene.createModelData({});
    thisScene.createLayer({model:mesh});
}
""" % (json.dumps(rig), extra)


def archive(folder, source, extra_files=None):
    folder.mkdir()
    scene = dict(objects=[dict(id=7, origin="36 24 0", angles=dict(script=source))])
    files = {"scene.json": json.dumps(scene).encode(),
             "models/card.json": b'{"material":"materials/grid.json"}',
             "materials/grid.json": b'{"passes":[{"shader":"genericimage4","textures":["grid"]}]}',
             "materials/grid.tex": b"TEXV0004\0"+struct.pack("<10I", 0, 0, 4, 4, 4, 4, 1, 4, 4, 64)+bytes(64)}
    files.update(extra_files or {})
    header = bytearray(struct.pack("<I8sI", 8, b"PKGV0025", len(files)))
    data = bytearray()
    for name, body in files.items():
        key = name.encode()
        header.extend(struct.pack("<I", len(key))+key+struct.pack("<II", len(data), len(body)))
        data.extend(body)
    pkg = folder / "scene.pkg"
    pkg.write_bytes(header+data)
    (folder / "project.json").write_text(json.dumps(dict(
        title="Sketch", type="scene", file="scene.json", general=dict(properties={}))))
    return pkg


class ScenePackageTests(unittest.TestCase):
    def test_native_playback_requires_a_complete_draw_loop(self):
        rig = skeleton()
        rig["constraints"] = [dict(type="slider", name="dial", animation="wave")]
        rig["animations"]["swing"] = dict(slider=dict(dial=dict(time=[{}, dict(time=1, value=1)])))
        source = controller(rig).split("export function init")[0] + """
export var scriptProperties = createScriptProperties().finish();
let clock, rig, parts = [];
export function init(){
    rig = new runtime.Skeleton(body);
    clock = player.setAnimation(0, 'swing', true);
    parts.push({});
    draw(true);
}
function draw(first) {
    for (let i=0; i<parts.length; i++) {
        const slot = parts[i];
        if (first) {
            slot.data = thisScene.createModelData({});
            slot.view = wrap(thisScene.createLayer({model:slot.data}));
        } else {
            slot.data.applyData({});
        }
    }
}
export function update(){
    draw(false);
    for (const slot of parts) slot.view.visible = thisLayer.visible;
}
"""
        _, layers, _ = self.export(source)
        self.assertIn("rfpkgNative", layers[0]["angles"]["script"])
        partial = source.replace("let i=0", "let i=1")
        _, layers, _ = self.export(partial, "partial")
        self.assertTrue(layers[0]["angles"]["script"] == partial, "keep partial rendering intact")
        self.assertEqual(len(layers), 2)

        for case, variant in {
            "local_wrapper": source.replace("if (first)", "function wrap(v){return v;} if (first)"),
            "shadowed_parts": source.replace("parts.push({});", "const parts = []; parts.push({});"),
            "filtered": source.replace("if (first)", "if (!slot) continue; if (first)"),
        }.items():
            with self.subTest(case=case):
                _, layers, _ = self.export(variant, case)
                self.assertTrue(layers[0]["angles"]["script"] == variant, case)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def export(self, source, case="input", extra_files=None):
        pkg = archive(self.root / case, source, extra_files)
        log = StringIO()
        with redirect_stdout(log):
            convert(pkg, self.root / "output", True, True)
        report = json.loads(log.getvalue().split("@pkg ")[-1])
        self.assertEqual(report["stage"], 5)
        folder = Path(report["result"])
        project = json.loads((folder / "project.json").read_bytes())
        return folder, json.loads((folder / project["file"]).read_bytes())["objects"], report

    def test_rig_and_image_in_one_script_keep_their_positions(self):
        source = controller(skeleton(), """
const card = engine.registerAsset('models/card.json');
function addCard(){ thisScene.createLayer({image:card, origin:new Vec3(17,23,0)}); }
""").replace("const mesh", "addCard(); const mesh")
        folder, layers, _ = self.export(source)
        self.assertEqual(layers[0]["angles"]["script"], source)
        self.assertEqual(len(layers), 3)
        puppet, = [o for o in layers if o.get("animationlayers")]
        self.assertEqual([a["name"] for a in puppet["animationlayers"]], ["wave"])
        spec = json.loads((folder / puppet["image"]).read_bytes())
        self.assertTrue((folder / spec["puppet"]).with_suffix(".json").is_file())
        card, = [o for o in layers if o.get("image") == "models/card.json"]
        self.assertEqual(list(map(float, card["origin"].split())), [17, 23, 0])

    def test_broken_rig_keeps_script_and_independent_image(self):
        rig = skeleton()
        rig["bones"][1]["parent"] = "missing"
        source = controller(rig, "const card = engine.registerAsset('models/card.json');").replace(
            "const mesh", "thisScene.createLayer({image:card, origin:new Vec3(5,9,0)}); const mesh")
        folder, layers, report = self.export(source)
        self.assertIn("已保留原脚本", report["details"])
        self.assertFalse(list(folder.rglob("*_puppet.*")))
        anchor, card = layers
        self.assertEqual(anchor["angles"]["script"], source)
        self.assertEqual(card["image"], "models/card.json")
        self.assertEqual(list(map(float, card["origin"].split())), [5, 9, 0])

    def test_missing_image_does_not_displace_valid_image_or_lose_rig(self):
        source = controller(skeleton(), """
const missing = engine.registerAsset('models/absent.json');
const card = engine.registerAsset('models/card.json');
""").replace("const mesh", """
    thisScene.createLayer({image:missing, origin:new Vec3(4,6,0)});
    thisScene.createLayer({image:card, origin:new Vec3(13,27,0)});
    const mesh""")
        folder, layers, report = self.export(source)
        self.assertIn("无法安全还原部分图片位置", report["details"])
        self.assertEqual(len(list(folder.rglob("*_puppet.json"))), 1)
        self.assertEqual(len(layers), 3)
        card, = [o for o in layers if o.get("image") == "models/card.json"]
        self.assertEqual(list(map(float, card["origin"].split())), [13, 27, 0])

    def test_literal_track_selects_the_named_animation_with_list_skins(self):
        rig = skeleton()
        rig["skins"] = [dict(name="default", attachments=rig["skins"]["default"])]
        rig["animations"]["bend"] = dict(bones={"arm": dict(rotate=[{}, dict(time=1, value=-30)])})
        source = controller(rig).replace("const mesh", """
    // state.setAnimation(0, 'wave', true);
    state.setAnimation(0, 'bend', true);
    const mesh""")
        _, layers, _ = self.export(source)
        anchor, puppet = layers
        self.assertEqual(anchor["angles"]["script"], source)
        tracks = puppet["animationlayers"]
        self.assertCountEqual([a["name"] for a in tracks], ["wave", "bend"])
        self.assertEqual([a["name"] for a in tracks if a["visible"]], ["bend"])

    def test_one_second_turn_across_skin_mesh_and_timing_variants(self):
        cases = product(("map", "list"), ("region", "mesh", "weighted"),
                        (12, 30, 60), ("angle", "value"), (-45, 90))
        for index, (skin, geometry, fps, key, angle) in enumerate(cases):
            with self.subTest(skin=skin, geometry=geometry, fps=fps, key=key, angle=angle):
                rig = skeleton()
                rig["skeleton"] = dict(fps=fps)
                rig["animations"]["wave"]["bones"]["arm"]["rotate"] = [{}, {"time": 1, key: angle}]
                if geometry != "region":
                    vertices = [0, 0, 4, 0, 0, 4] if geometry == "mesh" else [
                        1, 1, 0, 0, 1, 1, 1, 4, 0, 1, 1, 1, 0, 4, 1]
                    rig["skins"]["default"]["hand"]["tile"] = dict(
                        type="mesh", uvs=[0, 0, 1, 0, 0, 1], triangles=[0, 1, 2], vertices=vertices)
                if skin == "list":
                    rig["skins"] = [dict(name="default", attachments=rig["skins"]["default"])]
                folder, (_, layer), _ = self.export(controller(rig), str(index))
                spec = json.loads((folder / layer["image"]).read_bytes())
                doc = json.loads((folder / spec["puppet"]).with_suffix(".json").read_bytes())
                clip, = doc["animations"]
                self.assertEqual((clip["name"], clip["fps"], clip["length"]), ("wave", fps, fps))
                bones = {b["name"]: b["id"] for b in doc["puppet"]["bones"]}
                arm, = [b for b in clip["bones"] if b["id"] == bones["arm"]]
                last = arm["angles"]["c2"][-1]
                self.assertEqual(last["frame"], fps)
                self.assertAlmostEqual(last["value"], math.radians(angle), places=5)

    def test_damaged_rigs_keep_original_scene_without_partial_files(self):
        cases = {
            "lost parent": dict(bones=[dict(name="arm", parent="lost")]),
            "duplicate bone": dict(bones=[dict(name="arm"), dict(name="arm")]),
            "unknown skin": dict(skins=[dict(name="alt", attachments={})]),
            "bad fps": dict(skeleton=dict(fps=0)),
            "bad frame": dict(animations={"wave": dict(bones={"arm": dict(
                rotate=[dict(time=1, value=1), dict(time=.5, value=2)])})}),
            "too long": dict(animations={"wave": dict(bones={"arm": dict(
                rotate=[{}, dict(time=1000, value=5)])})}),
            "bad face": dict(skins={"default": {"hand": {"tile": dict(
                type="mesh", uvs=[0, 0, 1, 0, 0, 1], triangles=[0, 1, 4], vertices=[0, 0, 4, 0, 0, 4])}}}),
            "unknown bone": dict(skins={"default": {"hand": {"tile": dict(
                type="mesh", uvs=[0, 0, 1, 0, 0, 1], triangles=[0, 1, 2], vertices=[1, 7, 0, 0, 1]*3)}}}),
        }
        for case, changes in cases.items():
            with self.subTest(case=case):
                source = controller(dict(skeleton(), **changes))
                folder, layers, report = self.export(source, case)
                self.assertEqual(layers, [dict(id=7, origin="36 24 0", angles=dict(script=source))])
                self.assertIn("已保留原脚本", report["details"])
                self.assertEqual([p.name for p in (folder / "models").iterdir()], ["card.json"])
                self.assertFalse(list(folder.rglob("rfpkg*")))

    def test_repeated_atlas_page_preserves_draw_order_and_page_tags(self):
        rig = skeleton()
        rig["slots"] = [dict(name=name, bone="arm", attachment=key)
                        for name, key in (("back", "tile"), ("middle", "spot"), ("front", "tile"))]
        rig["skins"]["default"] = {
            slot["name"]: {slot["attachment"]: dict(type="region")} for slot in rig["slots"]}
        source = controller(rig).replace('const atlas = {"tile"', """
const ink = engine.registerAsset('materials/ink.json', true);
const pages = [{"tag":"ink"},{"tag":"grid"}];
const atlas = {"spot":[1,4,4,0,0,1,1],"tile" """)
        files = {"materials/ink.json": b'{"passes":[{"shader":"genericimage4","textures":["ink"]}]}',
                 "materials/ink.tex": b"TEXV0004\0"+struct.pack("<10I", 0, 0, 4, 4, 4, 4, 1, 4, 4, 64)+bytes(64)}
        folder, layers, _ = self.export(source, extra_files=files)
        specs = [json.loads((folder / layer["image"]).read_bytes()) for layer in layers[1:]]
        self.assertEqual([s["material"] for s in specs],
                         ["materials/ink.json", "materials/grid.json", "materials/ink.json"])
        self.assertEqual(len({s["puppet"] for s in specs}), 3)

    def test_affine_coordinates_survive_aliases_and_reordered_arithmetic(self):
        source = controller(skeleton(), """
const factor=(2+4)/3;
function fill(out,points,i,j) {
    const x = points[i] - 3;
    out[j++] = factor * x;
    out[j++] = (points[1+i] + 5) * factor;
}
""").replace("thisScene.createLayer({model:mesh});", """
    const panel=thisScene.createLayer({model:mesh});
    const origin=thisLayer.origin;
    panel.origin=new Vec3(4+origin.x,origin.y-2,0);
    panel.scale=new Vec3(3/2,1.5,1);""")
        folder, (_, puppet), _ = self.export(source)
        result = json.loads(next(folder.rglob("*.source.json")).read_bytes())
        self.assertEqual(result["pivot"], [3, -5])
        self.assertEqual(result["unit"], 2)
        self.assertEqual(list(map(float, puppet["origin"].split())), [40, 22, 0])
        self.assertEqual(list(map(float, puppet["scale"].split())), [1.5, 1.5, 1])

    def test_model_coordinates_ignore_unrelated_array_copies(self):
        source = controller(skeleton(), """
function copy(a,b,i,j) { a[j++]=b[i]*1; a[j++]=b[i+1]*1; }
""").replace("const mesh", """
    const i = indices[k]*2;
    buffer[j++] = points[i]*3;
    buffer[j++] = (points[i+1]-2)*3;
    const mesh""")
        folder, _, _ = self.export(source)
        info = json.loads(next(folder.rglob("*.source.json")).read_bytes())
        self.assertEqual((info["unit"], info["pivot"]), (3, [0, 2]))

    def test_unrelated_origin_is_not_a_controller_offset(self):
        source = controller(skeleton()).replace("thisScene.createLayer({model:mesh});", """
    const panel = thisScene.createLayer({model:mesh});
    const other = thisScene.getLayer('background');
    panel.origin = new Vec3(other.origin.x+8, other.origin.y-2, 0);""")
        _, (_, puppet), _ = self.export(source)
        self.assertEqual(list(map(float, puppet["origin"].split())), [36, 24, 0])

    def test_visibility_tracks_alias_of_controller_only(self):
        source = controller(skeleton()).replace("thisScene.createLayer({model:mesh});", """
    const context = {owner:thisLayer};
    const source = context.owner;
    const layer = thisScene.createLayer({model:mesh});
    layer.visible = source.visible !== false;""")
        _, (_, puppet), _ = self.export(source)
        self.assertIn("getLayerByID('7')", puppet["visible"]["script"])
        unrelated = source.replace("source.visible", "other.visible")
        _, (_, other), _ = self.export(unrelated, "unrelated")
        self.assertNotIn("getLayerByID", other["visible"]["script"])

    def test_playlist_alias_follows_the_selected_track(self):
        rig = skeleton()
        rig["animations"]["shift"] = dict(bones={"arm": dict(translate=[{}, dict(time=1, x=2)])})
        source = controller(rig, "const playlist = ['shift']; const alias = playlist;").replace(
            "const mesh", "const current = alias[0]; player.setAnimation(0,current,true); const mesh")
        _, (_, puppet), _ = self.export(source)
        self.assertEqual([a["name"] for a in puppet["animationlayers"] if a["visible"]], ["shift"])

    def test_only_created_layer_receives_position_and_visibility_across_loops(self):
        source = controller(skeleton(), """
let batch = [];
function sync() {
    for (const current of batch) {
        current.view.visible = thisLayer.visible;
        current.view.origin = new Vec3(thisLayer.origin.x+5,thisLayer.origin.y,0);
    }
    unrelated.origin = new Vec3(thisLayer.origin.x-10,thisLayer.origin.y,0);
    unrelated.scale = new Vec3(4,4,1);
}
""").replace("thisScene.createLayer({model:mesh});",
             "for (const slot of batch) slot.view = thisScene.createLayer({model:mesh});")
        _, (_, puppet), _ = self.export(source)
        self.assertEqual(list(map(float, puppet["origin"].split())), [41, 24, 0])
        self.assertEqual(list(map(float, puppet["scale"].split())), [1, 1, 1])
        self.assertIn("getLayerByID('7')", puppet["visible"]["script"])
