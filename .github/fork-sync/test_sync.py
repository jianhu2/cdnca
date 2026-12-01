"""Exercise real Git merges/pushes against disposable local bare repositories."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("sync.sh").resolve()
UPSTREAM_URL = "https://github.com/CDNCA/cdnca.git"
MARKER = "Fork-Sync-Upstream: CDNCA/cdnca/main"


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cdnca-fork-sync-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.upstream = self.root / "upstream.git"
        self.origin = self.root / "origin.git"
        self.source = self.root / "source"
        self.fork = self.root / "fork"
        self.runner = self.root / "runner"
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GIT_", "GITHUB_"))
        }
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=str(self.root / "gitconfig"),
            GIT_TERMINAL_PROMPT="0",
            GIT_AUTHOR_NAME="Sync Test",
            GIT_AUTHOR_EMAIL="sync-test@example.invalid",
            GIT_COMMITTER_NAME="Sync Test",
            GIT_COMMITTER_EMAIL="sync-test@example.invalid",
        )
        # The production script's upstream stays fixed; only fixture Git config
        # redirects it, so these tests cannot contact or update GitHub. Use
        # process-scoped config: Git 2.31 ignores GIT_CONFIG_GLOBAL and must
        # never be asked to write --global settings during a test.
        fixture_config = {
            "core.autocrlf": "false",
            "protocol.file.allow": "always",
            f"url.{self.upstream.as_posix()}.insteadOf": UPSTREAM_URL,
        }
        self.env["GIT_CONFIG_COUNT"] = str(len(fixture_config))
        for index, (key, value) in enumerate(fixture_config.items()):
            self.env[f"GIT_CONFIG_KEY_{index}"] = key
            self.env[f"GIT_CONFIG_VALUE_{index}"] = value
        for bare in (self.upstream, self.origin):
            self.git(self.root, "init", "--bare", "--initial-branch=main", str(bare))
        self.git(self.root, "init", "--initial-branch=main", str(self.source))
        self.write_commit(self.source, "app.txt", "base\n", "Initial upstream")
        self.base = self.git(self.source, "rev-parse", "HEAD")
        self.git(self.source, "remote", "add", "origin", str(self.upstream))
        self.git(self.source, "push", "origin", "main")
        self.git(self.root, "clone", str(self.upstream), str(self.fork))
        self.git(self.fork, "remote", "set-url", "origin", str(self.origin))
        self.write_commit(
            self.fork,
            ".github/workflows/fork-sync-upstream.yml",
            "name: fork-owned-workflow\n",
            f"Set up fork sync\n\n{MARKER}\nUpstream-Commit: {self.base}",
        )
        self.initial_fork = self.git(self.fork, "rev-parse", "HEAD")
        self.git(self.fork, "push", "origin", "main")
        self.git(self.root, "clone", str(self.origin), str(self.runner))

    def git(self, cwd, *args, input_text=None):
        result = subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, input=input_text,
            text=True, encoding="utf-8", errors="replace", capture_output=True,
        )
        if result.returncode:
            self.fail(f"git {args} failed:\n{result.stdout}\n{result.stderr}")
        return result.stdout.strip()

    def write_commit(self, repo, path, contents, message):
        destination = repo / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(contents, encoding="utf-8", newline="\n")
        self.git(repo, "add", "--", path)
        self.git(repo, "commit", "-m", message)

    def upstream_change(self, path="app.txt", contents="upstream update\n"):
        self.write_commit(self.source, path, contents, "Upstream update")
        self.git(self.source, "push", "origin", "main")
        return self.git(self.source, "rev-parse", "HEAD")

    def tip(self):
        return self.git(self.root, "--git-dir", str(self.origin), "rev-parse", "main")

    def run_sync(self, preview=True, success=True):
        result = subprocess.run(
            [shutil.which("bash") or "bash", SCRIPT.as_posix(), str(preview).lower()],
            cwd=self.runner, env=self.env, text=True, encoding="utf-8",
            errors="replace", capture_output=True,
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_preview_preserves_remote_and_keeps_fork_workflow(self):
        self.upstream_change()
        output = self.run_sync()
        self.assertIn("Fork sync: preview", output)
        self.assertEqual(self.tip(), self.initial_fork)
        self.assertEqual((self.runner / "app.txt").read_text(), "upstream update\n")
        self.assertTrue((self.runner / ".github/workflows/fork-sync-upstream.yml").is_file())

    def test_push_preserves_both_histories_and_records_checkpoint(self):
        upstream = self.upstream_change()
        self.run_sync(preview=False)
        merged = self.tip()
        parents = self.git(self.runner, "show", "-s", "--format=%P", merged).split()
        self.assertEqual(parents, [self.initial_fork, upstream])
        message = self.git(self.runner, "show", "-s", "--format=%B", merged)
        self.assertIn(f"Upstream-Commit: {upstream}", message)

    def test_repeated_sync_creates_no_commit(self):
        self.upstream_change()
        self.run_sync(preview=False)
        merged = self.tip()
        self.assertIn("Fork sync: up_to_date", self.run_sync(preview=False))
        self.assertEqual(self.tip(), merged)

    def test_initially_current_fork_is_a_noop(self):
        self.assertIn("Fork sync: up_to_date", self.run_sync(preview=False))
        self.assertEqual(self.tip(), self.initial_fork)

    def test_conflict_leaves_remote_untouched(self):
        self.upstream_change()
        self.write_commit(self.fork, "app.txt", "fork change\n", "Fork customization")
        self.git(self.fork, "push", "origin", "main")
        before = self.tip()
        self.assertIn("merge failed", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), before)
        self.assertEqual(self.git(self.runner, "status", "--porcelain"), "")

    def test_incoming_workflow_requires_review(self):
        self.upstream_change(".github/workflows/upstream-ci.yml", "name: upstream-ci\n")
        self.assertIn("manual review", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), self.initial_fork)

    def test_incoming_sync_automation_requires_review(self):
        self.upstream_change(".github/fork-sync/injected.sh", "echo unexpected\n")
        self.assertIn("manual review", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), self.initial_fork)

    def test_dirty_checkout_is_preserved(self):
        (self.runner / "app.txt").write_text("uncommitted\n", encoding="utf-8")
        self.assertIn("local changes", self.run_sync(preview=False, success=False))
        self.assertEqual((self.runner / "app.txt").read_text(), "uncommitted\n")
        self.assertEqual(self.tip(), self.initial_fork)

    def test_rewind_after_sync_is_rejected(self):
        self.upstream_change()
        self.run_sync(preview=False)
        before = self.tip()
        self.git(self.source, "push", "--force", "origin", f"{self.base}:refs/heads/main")
        self.assertIn("rewritten or rewound", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), before)

    def test_unrelated_upstream_history_is_rejected(self):
        tree = self.git(self.source, "mktree", input_text="")
        rewritten = self.git(self.source, "commit-tree", tree, "-m", "Unrelated history")
        self.git(self.source, "push", "--force", "origin", f"{rewritten}:refs/heads/main")
        self.assertIn("rewritten or rewound", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), self.initial_fork)

    def test_missing_checkpoint_is_rejected(self):
        self.git(self.fork, "commit", "--amend", "-m", "Setup without checkpoint")
        self.git(self.fork, "push", "--force", "origin", "main")
        before = self.tip()
        self.upstream_change()
        self.assertIn("No upstream checkpoint", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), before)

    def test_concurrent_remote_update_is_not_overwritten(self):
        self.upstream_change()
        self.write_commit(self.fork, "concurrent.txt", "keep this\n", "Concurrent edit")
        concurrent = self.git(self.fork, "rev-parse", "HEAD")
        self.git(self.fork, "push", "origin", f"{concurrent}:refs/heads/concurrent-fixture")
        hook = self.runner / ".git/hooks/pre-push"
        hook.write_text(
            '#!/usr/bin/env bash\n'
            f'git --git-dir="{self.origin.as_posix()}" update-ref refs/heads/main {concurrent}\n',
            encoding="utf-8", newline="\n",
        )
        hook.chmod(0o755)
        self.assertIn("push was rejected", self.run_sync(preview=False, success=False))
        self.assertEqual(self.tip(), concurrent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
