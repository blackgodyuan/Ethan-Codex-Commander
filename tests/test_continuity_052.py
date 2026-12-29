"""Independent regressions for the ten findings in the 0.5.2 review."""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import test_handoff as h
import test_control as c
import pointer_tx
from runtime import scan


class Evidence(TestCase):
    def setUp(self):
        self.f = f = h.Format()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.header = h.head(f.root, "one")

    def test_05_mixed_skip_and_late_ordinal(self):
        f = self.f
        for header in (self.header, h.head(f.root, "one", segment_id="first")):
            good = h.encode([header, h.tokens(1)])
            f.a.write_bytes(good)
            self.assertEqual(f.read()["action"], "continue")
            for body in (good.replace(b'"ordinal": 1', b'"ordinal": 50'),
                         good.replace(b', "ordinal": 0', b''),
                         good.replace(b', "ordinal": 1', b'')):
                f.a.write_bytes(body)
                bad = f.read(save=True)
                self.assertEqual(bad["action"], "verify")
                self.assertFalse(bad["tip"] or f.cursor.exists())

    def test_09_unlinked_input_order(self):
        f = self.f
        def plain(rows):
            return b"".join((json.dumps(row)+"\n").encode() for row in rows)
        f.a.write_bytes(plain([self.header] + [h.compact(n) for n in range(1, 5)]))
        f.b.write_bytes(plain([self.header, h.tokens(1)]))
        for pair in ((f.a, f.b), (f.b, f.a)):
            r = f.read(*pair, save=True)
            self.assertEqual((r["action"], r["lock"], r["history"]), ("verify", None, None))
            self.assertFalse(f.cursor.exists())
            self.assertEqual(f.read(*pair, prior_lock={"reason":"existing"})["lock"]["reason"], "existing")

    def test_10_conflict_and_usage(self):
        f = self.f
        f.a.write_bytes(h.encode([self.header, h.tokens(1), h.tokens(1, 2)]))
        r = f.read(save=True)
        self.assertIsNone(r["compactions"])
        self.assertEqual(r["window_chain"], "conflict")
        self.assertNotEqual(r["count_status"], "exact")
        self.assertFalse(f.cursor.exists() or r["tip"])
        ev = h.tokens(1)
        ev["payload"]["info"].pop("last_token_usage")
        f.a.write_bytes(h.encode([self.header, ev]))
        self.assertIn("last_token_usage", f.read()["reason"])


class Handoff(TestCase):
    def setUp(self):
        self.s = s = h.Site()
        s.setUp()
        self.addCleanup(s.doCleanups)
        s.index = h.material(s.state, s.base["instance"])
        self.d = s.ready_logs()

    def test_01_policy_prior_not_in_registry(self):
        s, d = self.s, self.d
        d["receiver"]["policy"] = dict(h.POLICY, prior_lock={"reason":"prior-evidence"})
        r = s.control("preflight", **d)
        self.assertFalse(r["ready"])
        self.assertEqual(r["receiver"]["lock"]["reason"], "prior-evidence")
        s.control("stop", True, False, **d)
        self.assertFalse(s.control("status")["transfers"])

    def test_07_do_not_edit_settings_during_switch(self):
        s, d = self.s, self.d
        s.control("stop", True, **d)
        s.cli(h.SCRIPTS/"domains.py", "ack-guide", "--apply", ok=False)
        self.assertTrue(s.control("preflight", **d)["can_receive"])
        cfg = s.state / "settings.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_bytes()), guide_shown=True)))
        blocked = s.control("preflight", **d)
        self.assertFalse(blocked["can_receive"] or blocked["resume"])
        self.assertIn("receive", [b["stage"] for b in blocked["blockers"]])


