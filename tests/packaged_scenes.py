"""Run with python -m tests.packaged_scenes after building the desktop app."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts.build import EXE, ROOT, compile_cs
from tests.test_scene_packages import archive, controller, skeleton
from tests.test_playback import SOURCE


class PackagedScenes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        binary = cls.root / EXE.name
        shutil.copyfile(EXE, binary)
        cls.probe = cls.root / "SceneProbe.exe"
        compile_cs(cls.probe, [ROOT / "tests/SceneProbe.cs"], ["/r:" + str(binary)])

    def run_jobs(self, *jobs):
        root = self.root / self._testMethodName
        root.mkdir()
        plan = root / "jobs.txt"
        plan.write_text("".join(json.dumps([str(p), mode, answer])+"\n"
                                for p, mode, answer in jobs), encoding="utf-8")
        output = subprocess.check_output([str(self.probe), str(plan), str(root / "out")],
                                         cwd=self.root, timeout=120, encoding="utf-8")
        records = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(len(records), len(jobs))
        for item in records:
            report = item["report"]
            self.assertEqual(report["stage"], 5, report)
            folder = Path(report["result"])
            project = json.loads((folder / "project.json").read_bytes())
            item["objects"] = json.loads((folder / project["file"]).read_bytes())["objects"]
        return records

    def test_inline_comment_preserves_rig_prompt_and_export(self):
        code = controller(skeleton()).replace("engine.registerAsset", "engine /* resource */ .registerAsset")
        pkg = archive(self.root / "comment", code)
        result, = self.run_jobs((pkg, "ask", "yes"))
        self.assertEqual(result["prompt"], "rig")
        _, puppet = result["objects"]
        self.assertEqual([a["name"] for a in puppet["animationlayers"]], ["wave"])

    def test_native_loop_and_ambiguous_draw_fallback(self):
        rig = skeleton()
        rig["constraints"] = [dict(type="slider", name="dial", animation="wave", mix=1)]
        rig["animations"]["swing"] = dict(slider=dict(dial=dict(time=[{}, dict(time=1, value=1)])))
        source = controller(rig).split("export function init")[0] + """
const list = ["swing"];
const link = {anchor:thisLayer};
""" + SOURCE.replace("anchor.visible", "link.anchor.visible")
        single = archive(self.root / "single", source)
        extra = source + "\nfunction spawn(){ thisScene.createLayer({}); }"
        ambiguous = archive(self.root / "ambiguous", extra)
        native, fallback = self.run_jobs((single, "on", ""), (ambiguous, "on", ""))
        for case in (native, fallback):
            _, puppet = case["objects"]
            self.assertEqual([a["name"] for a in puppet["animationlayers"] if a["visible"]], ["swing"])
        self.assertIn("已启用原生木偶播放", native["report"]["layerInfo"])
        self.assertIs(native["objects"][1]["visible"], True)
        self.assertIn("未启用原生木偶播放", fallback["report"]["details"])
        self.assertEqual(fallback["objects"][0]["angles"]["script"], extra)

    def test_batch_choices_and_failure_are_isolated(self):
        code = controller(skeleton())
        valid = archive(self.root / "valid", code)
        original = valid.read_bytes()
        broken = archive(self.root / "invalid", code.replace('"tile":[0,4', '"tile":[9,4'))
        plain = archive(self.root / "plain", "/* " + code + " */")
        image = archive(self.root / "image", "engine['registerAsset']('models/card.json');")
        results = self.run_jobs((valid, "off", ""), (valid, "ask", "no"), (broken, "on", ""),
                                (plain, "ask", "yes"), (image, "ask", "yes"), (valid, "on", ""))
        self.assertEqual([r["prompt"] for r in results], ["", "rig", "", "", "layers", ""])
        self.assertEqual([len(r["objects"]) for r in results], [1, 1, 1, 1, 2, 2])
        self.assertIn("已保留原脚本", results[2]["report"]["details"])
        self.assertEqual(results[4]["objects"][1]["image"], "models/card.json")
        self.assertTrue(results[5]["objects"][1]["animationlayers"][0]["visible"])
        self.assertEqual(len({r["report"]["result"] for r in results}), 6)
        for r in results[:5]:
            self.assertFalse(list(Path(r["report"]["result"]).rglob("*_puppet.*")))
        self.assertEqual(valid.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
