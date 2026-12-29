"""Maintenance regressions use disposable local targets and no customer data."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from test_upgrade import ROOT, contents
import commander
from manage import REL, MANIFEST, idle, replace, snapshot
from control import execute
from runtime import fingerprint


class Maintenance(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.guide = self.root / "AGENTS.md"
        self.guide.write_bytes(b"team rules\n")
        self.old = snapshot(self.root)
        self.proposed = commander.plan(self.root, self.old, False)
        self.state = self.root / ".commander"

    def install(self, finish=None):
        replace(self.root, self.old, self.proposed, commander.BUNDLE, finish)

    def cli(self, *args, ok=True, script=None):
        p = subprocess.run([sys.executable, "-I", "-B", script or ROOT / "commander.py", *args],
                           cwd=self.root, text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout + p.stderr

    def test_rollback_conflict_preserves_user_and_backup(self):
        def concurrent_edit():
            self.guide.write_bytes(self.guide.read_bytes() + b"another editor\n")
            raise OSError("simulated disk failure")
        with self.assertRaises((ValueError, OSError)):
            self.install(concurrent_edit)
        self.assertTrue(self.guide.read_bytes().endswith(b"another editor\n"))
        stage, = self.root.glob(".commander-stage-*")
        self.assertEqual((stage / "original.md").read_bytes(), self.old.guide)
        conflict = contents(self.root)
        self.cli("repair", "--apply", ok=False)
        self.assertEqual(contents(self.root), conflict)
        # A human has exported and reconciled the extra edit before retrying.
        self.guide.write_bytes(self.proposed.guide)
        self.cli("repair", "--apply")
        self.assertEqual(snapshot(self.root), self.old)
        self.assertFalse(list(self.root.glob(".commander-stage-*")))

    def test_rollback_preserves_changed_skill(self):
        current = self.root / REL / "SKILL.md"
        def changed():
            current.write_bytes(b"local edits")
            raise OSError("simulated disk failure")
        with self.assertRaises((ValueError, OSError)):
            self.install(changed)
        self.assertEqual(current.read_bytes(), b"local edits")
        self.assertTrue(list(self.root.glob(".commander-stage-*")))
        self.cli("repair", "--apply", ok=False)

    def test_before_publish_concurrent_edit_is_preserved(self):
        original = Path.rename
        def edit(src, dest):
            if dest.name == "original.md":
                self.guide.write_bytes(b"concurrent edit")
            return original(src, dest)
        with patch.object(Path, "rename", edit):
            with self.assertRaises((ValueError, OSError)):
                self.install()
        self.assertEqual(self.guide.read_bytes(), b"concurrent edit")

    def test_missing_publish_capability_keeps_live_files(self):
        original = contents(self.root)
        with patch("manage.os.link", side_effect=OSError("hard links unsupported")):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual(contents(self.root), original)
        idle(self.root)

    def test_pre_journal_repair_quarantines_stage(self):
        self.install()
        stage = self.root / ".commander-stage-early"
        stage.mkdir()
        (stage / "new").mkdir()
        (stage / "new/part").write_bytes(b"partial")
        before = contents(self.root)
        self.cli("repair")
        self.assertEqual(contents(self.root), before)
        self.cli("repair", "--apply")
        idle(self.root)
        self.assertEqual(snapshot(self.root), self.proposed)
        converted, = self.root.glob(".commander-repaired-*")
        self.assertEqual((converted / "new/part").read_bytes(), b"partial")

    def test_U04_process_exit_at_publish_boundaries(self):
        # Exit without Python cleanup. Every checkpoint must allow read-only diagnosis
        # and restore the exact pre-install guide without activating a duplicate.
        code = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import commander
point = sys.argv[2]
rename, link, touch = Path.rename, os.link, Path.touch
def move(src, dst):
    if point == 'prepare' and dst.name == 'transaction.json':
        os._exit(71)
    result = rename(src, dst)
    if point == dst.name:
        os._exit(71)
    return result
def publish(src, dst):
    link(src, dst)
    if point == 'published' and dst.name == 'AGENTS.md':
        os._exit(71)
def ready(src):
    touch(src)
    if point == src.name == 'ready':
        os._exit(71)
Path.rename, os.link, Path.touch = move, publish, ready
sys.argv = ['commander.py','install','--apply']
commander.main()
"""
        for point in ("prepare", "transaction.json", "codex-commander", "original.md", "published", "ready"):
            with self.subTest(point=point):
                p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ROOT), point],
                                   cwd=self.root, text=True, capture_output=True)
                self.assertEqual(p.returncode, 71, p.stderr)
                frozen = contents(self.root)
                self.cli("repair")
                self.assertEqual(contents(self.root), frozen)
                self.cli("repair", "--apply")
                idle(self.root)
                self.assertEqual(snapshot(self.root), self.old)
                self.assertFalse(self.state.exists())

    def test_journalless_backup_is_never_discarded(self):
        stage = self.root / ".commander-stage-uncertain"
        stage.mkdir()
        (stage / "original.md").write_bytes(b"missing journal")
        before = contents(self.root)
        self.cli("repair", "--apply", ok=False)
        self.assertEqual(contents(self.root), before)

    def test_suspended_work_blocks_maintenance(self):
        self.install()
        self.cli("install", "--init", "--apply")
        reg = self.state / "control.json"
        instance = json.loads((self.state / "identity.json").read_bytes())["instance"]
        record = dict(instance=instance, schema=2, revision=3, grants={}, transfers={}, jobs={},
                      writes={}, seats={}, operations={}, history=[])
        reg.write_text(json.dumps(record))
        idle(self.root)
        for field, item in (("transfers", {"phase": "received"}),
                            ("jobs", {"state": "active"}), ("writes", {"state": "active"}),
                            ("operations", {"state": "unknown"}),
                            ("operations", {"state": "done"})):
            with self.subTest(field=field, item=item):
                reg.write_text(json.dumps(dict(record, **{field: {"x": item}})))
                with self.assertRaises(ValueError):
                    idle(self.root)
        reg.write_text(json.dumps(dict(record, schema=1, history=[dict(action="write", task="t")])))
        with self.assertRaises(ValueError):
            idle(self.root)
        reg.unlink()
        (self.state / "memory-pending.json").write_bytes(b"{}")
        before = contents(self.root)
        self.cli("uninstall", "--apply", ok=False)
        self.assertEqual(contents(self.root), before)

    def test_rc1_upgrade_and_protected_downgrade(self):
        self.install()
        self.cli("install", "--init", "--apply")
        marker = self.root / REL / MANIFEST
        m = json.loads(marker.read_bytes())
        m["version"] = "0.5.0-rc.1"
        marker.write_text(json.dumps(m))
        instance = json.loads((self.state / "identity.json").read_bytes())["instance"]
        reg = self.state / "control.json"
        previous = dict(schema=1, instance=instance, revision=1, enabled=False, grants={}, transfers={},
                        locks={"past": {"reason": "old"}}, history=[], seats={}, operations={})
        reg.write_text(json.dumps(previous))
        self.cli("install", "--upgrade", "--init", "--apply")
        self.assertEqual(json.loads(reg.read_bytes()), previous)
        point, = (self.state / "recovery").iterdir()
        self.assertEqual(json.loads((point / "control.json").read_bytes()), previous)
        migration = dict(root=str(self.root), instance=instance, action="upgrade_registry",
                         history_verified=True, user_request=True, identity_verified=True,
                         authority_verified=True, authorized=True, evidence="history",
                         approval="upgrade", revision=1, request="upgrade-control")
        with self.assertRaises(ValueError):
            execute(self.root, instance, dict(migration, action="mode", enabled=True), True)
        unchanged = contents(self.root)
        preview = execute(self.root, instance, migration, False)
        self.assertFalse(preview["applied"])
        self.assertEqual(preview["legacy_digest"], fingerprint(previous))
        self.assertEqual(contents(self.root), unchanged)
        applied = execute(self.root, instance, migration, True)
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["legacy_digest"], preview["legacy_digest"])
        self.assertTrue(execute(self.root, instance, migration, True)["replay"])
        migrated = json.loads(reg.read_bytes())
        self.assertEqual(migrated["schema"], 2)
        self.assertEqual(migrated["locks"], previous["locks"])
        original = contents(self.root)
        self.cli("rollback", "--point", point.name, "--apply", ok=False)
        self.assertEqual(contents(self.root), original)

    def test_legacy_tables_guard_live_handoffs_and_writes(self):
        self.install()
        self.cli("install", "--init", "--apply")
        page = self.state / "controller-state.md"
        for section, state in (("调度权", "待接管"), ("活动需求", "执行中")):
            page.write_text(f"## {section}\n| R1 | entry | QA | {state} | ... | ... |\n", encoding="utf-8")
            before = contents(self.root)
            self.cli("uninstall", "--apply", ok=False)
            self.assertEqual(contents(self.root), before)
        page.write_text("## 调度权\n| C2 | entry | instance | 在任 | ... | ... |\n", encoding="utf-8")
        idle(self.root)

    def test_real_read_only_tree(self):
        self.install()
        self.cli("install", "--init", "--apply")
        files = [self.root, *self.root.rglob("*")]
        before = contents(self.root)
        modes = [(p, p.stat().st_mode) for p in files]
        try:
            for p, mode in modes:
                p.chmod(mode & ~0o222)
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                self.skipTest("run this chmod test as non-root")
            with self.assertRaises(PermissionError):
                (self.root / "forbidden").write_bytes(b"probe")
            doctor = self.cli("doctor", script=self.root / REL / "scripts/workspace.py")
            self.assertEqual(json.loads(doctor)["context_logs"], "unverified")
            self.cli("install", "--init")
            self.cli("uninstall")
            self.cli("uninstall", "--apply", ok=False)
            self.assertEqual(contents(self.root), before)
        finally:
            for p, mode in modes:
                p.chmod(mode)

    def test_live_editor_during_automatic_restore(self):
        real = os.link
        handle = []
        def interrupt():
            handle.append(self.guide.open("ab"))
            raise OSError("disk")
        def late(src, dst):
            if Path(src).name == "original.md":
                with handle[0] as f:
                    f.write(b"late edit")
                    f.flush()
                    os.fsync(f.fileno())
            return real(src, dst)
        with patch("manage.os.link", late), self.assertRaisesRegex(ValueError, "保留现场"):
            self.install(interrupt)
        stage, = self.root.glob(".commander-stage-*")
        self.assertTrue((stage/"interrupted.md").read_bytes().endswith(b"late edit"))
        self.assertEqual(snapshot(self.root), self.old)

    def test_crash_in_retired_directory(self):
        def crash(folder, **kw):
            (Path(folder)/"transaction.json").unlink()
            raise InterruptedError()
        with patch("manage.shutil.rmtree", crash), self.assertRaises(InterruptedError):
            self.install()
        self.assertEqual(snapshot(self.root), self.proposed)
        self.assertTrue(list(self.root.glob(".commander-cleanup-*")))
        idle(self.root)
        self.cli("install","--apply")
