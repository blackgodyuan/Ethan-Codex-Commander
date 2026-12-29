"""Disposable synthetic fixtures. No access to client sessions or other projects."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from test_checks import compact, tokens
from test_chain import CFG, missing, response
from runtime import QUESTIONS, scan

HERE = Path(__file__).resolve().parents[1]
SCRIPTS = Path(".agents/skills/codex-commander/scripts")
POLICY = dict(temporary=False, can_compact=False, estimate=6500, reserve=4000)


def encode(rows, start=0):
    return b"".join((json.dumps(dict(r, ordinal=i), ensure_ascii=False) + "\n").encode()
                    for i, r in enumerate(rows, start))


def head(root, name, **kw):
    return dict(type="session_meta", payload=dict(id=name, cwd=str(root), **kw))


def scene(root):
    blank = dict(type="event_msg", payload=dict(type="note", text="完整"))
    new = [head(root, "new", context_window={"window_id": "0"})] + [missing()] * 72
    new += [dict(response("r", 10, 3, 8, 2), payload=dict(response("r", 10, 3, 8, 2)["payload"], thread_id="new"))]
    (root / "new").write_bytes(encode(new + [blank] * (710 - len(new))))
    first = [head(root, "old"), compact(1)] + [blank] * 1488
    raw = encode(first)
    tail = encode([blank] * 55, len(first))
    (root / "parent").write_bytes(raw + tail)
    base = dict(thread_id="old", end_ordinal_exclusive=len(first), end_byte_offset=len(raw))
    child = [head(root, "old", history_base=base)] + [compact(n) for n in range(2, 9)]
    (root / "child").write_bytes(encode(child + [blank] * (12128 - len(first) - len(child)), len(first)))
    return len(tail)


def marker(instance, value, name="current"):
    return ("<!-- commander-" + name + " " + json.dumps(dict(value, instance=instance), sort_keys=True)
            + " -->\n").encode()


def material(state, instance, stale=False, new=None):
    new = new or dict(task="B", version="v2", evidence="published")
    old = dict(task="A", version="v1", evidence="local") if stale else new
    record = b"Evidence\n" + marker(instance, new, "result")
    (state / "runs/B.md").write_bytes(record)
    source = dict(new, record="B.md", sha256=sha256(record).hexdigest())
    (state / "controller-state.md").write_bytes(b"Authority\n" + marker(instance, source))
    (state / "memory").mkdir(exist_ok=True)
    for name in ("overview.md", "memory/CTRL.md"):
        (state / name).write_bytes(b"Prior decisions\r\n" + marker(instance, old))
    return dict(authoritative=new, pointers=dict(overview=old, memory=old))


def tree(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class Site(TestCase):
    installer = HERE / "commander.py"

    def cli(self, script, *args, data=None, ok=True):
        p = run([sys.executable, "-I", "-B", script, *args], cwd=self.root,
                input=json.dumps(data), capture_output=True, text=True)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(p.returncode == 0, ok, (args, p.stdout, p.stderr))
        return p.stdout or p.stderr

    def check(self, action, *args, data=None, ok=True):
        return json.loads(self.cli(SCRIPTS/"checks.py", action, "--project", ".", *args, data=data, ok=ok))

    def control(self, action, apply=False, ok=True, **kw):
        d = dict(self.base, action=action, request=action + str(self.rev), revision=self.rev)
        d.update(kw)
        result = self.check("control", *(["--apply"] if apply else []), data=d, ok=ok)
        if apply and ok:
            self.rev = result["revision"]
        return result

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.state = self.root / ".commander"
        (self.root / "AGENTS.md").write_bytes(b"custom rules\r\n")
        self.cli(self.installer, "install", "--init", "--apply")
        config = self.state / "settings.json"
        config.write_text(json.dumps(dict(json.loads(config.read_bytes()), persistent_mode=True,
                                          preferences=dict(enabled=False, language="en"))))
        instance = json.loads((self.state / "identity.json").read_bytes())["instance"]
        self.rev = 0
        self.base = dict(root=str(self.root), instance=instance, approval="appointment",
                         authorized=True, authority_verified=True, identity_verified=True, task="B", version="v2")
        self.control("mode", True, user_request=True, enabled=True)
        for role in ("CTRL", "PM", "FE", "BE", "QA", "REV", "OPS"):
            self.control("register", True, seat=role, role=role, thread="old" if role == "CTRL" else role,
                         number=1, generation=role + "-001", locked=role in ("CTRL", "QA", "REV"),
                         history_verified=True)
            if role != "CTRL":
                (self.state / "runs" / (role + ".md")).write_text(role)
        self.assertEqual(self.rev, 8)
        for role in ("PM", "FE", "BE", "QA", "REV", "OPS"):
            seq = [head(self.root, role), compact(1)]
            if role != "OPS":
                seq.append(compact(2))
            (self.root / role).write_bytes(encode(seq))
        self.tail = scene(self.root)
        self.index = material(self.state, instance, True)
        self.stop = dict(handoff="change", thread="old", generation="CTRL-001", seat="CTRL",
                         reason="locked", pending=[], boundaries="original", rollback="hold",
                         evidence="receipt", next_owner="new", inflight_checked=True)

    def usage(self, who, *paths):
        return self.check("usage", "--thread", who, "--role", "controller", "--policy", *paths,
                          data=dict(POLICY, prior_lock=who == "old"))

    def proposal(self):
        new, old = self.usage("new", "new"), self.usage("old", "parent", "child")
        def proof(name, gen, result, files):
            return dict(thread=name, generation=gen, latest_verified=True, policy=POLICY,
                        identity_verified=True, authority_verified=True, tip=result.get("tip"),
                        files=[str(self.root / f) for f in files])
        return dict(self.stop, receiver=proof("new", "CTRL-002", new, ["new"]),
                    origin=proof("old", "CTRL-001", old, ["child", "parent"]),
                    receiver_authorized=True, checks=dict.fromkeys(QUESTIONS, True),
                    references={k: "checked-" + k for k in QUESTIONS},
                    index=self.index, indexes_verified=True)

    def test_WIN_01(self):
        result = self.usage("new", "new")
        self.assertEqual(result["action"], "verify")
        self.assertIsNone(result["compactions"])
        self.assertIsNone(result.get("tip"))
        self.assertEqual(result.get("observed_compactions"), 0)
        self.assertEqual(result["file_prefix"]["lines"], 710)
        self.assertEqual((result["first_gap"], result["missing_usage"]), ([1, 2], 72))
        self.assertIn("window_id", result["reason"])

    def test_LOG_01(self):
        r = self.usage("old", "parent", "child")
        self.assertEqual((r["action"], r["compactions"]), ("handoff_pending", 8))
        self.assertEqual(r["file_prefix"]["lines"], 12128)
        self.assertEqual(r["lock"]["reason"], "historical")
        self.assertEqual(r["excluded_tail_bytes"], self.tail)
        self.assertEqual(self.usage("old", "child", "parent")["tip"], r["tip"])
        meter = self.check("meter", "--thread", "old", "child", "parent")
        self.assertEqual(meter["end"], 12128)
        self.assertEqual(meter["file_prefix"], r["file_prefix"])
        for role in ("PM", "FE", "BE", "QA", "REV", "OPS"):
            fact = self.check("usage", "--thread", role, "--role", role, role)
            self.assertEqual(fact["compactions"], 1 if role == "OPS" else 2)
            self.assertEqual(fact["action"], "handoff_pending" if role in ("QA", "REV") else "verify")
            self.assertIsNone(fact["remaining"])

    def test_IDX_01_CTRL_01(self):
        initial = tree(self.root)
        index = self.check("evidence", data=dict(self.base, check="pointers", **self.index))
        self.assertEqual((len(index["preview"]), index["missing"], index["written"]), (2, [], False))
        for operation in ("write", "memory"):
            self.assertIn("旧锁", self.control("grant", True, False, operation=operation, **self.stop)["reason"])
        preview = self.control("stop", **self.stop)
        self.assertEqual((preview["phase"], preview["applied"]), ("stopped", False))
        self.assertEqual(tree(self.root), initial)
        d = self.proposal()
        report = self.control("preflight", **d)
        self.assertTrue(report["can_stop"])
        self.assertFalse(report["ready"] or report["can_receive"] or report["can_yield"] or report["can_switch"])
        self.assertEqual(len(report["indexes"]["preview"]), 2)
        self.assertIn("window_id", report["receiver"]["reason"])
        self.cli(self.installer, "install", "--upgrade", "--init")
        self.assertEqual(tree(self.root), initial)
        self.control("stop", True, False, **d)
        self.assertEqual(self.control("status")["transfers"], {})

    def test_CTRL_04_no_stranding(self):
        self.control("stop", True, False, **self.stop)
        self.assertEqual(self.control("status")["transfers"], {})

    def ready_logs(self):
        (self.root / "new").write_bytes(encode([head(self.root, "new", context_window=dict(window_id="0")),
                                               tokens(120000)]))
        return self.proposal()

    def test_IDX_02_CTRL_02_03_04(self):
        d = self.ready_logs()
        initial = self.control("status")
        history = tree(self.state / "runs")
        protected = {name: (self.state / name).read_bytes() for name in ("overview.md", "memory/CTRL.md")}
        fake = dict(authoritative=self.index["authoritative"],
                    pointers=dict.fromkeys(("overview", "memory"), self.index["authoritative"]))
        self.assertFalse(self.control("preflight", **dict(d, index=fake))["ready"])
        fix = dict(d, owner_verified=True, request="amend")
        preview = self.control("repair_indexes", **fix)
        self.assertEqual(len(preview["plan"]["changes"]), 2)
        self.control("repair_indexes", True, False, **fix)
        self.control("repair_indexes", False, False, **dict(fix, receiver=dict(d["receiver"], files=d["origin"]["files"])))
        fix.update(user_request=True, maintenance_approval="separate", transaction=preview["transaction"])
        result = self.control("repair_indexes", True, **fix)
        self.assertTrue(result["verified"])
        self.assertTrue(self.control("repair_indexes", True, **fix)["replay"])
        for name, body in protected.items():
            self.assertTrue((self.state / name).read_bytes().startswith(body))
        self.assertEqual(self.control("status")["locks"], initial["locks"])
        self.assertEqual(self.control("status")["transfers"], {})
        d["index"] = fake
        self.assertTrue(self.control("preflight", **d)["formal_stop_ready"])
        self.control("stop", True, False, **dict(d, revision=8))
        self.control("preflight", True, False, **d)
        for step, phase in zip(("stop", "receive", "yield", "take", "confirm"),
                               ("stopped", "received", "released", "confirming", "complete")):
            args = dict(d)
            if step in ("receive", "take", "confirm"):
                args.update(thread="new", generation="CTRL-002")
            if step == "yield":
                args["stopped"] = True
                config = self.state / "settings.json"
                old_config = config.read_bytes()
                config.write_text(json.dumps(dict(json.loads(old_config), guide_shown=True)))
                self.assertFalse(self.control("preflight", **args)["ready"])
                config.write_bytes(old_config)
            if step == "confirm":
                args["readback"] = True
                real = self.state / "overview.md"
                saved = real.read_bytes()
                real.write_bytes(protected["overview.md"])
                self.control("confirm", True, False, **args)
                self.assertEqual(self.control("status")["seats"]["CTRL"]["status"], "confirming")
                real.write_bytes(saved)
            report = self.control("preflight", **args)
            self.assertEqual(report["resume"], step, report)
            if step == "receive":
                self.control("repair_indexes", True, False, **fix)
                self.control("receive", True, False, **dict(args, boundaries="changed"))
                self.control("receive", True, False, **dict(args, thread="someone"))
                self.control("take", True, False, **args)
                log = self.root / "new"
                with log.open("ab") as stream:
                    stream.write(encode([tokens(140000)], 2))
                self.assertFalse(self.control("preflight", **args)["ready"])
                self.control("receive", True, False, **args)
                self.cli(self.installer, "install", "--upgrade", "--init", ok=False)
                self.rev = self.control("status")["revision"]
                d["receiver"]["tip"] = self.usage("new", "new")["tip"]
            self.assertEqual(self.control(step, True, **args)["phase"], phase)
            self.assertTrue(self.control(step, True, **args)["replay"])
            status = self.control("status")
            self.assertEqual(status["transfers"]["change"]["phase"], phase)
            self.assertEqual(status["locks"], initial["locks"])
            self.assertTrue(status["persistent"] and status["enabled"])
            self.assertFalse(status["grants"] or status["operations"] or status.get("jobs"))
            if phase != "complete":
                self.assertNotEqual(status["seats"]["CTRL"]["status"], "active")
                self.cli(self.installer, "install", "--init", "--upgrade", ok=False)
        self.assertEqual(status["seats"], dict(initial["seats"], CTRL=dict(
            initial["seats"]["CTRL"], thread="new", generation="CTRL-002")))
        self.assertEqual(tree(self.state / "runs"), history)
        self.assertEqual(len(history), 7)
        self.assertEqual(len(status["floors"]["old"]["windows"]), 9)


class Recovery(TestCase):
    """Inject process interruptions inside the actual installed CLI's project."""
    def setUp(self):
        self.site = site = Site()
        site.setUp()
        self.addCleanup(site.doCleanups)
        self.root, self.state = site.root, site.state
        self.args = dict(site.base, **site.ready_logs(), action="repair_indexes", owner_verified=True,
                         request="repair", revision=8)
        self.call = lambda d, apply=True: self.run_request(d, apply)
        preview = self.call(self.args, False)
        self.args.update(transaction=preview["transaction"], user_request=True, maintenance_approval="separate")

    def run_request(self, request, apply):
        from control import execute
        return execute(self.root, self.site.base["instance"], request, apply)

    def interrupt(self):
        from unittest.mock import patch
        import pointer_tx
        real = pointer_tx.write_one
        def interruption(*args):
            real(*args)
            raise OSError("interrupted")
        with patch("pointer_tx.write_one", side_effect=interruption), self.assertRaises(OSError):
            self.call(self.args)
        self.assertEqual(len(self.site.check("evidence", data=dict(self.site.base,
                         check="current_indexes"))["preview"]), 1)
        self.assertTrue(self.site.control("status")["index_pending"])

    def test_IDX_02_resume_after_one(self):
        self.interrupt()
        snapshot = tree(self.root)
        self.assertTrue(self.call(self.args, False)["resume"])
        for change in (dict(thread="new"), dict(maintenance_approval="other"), dict(approval="other"),
                       dict(handoff="new"), dict(request="new"), dict(revision=9), dict(task="A")):
            with self.assertRaises(ValueError):
                self.call(dict(self.args, **change))
        self.site.cli(self.site.installer, "install", "--upgrade", ok=False)
        self.site.control("mode", True, False, enabled=False, user_request=True)
        self.assertEqual(snapshot, tree(self.root))
        self.assertTrue(self.site.check("control", "--apply", data=self.args)["verified"])
        self.assertFalse(self.site.control("status")["index_pending"])
        self.assertFalse(self.site.control("status")["transfers"])

    def test_IDX_02_third_party_and_authority(self):
        self.interrupt()
        for name in ("overview.md", "memory/CTRL.md", "runs/B.md", "controller-state.md"):
            path = self.state / name
            before = path.read_bytes()
            path.write_bytes(before + b"other change\n")
            snapshot = tree(self.root)
            with self.assertRaises(ValueError):
                self.call(self.args)
            self.assertEqual(tree(self.root), snapshot)
            path.write_bytes(before)

    def test_IDX_02_before_publish_and_after_commit(self):
        import pointer_tx
        from unittest.mock import patch
        real = pointer_tx.publish
        def cancel(path, body):
            if path.name != pointer_tx.PENDING:
                raise OSError("interrupt after moving original")
            real(path, body)
        with patch("pointer_tx.publish", side_effect=cancel), self.assertRaises(OSError):
            self.call(self.args)
        with patch.object(Path, "unlink", autospec=True, side_effect=OSError("cleanup")), self.assertRaises(OSError):
            self.call(self.args)
        # The orphan hard link has to match the exact pending bytes.
        from control import persist
        def after_commit(*args):
            persist(*args)
            raise OSError("receipt saved")
        with patch("control.persist", side_effect=after_commit), self.assertRaises(OSError):
            self.call(self.args)
        self.assertTrue(self.site.control("status")["index_pending"])
        self.assertTrue(self.call(self.args)["replay"])
        self.assertEqual(self.site.control("status")["revision"], 9)
        self.assertTrue(self.call(self.args)["replay"])
        self.assertEqual(len(self.site.control("status")["index_receipts"]), 1)

    def test_IDX_01_unsafe_missing_custom(self):
        from indexes import inspect
        def current(cfg=None):
            return inspect(self.state, self.site.base["instance"], cfg or {})
        self.assertEqual(current({"required_indexes":["custom"]})["missing"], ["custom"])
        path = self.state / "overview.md"
        original = path.read_bytes()
        path.write_bytes(original.replace(b'"v1"', b'"v2"').replace(b'"A"', b'"B"'))
        row = next(p for p in current()["preview"] if p["pointer"] == "overview")
        self.assertNotEqual(row["old"]["evidence"], row["new"]["evidence"])
        for data in (b"current B\n", original * 2, original + b"unclear\n",
                     original.replace(b'"task"', b'"historical":true,"task"')):
            path.write_bytes(data)
            self.assertTrue(current()["errors"])
            with self.assertRaises(ValueError):
                self.call(self.args)
        path.unlink()
        self.assertIn("overview", current()["missing"])
        path.symlink_to(self.state / "memory/CTRL.md")
        self.assertTrue(current()["blocked"])

    def test_IDX_01_custom_survives_config_change(self):
        from indexes import inspect
        authority = self.state / "controller-state.md"
        authority.write_bytes(authority.read_bytes().replace(b'"record":', b'"required_indexes":["review"], "record":'))
        instance = self.site.base["instance"]
        self.assertIn("review", inspect(self.state, instance, {})["missing"])
        (self.state / "indexes").mkdir()
        extra = self.state / "indexes/review.md"
        extra.write_bytes(marker(instance, self.site.index["pointers"]["memory"]))
        result = inspect(self.state, instance, {})
        self.assertEqual(len(result["preview"]), 3)
        with self.assertRaises(ValueError):
            self.call(self.args, False)
        extra.write_bytes(marker(instance, self.site.index["authoritative"]))
        self.assertEqual(len(self.call(self.args, False)["plan"]["changes"]), 2)

    def test_CTRL_03_unknown_operations_or_pending_memory(self):
        from control import read
        from handoff import check
        from workspace import settings
        cfg = settings(self.state / "settings.json")
        doc = read(self.state, self.site.base["instance"])
        doc["operations"]["external"] = dict(state="unknown")
        self.assertFalse(check(self.root, doc, self.args, cfg)["can_stop"])
        (self.state / "memory-pending.json").write_bytes(b"{}")
        self.assertFalse(self.site.control("preflight", **self.site.proposal())["can_stop"])
        with self.assertRaises(ValueError):
            self.call(self.args)


