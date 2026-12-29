"""Compare an editable reference and a reconstructed project against their scene packages."""
import argparse
import sys
from pathlib import Path
from collections import Counter

import numpy as np
from PIL import Image

from src.engine.model import Model
from src.engine.puppet import check
from src.engine.repair import catalog, load, validate
from src.engine.textures import rg88


def compare_control(folder):
    package = catalog(folder / "scene.pkg")
    total = Counter()
    for name, data in package.items():
        if not name.endswith("_puppet.mdl"):
            continue
        source = load((folder / name).with_suffix(".json"))
        p = source["puppet"]
        for binary in (bytes(data), (folder / name).read_bytes()):
            m = Model(binary)
            bones = p["bones"]
            ids = [t["id"] for t in bones]
            assert m.parents == [t["parent"] if t["parent"] is not None else -1 for t in bones]
            assert m.priority == [t["priorityoffset"] for t in bones]
            xyz = np.array([np.fromstring(t["origin"], sep=" ") for t in bones])
            np.testing.assert_allclose(m.world[:, :3, 3], xyz, atol=.001, rtol=0)
            ref = {t["id"]: np.fromstring(t["transform"], sep=" ").reshape(4, 4).T
                   for t in p.get("referencepose", [])}
            np.testing.assert_allclose(m.relative, [ref.get(i, np.eye(4)) for i in ids],
                                       atol=.001, rtol=0)
            for (parent, label, mat), original in zip(m.attachments, p.get("attachments", []), strict=True):
                assert (label, ids[parent]) == (original["name"], original["parent"])
                np.testing.assert_allclose(mat.T.ravel(), np.fromstring(original['transform'], sep=' '),
                                           atol=.001, rtol=0)
            if p.get("faces"):
                assert Counter(map(tuple, p["faces"])) == Counter(map(tuple, m.faces))
            fields = p["vertices"] or p["weights"]
            expected = [np.fromstring(t.get("position", t.get("localpos")), sep=" ") for t in fields]
            np.testing.assert_allclose(m.position, expected, atol=.001, rtol=0)
            weights = np.array([np.fromstring(t["weights"], sep=" ") for t in fields])
            indices = np.array([list(map(int, t["indices"].split())) for t in fields])
            assert ((np.asarray(ids)[m.indices] == indices) | (m.weights == 0)).all()
            np.testing.assert_allclose(m.weights, weights, atol=.0001, rtol=0)
            for clip, expected in zip(m.clips, source["animations"], strict=True):
                assert (clip.uid, clip.name, clip.mode, clip.length, clip.fps, clip.events) == (
                    expected['id'], expected['name'], expected['mode'], expected['length'],
                    expected['fps'], expected['events'] or [])
        total.update(bones=m.n, vertices=len(m.position), clips=len(m.clips))
    assert total["bones"], "No editable puppets to compare"
    print("对照工程 PKG 和当前 MDL 均通过", dict(total))


def compare_sample(base, output):
    package = catalog(base / "scene.pkg")
    models = {}
    pixels = rg_count = total_keys = 0
    for name, data in package.items():
        target = output / name
        assert data == target.read_bytes(), name
        if name.endswith("_puppet.mdl"):
            m = Model(bytes(data))
            models[target] = m
            doc = load(target.with_suffix(".json"))
            total_keys += check(doc, m)
            assert (output / doc["puppet"]["material"]).is_file()
            assert (output / (doc["puppet"]["texture"] + ".tex")).is_file()
        if name.endswith(".tex"):
            settings = load(target.with_suffix(".tex-json"))
            assert isinstance(settings["format"], str)
            if settings["format"] == "rg88":
                expected = rg88(target)
                with Image.open(target.with_suffix(".png")) as repaired:
                    assert repaired.mode == "RGB"
                    assert np.array_equal(expected, np.array(repaired)[:, :, :2])
                pixels += expected.size // 2
                rg_count += 1
    config = load(output / "project.json")
    assert not {"workshopid", "workshopurl"}.intersection(config)
    assert config['general']['properties'] == load(base / "project.json")['general']['properties']
    validate(output, load(output / config["file"]), config, models)
    for p in (output / "project.json", output / "scene.json"):
        assert not p.read_bytes().startswith(b"\xef\xbb\xbf")
    print("测试工程通过", output, f"{rg_count} RG88 maps, {pixels:,} pixels, {total_keys:,} transform keys")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("请使用未启用优化的 Python 运行测试")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="Editable puppet reference with its scene.pkg")
    parser.add_argument("sample", type=Path, help="Source scene directory with scene.pkg and project.json")
    parser.add_argument("output", type=Path, help="Rebuilt sample project")
    args = parser.parse_args()
    compare_control(args.control)
    compare_sample(args.sample, args.output)
