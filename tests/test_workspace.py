import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = Path(".agents/skills/codex-commander")


def files(root):
    return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}


class ProjectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.project = self.base / "示例 project"
        self.project.mkdir()
        self.guide = self.project / "AGENTS.md"
        self.src = ROOT / "commander.py"
        self.ws = self.project / SKILL / "scripts/workspace.py"
        self.checks = self.project / SKILL / "scripts/checks.py"
        self.state = self.project / ".commander"

    def cli(self, file, *args, ok=True, project=None, payload=None):
        cmd = [sys.executable, "-B", str(file), *args, "--project", str(project or self.project)]
        result = subprocess.run(cmd, capture_output=True, text=True, cwd=self.base,
                                input=json.dumps(payload) if payload else None)
        self.assertTrue(result.returncode == 0 if ok else result.returncode != 0,
                        (result.stdout, result.stderr))
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def install(self, **kw):
        return self.cli(self.src, "install", "--apply", **kw)

    def init(self):
        self.install()
        self.cli(self.ws, "init", "--apply")

    def test_preview_never_writes(self):
        self.cli(self.src, "install")
        self.assertEqual(list(self.project.iterdir()), [])
        self.install()
        before = files(self.project)
        self.cli(self.ws, "init")
        self.cli(self.src, "uninstall")
        self.assertEqual(files(self.project), before)

    def test_repeat_and_uninstall_preserve_data(self):
        for original in (b"", b"existing rules", b"line1\r\nline2\r\n"):
            with self.subTest(original=original):
                self.guide.write_bytes(original)
                self.init()
                (self.state / "runs/task.md").write_bytes(b"preserved")
                snapshot = files(self.project)
                self.init()
                self.assertEqual(files(self.project), snapshot)
                self.assertTrue(self.guide.read_bytes().startswith(original))
                self.cli(self.src, "uninstall", "--apply")
                self.cli(self.src, "uninstall", "--apply")
                self.assertEqual(self.guide.read_bytes(), original)
                self.assertEqual((self.state / "runs/task.md").read_bytes(), b"preserved")
                self.assertFalse((self.project / SKILL).exists())

    def test_uninstall_returns_clean_project(self):
        self.install()
        self.cli(self.src, "uninstall", "--apply")
        self.assertFalse(self.guide.exists())
        self.assertFalse((self.project / SKILL).exists())

    def test_uninstall_preserves_later_user_text(self):
        self.install()
        with self.guide.open("ab") as file:
            file.write(b"# Important\n")
        self.cli(self.src, "uninstall", "--apply")
        self.assertEqual(self.guide.read_bytes(), b"# Important\n")

    def test_edited_entry_or_package_protected(self):
        self.install()
        for f in (self.guide, self.project / SKILL / "SKILL.md"):
            data = f.read_bytes()
            f.write_bytes(data.replace(b"Codex Commander", b"Different", 1))
            before = files(self.project)
            self.cli(self.src, "uninstall", "--apply", ok=False)
            self.cli(self.src, "install", "--upgrade", "--apply", ok=False)
            self.assertEqual(before, files(self.project))
            f.write_bytes(data)

    def test_upgrade_keeps_runtime_and_entry(self):
        self.init()
        copy = self.base / "new"
        shutil.copytree(ROOT / "skills", copy / "skills")
        shutil.copyfile(self.src, copy / "commander.py")
        self.src = copy / "commander.py"
        new = copy / "skills/codex-commander/SKILL.md"
        new.write_bytes(new.read_bytes() + b"\n# Update\n")
        before = files(self.state)
        entry = self.guide.read_bytes()
        self.install(ok=False)
        self.cli(self.src, "install", "--upgrade", "--apply")
        self.assertEqual(self.guide.read_bytes(), entry)
        self.assertEqual(before, files(self.state))
        self.assertEqual((self.project / SKILL / "SKILL.md").read_bytes(), new.read_bytes())
        self.cli(self.ws, "doctor")

    def test_refuses_conflicting_rules_or_too_large(self):
        for original in ("启用主控模式", "## 主控协作模式", "a" * 32768):
            self.guide.write_text(original, encoding="utf-8")
            before = files(self.project)
            self.install(ok=False)
            self.assertEqual(files(self.project), before)

    def test_refuses_unmanaged_install(self):
        folder = self.project / SKILL
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("custom")
        before = files(self.project)
        self.install(ok=False)
        self.cli(self.src, "uninstall", "--apply", ok=False)
        self.assertEqual(files(self.project), before)

    def test_symlink_escape_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.project / ".agents").symlink_to(outside, target_is_directory=True)
        self.install(ok=False)
        self.assertFalse(self.guide.exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_two_projects_have_separate_state(self):
        self.init()
        other = self.base / "other"
        other.mkdir()
        before = files(self.project)
        self.install(project=other)
        self.cli(self.ws, "init", "--apply", project=other, ok=False)
        other_ws = other / SKILL / "scripts/workspace.py"
        self.cli(other_ws, "init", "--apply", project=other)
        self.assertNotEqual((self.state / "identity.json").read_bytes(),
                            (other / ".commander/identity.json").read_bytes())
        self.assertEqual(files(self.project), before)

    def test_copied_state_cannot_be_claimed(self):
        self.init()
        other = self.base / "copy"
        shutil.copytree(self.project, other)
        before = files(other)
        self.cli(other / SKILL / "scripts/workspace.py", "init", "--apply", project=other, ok=False)
        self.assertEqual(before, files(other))

    def test_partial_state_never_replaced(self):
        self.install()
        self.state.mkdir()
        (self.state / "controller-state.md").write_text("old")
        self.cli(self.ws, "init", "--apply", ok=False)
        self.assertEqual((self.state / "controller-state.md").read_text(), "old")

    def test_usage_and_receipt_cli(self):
        self.init()
        log = self.base / "fixture.jsonl"
        events = [
            dict(type="session_meta", payload=dict(id="sample", cwd=str(self.project))),
            dict(type="event_msg", context_window=dict(window_id="one"),
                 payload=dict(type="token_count", info=dict(model_context_window=112000,
                              last_token_usage=dict(total_tokens=92000))))]
        log.write_text("".join(json.dumps(e) + "\n" for e in events))
        report = json.loads(self.cli(self.checks, "usage", "--role", "branch", "--thread", "sample", str(log)))
        self.assertEqual(report["action"], "handoff_pending")
        data = json.loads((self.state / "identity.json").read_text())
        data.update(id="old", before={"active": ["keep", "old"], "archived": []},
                    after={"active": ["keep"], "archived": ["old"]})
        self.assertTrue(json.loads(self.cli(self.checks, "receipt", payload=data))["confirmed"])
        self.assertEqual(json.loads(self.cli(self.checks, "candidate", payload=data))["advice"], "hold")

    def test_no_chat_claim_from_local_probe(self):
        self.init()
        result = json.loads(self.cli(self.ws, "doctor"))
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["desktop_threads"], "unverified")
        self.assertEqual(result["archive"], "unverified")

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_git_ignores_local_runtime(self):
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        self.init()
        out = subprocess.check_output(["git", "status", "--porcelain", "-uall"],
                                      env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}, cwd=self.project)
        self.assertNotIn(b"?? .commander/", out)
        self.assertIn(b"AGENTS.md", out)
