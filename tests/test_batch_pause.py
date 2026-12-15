"""Exercise a partial run with no model loading, network requests or scheduled tasks."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import supervise
from batch_control import pause_at


class PauseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / ".work"
        self.limit = self.work / "generation" / "pause_at.json"
        self.limit.parent.mkdir(parents=True)

    def test_unlimited_and_invalid_settings(self):
        self.assertIsNone(pause_at(self.work))
        for invalid in [True, -1, 0, 1.5, "500"]:
            supervise.save(self.limit, {"sheets": invalid})
            with self.assertRaises(ValueError):
                pause_at(self.work)
        supervise.save(self.limit, {"sheets": 500})
        self.assertEqual(pause_at(self.work), 500)

    def test_existing_sheets_count_and_relaunch_skips_gpu(self):
        try:
            import generate_batch as g
        except ModuleNotFoundError as exc:
            if exc.name != "scipy":
                raise
            self.skipTest("Run in the renderer environment to test the GPU worker")
        work = self.work
        g.write(self.limit, {"sheets": 2})
        g.write(work / "completed/p0001/complete.json", {"id": "p0001"})
        for ident in ("p0001", "p0101", "p0201"):
            g.write(work / "selected" / (ident + ".json"), {"sha256": ident})
            g.write(self.root / "appearances" / (ident + ".json"), {})
            (work / "inputs").mkdir(exist_ok=True)
            (work / "inputs" / (ident + ".png")).touch()
        comfy = self.root / ".runtime/ComfyUI"
        comfy.mkdir(parents=True)
        (comfy / "main.py").touch()
        def render(work, _path, _namespace, ident, *_args):
            g.write(work / "completed" / ident / "complete.json", {"id": ident})
        with patch.object(g, "ROOT", self.root), patch.object(g.comfy, "server") as server, \
             patch.object(g, "recipe", return_value={"runtime": {}}), \
             patch.object(g.ImageFont, "truetype"), patch.object(g, "generate", side_effect=render) as run, \
             patch.object(g.time, "sleep", side_effect=AssertionError("Worker failed to pause")):
            g.run(work, self.root, None)
            self.assertEqual([call.args[3] for call in run.call_args_list], ["p0001", "p0101"])
            self.assertEqual(g.read(work / "generation/status.json")["status"], "paused")
            server.reset_mock()
            g.run(work, self.root, None)
            server.assert_not_called()
            self.assertFalse((work / "generation/finished.json").exists())

    def test_final_partial_batch_is_published_before_exit(self):
        w = self.work
        logs = w / "logs"
        logs.mkdir()
        supervise.save(self.limit, {"sheets": 2})
        supervise.save(w / "host.json", dict(tool_dirs=[], runtime=str(self.root),
                       selector_python="python", repo="test/test", pages="https://example.org"))
        supervise.save(w / "appearance-finished.json", {})
        supervise.save(w / "selection_complete.json", {"accepted": 3})
        (w / "selected").mkdir()
        for i in range(1, 4):
            (w / "selected" / f"p{i:04d}.json").touch()
        rows = [{"id": "p0001"}, {"id": "p0002"}]
        for row in rows:
            folder = w / "completed" / row["id"]
            folder.mkdir(parents=True)
            supervise.save(folder / "complete.json", row)
        receipt = w / "publication.json"
        supervise.save(receipt, dict(published=1, updated_epoch=int(time.time())))
        def publish(*args, **kwargs):
            supervise.save(receipt, dict(published=2, commit="verified", updated_epoch=int(time.time())))
            supervise.save(self.root / "manifest.json", rows)
            return Mock(returncode=0)
        with patch.dict(os.environ), patch.multiple(supervise, ROOT=self.root, WORK=w, LOGS=logs), \
             patch.object(supervise, "start") as launch, patch.object(supervise, "remote_ready") as online, \
             patch.object(supervise.subprocess, "run", side_effect=publish) as push, \
             patch.object(supervise.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
             patch.object(supervise.time, "sleep", side_effect=AssertionError("Supervisor failed to exit")):
            supervise.supervise()
            launch.assert_not_called()
            push.assert_called_once()
            online.assert_called_once_with(supervise.read(w / "host.json"), rows)
            self.assertEqual(supervise.read(w / "progress.json")["status"], "paused")
            self.assertFalse((w / "finished.json").exists())


if __name__ == "__main__":
    unittest.main()
