"""Exercise the installed Skill with an isolated project and no network."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SOURCE = Path(__file__).resolve().parents[1]
SCRIPTS = Path(".agents/skills/codex-commander/scripts")


class Domains(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.state = self.project / ".commander"
        self.cfg = self.state / "settings.json"
        self.index = self.state / "domains/index.md"
        self.installer = SOURCE / "commander.py"
        self.run_cmd(self.installer, "install", "--init", "--apply")

    def run_cmd(self, *args, payload=None, ok=True):
        result = subprocess.run([sys.executable, "-I", "-B", *args], cwd=self.project,
                                text=True, capture_output=True,
                                input=json.dumps(payload) if payload is not None else None)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def domains(self, *args, **kwargs):
        out = self.run_cmd(SCRIPTS / "domains.py", *args, **kwargs)
        return json.loads(out) if out else None

    def test_one_time_guide_only_after_ack(self):
        before = self.cfg.read_bytes()
        self.assertTrue(self.domains("plan")["guide"])
        self.domains("ack-guide")
        self.run_cmd(SCRIPTS / "workspace.py", "doctor")
        self.domains("plan", "--mode", "C", ok=False)
        self.assertEqual(before, self.cfg.read_bytes())
        self.domains("ack-guide", "--apply")
        self.assertIsNone(self.domains("plan")["guide"])
        self.run_cmd(SCRIPTS / "manage.py", "uninstall", "--apply")
        self.run_cmd(self.installer, "install", "--init", "--apply")
        self.assertIsNone(self.domains("plan")["guide"])

    def test_scopes_are_transient(self):
        initial = self.index.read_bytes()
        self.assertTrue(self.domains("plan", "--mode", "B")["confirm_before_full_analysis"])
        selected = self.domains("plan", "--mode", "C", "--target", "订单", "--target", "权限")
        self.assertEqual(selected["targets"], ["订单", "权限"])
        self.domains("plan", "--target", "不明确", ok=False)
        self.assertEqual(self.domains("plan")["scope"], "A")
        self.assertEqual(initial, self.index.read_bytes())

    def test_partial_overrides_and_disabled_reinstall(self):
        base = self.domains("show")
        self.assertTrue(base["enabled"])
        self.domains("set", "--apply", payload={"heroes": {"QA": "先锋"}})
        self.domains("set", "--apply", payload={"language": "English"})
        self.domains("off", "--apply")
        self.run_cmd(SCRIPTS / "manage.py", "uninstall", "--apply")
        self.run_cmd(self.installer, "install", "--init", "--apply")
        self.assertEqual(self.domains("show")["active"], {})
        active = self.domains("on", "--apply")["preferences"]["active"]
        self.assertEqual(active["heroes"]["QA"], "先锋")
        self.assertEqual(active["heroes"]["PM"], base["active"]["heroes"]["PM"])
        self.assertEqual(active["language"], "English")
        self.assertEqual(self.domains("restore", "--apply")["preferences"], base)

    def test_invalid_preferences_not_overwritten(self):
        before = self.cfg.read_bytes()
        for invalid in ({"id": "test"}, {"heroes": {"OTHER": "x"}}, {"enabled": 0},
                        {"language": "a\nb"}, {"styles": []}):
            self.domains("set", "--apply", payload=invalid, ok=False)
            self.assertEqual(self.cfg.read_bytes(), before)
        cfg = json.loads(before)
        cfg["preferences"] = False
        self.cfg.write_text(json.dumps(cfg))
        self.run_cmd(self.installer, "install", "--init", "--apply", ok=False)
        self.assertIs(json.loads(self.cfg.read_bytes())["preferences"], False)

    def test_old_optional_index_lazily_initialized(self):
        self.index.unlink()
        self.index.parent.rmdir()
        self.assertFalse(self.domains("init-index")["present"])
        self.assertTrue(self.domains("init-index", "--apply")["present"])
        self.index.write_bytes(b"hand-maintained")
        self.domains("init-index", "--apply")
        self.assertEqual(self.index.read_bytes(), b"hand-maintained")

    def test_reject_redirected_index(self):
        self.index.unlink()
        self.index.symlink_to(self.cfg)
        self.domains("init-index", "--apply", ok=False)

    def test_stats_boundaries(self):
        file = self.state / "runs/current.md"
        self.assertIsNone(self.domains("stats")["reuse_percent"])
        rows = []
        for i, kind in enumerate(["new"] * 2 + ["reuse"] * 6 + ["handoff"]):
            value = dict(date="2026-03-01", task=str(i), id=str(i), kind=kind, role="BE", domain="orders")
            rows.append("派单记录 " + json.dumps(value))
        file.write_text("\n".join(rows + [rows[0], "派单记录 invalid"]), encoding="utf-8")
        (file.parent / "old.md").write_text(rows[1].replace("03-01", "01-01"), encoding="utf-8")
        (file.parent / "missing.md").write_text("legacy")
        report = self.domains("stats", "--last", "1")
        self.assertEqual(report["runs"], ["current.md"])
        self.assertEqual(report["totals"], dict(new=2, reuse=6, handoff=1, unknown=1))
        self.assertEqual(report["roles"]["BE"], report["domains"]["orders"])
        self.assertEqual(report["created_threads"], 3)
        self.assertEqual(report["reuse_percent"], 75)
        self.assertEqual(report["unclassified_files"], ["missing.md"])

    def test_stats_no_history_guessing(self):
        record = self.state / "runs/conflict.md"
        line = '派单记录 {"date":"2026-01-01","task":"A","id":"aa","kind":"new","role":"QA"}'
        record.write_text(line + "\n" + line.replace("new", "reuse"), encoding="utf-8")
        self.assertIsNone(self.domains("stats")["reuse_percent"])
        record.unlink()
        record.symlink_to(self.cfg)
        self.domains("stats", ok=False)

    def test_restore_and_clear_are_distinct(self):
        self.domains("set", "--apply", payload={"language": "English"})
        self.domains("restore", "--apply")
        self.assertNotEqual(self.domains("show")["active"]["language"], "English")
        self.domains("on", "--apply")
        self.assertEqual(self.domains("show")["active"]["language"], "English")
        self.domains("clear", "--apply")
        self.assertNotIn("preferences", json.loads(self.cfg.read_bytes()))

    def test_dated_conflict_does_not_select_older_round(self):
        recent = self.state / "runs/recent.md"
        line = '    派单记录 {"date":"2026-01-02","task":"A","id":"aa","kind":"new","role":"QA"}'
        recent.write_text(line + "\n" + line.replace("new", "reuse"), encoding="utf-8")
        (recent.parent / "older.md").write_text(line.replace("01-02", "01-01"), encoding="utf-8")
        result = self.domains("stats", "--last", "1")
        self.assertEqual(result["runs"], ["recent.md"])
        self.assertEqual(result["issues"]["recent.md"]["conflicts"], 1)
        self.assertIsNone(result["reuse_percent"])

    def test_unverified_version_stops_upgrade(self):
        marker = self.project / SCRIPTS.parent / ".commander-install.json"
        data = json.loads(marker.read_bytes())
        for version in ("0.2.0", "9.9.9", None):
            if version:
                data["version"] = version
            else:
                data.pop("version")
            marker.write_text(json.dumps(data))
            before = marker.read_bytes()
            self.run_cmd(self.installer, "install", "--upgrade", "--apply", ok=False)
            self.assertEqual(marker.read_bytes(), before)
