import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
import check_framework_version as cfv  # noqa: E402


# --- Environment for git commits in throwaway repos -------------------------
# Set an author/committer identity via env so the tests never touch the real
# git config (and stay hermetic on CI runners that have none configured).
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    # Isolate from any user/global/system config that might inject hooks etc.
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def frontmatter(version, body="# Heading\n\nBody text.\n"):
    if version is None:
        return "---\ntitle: Example\n---\n" + body
    return f"---\ntitle: Example\nframework_version: {version}\n---\n" + body


class ParseFrontmatterTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(_rmtree, self.dir)

    def _write(self, text):
        path = self.dir / "doc.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_parses_keys_and_strips_quotes(self):
        path = self._write('---\nname: Example\nframework_version: "1.2.3"\n---\nbody\n')
        data = cfv.parse_frontmatter(path)
        self.assertEqual(data["name"], "Example")
        self.assertEqual(data["framework_version"], "1.2.3")

    def test_single_quotes_are_stripped(self):
        path = self._write("---\nframework_version: '2.0.0'\n---\nbody\n")
        self.assertEqual(cfv.parse_frontmatter(path)["framework_version"], "2.0.0")

    def test_missing_file_returns_empty(self):
        self.assertEqual(cfv.parse_frontmatter(self.dir / "nope.md"), {})

    def test_no_frontmatter_returns_empty(self):
        path = self._write("# Just a heading\n\nNo frontmatter here.\n")
        self.assertEqual(cfv.parse_frontmatter(path), {})

    def test_unterminated_frontmatter_returns_empty(self):
        path = self._write("---\nframework_version: 1.0.0\nstill going\n")
        self.assertEqual(cfv.parse_frontmatter(path), {})

    def test_lines_without_colon_are_ignored(self):
        path = self._write("---\nframework_version: 1.0.0\nplain line\n---\nbody\n")
        data = cfv.parse_frontmatter(path)
        self.assertEqual(data, {"framework_version": "1.0.0"})


