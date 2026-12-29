"""Exercise the installed commands in disposable projects without a network."""
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
REL = Path(".agents/skills/codex-commander")
MANAGE = REL / "scripts/manage.py"
WORKSPACE = REL / "scripts/workspace.py"


def contents(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class ManagementTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.target = self.base / "项目 with spaces"
        self.target.mkdir()
        self.source = self.base / "installer"
        shutil.copytree(ROOT / "skills", self.source / "skills")
        self.installer = self.source / "commander.py"
        shutil.copyfile(ROOT / "commander.py", self.installer)
        self.guide = self.target / "AGENTS.md"
        self.state = self.target / ".commander"
        self.dest = self.target / REL

    def cli(self, *args, cwd=None, ok=True):
        result = subprocess.run([sys.executable, "-I", "-B", *args], cwd=cwd or self.target,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, (args, result.stdout, result.stderr))
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout if ok else result.stderr

    def setup_project(self):
        return self.cli(self.installer, "install", "--init", "--apply")

    def routed(self, phrase, expected):
        line, = [s for s in self.guide.read_text(encoding="utf-8").splitlines()
                 if s.startswith("- 「" + phrase + "」")]
        args = shlex.split(line.split(chr(96))[1])
        self.assertEqual(args, ["python3", "-I", "-B", *expected])
        return self.cli(*args[3:])

    def test_routed_commands_after_source_is_gone(self):
        original = b"Team rules\r\n"
        self.guide.write_bytes(original)
        self.assertIn('"state": "ready"', self.setup_project())
        shutil.rmtree(self.source)
        doctor = json.loads(self.routed("检查主控模式", [str(WORKSPACE), "doctor", "--project", "."]))
        self.assertTrue(doctor["offline_uninstall"])
        self.assertEqual(doctor["version"], "0.5.0")
        self.assertEqual(doctor["installation"], "verified")
        extra = b"Added later\r\n"
        self.guide.write_bytes(self.guide.read_bytes() + extra)
        (self.state / "runs/one.md").write_bytes(b"work to preserve")
        records = contents(self.state)
        self.routed("卸载主控模式", [str(MANAGE), "uninstall", "--apply"])
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.guide.read_bytes(), original + extra)
        self.assertEqual(contents(self.state), records)

    def test_rc2_upgrade_requires_opt_in_and_preserves_state(self):
        self.setup_project()
        marker = self.dest / ".commander-install.json"
        manifest = json.loads(marker.read_bytes())
        manifest["version"] = "0.5.0-rc.2"
        marker.write_text(json.dumps(manifest), encoding="utf-8")
        before = contents(self.target)
        self.cli(self.installer, "install", "--init", "--apply", ok=False)
        self.cli(self.installer, "install", "--upgrade", "--init")
        self.assertEqual(before, contents(self.target))
        self.cli(self.installer, "install", "--upgrade", "--init", "--apply")
        self.assertEqual(json.loads(marker.read_bytes())["version"], "0.5.0")
        point, = (self.state / "recovery").iterdir()
        self.assertEqual(json.loads((point / REL / marker.name).read_bytes()), manifest)
        for path, data in before.items():
            if path.parts[0] == ".commander" or path == Path("AGENTS.md"):
                self.assertEqual((self.target / path).read_bytes(), data)

    def test_preview_install_and_uninstall_are_read_only(self):
        self.cli(self.installer, "install", "--init")
        self.assertEqual(list(self.target.iterdir()), [])
        self.setup_project()
        before = contents(self.target)
        self.cli(MANAGE, "uninstall")
        self.assertEqual(before, contents(self.target))

    def test_reinstall_preserves_identity_and_history(self):
        self.setup_project()
        (self.state / "handoffs/past.md").write_bytes(b"history")
        before = contents(self.target)
        self.setup_project()
        self.assertEqual(contents(self.target), before)
        self.cli(MANAGE, "uninstall", "--apply")
        self.assertFalse(self.guide.exists())
        self.setup_project()
        self.assertEqual(contents(self.target), before)

    def test_existing_uninitialized_install_can_finish_setup(self):
        self.cli(self.installer, "install", "--apply")
        self.assertFalse(self.state.exists())
        self.setup_project()
        self.assertEqual(json.loads(self.cli(WORKSPACE, "doctor"))["state"], "ready")

    def test_local_removal_requires_own_root(self):
        self.setup_project()
        other = self.base / "other"
        other.mkdir()
        self.cli(self.installer, "install", "--init", "--apply", cwd=other)
        snapshots = contents(self.base)
        self.cli(self.target / MANAGE, "uninstall", "--apply", cwd=other, ok=False)
        self.cli(MANAGE, "uninstall", "--project", str(other), "--apply", ok=False)
        self.assertEqual(contents(self.base), snapshots)

    def test_remove_rejects_local_edits(self):
        self.setup_project()
        for path in (self.guide, self.dest / "SKILL.md", self.dest / ".commander-install.json"):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original.replace(b"Codex Commander", b"custom", 1))
                before = contents(self.target)
                self.cli(MANAGE, "uninstall", "--apply", ok=False)
                self.assertEqual(contents(self.target), before)
                path.write_bytes(original)

    def test_partial_records_block_setup_before_install(self):
        self.state.mkdir()
        (self.state / "identity.json").write_text("{}", encoding="utf-8")
        before = contents(self.target)
        self.cli(self.installer, "install", "--init", "--apply", ok=False)
        self.assertEqual(contents(self.target), before)
        self.assertFalse(self.dest.exists())

    def test_init_failure_restores_previous_installation_and_rules(self):
        self.guide.write_bytes(b"user rules\n")
        self.cli(self.installer, "install", "--apply")
        before = contents(self.target)
        (self.source / "skills/codex-commander/assets/decisions.md").unlink()
        self.cli(self.installer, "install", "--upgrade", "--init", "--apply", ok=False)
        self.assertEqual(contents(self.target), before)
        self.assertFalse(self.state.exists())

    def test_invalid_options_do_not_write(self):
        self.cli(self.installer, "uninstall", "--init", "--apply", ok=False)
        self.cli(self.installer, "install", "--init", "--apply", "--project", "", ok=False)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_offline_uninstall_refuses_symlink(self):
        self.setup_project()
        original = self.base / "original"
        self.guide.rename(original)
        self.guide.symlink_to(original)
        before = contents(self.target)
        self.cli(MANAGE, "uninstall", "--apply", ok=False)
        self.assertTrue(self.guide.is_symlink())
        self.assertEqual(contents(self.target), before)

    def test_corrupt_upgrade_rolls_back_after_staging(self):
        # Exercise the post-swap rollback even when the source list is complete.
        self.cli(self.installer, "install", "--apply")
        before = contents(self.target)
        src = self.source / "skills/codex-commander"
        entry = src / "SKILL.md"
        entry.write_bytes(entry.read_bytes() + b"\nRevised\n")
        script = self.source / "fault.py"
        script.write_text("""import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import commander
def fail(*args):
    raise ValueError('simulated initialization failure')
commander.workspace.initialize = fail
try:
    commander.main()
except ValueError as exc:
    sys.exit(str(exc))
""")
        message = self.cli(script, "install", "--upgrade", "--init", "--apply", ok=False)
        self.assertIn("simulated initialization failure", message)
        self.assertEqual(contents(self.target), before)