class Maintenance(TestCase):
    def setUp(self):
        self.fixture = f = h.Recovery()
        f.setUp()
        self.addCleanup(f.doCleanups)

    def test_02_restart_cli_after_overview_move(self):
        f = self.fixture
        publish = pointer_tx.publish
        def interrupt(path, body):
            if path.name == "overview.md":
                raise OSError("interrupted")
            publish(path, body)
        with patch("pointer_tx.publish", side_effect=interrupt), self.assertRaises(OSError):
            f.call(f.args)
        self.assertTrue(f.site.control("status")["index_pending"])
        self.assertTrue(f.site.check("control", data=f.args)["resume"])
        f.site.check("control", "--apply", data=dict(f.args, thread="new"), ok=False)
        self.assertTrue(f.site.check("control", "--apply", data=f.args)["verified"])
        self.assertEqual(f.site.control("status")["revision"], 9)
        self.assertTrue(f.site.check("control", "--apply", data=f.args)["replay"])

    def test_06_receiver_tip_changed(self):
        f = self.fixture
        with (f.root / "new").open("ab") as stream:
            stream.write(h.encode([h.tokens(7)], 2))
        before = h.tree(f.state)
        with self.assertRaises(ValueError):
            f.call(f.args)
        self.assertEqual(before, h.tree(f.state))

    def test_07_configuration_fenced(self):
        f = self.fixture
        f.interrupt()
        f.site.cli(h.SCRIPTS/"domains.py", "ack-guide", "--apply", ok=False)
        self.assertTrue(f.call(f.args)["verified"])


class Branch(TestCase):
    def test_03_no_release_before_real_indexes(self):
        case = c.Control()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.register("QA", "tester")
        h.material(case.state, case.id, True, dict(task="R1", version="c1", evidence="official"))
        with self.assertRaises(ValueError):
            case.stop("QA")
        self.assertFalse(case.state_now()["transfers"])


class Legacy(TestCase):
    def test_04_no_preinstalled_markers(self):
        s = h.Site()
        with h.TemporaryDirectory() as tmp:
            s.root = Path(tmp).resolve()
            s.state = s.root / ".commander"
            s.cli(s.installer, "install", "--init", "--apply")
            before = h.tree(s.root)
            facts = json.loads(s.cli(h.SCRIPTS/"workspace.py", "doctor"))
            self.assertEqual(facts["installation"], "verified")
            summary = facts["workflow"]
            self.assertIn("memory", summary["missing"])
            self.assertEqual(summary["close"], "blocked")
            self.assertEqual(summary["handoff"], "blocked")
            self.assertIn("workflow", s.cli(s.installer, "install", "--init"))
            self.assertEqual(before, h.tree(s.root))

    def test_08_new_lock_at_receive_is_distinct_from_missing_evidence(self):
        s = h.Site()
        s.setUp()
        self.addCleanup(s.doCleanups)
        s.index = h.material(s.state, s.base["instance"])
        req = s.ready_logs()
        s.control("stop", True, **req)
        with (s.root / "new").open("ab") as out:
            out.write(h.encode([h.compact(n) for n in range(1, 5)], 2))
        s.control("receive", True, False, **dict(req, thread="new", generation="CTRL-002"))
        state = s.control("status")
        self.assertIn("new", state["locks"])
        s.rev = state["revision"]
        self.assertEqual(state["transfers"]["change"]["phase"], "stopped")
        diag = s.control("preflight", **req)
        self.assertFalse(diag["ready"])
        self.assertEqual(diag["recovery"], "receiver_locked")


