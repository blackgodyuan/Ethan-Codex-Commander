"""Native, paginated, synthetic only. All paths and appointments are disposable."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import test_handoff as h
from test_handoff_053 import (THREAD, CHILD, LAST, WIN, FILES, legacy, owner, approved,
                              proposal, completed)
from runtime import scan, fingerprint

ALPHA = "0.180.0-alpha.5.1"
PROFILE = "codex-desktop-0.180.0-alpha.5.1-paginated"
FLAGS = ("can_stop", "can_receive", "can_yield", "can_switch",
         "formal_stop_ready", "execution_ready")


def event(kind, **fields):
    return dict(type=kind, payload=fields)


def pair(thread, i, window=None):
    row = h.response("synthetic-%s" % i, 24000 + i, 250, 20, 5)
    row["payload"].update(thread_id=thread, session_id=thread, turn_id="turn", root_turn_id="turn")
    usage = row["payload"]["usage"]
    row["payload"].update(turn_token_usage=usage, thread_token_usage=usage)
    info = dict(last_token_usage=usage, total_token_usage=usage, last_usage_includes_reasoning=True,
                model_context_window=220000)
    token = event("event_msg", type="token_count", info=info)
    if window is not None:
        token["payload"]["context_window"] = dict(window_id=WIN[window])
    return row, token


def desktop(root, origin=False, evidence="none", version=ALPHA, child_window=0):
    thread = THREAD if origin else LAST
    stem = "rollout-2026-01-02T01-02-03-" + thread
    p, c = root/(stem+".jsonl"), root/(stem+"_"+CHILD+".jsonl")
    def header(n, **kw):
        return h.head(root, thread, session_id=thread, originator="Codex Desktop",
                      cli_version=version, history_mode="paginated",
                      context_window=dict(window_id=WIN[n]), **kw)
    def samples(a, b, window):
        return [r for i in range(a, b) for r in pair(thread, i, window if
                evidence == "all" or (evidence == "last" and i == 115) else None)]
    rows = [header(0), event("event_msg", type="task_started", note="按字节核验")]
    rows += samples(0, 1 if origin else 100, 0)
    if origin:
        rows.append(completed(1))
    prefix = h.encode(rows)
    p.write_bytes(prefix + h.encode([completed(2)], len(rows)))
    base = dict(thread_id=thread, end_ordinal_exclusive=len(rows), end_byte_offset=len(prefix))
    child = [header(child_window, history_base=base)]
    if origin:
        child += [completed(n) for n in range(2, 9)] + samples(1, 2, 8)
    else:
        child += samples(100, 116, 0)
    child.append(event("event_msg", type="task_complete", turn_id="turn"))
    c.write_bytes(h.encode(child, len(rows)))
    return [c, p]


def append(path, *rows):
    start = json.loads(path.read_bytes().splitlines()[-1])["ordinal"] + 1
    with path.open("ab") as stream:
        stream.write(h.encode(rows, start))


def change(path, index, **fields):
    rows = [json.loads(x) for x in path.read_bytes().splitlines()]
    rows[index]["payload"].update(fields)
    path.write_bytes(h.encode(rows, rows[0]["ordinal"]))


class Desktop(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def inspect(self, files, thread=THREAD, policy=None, checkpoint=None, save=False):
        return scan(files, self.root, thread, "controller", h.CFG, policy, checkpoint, save)

    def test_L01_02_exact_allowlist_and_physical_identity(self):
        for version in (ALPHA, "0.180.0"):
            files = desktop(self.root, True, version=version)
            r = self.inspect(files, policy=dict(prior_lock=True))
            self.assertEqual((r["compactions"], r.get("window_id"), r["missing_usage"],
                              r["count_status"]), (8, WIN[8], 2, "exact"))
            self.assertEqual((r["action"], r["lock"]["reason"]), ("handoff_pending", "prior_lock"))
            self.assertFalse(r["usage_verified"] or r["tip"])
            self.assertGreater(r["excluded_tail_bytes"], 0)
            if version == ALPHA:
                self.assertEqual(r["profile"], PROFILE)
        for win in (1, 8):
            r = self.inspect(desktop(self.root, True, child_window=win))
            self.assertEqual((r["lower_bound"], r["check_at"], r.get("reason_code")),
                             (1, [2, 1], "header_conflict"))
        other = self.inspect(desktop(self.root, True, version="0.180.0-alpha.5.2"))
        self.assertEqual((other["profile"], other["lower_bound"]), ("strict", 1))
        for field in (dict(originator="other"), dict(cli_version="0.180.0"),
                      dict(session_id=THREAD), dict(history_mode="other"),
                      dict(forked_from_id=CHILD), dict(cwd="/")):
            c, p = desktop(self.root, evidence="all")
            change(c, 0, **field)
            self.assertIsNone(self.inspect([c,p], LAST)["tip"], field)
        c, p = desktop(self.root, evidence="all")
        self.assertIsNone(self.inspect([c.rename(self.root/"copy"), p], LAST)["tip"])

    def test_L03_direct_parent_bytes_ordinal_rollback(self):
        files = desktop(self.root, True)
        c, p = files
        base = json.loads(c.read_bytes().splitlines()[0])["payload"]["history_base"]
        for key, value in (("thread_id", LAST), ("end_byte_offset", base["end_byte_offset"]-1),
                           ("end_ordinal_exclusive", base["end_ordinal_exclusive"]+1)):
            change(c, 0, history_base=dict(base, **{key:value}))
            self.assertIsNone(self.inspect(files)["compactions"])
        c, p = desktop(self.root, True)
        child = c.read_bytes()
        last = h.head(self.root, THREAD, session_id=THREAD, history_mode="paginated",
                      cli_version=ALPHA, originator="Codex Desktop", context_window=dict(window_id=WIN[0]))
        n = base["end_ordinal_exclusive"] + len(child.splitlines())
        last["payload"]["history_base"] = dict(thread_id=CHILD, end_ordinal_exclusive=n,
                                               end_byte_offset=len(child))
        a = c.with_name(c.name.replace(CHILD, LAST))
        a.write_bytes(h.encode([last], n))
        self.assertEqual(self.inspect([c,a,p])["compactions"], 8)
        append(a, event("event_msg", type="thread_rolled_back"))
        self.assertIsNone(self.inspect([c,a,p])["compactions"])
        change(a, 0, history_base=dict(last["payload"]["history_base"], thread_id=THREAD))
        self.assertIsNone(self.inspect([a,c,p])["file_prefix"])
        c, p = desktop(self.root, True)
        c.write_bytes(c.read_bytes().rstrip(b"\n"))
        r = self.inspect([c,p], policy=dict(prior_lock=True))
        self.assertEqual((r["lower_bound"], r["tip"], r["action"]), (8,None,"handoff_pending"))
        self.assertEqual(r.get("physical_chain"),"unverified")

    def test_L04_replay_cache_and_floor(self):
        files = desktop(self.root, evidence="all")
        c, p = files
        check = self.root/"cursor"
        self.assertTrue(self.inspect(files, LAST, {}, check, True)["tip"])
        saved = json.loads(check.read_bytes())["data"]
        saved["signature"] = fingerprint([7, str(self.root), None, LAST, "controller", h.CFG, 3, 80, None, False])
        check.write_text(json.dumps(dict(data=saved, digest=fingerprint(saved))))
        for status in ("failed", "cancelled", "requested", "pending"):
            append(c, event("compacted", status=status))
        append(c, completed(1), completed(1), h.tokens(10, WIN[1]))
        r = self.inspect(files, LAST, {}, check, True)
        self.assertFalse(r["incremental"])
        self.assertEqual((r["compactions"], r["replays"]), (1,1))
        append(c, h.tokens(22, WIN[1]))
        inc = self.inspect(files, LAST, {}, check)
        self.assertTrue(inc["incremental"])
        full = self.inspect(files, LAST)
        for key in ("tip","history","percent","compactions","missing_usage","profile","action"):
            self.assertEqual(inc[key], full[key])
        append(c, event("compacted", **dict(completed(1)["payload"], window_id=WIN[2])))
        bad = self.inspect(files, LAST, dict(prior_lock=True), check, True)
        self.assertEqual((bad["lower_bound"], bad["action"]), (1,"handoff_pending"))
        self.assertIsNone(bad["tip"])

    def test_C01_02_no_inference_from_usage_or_latest(self):
        for version in (ALPHA, "0.180.0"):
            for mode, gaps in (("none", 116), ("last", 115)):
                files = desktop(self.root, evidence=mode, version=version)
                r = self.inspect(files, LAST)
                self.assertEqual((r["action"],r["missing_usage"],r["first_gap"]), ("verify", gaps, [1,4]))
                self.assertEqual(r["count_status"], "unknown" if gaps==116 else "exact")
                self.assertTrue(all(r[k] is None for k in ("percent","remaining","tip")))
                self.assertEqual(r.get("reason_code"), "usage_window_missing")
                self.assertEqual(r.get("physical_chain"), "verified_prefix")
                self.assertGreater(r["excluded_tail_bytes"], 0)
                self.assertIn("历史", r["remedy"])
        c,p = desktop(self.root, evidence="all")
        change(c, -2, info={"model_context_window": 300000})
        self.assertEqual(self.inspect([c,p], LAST).get("reason_code"), "usage_fields_invalid")
        sample = h.tokens(0, WIN[0])
        sample["payload"]["context_window"] = dict(window_id=WIN[3])
        append(c, sample)
        r = self.inspect([c,p], LAST)
        self.assertIsNone(r["tip"])
        self.assertEqual(r.get("reason_code"), "window_conflict")

    def test_C03_04_response_then_same_window_only(self):
        c,p = desktop(self.root, evidence="all")
        read = lambda: self.inspect([c,p], LAST)
        r = read()
        self.assertEqual(r["action"], "continue")
        self.assertTrue(r["tip"] and r["usage_verified"])
        row, sample = pair(LAST, 201, 0)
        append(c, row)
        self.assertEqual(read().get("reason_code"), "response_pending")
        self.assertFalse(read()["tip"])
        append(c, sample)
        self.assertTrue(read()["tip"])
        self.assertFalse(self.inspect([c,p], LAST, dict(expected_tip=r["tip"]))["tip"])
        append(c, pair(LAST, 202)[0], completed(1), h.tokens(1, WIN[1]))
        self.assertFalse(read()["tip"])
        self.assertEqual(read()["action"], "verify")


def request(s, files):
    d = proposal(s)
    info = s.usage(LAST, *files)
    d["receiver"].update(thread=LAST, tip=info["tip"], file_prefix=info["file_prefix"],
                         files=list(map(str, files)))
    return dict(d, next_owner=LAST)


class InstalledDesktop(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()/"site"
        root.mkdir()
        self.s = legacy(root, full=True)
        self.s.files = desktop(root, True)

    def bootstrap(self):
        s = self.s
        before = s.control("status")
        result = s.check("control","--apply",data=approved(s,owner(s)))
        s.rev = result["revision"]
        after = s.control("status")
        for key in ("locks", "seats", "grants", "transfers"):
            self.assertEqual(before[key], after[key])

    def check_flags(self, d, flags, sources):
        s = self.s
        before = h.tree(s.root)
        result = s.control("preflight", **d)
        self.assertEqual(h.tree(s.root), before)
        self.assertEqual([x["source"] for x in result["blockers"]], sources)
        self.assertEqual("".join(str(int(result[k])) for k in FLAGS), flags)
        self.assertFalse(result["written"] or result["applied"])
        if "gate_reasons" in result:
            for k in FLAGS:
                self.assertEqual(result[k], not result["gate_reasons"][k], k)
        return result

    def test_I01_readonly_routes(self):
        s = self.s
        def read():
            return s.check("evidence", data=dict(s.base, check="current_indexes",
                           candidates=["A.md","B.md","gone.md"]))
        before = h.tree(s.root)
        result = read()
        self.assertEqual([x["status"] for x in result["candidates"]], ["unmanaged","unmanaged","missing"])
        self.assertEqual(result["classification"], "unmanaged")
        self.assertEqual(result.get("guidance",{}).get("route"), "owner_review")
        self.assertFalse(result["guidance"]["authorized"])
        self.assertEqual(result["guidance"]["files"][1:], list(FILES[1:]))
        self.assertEqual(result["guidance"]["route"],
                 json.loads(s.cli(h.SCRIPTS/"workspace.py","doctor"))["workflow"]["guidance"]["route"])
        self.assertEqual(h.tree(s.root), before)
        file = s.state/"overview.md"
        original = file.read_bytes()
        file.write_bytes(original + b"\n<!-- commander-current bad -->\n")
        self.assertEqual(read()["guidance"]["route"], "manual_review")
        file.unlink()
        blocked = s.check("evidence", data=dict(s.base,check="current_indexes"),ok=False)
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("overview.md", blocked["reason"])
        file.write_bytes(original)
        (s.state/"memory/CTRL.md").unlink()
        self.assertEqual(read()["classification"], "missing_files")
        h.material(s.state, s.base["instance"], stale=True)
        self.assertEqual(read()["guidance"]["route"], "pointer_review")
        s.check("control", data=owner(s), ok=False)

    def test_H01_all_combinations(self):
        s = self.s
        for managed in (False, True):
            if managed:
                self.bootstrap()
            for broken, missing in ((True, True),(False,True),(True,False),(False,False)):
                with self.subTest(managed=managed, broken=broken, missing=missing):
                    s.files = desktop(s.root, True, child_window=int(broken))
                    d = request(s, desktop(s.root, evidence="none" if missing else "all"))
                    sources = (["origin"] if broken else []) + (["receiver"] if missing else [])
                    if not managed:
                        sources.append("current_indexes")
                    flags = "000000" if broken else "100000" if missing else "110011" if managed else "110000"
                    r = self.check_flags(d, flags, sources)
                    self.assertEqual(r["maintenance"], "idle")
                    self.assertEqual(r["next_action"], "stop")
                    if missing:
                        issue = next(x for x in r["blockers"] if x["source"]=="receiver")
                        self.assertEqual((issue.get("code"),issue.get("missing_usage")), ("usage_window_missing",116))
                    if broken:
                        self.assertEqual(r["blockers"][0]["code"], "header_conflict")
                    if sources:
                        self.assertIsNone(r["resume"])
                        s.control("stop",False,False,**d)
        self.assertFalse(s.control("status")["transfers"])

    def test_H02_03_five_steps_and_fresh_work(self):
        s = self.s
        self.bootstrap()
        files = desktop(s.root, evidence="all")
        d = request(s, files)
        original = s.control("status")
        new = dict(d,thread=LAST,generation="CTRL-002")
        wrong = self.check_flags(new,"110000",[])
        self.assertIn("executor", wrong.get("gate_reasons",{}).get("execution_ready",[]))
        self.assertIn("approval", self.check_flags(dict(d,receiver_authorized=False),
                      "000000",["control.json"])["gate_reasons"]["formal_stop_ready"])
        self.check_flags(dict(d,pending=["unsettled"]), "000000",["control.json"])
        for step, actor, phase, flags in (
            ("stop",d,"stopped","110011"), ("receive",new,"received","110001"),
            ("yield",dict(d,stopped=True),"released","111001"),
            ("take",new,"confirming","111101"), ("confirm",dict(new,readback=True),"complete","111101")):
            if step=="receive":
                row, sample = pair(LAST, 130, 0)
                append(files[0],row)
                held = dict(request(s, files),thread=LAST,generation="CTRL-002")
                self.check_flags(held,"100000",["receiver"])
                s.control("receive",True,False,**held)
                status = s.control("status")
                s.rev = status["revision"]
                self.assertEqual(status["transfers"]["handoff"]["phase"], "stopped")
                append(files[0],sample)
                d["receiver"].update(request(s,files)["receiver"])
            actor = dict(actor,request="unique-"+step)
            if step=="take":
                self.assertEqual(s.control("status")["seats"]["CTRL"]["status"],"released")
                self.check_flags(dict(actor,revision=s.rev-1),"000000",["control.json"])
            r = self.check_flags(actor, flags, [])
            self.assertEqual(r["resume"], step)
            done = s.control(step,True,**actor)
            self.assertEqual(done["phase"], phase)
            self.assertTrue(s.control(step,True,**actor)["replay"])
            status = s.control("status")
            self.assertEqual(status["locks"],original["locks"])
            self.assertFalse(status["grants"])
            self.assertEqual(status["seats"]["CTRL"]["status"]=="active", phase=="complete")
        self.check_flags(new,"111100",[])
        work = dict(operation="write", environment="local", target=".commander/runs/B.md",
                    grant="new-work", administrative=True, seat="CTRL")
        s.control("grant", True, False, to="CTRL", **work, **d["origin"])
        s.control("write", True, False, **work, **d["receiver"])
        s.control("grant", True, to="CTRL", **work, **d["receiver"])
        self.assertTrue(s.control("write", True, **work, **d["receiver"])["applied"])
        s.control("finish", True, seat="CTRL", write="new-work", stopped=True,
                  evidence="isolated", **d["receiver"])

    def test_H01_external_first_read_has_no_confirmed_prefix(self):
        s = self.s
        d = request(s, desktop(s.root))
        d["origin"].update(tip=None,file_prefix=None)
        diag = self.check_flags(d,"000000",["origin","receiver","current_indexes"])
        self.assertEqual(diag["blockers"][0].get("code"),"origin_prefix_required")
        self.assertIn("file_prefix",diag["blockers"][0]["remedy"])
        self.assertFalse(diag["origin"]["tip"])
        self.assertEqual(diag["origin"]["compactions"],8)
        d["origin"]["file_prefix"] = diag["origin"]["file_prefix"]
        self.check_flags(d,"100000",["receiver","current_indexes"])


class NativeConflict(unittest.TestCase):
    def test_L04_transition_with_unrelated_context(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for version in (ALPHA, "0.180.0"):
                files = desktop(root, evidence="all", version=version)
                append(files[0], dict(completed(1), context_window=dict(window_id=WIN[5])),
                       h.tokens(22, WIN[1]))
                r = scan(files,root,LAST,"controller",h.CFG)
                self.assertIsNone(r["tip"])
                self.assertIsNone(r["compactions"])
