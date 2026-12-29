"""Run with python -B -m unittest discover -s tests. No project files required."""
from types import SimpleNamespace
import unittest

import numpy as np

from src.engine.model import Clip
from src.engine.puppet import animation, check_poses


def segment(count, front=1., back=1.):
    # Independent forward evaluation, sampled with a dense time lookup.
    t = np.linspace(0, 1, 50001)
    x = 3*(1-t)**2*t*(front/2) + 3*(1-t)*t**2*(1-back/2) + t**3
    return np.interp(np.arange(count)/count, x, 3*(1-t)*t**2 + t**3)


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.model = SimpleNamespace(editor=np.stack([np.eye(4)]*2), local_angles=np.zeros((2, 3)))

    def clip(self, mode="loop", wrapped=False):
        length = 144
        if mode == "loop":
            data = np.r_[segment(72), 1 - segment(72 if wrapped else 73)]
            if not wrapped:
                data[-1] = data[0]
        else:
            data = np.r_[segment(length, back=(length+1)/(2*length)), 1.]
        tracks = np.zeros((2, len(data), 9), dtype=np.float32)
        tracks[:, :, 6:] = 1.
        tracks[0, :, 5] = -.18 * data
        tracks[0, :, 0] = 25 * data
        tracks[0, 20:23, 6] += 1e-7
        return Clip(7, "motion", mode, 24, length, tracks, [True, False], None, [], wrapped)

    def test_simple_motions(self):
        for mode, wrapped, peak in (("loop", False, 72), ("loop", True, 72), ("mirror", False, 144)):
            with self.subTest(mode=mode, wrapped=wrapped):
                clip = self.clip(mode, wrapped)
                out = animation(self.model, clip, [4, 6])
                moving, still = out["bones"]
                self.assertFalse(still["enabled"])
                self.assertEqual(len(still["angles"]["c2"]), 1)
                self.assertEqual([k["frame"] for k in moving["angles"]["c2"]], [0, peak])
                self.assertEqual([k["value"] for k in moving["scale"]["c0"]], [1, 1])
                check_poses(self.model, clip, out, 0, moving)
                moving["angles"]["c2"][1]["value"] += .01
                with self.assertRaises(ValueError):
                    check_poses(self.model, clip, out, 0, moving)

    def test_preserve_complex_tracks(self):
        for kind in ("spike", "alpha", "open_loop", "multi_peak", "single"):
            with self.subTest(kind=kind):
                clip = self.clip()
                if kind == "spike":
                    clip.tracks[0, 17, 1] = .02
                elif kind == "alpha":
                    clip.alpha = np.ones(clip.tracks.shape[:2])
                    clip.alpha[0, 55] = 0
                elif kind == "open_loop":
                    clip.tracks[0, -1, 5] += .1
                elif kind == "multi_peak":
                    clip.tracks[1, :, 0] = np.sin(np.linspace(0, 4*np.pi, clip.tracks.shape[1]))
                    clip.tracks[1, -1, 0] = 0
                else:
                    clip.mode = "single"
                out = animation(self.model, clip, [4, 6])
                self.assertIsNone(out["smoothing"])
                keys = out["bones"][0]["angles"]["c2"]
                self.assertGreater(len(keys), 100)
                for key in keys:
                    self.assertEqual(key["value"], clip.tracks[0, key["frame"], 5])