def record_edits(s, who, record="DOC.md", evidence="accepted"):
    """Act as host after each ordinary administrative grant. No new write shortcut."""
    target = dict(task=s.base["task"], version=s.base["version"], evidence=evidence)
    instance = s.base["instance"]
    from indexes import digest, appended
    for file in ("runs/" + record, "controller-state.md", "overview.md"):
        path = s.state / file
        orig = path.read_bytes()
        area = dict(operation="write", environment="local", target=".commander/" + file,
                    grant="doc-" + str(s.rev), administrative=True)
        s.control("grant", True, to="CTRL", **who, **area)
        s.control("write", True, **who, **area)
        if file.startswith("runs/"):
            addition = h.marker(instance, target, "result")
        elif file == "controller-state.md":
            addition = h.marker(instance, dict(target, record=record,
                sha256=digest((s.state / "runs" / record).read_bytes())))
        else:
            addition = h.marker(instance, target)
        if b"<!-- commander-" in orig:
            row = json.loads(addition.split(b" ", 2)[2].split(b" -->")[0])
            row.pop("instance")
            data = appended(orig, instance, row)
        else:
            data = orig + b"\n" + addition
        path.write_bytes(data)
        s.control("finish", True, write=area["grant"], stopped=True, evidence="checked", **who)
    return dict(accepted=True, indexes_verified=True, index=dict(authoritative=target,
                     pointers=dict(overview=target, memory=target)), **who)


def unseeded(root, installer):
    s = h.Site()
    s.root, s.state = root, root / ".commander"
    s.cli(installer, "install", "--init", "--apply")
    s.rev = 0
    instance = json.loads((s.state / "identity.json").read_bytes())["instance"]
    s.base = dict(root=str(root), instance=instance, authorized=True, approval="original",
                  identity_verified=True, authority_verified=True, task="DOC", version="1")
    s.control("mode", True, user_request=True, enabled=True)
    s.control("register", True, seat="CTRL", role="CTRL", generation="CTRL-001", thread="author",
              number=1, history_verified=True, locked=False)
    log = root / "author"
    log.write_bytes(h.encode([h.head(root, "author"), h.tokens(10)]))
    who = dict(seat="CTRL", generation="CTRL-001", thread="author", policy=dict(estimate=10, reserve=10),
               latest_verified=True, files=[str(log)], tip=s.usage("author", "author")["tip"])
    (s.state / "runs/DOC.md").write_bytes(b"unstructured decision\n")
    return s, who


def memory_request(s, who, evidence="accepted"):
    return dict(who, request="memory-" + str(s.rev), owner_verified=True, pending=[],
                evidence=evidence, history_verified=True, source_verified=True, inflight_checked=True)


def approve_memory(s, request):
    plan = s.control("maintain_memory_index", **request)
    assert [row["file"] for row in plan["plan"]["changes"]] == ["memory/CTRL.md"]
    return dict(request, user_request=True, maintenance_approval="separate-" + str(s.rev),
                transaction=plan["transaction"])


