import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
import check_upstream_updates as cuu  # noqa: E402


GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def frontmatter(version):
    if version is None:
        return "---\ntitle: Example\n---\nBody.\n"
    return f"---\ntitle: Example\nframework_version: {version}\n---\nBody.\n"


class GetFrameworkVersionFromTextTests(unittest.TestCase):
    def test_extracts_version(self):
        self.assertEqual(
            cuu.get_framework_version_from_text(frontmatter("1.4.2")), "1.4.2"
        )

    def test_strips_quotes(self):
        text = '---\nframework_version: "3.0.1"\n---\nbody\n'
        self.assertEqual(cuu.get_framework_version_from_text(text), "3.0.1")

    def test_no_frontmatter_returns_none(self):
        self.assertIsNone(cuu.get_framework_version_from_text("# heading\nbody\n"))

    def test_unterminated_frontmatter_returns_none(self):
        self.assertIsNone(
            cuu.get_framework_version_from_text("---\nframework_version: 1.0.0\n")
        )

    def test_missing_key_returns_none(self):
        self.assertIsNone(
            cuu.get_framework_version_from_text("---\ntitle: Example\n---\nbody\n")
        )


class ParseSemverTests(unittest.TestCase):
    def test_parses_plain_triplet(self):
        self.assertEqual(cuu.parse_semver("1.2.3"), (1, 2, 3))

    def test_tolerates_v_prefix(self):
        self.assertEqual(cuu.parse_semver("v2.0.5"), (2, 0, 5))

    def test_ignores_trailing_prerelease(self):
        self.assertEqual(cuu.parse_semver("1.2.3-rc1"), (1, 2, 3))

    def test_unparseable_is_zero(self):
        self.assertEqual(cuu.parse_semver("not-a-version"), (0, 0, 0))

    def test_ordering_is_comparable(self):
        self.assertGreater(cuu.parse_semver("1.10.0"), cuu.parse_semver("1.9.9"))
        self.assertGreater(cuu.parse_semver("2.0.0"), cuu.parse_semver("1.99.99"))


def _init_repo(root):
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=str(root), env=GIT_ENV,
            check=True, capture_output=True, text=True,
        )

    git("init", "-q", "-b", "master")
    return git


class MainIntegrationTests(unittest.TestCase):
    """Build a local repo whose 'origin' remote is a second bare-ish repo that
    stands in for upstream, then run main() with --no-fetch."""

    def setUp(self):
        self.upstream = Path(tempfile.mkdtemp())
        self.local = Path(tempfile.mkdtemp())
        self.addCleanup(_rmtree, self.upstream)
        self.addCleanup(_rmtree, self.local)

        self.skill_dir = cuu.SKILL_DIR  # relative path string
        self._seed_upstream()
        self._clone_local()

        patcher_root = mock.patch.object(cuu, "ROOT", self.local)
        patcher_root.start()
        self.addCleanup(patcher_root.stop)

    def _seed_upstream(self):
        git = _init_repo(self.upstream)
        for name, version in self.upstream_versions().items():
            path = self.upstream / self.skill_dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(frontmatter(version), encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", "upstream seed")
        self.upstream_git = git

    def upstream_versions(self):
        return {name: "1.0.0" for name in cuu.FRAMEWORK_FILES}

    def _clone_local(self):
        subprocess.run(
            ["git", "clone", "-q", str(self.upstream), str(self.local)],
            env=GIT_ENV, check=True, capture_output=True, text=True,
        )

    def _local_git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=str(self.local), env=GIT_ENV,
            check=True, capture_output=True, text=True,
        )

    def _set_local_version(self, name, version):
        path = self.local / self.skill_dir / name
        path.write_text(frontmatter(version), encoding="utf-8")

    def _run_main(self, argv):
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["check_upstream_updates.py", *argv]):
            with redirect_stdout(buf):
                rc = cuu.main()
        return rc, buf.getvalue()

    def test_up_to_date_reports_ok(self):
        rc, out = self._run_main(["--remote", "origin", "--no-fetch"])
        self.assertEqual(rc, 0)
        self.assertIn("up to date", out)

    def test_detects_available_upstream_update(self):
        # Bump one file upstream past what the local clone has.
        path = self.upstream / self.skill_dir / "SKILL.md"
        path.write_text(frontmatter("2.0.0"), encoding="utf-8")
        self.upstream_git("add", "-A")
        self.upstream_git("commit", "-q", "-m", "bump SKILL")
        # Refresh the local clone's remote-tracking branch without a network fetch.
        self._local_git("fetch", "-q", "origin")

        rc, out = self._run_main(["--remote", "origin", "--no-fetch"])
        self.assertEqual(rc, 0)
        self.assertIn("Upstream updates available", out)
        self.assertIn("SKILL.md", out)
        self.assertIn("local 1.0.0 < upstream 2.0.0", out)

    def test_local_newer_than_upstream_is_not_an_update(self):
        self._set_local_version("SKILL.md", "9.9.9")
        rc, out = self._run_main(["--remote", "origin", "--no-fetch"])
        self.assertEqual(rc, 0)
        self.assertIn("up to date", out)

    def test_local_missing_version_is_reported_as_error(self):
        self._set_local_version("SKILL.md", None)
        rc, out = self._run_main(["--remote", "origin", "--no-fetch"])
        self.assertEqual(rc, 0)
        self.assertIn("Configuration errors", out)
        self.assertIn("SKILL.md", out)

    def test_missing_local_file_is_skipped(self):
        (self.local / self.skill_dir / "SKILL.md").unlink()
        rc, out = self._run_main(["--remote", "origin", "--no-fetch"])
        self.assertEqual(rc, 0)
        self.assertIn("Local file missing", out)

    def test_unknown_remote_falls_back_to_origin(self):
        rc, out = self._run_main(["--remote", "upstream", "--no-fetch"])
        self.assertEqual(rc, 0)
        self.assertIn("Falling back to 'origin'", out)

    def test_missing_ref_errors(self):
        rc, out = self._run_main(["--remote", "origin", "--branch", "nope", "--no-fetch"])
        self.assertEqual(rc, 1)
        self.assertIn("does not exist", out)


class NoRemotesTests(unittest.TestCase):
    def test_no_remotes_errors(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(_rmtree, root)
        _init_repo(root)
        with mock.patch.object(cuu, "ROOT", root):
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", ["check_upstream_updates.py", "--no-fetch"]):
                with redirect_stdout(buf):
                    rc = cuu.main()
        self.assertEqual(rc, 1)
        self.assertIn("No git remotes found", buf.getvalue())


def _rmtree(path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
