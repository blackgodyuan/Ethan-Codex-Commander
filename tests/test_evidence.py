from unittest import TestCase
from test_checks import SKILL
from evidence import evaluate, plan_tests, acceptance, table, pointers
import json


def qa():
    return dict(
        task="R1",
        case="screen",
        scope="component",
        artifact="hash",
        dependencies="deps",
        environment="local",
        fixture="demo",
        permission="user",
        driver="d1",
        driver_end="d1",
        inputs="standard",
        risk="normal",
        purpose="regression",
        source="src",
        version="c1",
        builds=[dict(ready=True, version="c1", artifact="hash")],
        selfcheck=True,
        actor="test",
        reviewer="controller",
        time="now",
        evidence="idx",
        role="QA",
        method="run",
        result="pass",
        independent=True,
    )


def spec_for(row):
    from evidence import FACTS
    return dict({k: row[k] for k in FACTS}, artifacts=[b["artifact"] for b in row["builds"]])


def frozen():
    row = qa()
    return dict(
        task="R1",
        version="c1",
        source="src",
        controller="old",
        environment="local",
        implementers=["dev"],
        cases=["screen"],
        tests={"screen": spec_for(row)},
        artifact="hash",
        driver="d1",
        pm=False,
        receipts=[row, dict(row, actor="auditor", role="REV", case="REV", method="review")],
    )


class Evidence(TestCase):
    def test_W01(self):
        want = dict(qa(), independent=False)
        first = plan_tests(dict(requests=[want] * 3, index=[]))
        self.assertEqual(first["planned_runs"], 1)
        second = plan_tests(dict(requests=[want] * 3, index=[qa()]))
        self.assertTrue(all(x["status"] == "reuse" for x in second["decisions"]))
        self.assertEqual(plan_tests(dict(requests=[qa()], index=[qa()]))["planned_runs"], 1)

    def test_W02_W06(self):
        w = dict(
            qa(),
            version="c2",
            independent=False,
            source="src2",
            builds=[dict(ready=True, version="c2", artifact="hash")],
        )

        def decision(**kwargs):
            return plan_tests(dict(requests=[dict(w, **kwargs)], index=[qa()]))["decisions"][0]["status"]

        self.assertEqual(decision(), "run")
        w["unaffected"] = {
            "from": "c1",
            "to": "c2",
            "case": "screen",
            "verified": True,
            "basis": "same dependencies",
        }
        self.assertEqual(decision(), "reuse")
        self.assertEqual(decision(driver="d2", driver_end="d2"), "run")
        self.assertEqual(decision(driver_end="d2"), "blocked")
        self.assertEqual(decision(builds=w["builds"] + [{"ready": False}]), "blocked")
        self.assertEqual(decision(risk="high"), "run")
        self.assertEqual(decision(final=True), "run")

    def test_W05(self):
        d = frozen()
        self.assertEqual(acceptance(d)["status"], "passed")
        d["receipts"][0]["method"] = "files"
        d["receipts"].append(dict(qa(), actor="old"))
        self.assertEqual(acceptance(d)["gaps"], [["QA", "screen"]])
        d["receipts"].append(dict(qa(), actor="dev"))
        self.assertEqual(acceptance(d)["status"], "partial")
        d["receipts"].append(qa())
        d["pm"] = True
        self.assertEqual(acceptance(d)["gaps"], [["PM", "PM"]])

    def test_W07(self):
        cfg = json.loads((SKILL / "assets/settings.json").read_bytes())
        cfg["roles"]["BE"] = "Custom"
        cfg["models"] = {r: dict(model="pinned", reasoning="high") for r in cfg["roles"]}
        self.assertEqual(evaluate(dict(check="route", kind="audit"), cfg)["roles"], {})
        r = evaluate(dict(check="route", kind="backend"), cfg)
        self.assertEqual(r["roles"]["BE"], "Custom")
        self.assertEqual(r["models"], cfg["models"])

    def test_W08(self):
        before = dict(id="stable", title="sample", status="open")
        d = dict(before=before, current=before, desired="ready", allowed=["ready"])
        self.assertEqual(table(d)["action"], "preserve")
        d.update(fixed=True, eligible=True, after=dict(before, status="ready"))
        self.assertEqual(table(d)["action"], "verified")
        with self.assertRaises(ValueError):
            table(dict(d, current=dict(before, id="different")))
        self.assertEqual(table(dict(d, after=dict(d["after"], extra=True)))["action"], "verify_only")

    def test_W09(self):
        doc = dict(
            authoritative=dict(version="v2", evidence="release", task="R1"),
            pointers=dict(overview=dict(version="v1"), memory=dict(version="v1"), past=dict(historical=True)),
        )
        orig = json.dumps(doc)
        self.assertEqual(len(pointers(doc)["preview"]), 2)
        self.assertEqual(orig, json.dumps(doc))
