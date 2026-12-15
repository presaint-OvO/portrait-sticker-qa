"""Regression tests for interrupted release uploads and partially published batches."""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import publish


class PublicationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "p0423_4x4.png"
        self.path.write_bytes(b"sheet")
        self.sha = publish.digest(self.path)
        self.starter = dict(name=self.path.name, id=12, state="starter", digest=None,
                            size=self.path.stat().st_size, updated_at="2020-01-01T00:00:00Z")
        self.uploaded = dict(self.starter, state="uploaded", digest="sha256:" + self.sha,
                             browser_download_url="verified")
        with patch.object(publish, "run", return_value="test"):
            self.remote = publish.Releases("test/test")
        self.remote.session = Mock()
        self.remote.tags["group"] = ("upload", {self.path.name: self.starter})

    def upload(self):
        return self.remote.upload("group", self.path.name, self.path, self.sha)

    def test_stalled_upload_can_advertise_the_full_file_size(self):
        session = self.remote.session
        session.get.return_value.json.return_value = self.starter
        session.post.return_value.json.return_value = self.uploaded
        self.assertEqual(self.upload(), "verified")
        session.delete.assert_called_once_with(self.remote.url + "/releases/assets/12", timeout=40)
        self.assertEqual(self.upload(), "verified")
        session.post.assert_called_once()

    def test_concurrent_completion_is_reused(self):
        session = self.remote.session
        session.get.return_value.json.return_value = self.uploaded
        self.assertEqual(self.upload(), "verified")
        session.delete.assert_not_called()
        session.post.assert_not_called()

    def test_active_upload_is_preserved(self):
        session = self.remote.session
        session.get.return_value.json.return_value = dict(
            self.starter, updated_at=datetime.now(timezone.utc).isoformat())
        with self.assertRaisesRegex(RuntimeError, "pending"):
            self.upload()
        session.delete.assert_not_called()
        session.post.assert_not_called()

    def test_retry_pushes_local_backlog_and_skips_failed_sample(self):
        def prepare(info, releases):
            if info["id"] == "p0002":
                raise ValueError("remote asset verification failed")
            return info

        snapshots = []
        work = self.root / ".work"
        for n in range(1, 6):
            ident = f"p{n:04}"
            folder = work / "completed" / ident
            folder.mkdir(parents=True)
            row = dict(id=ident, sheet_sha256=ident)
            publish.write_json(folder / "complete.json", row)
            if n == 1:
                publish.write_json(self.root / "manifest.json", [row])
        publish.write_json(work / "publication.json", {"published": 0})
        with patch.multiple(publish, ROOT=self.root, WORK=work, PUBLISH_BATCH_SIZE=2,
                            Releases=Mock(), prepare_row=prepare,
                            publish_snapshot=lambda rows, _: snapshots.append(sorted(rows))):
            with self.assertRaisesRegex(RuntimeError, "p0002"):
                publish.publish("test/test")
        self.assertEqual(snapshots, [["p0001"], ["p0001", "p0003", "p0004"],
                                     ["p0001", "p0003", "p0004", "p0005"]])


if __name__ == "__main__":
    unittest.main()