class Format(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a, self.b, self.c, self.cursor = (self.root / x for x in ("a", "b", "c", "cursor"))

    def read(self, *files, save=False, role="controller", **kw):
        return scan(list(files) or [self.a], self.root, "one", role, CFG, kw, self.cursor, save)

    def test_WIN_02_sources(self):
        t = tokens(100)
        t["payload"]["context_window"] = t.pop("context_window")
        h = head(self.root, "one", context_window=dict(window_id="0"))
        self.a.write_bytes(encode([h, t]))
        self.assertEqual((self.read()["compactions"], self.read()["action"]), (0, "continue"))
        for bad in (dict(t, context_window=dict(window_id="1")), tokens(5, 2),
                    dict(t, payload=dict(t["payload"], info=dict(total_token_usage=dict(total_tokens=1))))):
            self.a.write_bytes(encode([h, bad]))
            self.assertEqual(self.read()["action"], "verify")
        self.a.write_bytes(encode([h, t, dict(type="compacted", payload=dict(status="pending")),
                                   dict(type="message", payload=compact(1))]))
        self.assertEqual(self.read()["compactions"], 0)
        self.a.write_bytes(encode([h, t, compact(1), compact(1), tokens(40, 1)]))
        result = self.read()
        self.assertEqual((result["action"], result["compactions"], result["replays"]), ("verify_recovery", 1, 1))
        self.a.write_bytes(encode([h, t, compact(2)]))
        self.assertEqual(self.read()["action"], "verify")

    def test_WIN_03_raw_boundaries(self):
        for role, cap in dict(controller=3, PM=2, FE=2, BE=2, QA=1, REV=1, OPS=1).items():
            recovery = dict(dict.fromkeys(QUESTIONS, True), thread="one", window_id=str(cap), risk="normal")
            for value in (699999, 700000, 700001, 799999, 800000, 800001):
                with self.subTest(role=role, value=value):
                    seq = [head(self.root, "one")] + [compact(n + 1) for n in range(cap)]
                    self.a.write_bytes(encode(seq + [tokens(value, cap)]))
                    r = self.read(role=role, recovery=recovery)
                    self.assertEqual(bool(r["warnings"]), value >= 700000)
                    self.assertEqual(bool(r["lock"]), value >= 800000)
                    self.assertEqual(r["percent"], 70 if value < 750000 else 80)
                    self.a.write_bytes(encode(seq + [tokens(value, cap), tokens(1, cap), compact(cap+1)]))
                    self.assertEqual(self.read(role=role)["lock"]["reason"],
                                     "threshold" if value >= 800000 else "extra_compaction")

    def chain(self):
        self.first = encode([head(self.root, "one"), dict(type="message", payload={"text":"中"}),
                             response("a", 80, 40, 15, 3), compact(1)])
        self.a.write_bytes(self.first + encode([compact(2), compact(3)], 4))
        self.base = dict(thread_id="one", end_ordinal_exclusive=4, end_byte_offset=len(self.first))
        self.second = encode([head(self.root, "one", history_base=self.base), compact(2),
                              response("a", 80, 40, 15, 3)], 4)
        self.b.write_bytes(self.second + encode([compact(3)], 7))
        link = dict(self.base, end_ordinal_exclusive=7, end_byte_offset=len(self.second),
                    prefix_sha256=sha256(self.second).hexdigest(), offset_basis="parent_decoded_bytes")
        self.last = encode([head(self.root, "one", history_base=link), compact(3), compact(4), tokens(4, 4),
                            response("b", 75, 40, 9, 3)], 7)
        self.c.write_bytes(self.last)
        return [self.c, self.a, self.b]

    def test_LOG_01_byte_exact(self):
        # Match the sample dimensions only in this test. Derive the actual offset from the bytes.
        scene(self.root)
        parent, child = self.root / "parent", self.root / "child"
        lines = parent.read_bytes().splitlines(keepends=True)
        offset = sum(map(len, lines[:1490]))
        lines[2] = lines[2].replace(b'"text": "', b'"text": "' + b"x" * (5922721 - offset))
        parent.write_bytes(b"".join(lines))
        prefix = b"".join(lines[:1490])
        self.assertEqual(len(prefix), 5922721)
        child.write_bytes(child.read_bytes().replace(str(offset).encode(), str(len(prefix)).encode(), 1))
        result = scan([child, parent], self.root, "old", "controller", CFG)
        self.assertEqual(result["compactions"], 8)
        self.assertEqual(result["lock"]["at"], [2, 4])
        self.assertEqual(result["history"]["prefix"][0][2:], [len(prefix), sha256(prefix).hexdigest()])

    def test_LOG_02_three_segments(self):
        from meter import report, rollup
        files = self.chain()
        r = self.read(*files)
        self.assertEqual((r["compactions"], r["lock"]["at"]), (4, [3, 3]))
        self.assertEqual(self.read(*files, prior_lock={"reason":"older"})["lock"]["reason"], "older")
        row = report(files, self.root, "one", 0)
        self.assertEqual((row["replays"], row["end"]), (1, 12))
        self.assertEqual(row["file_prefix"], r["file_prefix"])
        e = dict(row, attributed=True, stage="test", role="CTRL", run="id")
        self.assertEqual(rollup(dict(run="id", entries=[e]))["measured"]["total_tokens"], 179)
        self.assertEqual(self.read(self.c, self.a)["action"], "verify")
        for changes in (dict(thread_id="other"), dict(end_byte_offset=len(self.first)-1),
                        dict(end_ordinal_exclusive=5), dict(offset_basis="global"), dict(prefix_sha256="wrong")):
            self.b.write_bytes(encode([head(self.root, "one", history_base=dict(self.base, **changes))], 4))
            self.assertEqual(self.read(self.a, self.b)["action"], "verify")

    def test_LOG_03_conflicting_replay_and_discarded_tail(self):
        from meter import report
        files = self.chain()
        self.b.write_bytes(self.second + encode([compact(30)], 7))
        self.assertEqual(self.read(*files)["compactions"], 4)
        self.c.write_bytes(self.last + encode([response("a", 30, 20, 5, 2)], 12))
        self.assertEqual(self.read(*files)["chain"], "partial")
        self.assertEqual(report(files, self.root, "one", 0)["chain"], "partial")

    def test_LOG_02_zstd(self):
        from shutil import which
        if not which("zstd"):
            self.skipTest("zstd not installed")
        files = self.chain()
        ref = self.read(*files)
        for path in files:
            path.write_bytes(run(["zstd", "-cq"], input=path.read_bytes(), capture_output=True, check=True).stdout)
        compressed = self.read(*files, save=True)
        self.assertEqual(compressed["file_prefix"], ref["file_prefix"])
        self.assertEqual(compressed["compactions"], 4)
        self.c.write_bytes(self.c.read_bytes()[:-3])
        self.assertEqual(self.read(*files)["lower_bound"], 4)

    def test_LOG_03_history_and_forks(self):
        files = self.chain()
        copy = self.root / "duplicate"
        copy.write_bytes(self.a.read_bytes())
        self.assertEqual(self.read(*files, copy)["action"], "verify")
        for change in (dict(cwd="/"), dict(forked_from_id="x"), dict(instance="other")):
            row = json.loads(self.first.splitlines()[0])
            row["payload"].update(change)
            self.a.write_bytes(encode([row]))
            self.assertEqual(self.read(*files)["action"], "verify")
        self.chain()
        before = self.read(*files, save=True)
        cursor = self.cursor.read_bytes()
        for data in (self.last[:-3], self.last.replace(b'"ordinal": 11', b'"ordinal": 99'),
                     self.last.replace(b'"total_tokens": 12004', b'"total_tokens": 12005')):
            self.c.write_bytes(data)
            after = self.read(*files, save=True)
            self.assertEqual(after["lock"], before["lock"])
            self.assertEqual(after["lower_bound"], 4)
            self.assertEqual(self.cursor.read_bytes(), cursor)
        self.c.write_bytes(self.last + encode([tokens(1, 4)], 12)[:-1])
        self.assertEqual(self.read(*files, save=True)["chain"], "partial")
        self.assertEqual(self.cursor.read_bytes(), cursor)
        with self.c.open("ab") as f:
            f.write(b"\n")
        self.assertEqual(self.read(*files)["compactions"], 4)
