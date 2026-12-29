"""Offline adversarial sequences. No real tool execution or external endpoints."""
import unittest
from unittest.mock import patch

import test_control as fixture
from test_checks import compact, tokens
from test_evidence import frozen, qa
from evidence import plan_tests, pointers, table, acceptance, route
from control import execute


class Gates(unittest.TestCase):
    def setUp(self):
        self.c = fixture.Control()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.c.register("OPS", "op")

    def test_action_substitution(self):
        c = self.c
        c.register("QA", "test")
        d = dict(operation="accept", grant="not-sign", environment="local", target="screen")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **d)
        with self.assertRaises(ValueError):
            c.do("sign", "QA", receipt=qa(), **c.evidence("QA"), **d)
        self.assertTrue(c.state_now()["grants"]["not-sign"]["active"])
        self.assertFalse(c.state_now().get("signatures"))

    def test_hidden_failure(self):
        c = self.c
        c.sign()
        d = dict(operation="sign", grant="negative", environment="local", target="screen")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **d)
        c.do("sign", "QA", receipt=dict(qa(), result="fail", evidence="failure"), **c.evidence("QA"), **d)
        c.grant("deploy")
        with self.assertRaises(ValueError):
            c.intent("deploy")
        self.assertFalse(c.state_now()["operations"])

    def test_wrong_artifact(self):
        cand = frozen()
        cand["receipts"][1]["artifact"] = "different"
        self.assertEqual(acceptance(cand)["status"], "partial")

    def test_close_unknown(self):
        c = self.c
        c.sign()
        c.grant("a")
        c.intent("a")
        with self.assertRaises(ValueError):
            c.do("close", accepted=True, **c.evidence("CTRL"))

    def test_close_wrong(self):
        c = self.c
        c.sign()
        with self.assertRaises(ValueError):
            c.do("close", accepted=True, version="other", **c.evidence("CTRL"))

    def test_no_early_retry_grant(self):
        c = self.c
        c.sign()
        c.grant("a")
        c.intent("a")
        with self.assertRaises(ValueError):
            c.grant("b")

    def test_stale_readback(self):
        c = self.c
        c.sign()
        c.grant("a")
        a = c.intent("a")
        old = dict(
            c.scope,
            key=a["key"],
            attempt_id=a.get("attempt_id", "A"),
            verified_readback=True,
            evidence="result-A",
            result="not_applied",
        )
        c.do("reconcile", **old)
        c.base.update(approval="fresh")
        c.grant("b", retry_of=a.get("attempt_id"))
        b = c.intent("b")
        with self.assertRaises(ValueError):
            c.do("reconcile", **old)
        with self.assertRaises(ValueError):
            c.do("reconcile", **dict(old, attempt_id=b["attempt_id"]))
        self.assertEqual(c.state_now()["operations"][a["key"]]["state"], "unknown")

    def test_receiver_over_cap(self):
        c = self.c
        c.stop("CTRL")
        c.log("next", tokens(1), *[compact(i) for i in range(1, 5)])
        with self.assertRaises(ValueError):
            c.do("receive", thread="next", generation="CTRL-002", handoff="h", **c.proof)
        self.assertEqual(c.state_now()["seats"]["CTRL"]["status"], "stopped")

    def test_snapshot_no_budget(self):
        c = self.c
        c.log("old", tokens(999999))
        with self.assertRaises(ValueError):
            c.grant("a")

    def test_empty_pointers(self):
        self.assertTrue(
            pointers(dict(authoritative=dict(version="c1", evidence="record", task="R1"), pointers={}))[
                "blocked"
            ]
        )

    def test_record_enums(self):
        row = dict(id="s", title="title", status="open")
        with self.assertRaises(ValueError):
            table(
                dict(before=row, current=row, desired="ready", allowed="not_ready", fixed=True, eligible=True)
            )

    def test_record_no_readback(self):
        c = self.c
        c.register("QA", "test")
        c.grant("g", operation="update_record")
        a = c.intent("g", operation="update_record")
        with self.assertRaises(ValueError):
            c.do(
                "reconcile",
                operation="update_record",
                target="service",
                environment="staging",
                key=a["key"],
                attempt_id=a.get("attempt_id", "A"),
                verified_readback=True,
                evidence="wrong",
                result="done",
            )

    def test_bad_history(self):
        for old in (
            dict(qa(), builds=[]),
            dict(qa(), selfcheck=False),
            dict(qa(), builds=[dict(ready=False, artifact="hash", version="c1")]),
        ):
            self.assertEqual(
                plan_tests(dict(requests=[dict(qa(), independent=False)], index=[old]))["planned_runs"], 1
            )

    def test_mandatory_not_independent(self):
        want = dict(qa(), independent=False, mandatory=True)
        self.assertEqual(plan_tests(dict(requests=[want] * 3, index=[]))["planned_runs"], 1)

    def test_retest_explicitly_closes_failure(self):
        c = self.c
        c.sign()
        d = dict(operation="sign", grant="failure", environment="local", target="screen")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **d)
        failed = c.do(
            "sign", "QA", receipt=dict(qa(), result="fail", evidence="defect"), **c.evidence("QA"), **d
        )
        first = next(iter(c.state_now()["jobs"]))
        job = c.dispatch(
            "QA",
            "screen",
            "dispatch2",
            test=qa(),
            build_evidence="new evidence",
            repeat_of=first,
            basis="defect",
            new_objective="verify fix",
        )["job"]
        d.update(grant="fixed")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **d)
        row = dict(qa(), evidence="run2")
        args = dict(receipt=row, job=job, recheck_basis="run2", **c.evidence("QA"), **d)
        with self.assertRaises(ValueError):
            c.do("sign", "QA", resolves="wrong", **args)
        c.do("sign", "QA", resolves=failed["receipt_id"], **args)
        c.grant("deploy")
        cand = frozen()
        cand["receipts"][0] = row
        self.assertTrue(c.intent("deploy", candidate=cand)["applied"])
        self.assertEqual(len(next(iter(c.state_now()["candidates"].values()))["signed"]), 4)

    def test_approval_binding(self):
        c = self.c
        c.sign()
        c.grant("a", candidate_id="other")
        with self.assertRaisesRegex(ValueError, "候选与批准"):
            c.intent("a")

    def test_reject_change_or_omit_required_roles(self):
        c = self.c
        c.sign()
        c.grant("a")
        for field in ("pm", "implementers", "cases", "tests", "artifact", "driver", "source", "environment"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                c.intent("a", candidate=dict(frozen(), **{field: "different"}))
        with self.assertRaises(ValueError):
            c.freeze(frozen())
        self.assertTrue(c.intent("a")["applied"])

    def test_control_checkpoint_survives_loss(self):
        from control import cursor

        c = self.c
        c.register("QA", "qa")
        c.log("qa", tokens(1), compact(1), tokens(10, 1))
        args = dict(operation="accept", environment="local", to="QA", target="screen")
        with self.assertRaisesRegex(ValueError, "verify_recovery"):
            c.grant("g", recipient=c.evidence("QA"), **args)
        cursor(c.state, c.id, "qa").unlink()
        c.log("qa", tokens(1))
        with self.assertRaises(ValueError):
            c.grant("g", recipient=c.evidence("QA"), **args)
        self.assertEqual(len(c.state_now()["floors"]["qa"]["windows"]), 2)

    def test_stale_receiver_after_receive_and_take(self):
        for blocked in ("yield", "take", "confirm"):
            c = fixture.Control()
            c.setUp()
            self.addCleanup(c.doCleanups)
            c.stop("CTRL")
            c.do("receive", thread="next", generation="CTRL-002", handoff="h", **c.proof)
            steps = [
                ("yield", dict(stopped=True)),
                ("take", dict(thread="next", generation="CTRL-002")),
                ("confirm", dict(c.proof, readback=True)),
            ]
            for step, args in steps:
                if step == blocked:
                    c.log("next", tokens(1), *[compact(i) for i in range(1, 5)])
                    with self.assertRaises(ValueError):
                        c.do(step, handoff="h", **args)
                    self.assertNotEqual(c.state_now()["seats"]["CTRL"]["status"], "active")
                    break
                c.do(step, handoff="h", **args)

    def test_missing_or_stale_index(self):
        c = self.c
        c.stop("CTRL")
        c.do("receive", thread="next", generation="CTRL-002", handoff="h", **c.proof)
        c.do("yield", handoff="h", stopped=True)
        d = c.prepare("take", thread="next", generation="CTRL-002", handoff="h")
        index = d.pop("index")
        with self.assertRaises(ValueError):
            execute(c.root, c.id, d, True)
        index["pointers"] = {}
        with self.assertRaises(ValueError):
            execute(c.root, c.id, dict(d, index=index), True)

    def test_temporary_task(self):
        c = self.c
        seat = "QA:extra"
        c.do(
            "register",
            seat,
            role="QA",
            thread="tmp",
            generation="QA-001",
            number=1,
            locked=False,
            history_verified=True,
            temporary=True,
        )
        c.log("tmp", tokens(1))
        c.base.update(task="R2")
        with self.assertRaisesRegex(ValueError, "增援"):
            c.grant("g", operation="accept", environment="local", to=seat, recipient=c.evidence(seat))
        with self.assertRaisesRegex(ValueError, "增援"):
            c.dispatch(seat, "screen", "d")

    def test_grant_rejected_on_recipient_replacement(self):
        c = self.c
        args = dict(operation="dispatch", grant="g", target="OPS", unit="item", environment="local")
        c.do("grant", to="CTRL", recipient=c.evidence("OPS"), **args, **c.evidence("CTRL"))
        c.stop("OPS")
        c.do("receive", "OPS", thread="next", generation="OPS-002", handoff="h", **c.proof)
        c.do("yield", "OPS", handoff="h", stopped=True)
        c.do("take", "OPS", thread="next", generation="OPS-002", handoff="h")
        c.do("confirm", "OPS", handoff="h", readback=True, **c.proof)
        self.assertFalse(c.state_now()["grants"]["g"]["active"])
        with self.assertRaises(ValueError):
            c.do("dispatch", recipient=c.evidence("OPS"), **args, **c.evidence("CTRL"))

    def test_pending_dispatch_and_replay(self):
        c = self.c
        c.freeze(frozen())
        c.register("QA", "test")
        job = c.dispatch("QA", "screen", "g", test=qa(), build_evidence="build")["job"]
        self.assertTrue(job)
        with self.assertRaises(ValueError):
            c.do(
                "dispatch",
                operation="dispatch",
                grant="g",
                environment="local",
                target="QA",
                unit="screen",
                test=qa(),
                recipient=c.evidence("QA"),
                build_evidence="build",
                **c.evidence("CTRL"),
            )
        with self.assertRaisesRegex(ValueError, "已在途"):
            c.dispatch("QA", "screen", "another", test=qa(), build_evidence="build")
        self.assertEqual(len(c.state_now()["jobs"]), 1)

    def test_required_builds(self):
        c = self.c
        cand = frozen()
        cand["tests"]["screen"]["artifacts"].append("second")
        c.freeze(cand)
        c.register("QA", "test")
        for i, bad in enumerate(
            (qa(), dict(qa(), builds=[]), dict(qa(), driver_end="other"), dict(qa(), selfcheck=False))
        ):
            with self.assertRaisesRegex(ValueError, "构建"):
                c.dispatch("QA", "screen", "g" + str(i), test=bad, build_evidence="build")
        good = qa()
        good["builds"].append(dict(ready=True, version="c1", artifact="second"))
        self.assertTrue(c.dispatch("QA", "screen", "yes", test=good, build_evidence="build")["eligible"])

    def test_scope_overlap_and_role(self):
        c = self.c
        c.register("QA", "test")
        for who, name in (("QA", "backend/app.py"), ("OPS", "ops/../main"), ("CTRL", "backend/app.py")):
            with self.assertRaises(ValueError):
                c.grant(
                    "wrong",
                    operation="write",
                    environment="local",
                    target=name,
                    to=who,
                    recipient=c.evidence(who),
                    administrative=True,
                )
        c.grant("ok", operation="write", environment="local", target="ops/config")
        with self.assertRaises(ValueError):
            c.grant("nested", operation="write", environment="local", target="ops/config/env")

    def test_full_external_row(self):
        c = self.c
        c.register("QA", "test")
        c.grant("g", operation="update_record")
        a = c.intent("g", operation="update_record")
        d = dict(
            c.scope,
            operation="update_record",
            key=a["key"],
            attempt_id=a["attempt_id"],
            verified_readback=True,
            evidence="readback",
            result="done",
        )
        row = dict(id="service", title="issue", status="ready")
        with self.assertRaises(ValueError):
            c.do("reconcile", after=dict(row, extra="changed"), **d)
        self.assertEqual(c.do("reconcile", after=row, **d)["state"], "done")

    def test_reviewer_before_close(self):
        c = self.c
        c.sign()
        c.grant("a")
        a = c.intent("a")
        args = dict(c.scope, key=a["key"], attempt_id=a["attempt_id"], verified_readback=True)
        c.do("reconcile", result="done", evidence="receipt", **args)
        with self.assertRaisesRegex(ValueError, "独立复核"):
            c.do("close", accepted=True, **c.evidence("CTRL"))
        c.do("review_operation", "QA", evidence="independent", **args, **c.evidence("QA"))
        c.do("close", accepted=True, **c.evidence("CTRL"))
        self.assertFalse(c.state_now()["enabled"])

    def memory_args(self):
        c = self.c
        c.register("QA", "test")
        data = dict(operation="memory", grant="note", environment="local", target="memory/QA.md")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **data)
        return dict(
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
        )

    def test_budget_handoff_note_only(self):
        c = self.c
        args = self.memory_args()
        c.log("test", tokens(10), tokens(810000))
        args.update(c.evidence("QA"))
        with self.assertRaises(ValueError):
            c.do("memory", "QA", **args)
        self.assertTrue(c.do("memory", "QA", handoff_only=True, **args)["applied"])

    def test_interrupted_memory(self):
        c = self.c
        args = self.memory_args()
        with patch("control.persist", side_effect=OSError("disk")), self.assertRaises(OSError):
            c.do("memory", "QA", **args, **c.evidence("QA"))
        self.assertTrue((c.state / "memory-pending.json").exists())
        with self.assertRaises(ValueError):
            c.do("mode", enabled=False, user_request=True)
        preview = c.do("repair_memory", apply=False)
        c.do("repair_memory", transaction=preview["transaction"])
        self.assertFalse(c.state_now()["grants"]["note"]["active"])
        self.assertFalse((c.state / "memory-pending.json").exists())

    def test_memory_conflict_retained(self):
        c = self.c
        args = self.memory_args()
        with patch("control.persist", side_effect=OSError("disk")), self.assertRaises(OSError):
            c.do("memory", "QA", **args, **c.evidence("QA"))
        (c.state / "memory/QA.md").write_text("manual")
        with self.assertRaises(ValueError):
            c.do("repair_memory", apply=False)
        self.assertEqual((c.state / "memory/QA.md").read_text(), "manual")

    def test_efficiency_event(self):
        c = self.c
        d = dict(kind="retry", unit="install", **c.evidence("CTRL"))
        out = [c.do("feedback", fingerprint=k, **d) for k in ("a", "a", "a", "b", "b")]
        self.assertEqual([r["notify"] for r in out], [False, True, False, False, True])
        cfg = dict(roles={}, models={"CTRL": dict(reasoning="high")})
        advice = route(dict(kind="docs"), cfg)
        self.assertEqual(advice["suggested_effort"], "low")
        self.assertFalse(advice["changed"])
        self.assertEqual(advice["models"]["CTRL"]["reasoning"], "high")

    def test_two_failures_need_two_resolutions(self):
        c = self.c
        c.sign()

        def review(label, result, **kw):
            d = dict(operation="sign", grant=label, environment="local", target="REV")
            c.do("grant", to="REV", recipient=c.evidence("REV"), **c.evidence("CTRL"), **d)
            row = dict(frozen()["receipts"][1], result=result, evidence=label)
            return c.do("sign", "REV", receipt=row, **c.evidence("REV"), **d, **kw)["receipt_id"]

        a, b = review("A", "fail"), review("B", "fail")
        with self.assertRaisesRegex(ValueError, "全部未决"):
            review("B-only", "pass", resolves=b, recheck_basis="B")
        review("both", "pass", resolves=[a, b], recheck_basis="both")
        c.grant("deploy")
        cand = frozen()
        cand["receipts"][1].update(evidence="both")
        self.assertTrue(c.intent("deploy", candidate=cand)["applied"])

    def test_temporary_cannot_reconcile_cross_task(self):
        c = self.c
        c.register("QA", "test")
        c.do(
            "register",
            "REV:temp",
            role="REV",
            thread="temp",
            generation="REV-001",
            number=1,
            locked=False,
            history_verified=True,
            temporary=True,
        )
        c.base.update(task="R2")
        c.grant("g", operation="update_record")
        a = c.intent("g", operation="update_record")
        with self.assertRaisesRegex(ValueError, "增援"):
            c.do(
                "reconcile",
                "REV:temp",
                operation="update_record",
                environment="staging",
                target="service",
                key=a["key"],
                attempt_id=a["attempt_id"],
                reconciliation_authorized=True,
                evidence="ack",
                result="not_applied",
                verified_readback=True,
                after=dict(id="service", title="issue", status="open"),
            )

    def test_stale_consistent_indexes(self):
        c = self.c
        c.sign()
        c.base.update(version="c0")
        with self.assertRaisesRegex(ValueError, "登记版本"):
            c.stop("CTRL")

    def test_after_keeps_json_types(self):
        before = dict(id="r", title="x", status="open", quantity=1)
        d = dict(before=before, current=before, desired="ready", allowed=["ready"], fixed=True, eligible=True)
        self.assertEqual(
            table(dict(d, after=dict(before, status="ready", quantity=True)))["action"], "verify_only"
        )

    def test_pm_cannot_be_omitted(self):
        c = self.c
        c.register("PM", "owner")
        job = c.dispatch("PM", "spec", "pm-plan")["job"]
        c.do("finish", "PM", job=job, stopped=True, evidence="spec")
        with self.assertRaisesRegex(ValueError, "产品"):
            c.freeze(frozen())

    def test_no_unregistered_reviewer(self):
        c = self.c
        c.sign()
        c.grant("no", reviewer="none")
        with self.assertRaisesRegex(ValueError, "独立复核人"):
            c.intent("no")

    def test_transfer_review_only(self):
        c = self.c
        c.sign()
        c.grant("a")
        a = c.intent("a")
        args = dict(c.scope, key=a["key"], attempt_id=a["attempt_id"])
        c.do("reconcile", result="done", evidence="external", verified_readback=True, **args)
        c.stop("QA", "newqa")
        c.do("receive", "QA", thread="newqa", generation="QA-002", handoff="h", **c.proof)
        c.do("yield", "QA", handoff="h", stopped=True)
        c.do("take", "QA", thread="newqa", generation="QA-002", handoff="h")
        c.do("confirm", "QA", handoff="h", readback=True, **c.proof)
        c.do(
            "reassign_review",
            approval="new-review",
            reviewer="newqa",
            reviewer_proof=c.evidence("QA"),
            review_authorized=True,
            reason="rotation",
            **c.evidence("CTRL"),
            **args,
        )
        c.do(
            "review_operation", "QA", evidence="readback", verified_readback=True, **c.evidence("QA"), **args
        )
        with self.assertRaises(ValueError):
            c.grant("repeat")
        self.assertEqual(len(c.state_now()["operations"]), 1)

    def test_old_attempt_cannot_review(self):
        c = self.c
        c.sign()
        c.grant("a")
        a = c.intent("a")
        args = dict(c.scope, key=a["key"], attempt_id=a["attempt_id"], verified_readback=True)
        c.do("reconcile", result="not_applied", evidence="A", **args)
        c.base.update(approval="fresh")
        c.grant("b", retry_of=a["attempt_id"])
        args.update(attempt_id=c.intent("b")["attempt_id"])
        c.do("reconcile", result="done", evidence="B", **args)
        with self.assertRaises(ValueError):
            c.do("review_operation", "QA", evidence="A", **c.evidence("QA"), **args)

    def test_no_job_no_accept_or_close(self):
        c = self.c
        c.register("QA", "test")
        d = dict(operation="accept", grant="qa", target="screen", environment="local")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **d)
        with self.assertRaisesRegex(ValueError, "派单"):
            c.do("accept", "QA", **d, **c.evidence("QA"))
        with self.assertRaises(ValueError):
            c.do("close", accepted=True, **c.evidence("CTRL"))

    def test_accept_only_once(self):
        c = self.c
        c.register("QA", "test")
        c.freeze(frozen())
        job = c.dispatch("QA", "screen", "d", test=qa(), build_evidence="complete")["job"]
        d = dict(operation="accept", grant="qa", target="screen", environment="local")
        c.do("grant", to="QA", recipient=c.evidence("QA"), **c.evidence("CTRL"), **d)
        with self.assertRaises(ValueError):
            c.do("accept", "QA", job=job, test=dict(qa(), builds=[]), **d, **c.evidence("QA"))
        self.assertTrue(c.do("accept", "QA", job=job, test=qa(), **d, **c.evidence("QA"))["eligible"])
        with self.assertRaises(ValueError):
            c.do("accept", "QA", job=job, test=qa(), **d, **c.evidence("QA"))

    def test_stale_tip_preserves_floor(self):
        c = self.c
        c.register("QA", "test")
        old = c.evidence("QA")
        c.log("test", tokens(10), compact(1), tokens(5, 1))
        d = dict(operation="accept", grant="a", environment="local", to="QA", target="screen")
        with self.assertRaises(ValueError):
            c.do("grant", recipient=old, **d, **c.evidence("CTRL"))
        c.log("test", tokens(10))
        with self.assertRaises(ValueError):
            c.do("grant", recipient=c.evidence("QA"), **d, **c.evidence("CTRL"))

    def test_stopped_controller(self):
        c = self.c
        d = dict(operation="write", environment="local", target="ops/tool.py")
        c.grant("a", **d)
        with self.assertRaisesRegex(ValueError, "未关闭授权"):
            c.stop("CTRL")
        c.do("mode", enabled=False, user_request=True)
        c.do("mode", enabled=True, user_request=True)
        c.stop("CTRL")
        with self.assertRaises(ValueError):
            c.do("write", "OPS", grant="a", **c.evidence("OPS"), **d)

    def test_handoff_budget_and_recovery(self):
        c = self.c
        c.register("FE", "front")
        data = dict(operation="memory", grant="n", environment="local", target="memory/FE.md")
        c.do("grant", to="FE", recipient=c.evidence("FE"), **c.evidence("CTRL"), **data)
        c.log("front", tokens(10), compact(1), tokens(801000, 1))
        e = c.evidence("FE")
        proof = dict(
            dict.fromkeys(fixture.QUESTIONS, True),
            task="wrong",
            version="c1",
            generation="FE-001",
            thread="front",
            window_id="1",
            risk="normal",
        )
        e["policy"]["recovery"] = proof
        m = dict(
            role="FE",
            previous=None,
            owner_verified=True,
            temporary=False,
            goal="g",
            scope="s",
            progress="p",
            evidence="ref",
            next="n",
            checked_at="now",
            handoff_only=True,
        )
        with self.assertRaisesRegex(ValueError, "恢复依据"):
            c.do("memory", "FE", **m, **data, **e)
        proof["task"] = "R1"
        self.assertTrue(c.do("memory", "FE", **m, **data, **e)["applied"])

    def test_prethreshold_note(self):
        c = self.c
        args = self.memory_args()
        c.log("test", tokens(10), tokens(799999))
        self.assertTrue(c.do("memory", "QA", **args, **c.evidence("QA"), handoff_only=True)["applied"])

    def test_stale_memory_grant(self):
        c = self.c
        c.freeze(frozen())
        args = self.memory_args()
        c.base.update(version="c2")
        second = frozen()
        second["version"] = "c2"
        second["tests"]["screen"]["version"] = "c2"
        c.freeze(second)
        with self.assertRaises(ValueError):
            c.do("memory", "QA", **args, version="c1", **c.evidence("QA"))

    def test_build_identity_read_only(self):
        d = frozen()
        d["tests"]["screen"]["artifacts"].append("second")
        self.assertEqual(acceptance(d)["status"], "partial")
        row = dict(qa(), independent=False, artifacts=["hash", "second"])
        self.assertEqual(plan_tests(dict(requests=[row], index=[qa()]))["decisions"][0]["status"], "blocked")
        a = dict(qa(), independent=False)
        b = dict(a, builds=a["builds"] + [dict(artifact="second", version="c1", ready=True)])
        self.assertEqual(plan_tests(dict(requests=[a, b], index=[]))["planned_runs"], 2)
        d = frozen()
        d["receipts"][0]["risk"] = "different"
        self.assertEqual(acceptance(d)["status"], "partial")

    def test_late_memory_create(self):
        import os

        c = self.c
        args = self.memory_args()
        target = c.state / "memory/QA.md"
        real = os.link

        def edit(src, dst):
            if dst == target:
                target.write_text("user edit")
            return real(src, dst)

        with patch("work.os.link", edit), self.assertRaises(OSError):
            c.do("memory", "QA", **args, **c.evidence("QA"))
        self.assertEqual(target.read_text(), "user edit")
        self.assertTrue((c.state / "memory-pending.json").exists())

    def test_late_memory_edit_on_registry_publish(self):
        import os

        c = self.c
        args = self.memory_args()
        target = c.state / "memory/QA.md"
        real = os.replace

        def edit(src, dst):
            if dst == c.state / "control.json":
                target.write_text("user edit")
            return real(src, dst)

        with patch("control.os.replace", edit), self.assertRaisesRegex(ValueError, "并发"):
            c.do("memory", "QA", **args, **c.evidence("QA"))
        self.assertEqual(target.read_text(), "user edit")
        self.assertTrue((c.state / "memory-pending.json").exists())

    def test_previous_memory_process_exit(self):
        import subprocess
        import sys
        from pathlib import Path

        c = self.c
        args = self.memory_args()
        c.do("memory", "QA", **args, **c.evidence("QA"))
        path = c.state / "memory/QA.md"
        previous = path.read_bytes()
        from hashlib import sha256

        c.do(
            "grant",
            to="QA",
            grant="note2",
            operation="memory",
            environment="local",
            target="memory/QA.md",
            recipient=c.evidence("QA"),
            **c.evidence("CTRL"),
        )
        args.update(grant="note2", previous=sha256(previous).hexdigest(), progress="updated")
        request = c.prepare("memory", "QA", **args, **c.evidence("QA"))
        script = """
import json, sys, os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from control import execute
d=json.load(sys.stdin)
real=os.link
def interrupt(src,dst):
    if Path(dst).name == "QA.md":
        os._exit(76)
    return real(src,dst)
os.link=interrupt
execute(Path(d['root']), d['instance'], d, True)
"""
        import json

        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                script,
                str(Path(__file__).resolve().parents[1] / "skills/codex-commander/scripts"),
            ],
            input=json.dumps(request),
            text=True,
            cwd=c.root,
        )
        self.assertEqual(result.returncode, 76)
        self.assertFalse(path.exists())
        preview = c.do("repair_memory", apply=False)
        self.assertEqual(preview["resolution"], "restore")
        self.assertFalse(path.exists())
        c.do("repair_memory", transaction=preview["transaction"])
        self.assertEqual(path.read_bytes(), previous)
        self.assertTrue(c.state_now()["grants"]["note2"]["active"])
        self.assertTrue(execute(c.root, c.id, request, True)["applied"])
        self.assertIn(b"updated", path.read_bytes())

    def test_external_registry_edit_preserved(self):
        import json, os

        c = self.c
        real = os.replace
        reg = c.state / "control.json"

        def edit(src, dst):
            if dst == reg:
                row = json.loads(reg.read_bytes())
                row.update(revision=row["revision"] + 1, manual=True)
                reg.write_text(json.dumps(row))
            return real(src, dst)

        with patch("control.os.replace", edit), self.assertRaisesRegex(ValueError, "冲突"):
            c.do("mode", enabled=False, user_request=True)
        (witness,) = c.state.glob("control-conflict-*.json")
        self.assertTrue(json.loads(witness.read_bytes())["manual"])
        with self.assertRaisesRegex(ValueError, "冲突"):
            c.state_now()

    def test_broken_trailing_event_keeps_completion(self):
        for tail in (b'{"type":\n', fixture.encode([compact(3)])):
            c = fixture.Control()
            c.setUp()
            self.addCleanup(c.doCleanups)
            c.register("QA", "test")
            c.freeze(frozen())
            c.dispatch("QA", "screen", "assignment", test=qa(), build_evidence="builder")
            first = c.evidence("QA")
            with (c.root / "test").open("ab") as out:
                out.write(fixture.encode([compact(1), tokens(10, 1)]) + tail)
            d = dict(operation="accept", grant="a", environment="local", to="QA", target="screen")
            with self.assertRaises(ValueError):
                c.do("grant", recipient=first, **d, **c.evidence("CTRL"))
            self.assertEqual(c.state_now()["floors"]["test"]["windows"], ["0", "1"])
            c.log("test", tokens(10))
            with self.assertRaises(ValueError):
                c.do("grant", recipient=c.evidence("QA"), **d, **c.evidence("CTRL"))

    def test_memory_handoff_grant_cannot_expand(self):
        c = self.c
        args = self.memory_args()
        c.log("test", tokens(10), tokens(701000))
        e = c.evidence("QA")
        e["policy"]["related_short"] = True
        c.do(
            "grant",
            to="QA",
            recipient=e,
            operation="memory",
            grant="note2",
            target="memory/QA.md",
            environment="local",
            handoff_only=True,
            **c.evidence("CTRL"),
        )
        args.update(grant="note2", size="small", progress="a" * 5000)
        with self.assertRaisesRegex(ValueError, "专用"):
            c.do("memory", "QA", **args, **e)
        with self.assertRaisesRegex(ValueError, "交接要点"):
            c.do("memory", "QA", handoff_only=True, **args, **e)
        args.update(progress="short")
        self.assertTrue(c.do("memory", "QA", handoff_only=True, **args, **e)["applied"])
