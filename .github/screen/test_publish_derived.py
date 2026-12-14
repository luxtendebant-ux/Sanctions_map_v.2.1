import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import publish_derived as publisher

class PublicationRaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.remote = self.base / "remote.git"
        self.worker = self.base / "worker"
        self.other = self.base / "other"
        self.run_git(self.base, "init", "--bare", str(self.remote))
        self.run_git(self.base, "clone", str(self.remote), str(self.worker))
        self.run_git(self.worker, "checkout", "-b", "main")
        self.run_git(self.worker, "config", "user.name", "test")
        self.run_git(self.worker, "config", "user.email", "test@example.invalid")
        for f in publisher.FILES:
            (self.worker / f).write_text("{}")
        (self.worker / "digest-queue.json").write_text(json.dumps({"items": [{"event_id": "original"}]}))
        (self.worker / "index.html").write_text("old")
        self.run_git(self.worker, "add", ".")
        self.run_git(self.worker, "commit", "-m", "initial")
        self.run_git(self.worker, "push", "-u", "origin", "main")
        self.run_git(self.base, "clone", "--branch", "main", str(self.remote), str(self.other))
        self.run_git(self.other, "config", "user.name", "other")
        self.run_git(self.other, "config", "user.email", "other@example.invalid")

    def tearDown(self):
        self.temp.cleanup()

    def run_git(self, root, *args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def advance_remote(self):
        (self.other / "index.html").write_text("new legal release")
        (self.other / "digest-queue.json").write_text(json.dumps({"items": [
            {"event_id": "original", "status": "latest"},
            {"event_id": "upstream-event"}]}))
        self.run_git(self.other, "add", ".")
        self.run_git(self.other, "commit", "-m", "concurrent release")
        self.run_git(self.other, "push", "origin", "main")

    def dirty_outputs(self):
        (self.worker / "map-data-open.json").write_text("old generated output")
        (self.worker / "digest-queue.json").write_text(json.dumps({"items": [
            {"event_id": "original"}, {"event_id": "downloaded-event"}]}))

    def test_race_rebuilds_latest_html_and_preserves_both_queues(self):
        self.dirty_outputs()
        self.advance_remote()
        calls = []
        def build(root, refresh):
            calls.append(refresh)
            self.assertEqual((root / "index.html").read_text(), "new legal release")
            (root / "map-data-open.json").write_text((root / "index.html").read_text())
        result = publisher.publish(self.worker, refresh=True, builder=build)
        self.assertEqual(result, {"status": "published", "attempts": 2})
        self.assertEqual(calls, [True])
        self.run_git(self.other, "pull", "--ff-only")
        self.assertEqual((self.other / "map-data-open.json").read_text(), "new legal release")
        items = json.loads((self.other / "digest-queue.json").read_text())["items"]
        self.assertEqual({x["event_id"] for x in items},
                         {"original", "downloaded-event", "upstream-event"})
        self.assertEqual(next(x for x in items if x["event_id"] == "original")["status"], "latest")
        self.assertEqual((self.worker / "index.html").read_text(), "old")

    def test_permission_failure_is_not_relabelled_success(self):
        self.dirty_outputs()
        with self.assertRaisesRegex(RuntimeError, "without upstream advancement"):
            publisher.publish(self.worker, push=lambda root: subprocess.CompletedProcess([], 1))
        self.assertEqual(self.run_git(self.other, "log", "-1", "--format=%s").stdout.strip(), "initial")

    def test_rebuild_failure_does_not_publish_stale_data(self):
        self.dirty_outputs()
        self.advance_remote()
        with self.assertRaises(RuntimeError):
            publisher.publish(self.worker, builder=mock.Mock(side_effect=RuntimeError("validation failed")))
        self.assertEqual(self.run_git(self.other, "log", "-1", "--format=%s").stdout.strip(), "concurrent release")
        self.assertEqual(len(self.run_git(self.worker, "worktree", "list", "--porcelain").stdout.split("worktree ")) - 1, 1)

    def test_unchanged_outputs_need_no_push(self):
        push = mock.Mock()
        self.assertEqual(publisher.publish(self.worker, push=push)["status"], "unchanged")
        push.assert_not_called()

    def test_unexpected_staged_input_is_refused(self):
        self.dirty_outputs()
        (self.worker / "index.html").write_text("operator edit")
        self.run_git(self.worker, "add", "index.html")
        with self.assertRaisesRegex(RuntimeError, "Unexpected staged"):
            publisher.publish(self.worker)

if __name__ == "__main__":
    unittest.main()