class NarrowPermissions(TestCase):
    def test_04_memory_only_create_append_and_close(self):
        with h.TemporaryDirectory() as tmp:
            s, who = unseeded(Path(tmp).resolve(), h.Site.installer)
            for task in ("DOC", "NEXT"):
                s.base["task"] = task
                if task == "NEXT":
                    (s.state/"runs/NEXT.md").write_bytes(b"another decision\n")
                s.control("maintain_memory_index", False, False, **memory_request(s, who))
                close = record_edits(s, who, task+".md")
                s.control("close", False, False, **close)
                before = h.tree(s.state)
                name = Path("memory/CTRL.md")
                approved = approve_memory(s, memory_request(s, who))
                for bad in (dict(user_request=False), dict(transaction="other"), dict(thread="other"),
                            dict(maintenance_approval="original"), dict(evidence="wrong"), dict(revision=1)):
                    s.control("maintain_memory_index", True, False, **dict(approved, **bad))
                self.assertEqual(h.tree(s.state), before)
                self.assertTrue(s.control("maintain_memory_index", True, **approved)["verified"])
                self.assertTrue(s.control("maintain_memory_index", True, **approved)["replay"])
                after = h.tree(s.state)
                self.assertTrue(after[name].startswith(before.get(name, b"")))
                self.assertEqual({p for p in before.keys() | after.keys() if before.get(p) != after.get(p)},
                                 {name, Path("control.json")})
                self.assertTrue(s.control("close", True, **close)["applied"])
                if task == "DOC":
                    s.control("mode", True, user_request=True, enabled=True)

    def test_08_reassign_once_then_continue(self):
        self.reassign_case(None)

    def test_08_reassign_with_earlier_threshold(self):
        self.reassign_case(dict(reason="extra_compaction", at=[1,7]))

    def test_08_reassign_with_opaque_prior(self):
        self.reassign_case(True)

    def reassign_case(self, prior):
        s = h.Site()
        s.setUp()
        self.addCleanup(s.doCleanups)
        d = s.ready_logs()
        repair = dict(d, owner_verified=True, request="original-repair")
        tx = s.control("repair_indexes", **repair)["transaction"]
        s.control("repair_indexes", True, **dict(repair, transaction=tx,
                                               maintenance_approval="initial-repair", user_request=True))
        s.index["pointers"] = dict.fromkeys(("memory", "overview"), s.index["authoritative"])
        s.control("stop", True, **d)
        (s.root/"next").write_bytes(h.encode([h.head(s.root,"next"), h.tokens(1)]))
        new = dict(d["receiver"], thread="next", files=[str(s.root/"next")], tip=s.usage("next","next")["tip"])
        req = dict(d, next_owner="next", receiver=new, previous_receiver="new", request="replace")
        s.control("reassign_receiver", False, False, **req)
        events = [h.compact(n) for n in range(1,4)]
        if isinstance(prior, dict):
            events.append(h.tokens(800000,3))
        with (s.root/"new").open("ab") as out:
            out.write(h.encode(events + [h.compact(4)], 2))
        d["receiver"]["policy"] = dict(h.POLICY, prior_lock=prior)
        if prior:
            d["receiver"]["tip"] = s.usage("new","new")["tip"]
        s.control("receive", True, False, **dict(d, thread="new", generation="CTRL-002"))
        if isinstance(prior, dict):
            self.assertEqual(s.control("status")["locks"]["new"], dict(reason="threshold", at=[1,6]))
        before = s.control("status")
        s.rev = before["revision"]
        req["previous_proof"] = dict(d["receiver"], file_prefix=s.usage("new","new")["file_prefix"])
        stage = s.control("reassign_receiver", **req)
        self.assertEqual(before, s.control("status"))
        self.assertEqual(stage["plan"]["verified_lock"]["at"], [1, 6])
        self.assertEqual(stage["plan"]["verified_lock"]["reason"],
                         "threshold" if isinstance(prior, dict) else "extra_compaction")
        req.update(transaction=stage["transaction"], user_request=True, reassignment_approval="separate")
        for invalid in (dict(user_request=False), dict(transaction="wrong"), dict(boundaries="more"),
                        dict(previous_receiver="other"), dict(thread="new"), dict(reassignment_approval="appointment")):
            s.control("reassign_receiver", True, False, **dict(req, **invalid))
        self.assertEqual(before, s.control("status"))
        s.control("reassign_receiver", True, **req)
        self.assertTrue(s.control("reassign_receiver", True, **req)["replay"])
        s.control("reassign_receiver", True, False, **dict(req, request="again"))
        after = s.control("status")
        self.assertEqual(after["locks"], before["locks"])
        self.assertEqual(after["seats"], before["seats"])
        self.assertEqual(after["transfers"]["change"]["phase"], "stopped")
        self.assertEqual(after["transfers"]["change"]["next_owner"], "next")
        s.control("receive", True, False, **dict(d, thread="new", generation="CTRL-002"))
        d.update(next_owner="next", receiver=new)
        for step in ("receive","yield","take","confirm"):
            data = dict(d, stopped=True, readback=True)
            if step != "yield":
                data.update(thread="next", generation="CTRL-002")
            self.assertEqual(s.control("preflight", **data)["resume"], step)
            s.control(step, True, **data)
        self.assertEqual(s.control("status")["seats"]["CTRL"]["thread"], "next")
        self.assertEqual(s.control("status")["locks"], before["locks"])


