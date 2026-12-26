"""Offline upgrade regressions. No Git checkout, network, or live session required."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
import commander
from manage import MANIFEST, REL, V3, replace, snapshot


def contents(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class UpgradeFromV3(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.guide = self.root / "AGENTS.md"
        self.dest = self.root / REL
        # Freeze the original v0.3.0 managed block independently of the new template.
        self.assertEqual(sha256(V3.encode()).hexdigest(),
                         "d725c5db28298c3a6f678e1907bafdb55287aee9a1e8e3495c0601dafae362ac")
        block = ("\n\n" + V3).replace("\n", "\r\n")
        self.guide.write_bytes(b"before\r\n" + block.encode() + b"after\r\n")
        # Only a minimal managed tree is needed to test manifest ownership and rollback.
        (self.dest / "scripts").mkdir(parents=True)
        files = {"SKILL.md": b"older skill", "scripts/workspace.py": b"# older script"}
        for name, data in files.items():
            (self.dest / name).write_bytes(data)
        marker = dict(schema=1, version="0.3.0", block=block, had_guide=True,
                      files={name: sha256(data).hexdigest() for name, data in files.items()})
        (self.dest / MANIFEST).write_bytes(json.dumps(marker).encode())
        self.state = self.root / ".commander"
        for folder in ("runs", "handoffs", "product", "domains"):
            (self.state / folder).mkdir(parents=True)
        for name in ("overview.md", "decisions.md", "roster.md", "controller-state.md",
                     "product/orders.md", "domains/index.md", "runs/R1.md", "handoffs/QA.md"):
            (self.state / name).write_bytes(b"R1 handoff_pending")
        (self.state / ".gitignore").write_bytes(b"*\n")
        identity = dict(schema=1, root=str(self.root), instance=str(uuid4()))
        cfg = dict(schema=1, roles={r: r for r in ("CTRL", "PM", "FE", "BE", "QA", "REV", "OPS")},
                   handoff_percent=82, controller_compactions=1, guide_shown=True,
                   preferences={"enabled": False, "heroes": {"QA": "Tester"}})
        for key, value in (("settings", cfg), ("identity", identity)):
            (self.state / (key + ".json")).write_bytes(json.dumps(value).encode())
        self.upgrade = [ROOT / "commander.py", "install", "--upgrade", "--init"]

    def cli(self, *args, ok=True):
        call = subprocess.run([sys.executable, "-I", "-B", *args], cwd=self.root,
                              text=True, capture_output=True)
        self.assertEqual(call.returncode == 0, ok, call.stdout + call.stderr)
        self.assertNotIn("Traceback", call.stderr)
        return call.stdout

    def test_v3_preview_checkpoint_and_reinstall(self):
        original = contents(self.root)
        private = contents(self.state)
        installed = contents(self.dest)
        self.cli(*self.upgrade)
        self.assertEqual(contents(self.root), original)
        self.cli(*self.upgrade, "--apply")
        saved, = (self.state / "recovery").iterdir()
        self.assertEqual(contents(saved / REL), installed)
        self.assertEqual((saved / "AGENTS.md").read_bytes(), original[Path("AGENTS.md")])
        for key in ("settings.json", "identity.json"):
            self.assertEqual((saved / key).read_bytes(), private[Path(key)])
        for key, data in private.items():
            self.assertEqual((self.state / key).read_bytes(), data)
        result = json.loads(self.cli(REL / "scripts/workspace.py", "doctor"))
        self.assertEqual(result["version"], commander.VERSION)
        self.assertFalse(result["guide_pending"])
        self.assertFalse(result["preferences_enabled"])
        upgraded = contents(self.root)
        self.cli(*self.upgrade, "--apply")
        self.assertEqual(contents(self.root), upgraded)
        (self.state / "runs/R2.md").write_bytes(b"new work after upgrade")
        current = contents(self.state)
        self.cli(REL / "scripts/manage.py", "uninstall", "--apply")
        self.assertEqual(self.guide.read_bytes(), b"before\r\nafter\r\n")
        self.assertEqual(contents(self.state), current)
        self.cli(ROOT / "commander.py", "install", "--init", "--apply")
        self.assertEqual(contents(self.state), current)

    def test_failed_final_check_restores_managed_files(self):
        original = contents(self.root)
        before = snapshot(self.root)
        after = commander.plan(self.root, before, True)

        def fail_after_publish():
            self.assertEqual(snapshot(self.root), after)
            raise ValueError("simulated verification failure")

        with self.assertRaisesRegex(ValueError, "simulated verification failure"):
            replace(self.root, before, after, source=commander.BUNDLE, finish=fail_after_publish)
        self.assertEqual(contents(self.root), original)

    def test_v3_hand_edits_block_upgrade(self):
        for path in (self.guide, self.dest / "SKILL.md"):
            with self.subTest(path=path.name):
                saved = path.read_bytes()
                path.write_bytes(saved.replace(b"Codex Commander", b"local choice", 1)
                                 if path == self.guide else saved + b"local edit")
                edited = contents(self.root)
                self.cli(*self.upgrade, "--apply", ok=False)
                self.assertEqual(contents(self.root), edited)
                path.write_bytes(saved)


if __name__ == "__main__":
    unittest.main()
