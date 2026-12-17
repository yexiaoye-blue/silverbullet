import unittest
from unittest.mock import patch
import plan
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "deploy"))
import update


class ReleaseTests(unittest.TestCase):
    def test_version_gates(self):
        current = "3.0.1-tei.1"
        self.assertEqual(update.decide(current, current), "skip")
        self.assertEqual(update.decide(current, "3.0.0-tei.9"), "skip")
        self.assertEqual(update.decide(current, "3.0.1-tei.2"), "deploy")
        self.assertEqual(update.decide(current, "3.0.12-tei.1"), "deploy")
        self.assertEqual(update.decide(current, "3.1.0-tei.1"), "approval")
        self.assertEqual(update.decide(current, "4.0.0-tei.1", "3.1.0-tei.1"), "approval")
        self.assertEqual(update.decide(current, "4.0.0-tei.1", "4.0.0-tei.1"), "deploy")

    def test_source_pin_and_skip(self):
        release = dict(tag_name="3.0.1", draft=False, prerelease=False)
        assets = [dict(name=n, state="uploaded", size=100) for n in ("image.tar.gz", "release.json")]
        sha = "a" * 40
        old = dict(release, tag_name="3.0.1-tei.1", assets=assets, body="Upstream commit: " + sha)
        with patch.object(plan, "gh", side_effect=[release, dict(sha=sha), []]):
            self.assertEqual(plan.plan()["build"], "true")
        with patch.object(plan, "gh", side_effect=[release, dict(sha=sha), [old]]):
            self.assertEqual(plan.plan()["build"], "false")
        with patch.object(plan, "gh", side_effect=[release, dict(sha="b" * 40), [old]]):
            with self.assertRaisesRegex(ValueError, "moved"):
                plan.plan()
        with patch.object(plan, "gh", side_effect=[release, dict(sha=sha), [dict(old, assets=[])]]):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                plan.plan()

    def test_beta_not_accepted(self):
        with patch.object(plan, "gh", return_value=dict(draft=False, prerelease=True, tag_name="3.1.0-rc1")):
            with self.assertRaisesRegex(ValueError, "stable"):
                plan.plan()

    def test_fallback_to_release_url(self):
        from tempfile import TemporaryDirectory
        tag = "3.0.1-tei.1"
        url = f"https://github.com/{update.REPO}/releases/download/{tag}/release.json"
        with TemporaryDirectory() as tmp, patch.object(update, "download", side_effect=[RuntimeError(), None]) as get:
            path = Path(tmp)/"asset"
            path.write_bytes(b"abc")
            meta = dict(id=42, name="release.json", browser_download_url=url, size=3, digest="sha256:" + update.checksum(path))
            update.asset(dict(tag_name=tag, assets=[meta]), "release.json", path, 100, 10)
            self.assertEqual(get.call_args_list[0].args[0], update.API + "/releases/assets/42")
            self.assertEqual(get.call_args_list[1].args[0], url)

    def test_range_resume_assembles_in_order(self):
        from tempfile import TemporaryDirectory
        import subprocess
        body = b"abc" * 390000
        meta = {"digest": "sha256:" + "a" * 64, "size": len(body)}
        starts = []

        def read_range(args, **kwargs):
            first, last = map(int, args[args.index("--range") + 1].split("-"))
            starts.append(first)
            chunk = body[first:last+1]
            if first == 524288:
                chunk = chunk[:123]
            return subprocess.CompletedProcess(args, 0, chunk, b"206")

        with TemporaryDirectory() as tmp, patch.object(update, "STORE", Path(tmp)), patch.object(
            update, "run", return_value="https://release-assets.githubusercontent.com/test"
        ), patch.object(update.sp, "run", side_effect=read_range):
            partial = Path(tmp) / ("parts-" + "a"*64)
            partial.mkdir()
            (partial / "0").write_bytes(body[:876])
            path = Path(tmp)/"target"
            update.download_image("https://api.github.com/test", path, meta)
            self.assertEqual(path.read_bytes(), body)
            self.assertIn(876, starts)
            self.assertIn(524288 + 123, starts)
            self.assertFalse(partial.exists())

    def test_archive_integrity(self):
        from tempfile import TemporaryDirectory
        tag = "3.0.1-tei.1"
        url = f"https://github.com/{update.REPO}/releases/download/{tag}/release.json"
        meta = dict(id=42, name="release.json", browser_download_url=url, size=3, digest="sha256:" + "0"*64)
        with TemporaryDirectory() as tmp, patch.object(update, "download"):
            path = Path(tmp)/"asset"
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                update.asset(dict(tag_name=tag, assets=[meta]), "release.json", path, 100, 10)

if __name__ == "__main__":
    unittest.main()
