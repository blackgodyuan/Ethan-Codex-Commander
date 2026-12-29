import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
import subprocess
import sys
from test_upgrade import contents, ROOT
import commander
from manage import REL, exclusive, idle, snapshot
from work import efficiency
from control import execute, read
from workspace import status


class Lifecycle(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cli("install", "--init", "--apply")
        self.state = self.root / ".commander"
        self.identity = json.loads((self.state / "identity.json").read_bytes())
        self.reg = self.state / "control.json"
        self.installed = self.root / REL / "scripts"

    def cli(self, *a, ok=True, entry=None):
        p = subprocess.run(
            [sys.executable, "-I", "-B", str(entry or ROOT / "commander.py"), *a],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout + p.stderr

    def test_U01_U03_U07_offline(self):
        cfg = self.state / "settings.json"
        data = json.loads(cfg.read_bytes())
        data.pop("role_compactions")
        data["future"] = {"opaque": True}
        cfg.write_bytes(json.dumps(data).encode())
        before = contents(self.root)
        self.cli("install", "--init")
        self.cli("install", "--init", "--apply")
        doctor = json.loads(self.cli("doctor", entry=self.installed / "workspace.py"))
        self.assertFalse(doctor["enabled"])
        self.assertFalse(self.reg.exists())
        self.assertEqual(doctor["desktop_threads"], "unverified")
        self.assertEqual(contents(self.root), before)
        with patch("pathlib.Path.write_bytes", side_effect=PermissionError):
            self.assertEqual(status(self.root), "ready")
            self.assertEqual(read(self.state, self.identity["instance"])["revision"], 0)

    def test_U04_busy_and_disk(self):
        d = dict(
            self.identity,
            action="mode",
            request="1",
            revision=0,
            enabled=True,
            authorized=True,
            approval="user",
            identity_verified=True,
            user_request=True,
        )
        with exclusive(self.root):
            self.cli("uninstall", "--apply", ok=False)
        with patch("control.os.link", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                execute(self.root, self.identity["instance"], d, True)
        self.assertFalse(self.reg.exists())
        execute(self.root, self.identity["instance"], d, True)
        row = json.loads(self.reg.read_bytes())
        for change in (
            {"seats": {"QA": {"status": "released"}}},
            {"operations": {"key": {"state": "unknown"}}},
            {"grants": {"id": {"active": True}}},
        ):
            self.reg.write_text(json.dumps(dict(row, **change)))
            with self.assertRaises(ValueError):
                idle(self.root)

    def test_U04_crash_between_renames(self):
        before = contents(self.root)
        script = self.root.parent / ("crash-" + self.root.name + ".py")
        self.addCleanup(script.unlink, missing_ok=True)
        script.write_text(
            """import sys,os
sys.path.insert(0,%r)
import commander
from pathlib import Path
rename=Path.rename
def interrupt(src,dest):
    result=rename(src,dest)
    if dest.name=='old':
        os._exit(71)
    return result
Path.rename=interrupt
commander.main()
"""
            % str(ROOT)
        )
        self.cli("uninstall", "--apply", entry=script, ok=False)
        self.assertFalse((self.root / REL).exists())
        interrupted = contents(self.root)
        self.cli("repair")
        self.assertEqual(contents(self.root), interrupted)
        self.cli("repair", "--apply")
        self.assertTrue(snapshot(self.root).manifest)
        for path, body in before.items():
            self.assertEqual((self.root / path).read_bytes(), body)

    def test_U05_U06_retained_lock(self):
        d = dict(
            self.identity,
            action="mode",
            request="1",
            revision=0,
            enabled=True,
            authorized=True,
            approval="user",
            identity_verified=True,
            user_request=True,
        )
        execute(self.root, self.identity["instance"], d, True)
        row = json.loads(self.reg.read_bytes())
        row["locks"]["before"] = {"reason": "old"}
        self.reg.write_text(json.dumps(row))
        before = contents(self.state)
        self.cli("uninstall", "--apply", entry=self.installed / "manage.py")
        self.cli("install", "--init", "--apply")
        self.assertEqual(before, contents(self.state))

    def test_T06_T08(self):
        text = "\n".join(str(i) * 30 for i in range(7))
        row = dict(role="QA", stage="test", window="1", text=text, response="same")
        d = dict(kind="overlap", entries=[row, dict(row, images=1), dict(row, window="2")], detail=True)
        out = efficiency(d, {})
        self.assertEqual(out["overlap"], 210)
        self.assertEqual(out["images"], 1)
        self.assertFalse(out["detail"][0]["attributable"])
        self.assertIsNone(out["savings"])
        models = {"CTRL": {"name": "fixed", "reasoning": "xhigh"}}
        for kind in ("retry", "read", "screenshot", "wait"):
            r = efficiency(
                dict(kind=kind, count=2, fingerprint="s", previous="s"),
                dict(models=models, feedback={kind: 2}),
            )
            self.assertEqual(r["models"], models)
            self.assertTrue(r["signal"])

    def test_T08_no_quality_trade(self):
        from benchmark import plan, compare, CONDITIONS, FIELDS, ERRORS

        data = plan()
        for pair in data:
            for k in pair["order"]:
                pair[k] = dict(
                    dict.fromkeys(CONDITIONS, "same"),
                    **dict.fromkeys(FIELDS, 1),
                    **dict.fromkeys(ERRORS, 0),
                    roles={"CTRL": 1, "QA": 1},
                    cases=["a"],
                    detected=["b"],
                    complete=True,
                    overheads_included=True,
                )
        self.assertEqual(compare(data)["cold"]["min_median_max"]["candidate"]["total"], [2] * 3)
        data[0]["candidate"]["downgrade"] = 1
        with self.assertRaises(ValueError):
            compare(data)

    def test_installed_controls_and_scoped_usage(self):
        from test_chain import encode
        from test_checks import tokens

        checks = self.installed / "checks.py"

        def invoke(action, data, *args):
            proc = subprocess.run(
                [sys.executable, "-I", "-B", checks, action, "--project", ".", *args],
                input=json.dumps(dict(self.identity, **data)),
                text=True,
                capture_output=True,
                cwd=self.root,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        initial = invoke("control", dict(action="status"))
        self.assertEqual(initial["revision"], 0)
        auth = dict(approval="request", authorized=True, identity_verified=True, user_request=True)
        d = dict(auth, request="enable", action="mode", enabled=True, revision=0)
        self.assertFalse(invoke("control", d)["applied"])
        self.assertFalse(self.reg.exists())
        self.assertTrue(invoke("control", d, "--apply")["applied"])
        role = dict(
            auth,
            action="register",
            request="actor",
            authority_verified=True,
            seat="CTRL",
            role="CTRL",
            number=1,
            generation="CTRL-001",
            history_verified=True,
            thread="one",
            locked=False,
            revision=1,
        )
        invoke("control", role, "--apply")
        folder = self.root / "2026/01/01"
        folder.mkdir(parents=True)
        log = folder / "rollout-one-extra.jsonl"
        log.write_bytes(
            encode([dict(type="session_meta", payload=dict(id="one", cwd=str(self.root))), tokens(10)])
        )
        args = [
            "--thread",
            "one",
            "--role",
            "controller",
            "--log-root",
            str(self.root),
            "--date",
            "2026-01-01",
        ]
        r = invoke("usage", role, *args, "--policy", "--save")
        self.assertEqual(r["action"], "continue")
        before = contents(self.root)
        self.assertTrue(invoke("usage", role, *args, "--policy")["incremental"])
        self.assertEqual(invoke("evidence", dict(check="route", kind="audit"))["roles"], {})
        self.assertTrue(
            invoke("feedback", dict(kind="retry", count=2, fingerprint="s", previous="s"))["signal"]
        )
        self.assertEqual(contents(self.root), before)
        from test_checks import compact
        with log.open("ab") as f:
            f.write(encode([compact(i) for i in range(1,5)]) + b"{")
        partial = invoke("usage", role, *args, "--policy", "--save")
        self.assertEqual(partial["action"], "handoff_pending")
        self.assertIn("one", invoke("control", dict(action="status"))["locks"])
        for cursor in (self.state/"cursors").glob("*.json"):
            cursor.unlink()
        log.write_bytes(encode([dict(type="session_meta", payload=dict(id="one",cwd=str(self.root))),tokens(10)]))
        self.assertEqual(invoke("usage", role, *args, "--policy")["action"], "handoff_pending")
