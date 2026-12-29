import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from concurrent.futures import ThreadPoolExecutor
from test_chain import encode, CFG
from test_checks import tokens, compact
from control import execute, read, QUESTIONS
from runtime import scan, fingerprint
from test_evidence import frozen, spec_for
from workspace import initialize
from test_handoff import material


class Control(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        initialize(self.root)
        self.state = self.root / ".commander"
        self.id = json.loads((self.state / "identity.json").read_bytes())["instance"]
        self.base = dict(
            indexes_verified=True,
            root=str(self.root),
            instance=self.id,
            approval="approved",
            authorized=True,
            identity_verified=True,
            authority_verified=True,
            task="R1",
            version="c1",
        )
        self.do("mode", enabled=True, user_request=True)
        self.register("CTRL", "old")
        self.proof = dict(
            checks=dict.fromkeys(QUESTIONS, True),
            next_owner="next",
            evidence="index",
            receiver_authorized=True,
            independent=True,
            implementers=["dev"],
        )
        material(self.state, self.id, new=dict(task="R1", version="c1", evidence="official"))
        self.scope = dict(environment="staging", operation="deploy", target="service")

    def state_now(self):
        return read(self.state, self.id)

    def prepare(self, action, seat="CTRL", **kwargs):
        doc = self.state_now()
        a = doc["seats"].get(seat, {})
        rev = doc["revision"]
        data = dict(
            self.base,
            seat=seat,
            action=action,
            revision=rev,
            request=str(rev),
            thread=a.get("thread"),
            generation=a.get("generation"),
        )
        data.update(kwargs)
        if action in ("receive", "yield", "take", "confirm"):
            t = doc["transfers"][data["handoff"]]
            who = data["thread"] if action == "receive" else t["receiver"]
            gen = data["generation"] if action == "receive" else t["new_generation"]
            if not (self.root / who).exists():
                self.log(who, tokens(1))
            data.setdefault("receiver", self.actor_proof(seat.split(":")[0], who, gen))
        if seat == "CTRL" and action in ("stop", "receive", "yield", "take", "confirm"):
            who = data.get("next_owner", "next")
            if action == "stop":
                if not (self.root / who).exists():
                    self.log(who, tokens(1))
                data.setdefault("receiver", self.actor_proof("CTRL", who, "CTRL-002"))
            data.setdefault("origin", self.actor_proof("CTRL", "old", "CTRL-001"))
            for key, value in dict(self.proof, reason="switch", inflight_checked=True, boundaries="scope",
                                   rollback="pause", pending=[], references={k:"verified-" + k for k in QUESTIONS}).items():
                data.setdefault(key, value)
        if action in ("take", "confirm", "close", "stop", "receive", "yield"):
            if seat != "CTRL":
                data.setdefault("indexes_verified", True)
                if action == "stop":
                    who = data["next_owner"]
                    if not (self.root / who).exists():
                        self.log(who, tokens(1))
                    for k, v in self.proof.items():
                        data.setdefault(k, v)
                    data.setdefault("receiver", self.actor_proof(seat, who, seat + "-002"))
                elif action != "close":
                    data["next_owner"] = doc["transfers"][data["handoff"]]["next_owner"]
            ref = dict(task=data["task"], version=data["version"], evidence="official")
            data.setdefault("index", dict(authoritative=ref, pointers=dict(overview=ref, memory=ref)))
        if action == "intent" and "QA" in doc["seats"]:
            data.setdefault("reviewer_proof", self.evidence("QA"))
        if action in ("reconcile", "review_operation"):
            data.setdefault("attempt_id", doc["operations"][data["key"]]["attempt_id"])
        return data

    def do(self, *args, apply=True, **kwargs):
        return execute(self.root, self.id, self.prepare(*args, **kwargs), apply)

    def register(self, role, thread):
        self.do(
            "register",
            role,
            role=role,
            thread=thread,
            generation=role + "-001",
            number=1,
            locked=False,
            history_verified=True,
        )
        self.log(thread, tokens(10))

    def log(self, thread, *events):
        (self.root / thread).write_bytes(
            encode([dict(type="session_meta", payload=dict(id=thread, cwd=str(self.root)))] + list(events))
        )

    def evidence(self, seat):
        actor = self.state_now()["seats"][seat]
        return self.actor_proof(seat.split(":")[0], actor["thread"], actor["generation"])

    def actor_proof(self, seat, thread, generation):
        actor = dict(thread=thread, generation=generation)
        path = self.root / actor["thread"]
        r = scan([path], self.root, actor["thread"], "controller" if seat == "CTRL" else seat, CFG)
        return dict(
            files=[str(path)],
            thread=actor["thread"],
            generation=actor["generation"],
            policy=dict(estimate=300, reserve=500),
            tip=r["tip"],
            latest_verified=True,
            identity_verified=True,
            authority_verified=True,
        )

    def stop(self, seat, next_owner="next"):
        self.do(
            "stop",
            seat,
            handoff="h",
            reason="switch",
            pending=[],
            boundaries="scope",
            rollback="pause",
            evidence="index",
            next_owner=next_owner,
            inflight_checked=True,
        )

    def test_H09(self):
        self.register("REV", "review")
        self.stop("REV", "new")
        proof = dict(self.proof, thread="dev", generation="REV-002", handoff="h")
        for bad in (proof, dict(proof, thread="new", checks={"goal": True})):
            with self.assertRaises(ValueError):
                self.do("receive", "REV", **bad)
        self.do("receive", "REV", **dict(proof, thread="new"))
        with self.assertRaises(ValueError):
            self.do("take", "REV", handoff="h", thread="new", generation="REV-002")

    def test_H10(self):
        self.stop("CTRL")
        proposals = [
            self.prepare("receive", thread=t, generation="CTRL-002", handoff="h", request=t, **self.proof)
            for t in ("next", "y")
        ]

        def attempt(d):
            try:
                return execute(self.root, self.id, d, True)["applied"]
            except ValueError as exc:
                return str(exc)

        before = self.state_now()
        with ThreadPoolExecutor(2) as pool:
            accepted, other = pool.map(attempt, proposals)
        self.assertIsInstance(other, str)
        if accepted is not True:
            # The unappointed caller can hold LOCK_NB while being rejected.
            # Only contention plus an entirely unchanged registry permits retry.
            self.assertIn("目录互斥", accepted)
            self.assertIn("唯一接收人不符", other)
            self.assertEqual(self.state_now(), before)
            self.assertTrue(execute(self.root, self.id, dict(proposals[0], action="preflight"))["execution_ready"])
            self.assertIs(attempt(proposals[0]), True)
        received = self.state_now()
        self.assertEqual(received["revision"], before["revision"] + 1)
        self.assertEqual(received["transfers"]["h"]["phase"], "received")
        t = received["transfers"]["h"]["receiver"]
        self.assertEqual(t, "next")
        self.do("yield", handoff="h", stopped=True)
        self.assertEqual(self.state_now()["seats"]["CTRL"]["status"], "released")
        q = self.prepare("take", thread=t, generation="CTRL-002", handoff="h")
        self.assertIs(attempt(q), True)
        self.assertTrue(execute(self.root, self.id, q, True)["replay"])
        self.assertEqual(execute(self.root, self.id, dict(q, request="again"), True)["phase"], "confirming")
        self.assertEqual(self.state_now()["seats"]["CTRL"]["status"], "confirming")
        self.do("confirm", handoff="h", readback=True, **self.proof)
        self.assertEqual(self.state_now()["seats"]["CTRL"]["generation"], "CTRL-002")
        with self.assertRaises(ValueError):
            self.do("write", thread="old", generation="CTRL-001")
        self.assertTrue(self.state_now()["enabled"])

    def grant(self, g, **changes):
        data = dict(
            self.scope,
            grant=g,
            to="OPS",
            reviewer="test",
            rollback="point",
            stop_condition="error",
            external_approval=True,
            candidate_id=fingerprint({k: v for k, v in frozen().items() if k != "receipts"}),
            recipient=self.evidence("OPS"),
            **self.evidence("CTRL"),
        )
        data.update(changes)
        if data["operation"] == "update_record":
            before = dict(id="service", title="issue", status="open")
            data.setdefault(
                "record",
                dict(
                    before=before,
                    current=before,
                    desired="ready",
                    allowed=["ready"],
                    fixed=True,
                    eligible=True,
                ),
            )
        return self.do("grant", **data)

    def intent(self, g, **changes):
        d = dict(
            self.scope,
            grant=g,
            controller=self.evidence("CTRL"),
            release_verified=True,
            **self.evidence("OPS"),
        )
        before = dict(id="service", title="issue", status="open")
        d.update(
            candidate=frozen(),
            record=dict(
                before=before, current=before, desired="ready", allowed=["ready"], fixed=True, eligible=True
            ),
        )
        d.update(changes)
        return self.do("intent", "OPS", **d)

    def freeze(self, cand):
        basis = {k: v for k, v in cand.items() if k != "receipts"}
        self.do("freeze", candidate=basis, evidence="accepted-plan", **self.evidence("CTRL"))

    def dispatch(self, seat, unit, grant, **kw):
        data = dict(
            operation="dispatch",
            grant=grant,
            environment="local",
            target=seat,
            recipient=self.evidence(seat),
            unit=unit,
            **self.evidence("CTRL"),
        )
        self.do("grant", to="CTRL", **data)
        return self.do("dispatch", **data, **kw)

    def assign(self, row, grant):
        if row["role"] == "QA":
            return dict(job=self.dispatch("QA", row["case"], grant, test=row, build_evidence="build")["job"])
        return {}

    def sign(self):
        self.freeze(frozen())
        for row in frozen()["receipts"]:
            role = row["role"]
            self.register(role, row["actor"])
            d = dict(operation="sign", grant=role, environment="local", target=row["case"])
            self.do("grant", to=role, recipient=self.evidence(role), **self.evidence("CTRL"), **d)
            self.do("sign", role, receipt=row, **self.assign(row, "job-1"), **self.evidence(role), **d)

    def test_H11_W03(self):
        self.register("OPS", "op")
        with self.assertRaises(ValueError):
            self.grant("a", external_approval=False)
        self.grant("a")
        for k in ("version", "task", "operation", "environment", "target"):
            with self.assertRaises(ValueError):
                self.intent("a", **{k: "other"})
        with self.assertRaisesRegex(ValueError, "独立复核人"):
            self.intent("a")
        self.sign()
        self.assertFalse(self.intent("a", apply=False)["external_executed"])
        self.assertFalse(self.state_now()["operations"])
        key = self.intent("a")["key"]
        with self.assertRaisesRegex(ValueError, "禁止重放"):
            self.grant("b")
        self.do(
            "reconcile",
            key=key,
            result="not_applied",
            verified_readback=True,
            evidence="transaction",
            **self.scope,
        )
        self.base["approval"] = "approved retry"
        self.grant("b", retry_of=self.state_now()["operations"][key]["attempt_id"])
        self.assertEqual(self.intent("b")["key"], key)
        self.do(
            "reconcile",
            key=key,
            result="done",
            verified_readback=True,
            evidence="transaction-B",
            **self.scope,
        )
        with self.assertRaisesRegex(ValueError, "禁止重放"):
            self.grant("c")

    def test_H12(self):
        self.register("OPS", "op")
        self.log("old", tokens(1), *[compact(i) for i in range(1, 5)])
        with self.assertRaisesRegex(ValueError, "handoff_pending"):
            self.grant("x")
        for enabled in (False, True):
            self.do("mode", enabled=enabled, user_request=True)
        self.log("old", tokens(1))
        with self.assertRaisesRegex(ValueError, "旧锁"):
            self.grant("x")
        self.assertIn("old", self.state_now()["locks"])
        self.assertEqual(len(self.state_now()["seats"]), 2)

    def test_H05_role_and_H11_all_actions(self):
        self.register("OPS", "op")
        self.sign()
        for i, op in enumerate(("migrate", "update_record")):
            grant = "g" + str(i)
            self.grant(grant, operation=op)
            self.intent(grant, operation=op)
            with self.assertRaisesRegex(ValueError, "禁止重放"):
                self.grant("retry" + grant, operation=op)
        with (self.root / "op").open("ab") as f:
            f.write(encode([compact(1), compact(2)]))
        with self.assertRaisesRegex(ValueError, "handoff_pending"):
            self.grant("locked")
        self.assertIn("op", self.state_now()["locks"])

    def test_H12_close_keeps_enabled_no_authority(self):
        cfg = self.state / "settings.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_bytes()), persistent_mode=True)))
        self.do("mode", enabled=True, user_request=True)
        self.register("OPS", "op")
        self.grant("local", operation="write", environment="local", target="ops/service")
        data = dict(self.scope, **self.evidence("OPS"), grant="local")
        data.update(operation="write", environment="local", target="ops/service")
        self.assertTrue(self.do("write", "OPS", **data)["eligible"])
        with self.assertRaisesRegex(ValueError, "在途"):
            self.do("close", accepted=True, **self.evidence("CTRL"))
        self.do("finish", "OPS", write="local", stopped=True, evidence="saved", **self.evidence("OPS"))
        self.do("close", accepted=True, **self.evidence("CTRL"))
        self.assertTrue(self.state_now()["enabled"])
        with self.assertRaises(ValueError):
            self.do("write", "OPS", **data)

    def test_W04_single_operator(self):
        self.register("OPS", "op")
        self.sign()
        with self.assertRaises(ValueError):
            self.grant("g", to="CTRL")
        self.grant("g", to="CTRL", exception="only client", minimal_step="confirm", review_gap="QA pending")
        proof = self.evidence("CTRL")
        d = dict(self.scope, grant="g", controller=proof, release_verified=True, **proof)
        incomplete = frozen()
        incomplete["receipts"][0]["method"] = "files"
        with self.assertRaises(ValueError):
            self.do("intent", candidate=incomplete, **d)
        key = self.do("intent", candidate=frozen(), **d)["key"]
        result = dict(self.scope, key=key, verified_readback=True, evidence="external")
        self.do("reconcile", result="done", **result)
        with self.assertRaises(ValueError):
            self.do("review_operation", **result, **proof)
        result["evidence"] = "qa-check"
        self.assertTrue(self.do("review_operation", "QA", **result, **self.evidence("QA"))["reviewed"])

    def test_W_return_handoff_two_releases(self):
        self.register("OPS", "op")
        self.sign()
        self.grant("one")
        key = self.intent("one")["key"]
        self.do("reconcile", key=key, result="done", verified_readback=True, evidence="log", **self.scope)
        self.do(
            "review_operation",
            "QA",
            key=key,
            verified_readback=True,
            evidence="log2",
            **self.scope,
            **self.evidence("QA"),
        )
        self.stop("OPS", "op2")
        self.do("receive", "OPS", thread="op2", generation="OPS-002", handoff="h", **self.proof)
        self.do("yield", "OPS", handoff="h", stopped=True)
        self.do("take", "OPS", thread="op2", generation="OPS-002", handoff="h")
        self.do("confirm", "OPS", readback=True, handoff="h", **self.proof)
        self.log("op2", tokens(1))
        self.base.update(version="c2", approval="new approval")
        candidate = frozen()
        candidate.update(version="c2", source="fixed", driver="d2")
        for row in candidate["receipts"]:
            role = row["role"]
            row.update(
                version="c2",
                source="fixed",
                driver="d2",
                driver_end="d2",
                builds=[dict(ready=True, version="c2", artifact="hash")],
            )
        candidate["tests"]["screen"] = spec_for(candidate["receipts"][0])
        self.grant("two", candidate_id=fingerprint({k: v for k, v in candidate.items() if k != "receipts"}))
        with self.assertRaises(ValueError):
            self.intent("two")
        self.freeze(candidate)
        for row in candidate["receipts"]:
            role = row["role"]
            args = dict(operation="sign", grant=role + "-2", environment="local", target=row["case"])
            self.do("grant", to=role, recipient=self.evidence(role), **self.evidence("CTRL"), **args)
            self.do("sign", role, receipt=row, **self.assign(row, "job-2"), **self.evidence(role), **args)
        key2 = self.intent("two", candidate=candidate)["key"]
        self.assertNotEqual(key2, key)
        self.assertEqual(self.state_now()["operations"][key2]["actor"], "op2")

    def test_protected_memory_and_stale_tip(self):
        self.register("QA", "qa")
        data = dict(operation="memory", grant="note", environment="local", target="memory/QA.md")
        self.do("grant", to="QA", recipient=self.evidence("QA"), **self.evidence("CTRL"), **data)
        args = dict(
            data,
            role="QA",
            previous=None,
            owner_verified=True,
            temporary=False,
            goal="scope",
            scope="only tests",
            progress="setup",
            evidence="ref",
            next="test",
            checked_at="now",
            **self.evidence("QA"),
        )
        with (self.root / "qa").open("ab") as f:
            f.write(encode([tokens(99)]))
        with self.assertRaises(ValueError):
            self.do("memory", "QA", **args)
        args.update(self.evidence("QA"))
        self.assertTrue(self.do("memory", "QA", **args)["applied"])
        self.stop("QA")
        with self.assertRaises(ValueError):
            self.do("memory", "QA", **args)