class RunGitTests(unittest.TestCase):
    def test_returns_returncode_stdout_stderr(self):
        with mock.patch.object(cfv.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess(
                args=[], returncode=3, stdout="out", stderr="err"
            )
            rc, out, err = cfv.run_git(["status"])
        self.assertEqual((rc, out, err), (3, "out", "err"))
        # Invoked as a git subcommand from the repo ROOT.
        args, kwargs = run.call_args
        self.assertEqual(args[0][:2], ["git", "status"])
        self.assertEqual(kwargs["cwd"], str(cfv.ROOT))


class GetBaseCommitTests(unittest.TestCase):
    def _patch_run_git(self, verify_ok):
        """verify_ok(ref) -> bool decides which `rev-parse --verify` calls pass."""

        def fake(args):
            if args[:2] == ["rev-parse", "--verify"]:
                return (0 if verify_ok(args[2]) else 1, "", "")
            return (0, "", "")

        return mock.patch.object(cfv, "run_git", side_effect=fake)

    def test_prefers_origin_base_ref_on_pull_request(self):
        with mock.patch.dict(os.environ, {"GITHUB_BASE_REF": "main"}, clear=True):
            with self._patch_run_git(lambda ref: ref == "origin/main"):
                self.assertEqual(cfv.get_base_commit(), "origin/main")

    def test_falls_back_to_bare_base_ref(self):
        with mock.patch.dict(os.environ, {"GITHUB_BASE_REF": "main"}, clear=True):
            with self._patch_run_git(lambda ref: ref == "main"):
                self.assertEqual(cfv.get_base_commit(), "main")

    def test_push_build_uses_previous_commit(self):
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}, clear=True):
            with self._patch_run_git(lambda ref: ref == "HEAD~1"):
                self.assertEqual(cfv.get_base_commit(), "HEAD~1")

    def test_local_run_uses_head(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self._patch_run_git(lambda ref: ref == "HEAD"):
                self.assertEqual(cfv.get_base_commit(), "HEAD")

    def test_returns_none_when_no_refs_resolve(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self._patch_run_git(lambda ref: False):
                self.assertIsNone(cfv.get_base_commit())


class HasNonTrivialChangesTests(unittest.TestCase):
    def setUp(self):
        self.path = cfv.ROOT / "some" / "file.md"

    def _run(self, diff, rc=0):
        with mock.patch.object(cfv, "run_git", return_value=(rc, diff, "")):
            return cfv.has_non_trivial_changes(self.path, "BASE")

    def test_version_only_change_is_trivial(self):
        diff = (
            "@@ -2 +2 @@\n"
            "-framework_version: 1.0.0\n"
            "+framework_version: 1.1.0\n"
        )
        self.assertFalse(self._run(diff))

    def test_body_change_without_version_bump_is_non_trivial(self):
        diff = "@@ -5 +5 @@\n-old body line\n+new body line\n"
        self.assertTrue(self._run(diff))

    def test_body_change_with_version_bump_is_trivial(self):
        diff = (
            "@@ -2,5 +2,5 @@\n"
            "-framework_version: 1.0.0\n"
            "+framework_version: 1.1.0\n"
            "-old body line\n"
            "+new body line\n"
        )
        self.assertFalse(self._run(diff))

    def test_whitespace_and_fence_lines_are_ignored(self):
        diff = "@@ -1,3 +1,3 @@\n-   \n+\n---\n"
        self.assertFalse(self._run(diff))

    def test_diff_headers_are_ignored(self):
        diff = (
            "--- a/file.md\n"
            "+++ b/file.md\n"
            "@@ -1 +1 @@\n"
            "-framework_version: 1.0.0\n"
            "+framework_version: 2.0.0\n"
        )
        self.assertFalse(self._run(diff))

    def test_failed_diff_is_treated_as_a_change(self):
        self.assertTrue(self._run("", rc=1))


def _init_repo(root):
    def git(*args):
        subprocess.run(
            ["git", *args], cwd=str(root), env=GIT_ENV,
            check=True, capture_output=True, text=True,
        )

    git("init", "-q", "-b", "master")
    return git


class MainIntegrationTests(unittest.TestCase):
    """Drive main() against a throwaway git repo by pointing the module's
    ROOT/SKILL_DIR/FRAMEWORK_FILES globals at it."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(_rmtree, self.root)
        self.skill_dir = self.root / ".claude" / "skills" / "job-application-assistant"
        self.skill_dir.mkdir(parents=True)
        self.git = _init_repo(self.root)

        patcher_root = mock.patch.object(cfv, "ROOT", self.root)
        patcher_skill = mock.patch.object(cfv, "SKILL_DIR", self.skill_dir)
        patcher_root.start()
        patcher_skill.start()
        self.addCleanup(patcher_root.stop)
        self.addCleanup(patcher_skill.stop)

    def _write_file(self, name, text):
        path = self.skill_dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def _refresh_framework_files(self):
        files = sorted(self.skill_dir.glob("*.md"))
        patcher = mock.patch.object(cfv, "FRAMEWORK_FILES", files)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _commit(self, message="commit"):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def test_clean_committed_tree_passes(self):
        self._write_file("SKILL.md", frontmatter("1.0.0"))
        self._refresh_framework_files()
        self._commit()
        self.assertEqual(cfv.main(), 0)

    def test_missing_framework_version_fails(self):
        self._write_file("SKILL.md", frontmatter(None))
        self._refresh_framework_files()
        self._commit()
        self.assertEqual(cfv.main(), 1)

    def test_body_edit_without_version_bump_fails(self):
        path = self._write_file("SKILL.md", frontmatter("1.0.0"))
        self._refresh_framework_files()
        self._commit()
        # Edit the body in the working tree, leaving framework_version untouched.
        path.write_text(frontmatter("1.0.0", body="# Heading\n\nEdited body.\n"),
                        encoding="utf-8")
        self.assertEqual(cfv.main(), 1)

    def test_body_edit_with_version_bump_passes(self):
        path = self._write_file("SKILL.md", frontmatter("1.0.0"))
        self._refresh_framework_files()
        self._commit()
        path.write_text(frontmatter("1.1.0", body="# Heading\n\nEdited body.\n"),
                        encoding="utf-8")
        self.assertEqual(cfv.main(), 0)

    def test_no_base_commit_skips_diff_checks(self):
        # An empty repo (no commits) has no HEAD, so diff checks are skipped;
        # a well-formed file still passes the frontmatter lint.
        self._write_file("SKILL.md", frontmatter("1.0.0"))
        self._refresh_framework_files()
        self.assertEqual(cfv.main(), 0)


def _rmtree(path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
