"""Reproducible synthetic fixtures. Never discover or modify real client logs."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import test_handoff as h
from test_chain import missing, response
from runtime import scan

THREAD = "01234567-89ab-7def-8123-456789abcdef"
CHILD = "01234567-89ab-7def-8123-456789abcdea"
LAST = "01234567-89ab-7def-8123-456789abcdeb"
WIN = ["12345678-1234-7123-8123-%012d" % n for n in range(12)]
TARGET = dict(task="B", version="v2", evidence="acceptance-and-release")
FILES = ("runs/B.md", "controller-state.md", "overview.md", "memory/CTRL.md")


def name(root, rid):
    suffix = "" if rid == THREAD else "_" + rid
    return root / ("rollout-2026-01-01T00-00-00-" + THREAD + suffix + ".jsonl")


def header(root, window=0, **fields):
    return h.head(root, THREAD, session_id=THREAD, cli_version="0.180.0",
                  history_mode="paginated", context_window={"window_id": WIN[window]}, **fields)


def completed(n):
    return dict(type="compacted", payload=dict(first_window_id=WIN[0], window_number=n,
                previous_window_id=WIN[n-1], window_id=WIN[n], replacement_history=[]))


def base(rid, prefix, start=0):
    return dict(thread_id=rid, end_ordinal_exclusive=start + len(prefix.splitlines()),
                end_byte_offset=len(prefix), prefix_sha256=sha256(prefix).hexdigest())


def scene(root, full=False, window=0, count=1490, tail=55):
    blank = dict(type="event_msg", payload=dict(type="note", text="合成记录"))
    a, b = name(root, THREAD), name(root, CHILD)
    prefix = h.encode([header(root), h.tokens(10, WIN[0]) if full else missing(),
                       completed(1)] + [blank] * (count - 3))
    discarded = h.encode([completed(2)] + [blank] * (tail-1), count)
    a.write_bytes(prefix + discarded)
    rows = [header(root, window, history_base=base(THREAD, prefix))]
    rows += [completed(n) for n in range(2, 9)] + [h.tokens(10, WIN[8]) if full else missing()]
    b.write_bytes(h.encode(rows, count))
    items = [h.head(root, "new", context_window=dict(window_id="0"))] + [blank] * 19
    items += [h.tokens(120000) if full else missing() for _ in range(100)]
    record = response("r", 10, 3, 8, 2)
    record["payload"].update(thread_id="new", session_id="new", turn_id="turn", root_turn_id="turn")
    items.append(record)
    if full:
        # Full evidence includes a current reading AFTER the last new response.
        items.append(h.tokens(120001))
    (root / "new").write_bytes(h.encode(items + [blank] * (948-len(items))))
    return [b, a], len(discarded)


def legacy(root, installer=h.HERE/"commander.py", full=False):
    s = h.Site()
    s.root, s.state = root, root/".commander"
    (root/"AGENTS.md").write_bytes(b"custom rules\r\n")
    s.cli(installer, "install", "--init", "--apply")
    config = s.state/"settings.json"
    config.write_text(json.dumps(dict(json.loads(config.read_bytes()), persistent_mode=True,
        preferences=dict(enabled=False, heroes={"QA":"reviewer"}))))
    s.rev = 0
    s.base = dict(root=str(root), instance=json.loads((s.state/"identity.json").read_bytes())["instance"],
                  approval="appointment", authorized=True, identity_verified=True,
                  authority_verified=True, task="B", version="v2")
    s.control("mode", True, user_request=True, enabled=True)
    for role in ("CTRL", "PM", "FE", "BE", "QA", "REV", "OPS"):
        s.control("register", True, seat=role, role=role, thread=THREAD if role=="CTRL" else role,
                  number=1, generation=role+"-001", locked=role in ("CTRL","QA","REV"), history_verified=True)
    (s.state/"memory").mkdir(exist_ok=True)
    (s.state/"memory/QA.md").write_bytes(b"private historical QA evidence")
    (s.state/"runs/A.md").write_bytes(b"A local delivery only\r\n")
    for rel, body in zip(FILES, [b"B released\r\n", b"# B released", b"A local\r\n", b"A local"]):
        (s.state/rel).write_bytes(body)
    s.files, s.excluded = scene(root, full)
    return s


def proposal(s):
    def actor(thread, gen, files):
        result = s.usage(thread, *files)
        return dict(thread=thread, generation=gen, latest_verified=True, policy=h.POLICY,
                    identity_verified=True, authority_verified=True, tip=result.get("tip"),
                    file_prefix=result.get("file_prefix"), files=list(map(str, files)))
    return dict(handoff="handoff", seat="CTRL", thread=THREAD, generation="CTRL-001",
                reason="locked", pending=[], boundaries="original", rollback="hold",
                evidence="receipt", next_owner="new", inflight_checked=True, receiver_authorized=True,
                origin=actor(THREAD, "CTRL-001", s.files), receiver=actor("new", "CTRL-002", [s.root/"new"]),
                checks=dict.fromkeys(h.QUESTIONS, True), references={k:"source-"+k for k in h.QUESTIONS},
                indexes_verified=True, index=dict(authoritative=TARGET, pointers=dict.fromkeys(("overview","memory"), TARGET)))


def owner(s):
    return dict(s.base, action="bootstrap_indexes", request="first", revision=s.rev,
                actor_kind="project_owner", executor="uid:" + str(s.root.stat().st_uid), approval="owner-basis",
                owner_verified=True, source_verified=True, history_verified=True, inflight_checked=True,
                pending=[], origin=dict(thread=THREAD, generation="CTRL-001"),
                record="B.md", candidates=["A.md", "B.md"], result="published",
                **TARGET)


def approved(s, req):
    p = s.check("control", data=req)
    path = s.root.parent / "owner-approval.json"
    body = dict(action=req["action"], instance=req["instance"], executor=req["executor"],
                request=req["request"], transaction=p["transaction"], maintenance_approval="approve-once")
    path.write_text(json.dumps(body))
    path.chmod(0o600)
    return dict(req, user_request=True, transaction=p["transaction"], maintenance_approval="approve-once",
                approval_file=str(path))


class Native(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_LOG_01_initial_header(self):
        files, excluded = scene(self.root)
        r = scan(files, self.root, THREAD, "controller", h.CFG)
        self.assertEqual(r["compactions"], 8, r)
        self.assertEqual(r["window_id"], WIN[8])
        self.assertEqual(r["lock"]["at"], [2, 4])
        self.assertEqual(r["excluded_tail_bytes"], excluded)
        self.assertFalse(r["usage_verified"] or r["tip"])

    def test_WIN_01_no_borrow(self):
        scene(self.root)
        r = scan([self.root/"new"], self.root, "new", "controller", h.CFG)
        self.assertEqual((r["action"], r["count_status"], r["observed_compactions"]), ("verify","unknown",0))
        self.assertEqual((r["first_gap"], r["missing_usage"], r["check_at"]), ([1,21],100,[1,948]))
        self.assertFalse(r["usage_verified"] or r["tip"] or r["percent"])
        self.assertIsNone(r["last_verified_usage"])
        self.assertIn("客户端", r["remedy"])


class Installed(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()/"project"
        root.mkdir()
        self.s = legacy(root)

    def test_IDX_01_owner_only(self):
        s = self.s
        before = h.tree(s.root)
        req = owner(s)
        p = s.check("control", data=req)
        self.assertEqual([x["file"] for x in p["plan"]["changes"]], list(FILES))
        self.assertEqual(h.tree(s.root), before)
        data = approved(s, req)
        result = s.check("control", "--apply", data=data)
        self.assertTrue(result["verified"])
        self.assertTrue(s.check("control", "--apply", data=data)["replay"])
        for rel in FILES:
            self.assertTrue((s.state/rel).read_bytes().startswith(before[Path(".commander")/rel]))
        self.assertFalse(s.check("evidence", data=dict(s.base, check="current_indexes"))["blocked"])
        self.assertFalse(s.control("status")["transfers"])

    def test_CTRL_01_no_early_stop(self):
        s = self.s
        args = proposal(s)
        before = h.tree(s.root)
        report = s.control("preflight", **args)
        self.assertFalse(report["formal_stop_ready"])
        self.assertEqual(h.tree(s.root), before)
        self.assertEqual(report["origin"]["compactions"], 8)
        self.assertEqual(report["receiver"]["count_status"], "unknown")
        self.assertEqual(report["indexes"]["classification"], "unmanaged")
        s.control("stop", True, False, **args)
        self.assertFalse(s.control("status")["transfers"])

    def test_IDX_02_bound_approval(self):
        s = self.s
        req = owner(s)
        base = h.tree(s.root)
        data = approved(s, req)
        candidates = s.check("evidence", data=dict(s.base, check="current_indexes",
                             candidates=["A.md","B.md","absent.md"]))["candidates"]
        self.assertEqual([r["status"] for r in candidates], ["unmanaged","unmanaged","missing"])
        for change in (dict(executor=THREAD), dict(executor="new"), dict(actor_kind="CTRL"),
                       dict(seat="CTRL"), dict(user_request=False), dict(maintenance_approval=req["approval"]),
                       dict(revision=7), dict(transaction="other"), dict(task="A"), dict(result="local"),
                       dict(evidence="different"), dict(record="../B.md"), dict(owner_verified=False),
                       dict(approval_file=str(s.state/"identity.json")), dict(pending=["operation"])):
            s.check("control", "--apply", data=dict(data, **change), ok=False)
        approval = Path(data["approval_file"])
        approval.chmod(0o644)
        s.check("control", "--apply", data=data, ok=False)
        approval.chmod(0o600)
        self.assertEqual(h.tree(s.root), base)
        for rel in (*FILES, "runs/A.md"):
            file = s.state/rel
            original = file.read_bytes()
            file.write_bytes(original + b" changed")
            before = h.tree(s.root)
            s.check("control", "--apply", data=data, ok=False)
            self.assertEqual(h.tree(s.root), before)
            file.write_bytes(original)
        config = s.state/"settings.json"
        config.write_text(json.dumps(dict(json.loads(config.read_bytes()), required_indexes=["custom"])))
        s.check("control", data=req, ok=False)
        extra = s.state/"indexes/custom.md"
        extra.parent.mkdir()
        extra.write_bytes(h.marker(req["instance"], TARGET))
        s.check("control", data=req)
        original = extra.read_bytes()
        data = approved(s, req)
        s.check("control", "--apply", data=data)
        self.assertEqual(extra.read_bytes(), original)
        self.assertIn("custom", s.check("evidence", data=dict(s.base, check="current_indexes"))["required"])

    def test_IDX_02_partial_and_damaged(self):
        s = self.s
        req = owner(s)
        f = s.state/"overview.md"
        original = f.read_bytes()
        marker = h.marker(req["instance"], TARGET)
        for body in (marker, marker+marker, b"<!-- commander-current bad -->\n", b"<!--commander-result"):
            f.write_bytes(original+body)
            check = s.check("evidence", data=dict(s.base, check="current_indexes"))
            self.assertEqual(check["classification"], "partial" if body == marker else "invalid")
            s.check("control", data=req, ok=False)
        f.write_bytes(original)
        copy = s.state/"overview-copy"
        copy.write_bytes(original)
        data = approved(s, req)
        copy.replace(f)
        s.check("control", "--apply", data=data, ok=False)
        self.assertEqual(s.control("status")["revision"], 8)

    def test_IDX_03_each_boundary_and_receipt(self):
        from unittest.mock import patch
        import bootstrap
        import control
        s = self.s
        data = approved(s, owner(s))
        original = h.tree(s.state)
        publish = bootstrap.publish

        for i, rel in enumerate(FILES):
            for after in (False, True):
                def interrupt(path, body):
                    if path == s.state/rel and not after:
                        raise OSError("moved")
                    publish(path, body)
                    if path == s.state/rel and after:
                        raise OSError("published")
                with patch("bootstrap.publish", side_effect=interrupt), self.assertRaises(OSError):
                    control.execute(s.root, data["instance"], data, True)
                snapshot = h.tree(s.root)
                self.assertTrue(s.control("status")["index_pending"])
                doctor = json.loads(s.cli(h.SCRIPTS/"workspace.py","doctor"))
                self.assertEqual(doctor["workflow"]["step"], "resume_index_transaction")
                preview = s.check("control", data=data)
                self.assertTrue(preview["resume"])
                self.assertEqual(preview["steps"][i], "done" if after else "moved")
                self.assertEqual(h.tree(s.root), snapshot)
                s.cli(h.HERE/"commander.py", "install","--upgrade", ok=False)
                s.check("control", "--apply", data=dict(data, request="other"), ok=False)
                if i == 0 and after:
                    backup = s.state/"recovery"/("bootstrap-" + data["transaction"])/"0"
                    for protected in (backup, Path(data["approval_file"])):
                        saved = protected.read_bytes()
                        protected.write_bytes(saved + b" ")
                        changed = h.tree(s.root)
                        s.check("control", "--apply", data=data, ok=False)
                        self.assertEqual(changed, h.tree(s.root))
                        protected.write_bytes(saved)
                    path = s.state/rel
                    written = path.read_bytes()
                    path.write_bytes(written+b"concurrent")
                    changed = h.tree(s.root)
                    s.check("control", "--apply", data=data, ok=False)
                    self.assertEqual(changed, h.tree(s.root))
                    path.write_bytes(written)

        persist = control.persist
        def committed(*args):
            persist(*args)
            raise OSError("after receipt")
        with patch("control.persist", side_effect=committed), self.assertRaises(OSError):
            control.execute(s.root, data["instance"], data, True)
        result = s.check("control", "--apply", data=data)
        self.assertTrue(result["replay"])
        self.assertEqual(result["revision"], 9)
        self.assertEqual(len(s.control("status")["index_receipts"]), 1)
        for i, rel in enumerate(FILES):
            self.assertEqual((s.state/result["backup"]/str(i)).read_bytes(), original[Path(rel)])
            self.assertTrue((s.state/rel).read_bytes().startswith(original[Path(rel)]))

    def test_CTRL_04_receiver_gap_after_stop(self):
        s = self.s
        s.files, _ = scene(s.root, True)
        req = approved(s, owner(s))
        s.check("control", "--apply", data=req)
        s.rev = s.control("status")["revision"]
        d = proposal(s)
        self.assertTrue(s.control("preflight", **d)["formal_stop_ready"])
        s.control("stop", True, **d)
        old = s.control("status")
        with (s.root/"new").open("ab") as stream:
            stream.write(h.encode([missing(), h.tokens(1)], 948))
        args = dict(proposal(s), thread="new", generation="CTRL-002")
        diag = s.control("preflight", **args)
        self.assertEqual(diag["recovery"], "verify_receiver")
        self.assertEqual(diag["receiver"]["last_verified_usage"], [1,950])
        self.assertFalse(diag["receiver"]["tip"] or diag["execution_ready"])
        self.assertFalse(diag["receiver"]["usage_verified"])
        s.control("receive", True, False, **args)
        status = s.control("status")
        self.assertEqual(status["locks"], old["locks"])
        self.assertEqual(status["transfers"], old["transfers"])
        self.assertEqual(status["transfers"]["handoff"]["phase"], "stopped")
        s.rev = status["revision"]
        reread = s.control("preflight", **args)
        self.assertEqual(reread["recovery"], "preserve_history")
        self.assertIn("历史", reread["remedy"])
        self.assertEqual(status["floors"]["new"]["prefix"][-1][1], 950)
        self.assertFalse(reread["execution_ready"])
        s.control("reassign_receiver", True, False, previous_receiver="new", **d)
        s.cli(h.HERE/"commander.py","install","--upgrade",ok=False)
        self.assertEqual(status, s.control("status"))

    def test_CTRL_03_unregistered_origin_cannot_use_exception(self):
        from handoff import check
        from control import read
        from workspace import settings
        s = self.s
        s.files, _ = scene(s.root, True)
        s.check("control", "--apply", data=approved(s, owner(s)))
        doc = read(s.state, s.base["instance"])
        del doc["locks"][THREAD]  # in-memory counterfactual only
        args = dict(s.base, **proposal(s), revision=doc["revision"], action="stop")
        args["origin"]["tip"] = None
        for formal in (False, True):
            self.assertFalse(check(s.root, doc, args, settings(s.state/"settings.json"), formal)["ready"])


class Formats(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def read(self, files, **kw):
        return scan(files, self.root, THREAD, "controller", h.CFG, **kw)

    def test_LOG_02_header_modes_and_parent_proof(self):
        for win in (1, 10):
            files, _ = scene(self.root, window=win, count=17)
            self.assertIn("首窗", self.read(files)["reason"])
        for win in (0,1,10):
            a, b = self.root/"a", self.root/"b"
            parent = h.encode([h.head(self.root, THREAD, context_window=dict(window_id="0")), h.compact(1)])
            a.write_bytes(parent)
            b.write_bytes(h.encode([h.head(self.root, THREAD, context_window=dict(window_id=str(win)),
                              history_base=base(THREAD, parent)), h.compact(2)], 2))
            self.assertEqual(self.read([b,a])["compactions"], 2 if win == 1 else None)
        files, _ = scene(self.root, count=15)
        child, parent = files
        rows = [json.loads(x) for x in child.read_bytes().splitlines()]
        del rows[0]["payload"]["history_base"]["prefix_sha256"]
        child.write_bytes(h.encode(rows,15))
        self.assertEqual(self.read(files)["compactions"], 8)
        child.write_bytes(child.read_bytes().replace(b"0.180.0",b"0.179.0"))
        self.assertFalse(self.read(files)["tip"])
        child.write_bytes(h.encode(rows,15))
        for change in (dict(session_id=CHILD), dict(forked_from_id=CHILD), dict(cwd="/"),
                       dict(subagent_history_start_ordinal=1)):
            first = dict(rows[0], payload=dict(rows[0]["payload"], **change))
            child.write_bytes(h.encode([first]+rows[1:],15))
            self.assertIsNone(self.read(files)["compactions"])

    def test_LOG_02_three_rollouts_and_meter(self):
        from meter import report, rollup
        a,b,c = [name(self.root,r) for r in (THREAD, CHILD, LAST)]
        parent = h.encode([header(self.root), completed(1)])
        a.write_bytes(parent)
        child = h.encode([header(self.root, history_base=base(THREAD,parent)), completed(2)], 2)
        b.write_bytes(child)
        r = response("id",11,2,4,1)
        r["payload"]["thread_id"] = THREAD
        def third(rid):
            return h.encode([header(self.root, history_base=base(rid, child, 2)), completed(3), completed(3),
                             completed(4), r],4)
        c.write_bytes(third(CHILD))
        files = [b,c,a]
        good = self.read(files)
        self.assertEqual((good["compactions"],good["replays"]), (4,1))
        entry = report(files,self.root,THREAD,0)
        self.assertEqual(entry["file_prefix"], good["file_prefix"])
        entry.update(attributed=True,role="CTRL",stage="work",run="task")
        self.assertEqual(rollup(dict(run="task",entries=[entry]))["measured"]["total_tokens"], 15)
        c.write_bytes(third(THREAD))
        self.assertIsNone(self.read(files)["compactions"])
        c.write_bytes(third(CHILD))
        import shutil, subprocess
        if shutil.which("zstd"):
            compressed = b.with_suffix(".jsonl.zst")
            data = subprocess.check_output(["zstd","-cq",str(b)])
            compressed.write_bytes(data)
            self.assertEqual(self.read([c,a,compressed])["file_prefix"], good["file_prefix"])
            compressed.write_bytes(data[:-2])
            self.assertIsNone(self.read([c,a,compressed])["compactions"])

    def test_LOG_03_ambiguity_history_and_tampering(self):
        files, _ = scene(self.root, count=9)
        cursor = self.root/"cursor"
        child, parent = files
        last = h.tokens(1,WIN[8])
        rows = [json.loads(x) for x in child.read_bytes().splitlines()]
        child.write_bytes(h.encode(rows[0:-1]+[last],9))
        old = self.read(files, checkpoint=cursor, save=True)
        self.assertEqual(old["compactions"],8)
        saved = cursor.read_bytes()
        parent.write_bytes(parent.read_bytes().replace(b"note",b"edit",1))
        broken = self.read(files, checkpoint=cursor,save=True)
        self.assertEqual((broken["lower_bound"],broken["lock"]), (8,old["lock"]))
        self.assertEqual(saved,cursor.read_bytes())
        # Two physical candidates end at identical decoded boundaries.
        a,b,c = (self.root/k for k in "abc")
        first = h.encode([h.head(self.root,THREAD)])
        middle = h.encode([h.head(self.root,THREAD,history_base=base(THREAD,first))],1)
        padding = b'{"type":"note","ordinal":1,"payload":{}}'
        a.write_bytes(first+padding+b" "*(len(middle)-len(first)-len(padding)-1)+b"\n")
        self.assertEqual(a.stat().st_size,len(middle))
        b.write_bytes(middle)
        c.write_bytes(h.encode([h.head(self.root,THREAD,history_base=base(THREAD,middle,1))],2))
        self.assertIn("不唯一",self.read([a,b,c])["reason"])

    def test_WIN_02_replay_conflicts_and_gaps(self):
        f = name(self.root,THREAD)
        f.write_bytes(h.encode([header(self.root), missing()]))
        missing_native = self.read([f])
        self.assertEqual(missing_native["action"], "verify")
        self.assertIsNone(missing_native["tip"])
        self.assertIsNone(missing_native["compactions"])
        ev = h.tokens(100,WIN[0])
        ev["payload"]["context_window"] = ev["context_window"]
        f.write_bytes(h.encode([header(self.root),ev]))
        self.assertEqual(self.read([f])["compactions"], 0)
        for field in ("first_window_id", "previous_window_id", "window_number", "window_id"):
            bad = completed(1)
            del bad["payload"][field]
            f.write_bytes(h.encode([header(self.root),ev,bad]))
            self.assertIsNone(self.read([f])["tip"])
        f.write_bytes(h.encode([header(self.root),ev,missing(),ev]))
        got = self.read([f])
        self.assertEqual(got["last_verified_usage"],[1,4])
        self.assertFalse(got["tip"] or got["usage_verified"] or got["percent"])
        f.write_bytes(h.encode([header(self.root),ev,dict(type="event_msg",payload=dict(type="thread_rolled_back"))]))
        self.assertIsNone(self.read([f])["tip"])


class CandidateLogs(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_LOG_03_meter_replayed_transition(self):
        from meter import report
        f = name(self.root, THREAD)
        f.write_bytes(h.encode([header(self.root), completed(1), completed(1)]))
        self.assertIn("压缩用量覆盖待核", report([f], self.root, THREAD, 1)["coverage"])
        self.assertNotIn("压缩用量覆盖待核", report([f], self.root, THREAD, 2)["coverage"])

    def test_WIN_02_response_after_sample_and_incremental_replay(self):
        f, cursor = self.root/"one", self.root/"cursor"
        def read():
            return scan([f], self.root, "one", "controller", h.CFG, checkpoint=cursor, save=True)
        first = response("first", 10, 3, 8, 2)
        fresh = response("next", 11, 3, 8, 2)
        rows = [h.head(self.root, "one"), first, h.tokens(15000), first]
        f.write_bytes(h.encode(rows))
        self.assertTrue(read()["usage_verified"])
        old = cursor.read_bytes()
        rows += [fresh, first, dict(type="event_msg", payload=dict(type="note"))]
        f.write_bytes(h.encode(rows))
        r = read()
        self.assertTrue(r["incremental"])
        self.assertFalse(r["usage_verified"])
        self.assertEqual([r[k] for k in ("tip","percent","remaining")], [None]*3)
        self.assertEqual((r["action"], r["last_verified_usage"], r["pending_response"]), ("verify",[1,3],[1,5]))
        self.assertEqual(cursor.read_bytes(), old)
        f.write_bytes(h.encode(rows + [h.tokens(18000), fresh]))
        self.assertTrue(read()["usage_verified"])

    def test_WIN_01_response_alone_never_proves_zero(self):
        f = self.root/"one"
        ev = response("unpaired",10,3,8,2)
        ev["context_window"] = {"window_id":"0"}
        f.write_bytes(h.encode([h.head(self.root,"one",context_window={"window_id":"0"}), ev]))
        r = scan([f],self.root,"one","controller",h.CFG)
        self.assertEqual((r["count_status"], r["compactions"], r["tip"]), ("unknown",None,None))
        self.assertFalse(r["usage_verified"])

    def test_LOG_03_pending_retains_lock_without_resume(self):
        f, cursor = self.root/"one", self.root/"cursor"
        f.write_bytes(h.encode([h.head(self.root,"one"), *[h.compact(i) for i in range(1,5)],
                                h.tokens(4,4), response("pending",10,3,8,2)]))
        r = scan([f],self.root,"one","controller",h.CFG,checkpoint=cursor,save=True)
        self.assertIsNone(r["tip"])
        floor = json.loads(cursor.read_bytes())["data"]
        self.assertIsNone(floor["next"])
        self.assertEqual(floor["lock"],r["lock"])
        f.write_bytes(b"")
        truncated = scan([f],self.root,"one","controller",h.CFG,checkpoint=cursor,save=True)
        self.assertEqual((truncated["lower_bound"],truncated["lock"]),(4,r["lock"]))

    def test_WIN_02_compaction_does_not_pair_an_earlier_response(self):
        f = self.root/"one"
        f.write_bytes(h.encode([h.head(self.root,"one"), h.tokens(14000), response("last",10,3,8,2),
                                h.compact(1), h.tokens(15000,1)]))
        r = scan([f],self.root,"one","controller",h.CFG)
        self.assertEqual(r["compactions"], 1)
        self.assertFalse(r["tip"] or r["usage_verified"])


class CandidateInstalled(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()/"project"
        root.mkdir()
        self.s = legacy(root, full=True)

    def ready(self):
        s = self.s
        s.rev = s.check("control","--apply",data=approved(s, owner(s)))["revision"]
        return s

    def test_IDX_02_owner_identity_at_preview(self):
        s = self.s
        for executor in ("new", "unassigned", "uid:" + str(s.root.stat().st_uid + 1)):
            with self.subTest(executor=executor):
                s.check("control", data=dict(owner(s),executor=executor), ok=False)
        self.assertEqual(s.control("status")["revision"],8)

    def test_IDX_02_owner_private_location(self):
        s = self.s
        data = approved(s, owner(s))
        folder = s.root.parent/"shared"
        folder.mkdir()
        folder.chmod(0o777)
        path = folder/"approval.json"
        Path(data["approval_file"]).rename(path)
        s.check("control","--apply",data=dict(data,approval_file=str(path)),ok=False)
        self.assertEqual(s.control("status")["revision"],8)

    def test_IDX_03_backup_created_during_move(self):
        from unittest.mock import patch
        import control
        s = self.s
        data = approved(s, owner(s))
        backup = s.state/"recovery"/("bootstrap-"+data["transaction"])/"0"
        old = (s.state/FILES[0]).read_bytes()
        exists = Path.exists
        checks = []
        def race(path):
            result = exists(path)
            # Simulate a stale negative lookup at the last check before the move.
            if path == backup and exists(path.parent) and not result:
                checks.append(path)
                if len(checks) == 2:
                    path.write_bytes(b"other writer")
            return result
        with patch.object(Path, "exists", race), self.assertRaises((ValueError,OSError)):
            control.execute(s.root, data["instance"], data, True)
        self.assertEqual(backup.read_bytes(), b"other writer")
        self.assertEqual((s.state/FILES[0]).read_bytes(), old)
        self.assertEqual(s.control("status")["revision"],8)

    def test_CTRL_03_high_risk_survives_every_step(self):
        s = self.ready()
        d = dict(proposal(s),high_risk=True,external_checked=True)
        s.control("stop",True,**d)
        for action in ("receive","yield","take","confirm"):
            step = dict(d,stopped=True,readback=True)
            if action != "yield":
                step.update(thread="new",generation="CTRL-002")
            dropped = dict(step)
            del dropped["high_risk"], dropped["external_checked"]
            before = h.tree(s.root)
            for bad in (dropped,dict(step,high_risk=False),dict(step,external_checked=False)):
                self.assertFalse(s.control("preflight",**bad)["execution_ready"])
                s.control(action,True,False,**bad)
            self.assertEqual(h.tree(s.root),before)
            s.control(action,True,**step)
        self.assertEqual(s.control("status")["transfers"]["handoff"]["phase"],"complete")

    def test_CTRL_04_late_response_and_same_number_recovery(self):
        s = self.ready()
        s.control("stop", True, **proposal(s))
        old = s.control("status")
        ev = response("fresh",11,3,8,2)
        ev["payload"]["thread_id"] = "new"
        with (s.root/"new").open("ab") as stream:
            stream.write(h.encode([ev],948))
        def request():
            return dict(proposal(s),thread="new",generation="CTRL-002")
        d = request()
        self.assertFalse(s.control("preflight",**d)["execution_ready"])
        s.control("receive",True,False,**d)
        status = s.control("status")
        self.assertEqual(status["locks"],old["locks"])
        self.assertEqual(status["transfers"],old["transfers"])
        s.rev = status["revision"]
        with (s.root/"new").open("ab") as stream:
            stream.write(h.encode([h.tokens(120002)],949))
        self.assertTrue(s.control("preflight",**request())["execution_ready"])
        self.assertEqual(s.control("receive",True,**request())["phase"],"received")
