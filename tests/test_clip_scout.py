import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clip_scout import analyze, build_manifest, candidate_windows
from media_worker import render_clips

class CandidateTests(unittest.TestCase):
    def test_static_source_still_has_reviewable_windows(self):
        windows = candidate_windows(40, [], 10, 15, 5)
        self.assertTrue(windows)
        self.assertTrue(all(0 <= w["start"] < w["end"] <= 40 for w in windows))
        self.assertTrue(all(10 <= w["end"]-w["start"] <= 15 for w in windows))
        self.assertEqual(windows, candidate_windows(40, [], 10, 15, 5))

    def test_short_source_and_bad_arguments(self):
        self.assertEqual(candidate_windows(2, [], 10, 20, 3)[0]["end"], 2)
        for duration, minimum, maximum, top in [(0, 1, 2, 3), (10, 3, 2, 3), (10, 1, 2, 0), (float("nan"), 1, 2, 3)]:
            with self.subTest(duration=duration, minimum=minimum, maximum=maximum, top=top):
                with self.assertRaises(ValueError):
                    candidate_windows(duration, [], minimum, maximum, top)

    def test_scene_cuts_prioritize_review_not_claims(self):
        windows = candidate_windows(30, [5, 10, 15, 20, 25], 10, 15, 4)
        self.assertTrue(any(w["scene_cuts"] for w in windows))
        self.assertEqual(len({w["id"] for w in windows}), len(windows))
        self.assertTrue(all(w["review_required"] for w in windows))

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg not installed")
class ScoutIntegrationTests(unittest.TestCase):
    def test_real_scene_scan_selection_and_render(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            media = root / "test_fixture.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=30:d=1",
                            "-f", "lavfi", "-i", "color=c=white:s=160x90:r=30:d=1",
                            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
                            "-c:v", "libx264", str(media)], check=True)
            report = analyze(media, "synthetic fixture", "generated test only", minimum=.5, maximum=1.5, top=3)
            self.assertTrue(any(abs(t-1)<.15 for t in report["scene_boundary_seconds"]))
            self.assertEqual(report["editorial_review"], "required")
            picks = [report["candidates"][0]["id"]]
            manifest = build_manifest(report, picks)
            result = render_clips(manifest["segments"], root / "preview.mp4", vertical=True)
            self.assertEqual(result["technical_decode"], "PASS")
            self.assertEqual(result["editorial_review"], "required")
            stale = dict(manifest["segments"][0], expected_sha256="0"*64)
            with self.assertRaisesRegex(ValueError, "source changed since candidate selection"):
                render_clips([stale], root / "stale.mp4")
            with self.assertRaises(ValueError):
                build_manifest(report, ["missing"])
            with self.assertRaises(ValueError):
                build_manifest(report, picks+picks)
            media.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                build_manifest(report, picks)

    def test_invalid_media_is_not_reported_as_success(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.mp4"
            bad.write_text("invalid")
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                analyze(bad, "test", "test")
            with self.assertRaises(ValueError):
                analyze(bad, "", "test")