class AdditionalBoundaries(TestCase):
    def test_01_historical_precedence(self):
        from runtime import prior_lock
        early, late = dict(reason="threshold", at=[1,2]), dict(reason="extra_compaction", at=[2,1])
        self.assertEqual(prior_lock(None, early, late), early)
        self.assertEqual(prior_lock(late, early), early)
        self.assertEqual(prior_lock(early, True), early)

    def test_02_both_targets_restart_matrix(self):
        for target in ("CTRL.md", "overview.md"):
            for event in ("backup", "publication", "readback"):
                with self.subTest(file=target, event=event):
                    f = h.Recovery()
                    f.setUp()
                    try:
                        initial = h.tree(f.state)
                        publish, write = pointer_tx.publish, pointer_tx.write_one
                        def publish_once(path, data):
                            if path.name == target and event == "backup":
                                raise OSError("before publish")
                            publish(path, data)
                            if path.name == target and event == "publication":
                                raise OSError("before readback")
                        def write_once(state, tx, row):
                            write(state, tx, row)
                            if Path(row["file"]).name == target and event == "readback":
                                raise OSError("after readback")
                        with patch("pointer_tx.publish", side_effect=publish_once), \
                                patch("pointer_tx.write_one", side_effect=write_once), self.assertRaises(OSError):
                            f.call(f.args)
                        before = h.tree(f.state)
                        self.assertTrue(f.site.check("control", data=f.args)["resume"])
                        doctor = json.loads(f.site.cli(h.SCRIPTS/"workspace.py", "doctor"))
                        self.assertTrue(doctor["workflow"]["index_pending"])
                        self.assertEqual(before, h.tree(f.state))
                        self.assertTrue(f.site.check("control", "--apply", data=f.args)["verified"])
                        self.assertEqual(len(f.site.control("status")["index_receipts"]), 1)
                        for path in (Path("memory/CTRL.md"), Path("overview.md")):
                            self.assertTrue((f.state/path).read_bytes().startswith(initial[path]))
                    finally:
                        f.doCleanups()

    def test_03_all_roles_and_temporary_seats(self):
        for role in ("PM","FE","BE","QA","REV","OPS"):
            for temp in (False, True):
                with self.subTest(role=role, temporary=temp):
                    case = c.Control()
                    case.setUp()
                    try:
                        seat = role + ":reserve" if temp else role
                        case.do("register", seat, role=role, thread="worker", generation=role+"-001",
                                temporary=temp, locked=False, number=1, history_verified=True)
                        case.log("next", h.tokens(10))
                        req = case.prepare("stop", seat, handoff="h", reason="rotation", next_owner="next", pending=[],
                                           receiver=case.actor_proof(role,"next",role+"-002"),
                                           boundaries="local", rollback="hold", inflight_checked=True)
                        from control import execute
                        preview = dict(req, action="preflight")
                        initial = h.tree(case.state)
                        self.assertTrue(execute(case.root, case.id, preview)["formal_stop_ready"])
                        self.assertEqual(initial, h.tree(case.state))
                        if role in ("QA", "REV"):
                            self.assertFalse(execute(case.root, case.id, dict(preview, independent=False))["ready"])
                        h.material(case.state, case.id, True, dict(task="R1", version="c1", evidence="official"))
                        self.assertFalse(execute(case.root, case.id, preview)["ready"])
                        with self.assertRaises(ValueError):
                            execute(case.root, case.id, req, True)
                        self.assertFalse(case.state_now()["transfers"])
                        h.material(case.state, case.id, False, dict(task="R1", version="c1", evidence="official"))
                        execute(case.root, case.id, req, True)
                        case.do("receive", seat, thread="next", generation=role+"-002", handoff="h", **case.proof)
                        h.material(case.state, case.id, True, dict(task="R1", version="c1", evidence="official"))
                        with self.assertRaises(ValueError):
                            case.do("yield", seat, handoff="h", stopped=True)
                        self.assertEqual(case.state_now()["transfers"]["h"]["phase"], "received")
                        h.material(case.state, case.id, False, dict(task="R1", version="c1", evidence="official"))
                        case.do("yield", seat, handoff="h", stopped=True)
                        case.do("take", seat, thread="next", generation=role+"-002", handoff="h")
                        case.do("confirm", seat, handoff="h", readback=True, **case.proof)
                        self.assertEqual(case.state_now()["seats"][seat]["thread"], "next")
                    finally:
                        case.doCleanups()

    def test_04_memory_conflict_and_resume_create(self):
        with h.TemporaryDirectory() as tmp:
            s, who = unseeded(Path(tmp).resolve(), h.Site.installer)
            record_edits(s, who)
            req = approve_memory(s, memory_request(s, who))
            mem = s.state/"memory/CTRL.md"
            mem.parent.mkdir(exist_ok=True)
            mem.write_bytes(b"third party\n")
            s.control("maintain_memory_index", True, False, **req)
            self.assertEqual(mem.read_bytes(), b"third party\n")
            mem.unlink()
            from control import execute
            args = dict(s.base, action="maintain_memory_index", revision=s.rev, **req)
            with patch("pointer_tx.write_one", side_effect=OSError("pending")), self.assertRaises(OSError):
                execute(s.root, s.base["instance"], args, True)
            self.assertTrue(s.control("maintain_memory_index", **req)["resume"])
            s.control("maintain_memory_index", True, False, **dict(req, maintenance_approval="different"))
            with (s.root/"author").open("ab") as log:
                log.write(h.encode([h.tokens(15)], 2))
            s.control("maintain_memory_index", True, False, **req)
            fresh = dict(files=who["files"], tip=s.usage("author","author")["tip"],
                         policy=who["policy"], latest_verified=True)
            self.assertTrue(s.control("maintain_memory_index", True, resume_proof=fresh, **req)["verified"])
            self.assertTrue(mem.is_file())

    def test_04_custom_or_ambiguous_memory_blocks(self):
        with h.TemporaryDirectory() as tmp:
            s, who = unseeded(Path(tmp).resolve(), h.Site.installer)
            record_edits(s, who)
            req = memory_request(s, who)
            s.control("maintain_memory_index", False, False, **dict(req, policy=dict(who["policy"], prior_lock=True)))
            mem = s.state/"memory/CTRL.md"
            mem.parent.mkdir(exist_ok=True)
            mem.write_bytes(b"<!-- commander-current malformed -->\n")
            s.control("maintain_memory_index", False, False, **req)
            mem.write_bytes(b"free history\n")
            settings = s.state/"settings.json"
            settings.write_text(json.dumps(dict(json.loads(settings.read_bytes()), required_indexes=["custom"])))
            s.control("maintain_memory_index", False, False, **req)

    def test_09_cli_save_no_new_lock(self):
        with h.TemporaryDirectory() as tmp:
            s, who = unseeded(Path(tmp).resolve(), h.Site.installer)
            header = h.head(s.root, "author")
            for name, events in (("a",[h.compact(n) for n in range(1,5)]), ("b",[h.tokens(1)])):
                (s.root/name).write_text("".join(json.dumps(row)+"\n" for row in [header]+events))
            snapshot = h.tree(s.state)
            for paths in (("a","b"),("b","a")):
                result = s.check("usage","--save","--policy","--thread","author","--role","controller",
                                 *paths, data=dict(s.base, **who))
                self.assertEqual((result["action"], result["lock"]), ("verify", None))
                self.assertEqual(snapshot, h.tree(s.state))


