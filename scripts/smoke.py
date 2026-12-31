"""Test a standalone copy of the shipped .exe. Optionally pass a directory for UI captures."""
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from build import ROOT, EXE, FX, GITHUB_REPOSITORY, compile_cs

def make_package(path, files=None):
    """Tiny archives for queue and report tests without wallpaper fixtures."""
    path.parent.mkdir()
    files = files or {"content.txt": path.stem.encode("utf-8")}
    header = bytearray(struct.pack("<I8sI", 8, b"PKGV0025", len(files)))
    payload = bytearray()
    for name, data in files.items():
        key = name.encode("utf-8")
        header.extend(struct.pack("<I", len(key)) + key + struct.pack("<II", len(payload), len(data)))
        payload.extend(data)
    path.write_bytes(header + payload)


def make_reports(tmp):
    binding = {"user": "missing_control", "value": 1}
    scene = {"general": {"bloomthreshold": binding},
             "objects": [{"name": "草地", "id": 1,
                          "visible": {"user": {"name": "mode", "condition": "1"}, "value": True},
                          "alpha": {"value": 1, "scriptproperties": {"user": binding}}}]}
    for case in ("source", "mixed", "clean", "no_metadata"):
        path = tmp / case / "scene.pkg"
        files = {"scene.json": json.dumps(scene).encode()}
        if case == "mixed":
            files["models/broken_puppet.mdl"] = b"truncated"
            files["models/broken.json"] = b'{"puppet":"models/broken_puppet.mdl"}'
            mixed = dict(scene, objects=scene["objects"] + [
                {"id": 2, "image": "models/broken.json", "textures": ["masks/missing"]}])
            files["scene.json"] = json.dumps(mixed).encode()
        make_package(path, files)
        if case == "no_metadata":
            continue
        props = {"mode": {"type": "combo", "value": "1"}}
        if case == "clean":
            props["missing_control"] = {"type": "slider", "value": 1}
            props["picture"] = {"type": "image", "image": "assets/分组/logo.webp"}
            image = path.parent / props["picture"]["image"]
            image.parent.mkdir(parents=True)
            image.write_bytes(b"image fixture")
            (path.parent / "assets/extra.txt").write_bytes(b"extra")
        path.with_name("project.json").write_text(json.dumps(
            {"title": case, "type": "scene", "file": "scene.json", "general": {"properties": props}}),
            encoding="utf-8")

def make_layer_cases(tmp):
    script = ("const asset=engine.registerAsset('models/tree.json');\n"
              "export function init(){thisScene.createLayer({image:asset,origin:new Vec3(1,2,0)});}")
    for case in ("plain", "forest", "river", "lake", "hill", "cloud"):
        pkg = tmp / case / "scene.pkg"
        code = "/* "+script+" */" if case == "plain" else script
        if case == "forest":
            code = script.splitlines()[0]
        if case in ("hill", "cloud"):
            code += """
const mat=engine.registerAsset('materials/tree.json',true);
const rig={"bones":[{"name":"root"}],"slots":[{"name":"bud"}],"skins":{"default":{}},"animations":{"turn":{}}};
function mesh(){return thisScene.createModelData({});}"""
        scene = {"objects": [{"id": 1, "angles": {"script": code}}]}
        make_package(pkg, {
            "scene.json": json.dumps(scene).encode(),
            "models/tree.json": b'{"material":"materials/tree.json"}',
            "materials/tree.json": b'{"passes":[{"textures":["tree"]}]}',
            "materials/tree.tex": b"TEXV0004\0"+struct.pack("<10I", 0, 0, 1, 1, 1, 1, 1, 1, 1, 4)+bytes(4),
        })
        pkg.with_name("project.json").write_text(json.dumps({
            "title": case, "type": "scene", "file": "scene.json", "general": {"properties": {}}
        }), encoding="utf-8")


def run(tmp):
    library = tmp / "订阅"
    library.mkdir()
    for entry in ("scene", "gifscene"):
        pkg = library / entry / (entry + ".pkg")
        make_package(pkg, {entry + ".json": b'{"objects":[]}'})
        pkg.with_name("project.json").write_text(json.dumps({
            "type": "scene", "title": entry, "file": entry + ".json",
            "general": {"properties": {"mode": {"value": "1"}}}
        }), encoding="utf-8")
    make_package(tmp / "甲/one.pkg")
    make_package(tmp / "乙/two.pkg")
    (tmp / "甲/assets").mkdir()
    (tmp / "甲/assets/背景.png").write_bytes(b"plain extraction")
    make_reports(tmp)
    make_layer_cases(tmp)
    portable = tmp / "单文件 便携包"
    portable.mkdir()
    binary = portable / EXE.name
    shutil.copyfile(EXE, binary)
    test = portable / "smoke.exe"
    switches = ["/r:" + str(binary)]
    if GITHUB_REPOSITORY:
        switches.extend(["/define:GITHUB_RELEASES", "/r:" + str(FX / "System.Net.Http.dll")])
    compile_cs(test, [ROOT / "tests/Smoke.cs"], switches)
    subprocess.run([str(test), str(tmp), str(portable)] + sys.argv[1:], check=True, cwd=portable, timeout=240)
    for entry in ("scene", "gifscene"):
        folder = portable / (entry + " - " + entry)
        config = json.loads((folder / "project.json").read_bytes())
        assert config["file"] == entry + ".json" and (folder / config["file"]).is_file()
        assert config["general"]["properties"] == {"mode": {"value": "1"}}
    print("PASS: subscription folder discovery and scene/gifscene entry preservation")
    assert (portable / "甲 - one/content.txt").read_bytes() == b"one"
    assert (portable / "乙 - two/content.txt").read_bytes() == b"two"
    assert (portable / "甲 - one/assets/背景.png").read_bytes() == b"plain extraction"
    assert not (portable / "乙 - two/assets").exists()
    clean = portable / "clean - clean"
    prop = json.loads((clean / "project.json").read_bytes())["general"]["properties"]["picture"]
    assert (clean / prop["image"]).read_bytes() == b"image fixture"
    assert (clean / "assets/extra.txt").read_bytes() == b"extra"
    print("PASS: external assets, nested names, unreferenced files and per-package isolation")
    results = portable / "转换结果"
    for name in ("clean - clean", "clean - clean (2)", "source - source"):
        assert (results / name / "project.json").is_file()
    plain = results / (portable.name+" - 坏包")
    assert (plain / "scene.json").is_file()
    assert (plain / "project.json").is_file()
    assert not list(plain.rglob("*_puppet.json"))
    print("PASS: retry failed inputs, leave successful results intact and avoid overwrites")

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=EXE.parent) as tmp:
        run(Path(tmp))
