import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent / "deploy"))
import receive


class Reception(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.gz"

    def envelope(self, wrong_tag=False, truncate=False):
        tag = "3.0.1-tei.1"
        image = receive.u.IMAGE + ":" + tag
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as tar:
            raw = json.dumps([{"RepoTags": [image + ("x" if wrong_tag else "")]}]).encode()
            entry = tarfile.TarInfo("manifest.json")
            entry.size = len(raw)
            tar.addfile(entry, io.BytesIO(raw))
        blob = data.getvalue()
        sha = "5" * 40
        m = dict(tag=tag, image=image, sha256=hashlib.sha256(blob).hexdigest(), revision=sha,
                 tree=sha, source=sha, digest="sha256:"+"6"*64,
                 run="https://github.com/" + receive.u.REPO + "/actions/runs/123")
        release = dict(tag_name=tag, draft=False, prerelease=False, body="Upstream commit: " + sha)
        line = json.dumps(dict(release=release, manifest=m, bytes=len(blob))).encode()
        return io.BytesIO(line + b"\n" + (blob[:-1] if truncate else blob))

    def test_accepted(self):
        self.assertEqual(receive.receive(self.envelope(), self.path)["tag"], "3.0.1-tei.1")

    def test_incomplete(self):
        with self.assertRaisesRegex(RuntimeError, "Short"):
            receive.receive(self.envelope(truncate=True), self.path)

    def test_corrupt(self):
        data = self.envelope()
        data.getbuffer()[-1] ^= 1
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            receive.receive(data, self.path)

    def test_wrong_image(self):
        with self.assertRaisesRegex(RuntimeError, "tags"):
            receive.receive(self.envelope(wrong_tag=True), self.path)

    def test_no_upgrade_without_exact_approval(self):
        with patch.object(receive.u, "current_image", return_value=receive.u.IMAGE + ":3.0.1-tei.1"), \
                patch.object(receive.u, "run") as run:
            receive.install(self.path, dict(tag="3.1.0-tei.1"), None)
            run.assert_not_called()

    def test_receiver_rejects_shell(self):
        with patch.dict("os.environ", {"SSH_ORIGINAL_COMMAND": "bash"}), self.assertRaises(SystemExit):
            receive.main()


if __name__ == "__main__":
    unittest.main()