class CrossCases(TestCase):
    def test_03_same_role_pending_generation(self):
        case = c.Control()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.register("QA", "tester")
        case.do("register", "QA:reserve", role="QA", thread="helper", generation="QA-002",
                temporary=True, number=2, history_verified=True, locked=False)
        case.log("first", h.tokens(5))
        case.log("second", h.tokens(5))
        def stop(seat, key, name, gen):
            case.do("stop", seat, handoff=key, reason="rotate", pending=[], boundaries="assigned",
                    rollback="hold", next_owner=name, inflight_checked=True,
                    receiver=case.actor_proof("QA", name, gen))
        stop("QA", "first-op", "first", "QA-003")
        with self.assertRaises(ValueError):
            stop("QA:reserve", "second-op", "second", "QA-003")
        with self.assertRaises(ValueError):
            case.do("register", "QA:extra", role="QA", thread="additional", generation="QA-003",
                    temporary=True, number=3, history_verified=True, locked=False)
        case.register("BE", "backend")
        case.do("receive", "QA", thread="first", generation="QA-003", handoff="first-op", **case.proof)
        stop("QA:reserve", "second-op", "second", "QA-004")
        case.do("receive", "QA:reserve", thread="second", generation="QA-004", handoff="second-op", **case.proof)
        self.assertEqual(case.state_now()["transfers"]["second-op"]["phase"], "received")

    def test_04_new_lock_after_memory_transaction(self):
        with h.TemporaryDirectory() as tmp:
            s, who = unseeded(Path(tmp).resolve(), h.Site.installer)
            record_edits(s, who)
            req = approve_memory(s, memory_request(s, who))
            from control import execute
            args = dict(s.base, action="maintain_memory_index", revision=s.rev, **req)
            with patch("pointer_tx.write_one", side_effect=OSError("pending")), self.assertRaises(OSError):
                execute(s.root, s.base["instance"], args, True)
            with (s.root/"author").open("ab") as log:
                log.write(h.encode([h.compact(n) for n in range(1, 5)], 2))
            current = s.usage("author", "author")
            updated = dict(files=who["files"], tip=current["tip"], policy=who["policy"], latest_verified=True)
            s.control("maintain_memory_index", True, False, resume_proof=updated, **req)
            updated["overlimit"] = True
            snap = h.tree(s.state)
            stage = s.control("maintain_memory_index", resume_proof=updated, **req)
            for bad in (dict(), dict(approval=req["maintenance_approval"]), dict(transaction="other", approval="new")):
                s.control("maintain_memory_index", True, False, resume_proof=dict(updated, **bad), **req)
            self.assertEqual(h.tree(s.state), snap)
            updated.update(approval="new user approval", transaction=stage["overlimit_transaction"])
            self.assertTrue(s.control("maintain_memory_index", True, resume_proof=updated, **req)["verified"])
            after = s.control("status")
            self.assertFalse(after["index_pending"])
            self.assertEqual(after["locks"]["author"], current["lock"])
            self.assertEqual(after["index_receipts"][0]["overlimit_approval"], "new user approval")
            s.control("maintain_memory_index", False, False, **memory_request(s, who))

    def test_07_preflight_executable_separate_from_stage(self):
        s = h.Site()
        s.setUp()
        self.addCleanup(s.doCleanups)
        s.index = h.material(s.state, s.base["instance"])
        d = s.ready_logs()
        s.control("stop", True, **d)
        self.assertFalse(s.control("preflight", **d)["execution_ready"])
        receiving = dict(d, thread="new", generation="CTRL-002")
        self.assertTrue(s.control("preflight", **receiving)["execution_ready"])
        s.control("receive", True, **receiving)
        self.assertFalse(s.control("preflight", **d)["execution_ready"])
        self.assertTrue(s.control("preflight", stopped=True, **d)["execution_ready"])
        s.control("yield", True, stopped=True, **d)
        s.control("take", True, **receiving)
        self.assertFalse(s.control("preflight", **receiving)["execution_ready"])
        self.assertTrue(s.control("preflight", readback=True, **receiving)["execution_ready"])
