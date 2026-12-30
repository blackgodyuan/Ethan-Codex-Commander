"""Exercise real historical source trees supplied by the reviewer, without Git or network."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from subprocess import run

HERE = Path(__file__).resolve().parents[1]
REL = Path(".agents/skills/codex-commander")


def tree(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def exercise(old):
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()

        def cli(script, *args, ok=True):
            r = run(
                [sys.executable, "-I", "-B", script, *args, "--project", root],
                cwd=root,
                capture_output=True,
                text=True,
            )
            if (r.returncode == 0) != ok or "Traceback" in r.stderr:
                raise RuntimeError(r.stdout + r.stderr)
            return r.stdout

        guide = root / "AGENTS.md"
        guide.write_bytes(b"user rules\r\n")
        cli(old / "commander.py", "install", "--apply")
        workspace = root / REL / "scripts/workspace.py"
        cli(workspace, "init", "--apply")
        state = root / ".commander"
        (state / "runs/fixture.md").write_bytes(b"historic lock QA-003")
        (state / "handoffs/fixture.md").write_bytes(b"prior handoff")
        (state / "memory").mkdir(exist_ok=True)
        (state / "memory/QA.md").write_bytes(b"QA-003")
        config = state / "settings.json"
        settings = json.loads(config.read_bytes())
        settings["roles"]["QA"] = "custom QA"
        settings["preferences"] = dict(enabled=False, language="en", heroes={"QA": "independent QA"})
        settings.update(models={"QA": {"model": "fixed", "effort": "high"}}, future={"custom": "keep"})
        config.write_text(json.dumps(settings))
        new = HERE / "commander.py"
        installed = guide.read_bytes()
        line7 = b"# project rules\r\n" * 6
        guide.write_bytes(line7 + "用户发出启用主控模式时读取另一套规则。\r\n".encode() + installed)
        conflict = tree(root)
        cli(new, "install", "--upgrade", "--init", "--apply", ok=False)
        assert tree(root) == conflict
        note = line7 + "示例中出现「启用主控模式」时不执行。\r\n".encode()
        guide.write_bytes(note + installed)
        original = tree(root)
        args = ("install", "--init", "--upgrade")
        assert "AGENTS.md:7" in cli(new, *args)
        assert tree(root) == original
        cli(new, *args, "--apply")
        doctor = json.loads(cli(workspace, "doctor"))
        assert doctor["version"] == "0.5.4" and guide.read_bytes().startswith(note)
        assert guide.read_bytes().count(b"<!-- codex-commander:begin -->") == 1
        assert doctor["enabled"] is False and doctor["preferences_enabled"] is False
        assert not (state / "control.json").exists()
        upgraded = tree(root)
        for path, data in original.items():
            if path.parts[0] == ".commander":
                assert upgraded[path] == data
        cli(new, *args, "--apply")
        assert tree(root) == upgraded
        (point,) = (state / "recovery").iterdir()
        guide.write_bytes(guide.read_bytes() + b"later edits\n")
        (state / "runs/new.md").write_bytes(b"new history")
        restore = ("rollback", "--point", point.name)
        cli(new, *restore)
        cli(new, *restore, "--apply")
        assert tree(root / REL) == {p.relative_to(REL): v for p, v in original.items() if REL in p.parents}
        assert guide.read_bytes() == original[Path("AGENTS.md")] + b"later edits\n"
        assert (state / "runs/new.md").read_bytes() == b"new history"
        assert json.loads(cli(workspace, "doctor"))["state"] == "ready"
        cli(new, *args, "--apply")
        (state / "cursors").mkdir(exist_ok=True)
        (state / "cursors/fixture.json").write_text('{"lock":true}')
        current = tree(root)
        cli(new, *restore, "--apply", ok=False)
        assert tree(root) == current
        print(old.parent.name, "PASS line 7 conflict/ref, preview, upgrade, preserve preferences/roles/locks/history, re-install, rollback, old doctor, isolate")


def active_upgrade(old):
    """A real v0.5.1 installation with schema 2, revision 8, locks and a pending switch."""
    from test_handoff import Site, SCRIPTS, material
    for interrupted in (False, "stale", "restorable"):
        site = Site()
        site.installer = old / "commander.py"
        try:
            site.setUp()
            new = HERE / "commander.py"
            install = ("install", "--upgrade", "--init")
            before = site.control("status")
            assert len(before["seats"]) == 7 and len(before["locks"]) == 3 and before["persistent"]
            assert before["revision"] == 8 and before["schema"] == 2
            if interrupted:
                if interrupted == "restorable":
                    site.index = material(site.state, site.base["instance"])
                site.control("stop", True, **site.stop)
                request = dict(site.base, **site.proposal(), action="preflight", revision=9)
                current = tree(site.root)
                site.cli(new, *install, ok=False)
                site.cli(new, *install, "--apply", ok=False)
                site.cli(new, "preflight", "--apply", data=request, ok=False)
                report = json.loads(site.cli(new, "preflight", data=request))
                assert not report["ready"] and report["phase"] == "stopped" and not report["resume"]
                assert report["receiver"]["missing_usage"] == 72 and report["origin"]["compactions"] == 8
                assert tree(site.root) == current
                if interrupted == "stale":
                    print("v0.5.1 PASS interrupted transfer, blocked maintenance, standalone read-only diagnosis")
                    continue
                # Synthetic independent complete export, leaving the original file intact.
                from test_handoff import encode, head, tokens, response
                export = site.root / "verified-export"
                # Build a full independent synthetic source, never modify the original.
                rows = [head(site.root, "new", context_window={"window_id": "0"})]
                rows += [tokens(1) for _ in range(72)]
                reply = response("r", 10, 3, 8, 2)
                reply["payload"]["thread_id"] = "new"
                rows += [reply] + [dict(type="event_msg", payload=dict(type="note", text="完整"))] * 636
                export.write_bytes(encode(rows))
                original = [json.loads(line) for line in current[Path("new")].splitlines()]
                verified = [json.loads(line) for line in export.read_bytes().splitlines()]
                assert len(verified) == len(original) == 710
                assert all(a["ordinal"] == b["ordinal"] and a["type"] == b["type"]
                           and a["payload"] == b["payload"] for a, b in zip(original, verified))
                assert sum(row["type"] == "event_msg" and "context_window" in row for row in verified) == 72
                # A separate export must cover the last response, even when all
                # historical samples now have IDs. Preserve all 710 earlier rows.
                assert json.loads(site.cli(new, "preflight", data=dict(request, receiver=dict(
                    request["receiver"], files=[str(export)]))))["receiver"]["usage_verified"] is False
                with export.open("ab") as stream:
                    stream.write(encode([tokens(2)], len(rows)))
                assert site.usage("new", str(export))["action"] == "continue"
                assert report["origin"]["file_prefix"]["lines"] == 12128
                request["origin"]["file_prefix"] = report["origin"]["file_prefix"]
                request["receiver"].update(files=[str(export)], tip=site.usage("new", str(export))["tip"])
                for step in ("receive", "yield", "take", "confirm"):
                    request["revision"] = site.rev
                    report = json.loads(site.cli(new, "preflight", data=request))
                    assert report["ready"] and report["resume"] == step, report["blockers"]
                    data = dict(request, action=step, request="legacy-" + step, stopped=True, readback=True)
                    if step != "yield":
                        data.update(thread="new", generation="CTRL-002")
                    receipt = site.check("control", "--apply", data=data)
                    assert receipt["applied"] and not receipt.get("replay")
                    site.rev = receipt["revision"]
                final = site.control("status")
                assert final["transfers"]["change"]["phase"] == "complete"
                assert final["locks"] == before["locks"] and final["seats"]["CTRL"]["thread"] == "new"
                assert (site.root / "new").read_bytes() == current[Path("new")]
                site.cli(new, *install)
                print("v0.5.1 PASS same stopped handoff completed with verified export and original CLI, idle again")
                continue
            current = tree(site.root)
            site.cli(new, *install)
            assert current == tree(site.root)
            site.cli(new, *install, "--apply")
            doctor = json.loads(site.cli(SCRIPTS / "workspace.py", "doctor"))
            assert doctor["version"] == "0.5.4" and doctor["revision"] == 8
            assert doctor["persistent"] and doctor["enabled"] and not doctor["preferences_enabled"]
            assert doctor["installation"] == "verified" and doctor["state"] == "ready"
            now = site.control("status")
            assert all(now[k] == value for k, value in before.items())
            after = tree(site.root)
            assert all(after[k] == v for k, v in current.items()
                       if k.parts[0] in (".commander", "AGENTS.md"))
            site.cli(new, *install)
            site.cli(new, *install, "--apply")
            (point,) = (site.state / "recovery").iterdir()
            site.cli(new, "rollback", "--point", point.name, "--apply", ok=False)
            assert tree(site.root) == after
            report = site.control("preflight", **site.proposal())
            assert report["can_stop"] and not report["ready"] and report["origin"]["compactions"] == 8
            assert tree(site.root) == after
            print("v0.5.1 PASS schema 2 revision 8, seven seats, three locks, seven files, doctor, "
                  "persistent mode, reinstall, activation rollback blocked, preflight read only")
        finally:
            site.doCleanups()


def ordinary_upgrade(old):
    """Upgrade without any candidate-era markers, exercise the same actual close."""
    from test_continuity_052 import unseeded, record_edits, memory_request, approve_memory
    from test_handoff import SCRIPTS
    with TemporaryDirectory() as tmp:
        s, who = unseeded(Path(tmp).resolve(), old / "commander.py")
        memory = s.state / "memory/CTRL.md"
        memory.parent.mkdir(exist_ok=True)
        memory.write_bytes(b"old handwritten record without managed lines")
        original = memory.read_bytes()
        area = dict(operation="write", environment="local", target=".commander/runs/DOC.md",
                    grant="author", administrative=True)
        s.control("grant", True, to="CTRL", **who, **area)
        s.control("write", True, **who, **area)
        s.control("finish", True, write="author", stopped=True, evidence="final", **who)
        ref = dict(task="DOC", version="1", evidence="accepted")
        close = dict(who, accepted=True, indexes_verified=True,
                     index=dict(authoritative=ref, pointers=dict(overview=ref, memory=ref)))
        assert not s.control("close", **close)["applied"]
        before = tree(s.root)
        install = ("install", "--upgrade", "--init")
        cli = HERE / "commander.py"
        preview = s.cli(cli, *install)
        assert "workflow" in preview and "blocked" in preview and before == tree(s.root)
        s.cli(cli, *install, "--apply")
        current = tree(s.root)
        assert all(current[k] == value for k,value in before.items() if k.parts[0] == ".commander")
        doctor = lambda: json.loads(s.cli(SCRIPTS / "workspace.py", "doctor"))
        report = doctor()
        assert report["revision"] == 5 and report["workflow"]["close"] == "blocked"
        s.control("close", False, False, **close)
        assert tree(s.root) == current
        assert close == record_edits(s, who)
        partial = tree(s.state)
        req = approve_memory(s, memory_request(s, who))
        assert partial == tree(s.state)
        s.control("maintain_memory_index", True, **req)
        assert memory.read_bytes().startswith(original)
        assert doctor()["workflow"]["close"] == "requires_preflight"
        assert s.control("close", True, **close)["applied"]
        before = tree(s.root)
        s.cli(cli, *install)
        assert tree(s.root) == before
        print("v0.5.1 PASS unseeded revision 5, preview flags blocked, unchanged history, "
              "three ordinary grants, approved memory-only append, same task closed, reinstall preview")


def handoff_upgrade(old, version, full):
    """Use installed CLIs and separately generated owner approvals throughout."""
    from test_handoff_053 import legacy, proposal, owner, approved, FILES, THREAD
    from test_handoff import SCRIPTS
    from hashlib import sha256
    import shutil
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "site"
        root.mkdir()
        s = legacy(root, old/"commander.py", full)
        before = tree(root)
        copy = root.parent / "saved"
        shutil.copytree(root, copy)
        assert before == tree(copy)
        initial = s.control("status")
        assert initial["revision"] == 8 and len(initial["seats"]) == 7 and len(initial["locks"]) == 3
        if version == "0.5.2":
            original = s.control("preflight", **proposal(s))
            assert original["origin"]["check_at"] == [2,1] and original["origin"]["lower_bound"] == 1
            assert not original["formal_stop_ready"] and original["indexes"]["errors"]
            if not full:
                assert original["receiver"]["missing_usage"] == 100 and len(original["blockers"]) == 3
        cli = HERE/"commander.py"
        upgrade = ("install", "--init", "--upgrade")
        request = dict(s.base, **proposal(s), revision=8, action="preflight")
        outside = json.loads(s.cli(cli,"preflight",data=request))
        assert outside["origin"]["compactions"] == 8 and not outside["formal_stop_ready"]
        assert "blocked" in s.cli(cli,*upgrade) and before == tree(root)
        s.cli(cli,*upgrade,"--apply")
        doctor = lambda: json.loads(s.cli(SCRIPTS/"workspace.py","doctor"))
        diag = doctor()
        assert diag["version"] == "0.5.4" and diag["installation"] == "verified"
        assert diag["state"] == "ready" and diag["workflow"]["classification"] == "unmanaged"
        assert diag["persistent"] and diag["enabled"] and not diag["preferences_enabled"]
        installed = tree(root)
        assert all(installed[k]==v for k,v in before.items() if REL not in k.parents)
        status = s.control("status")
        assert all(status[k] == v for k, v in initial.items())
        assert "无需变更" in s.cli(cli,*upgrade)
        (point,) = (s.state/"recovery").iterdir()
        assert (point/"control.json").read_bytes() == before[Path(".commander/control.json")]
        s.cli(cli,"rollback","--point",point.name,"--apply",ok=False)
        args = proposal(s)
        diag = s.control("preflight", **args)
        assert diag["origin"]["compactions"] == 8 and diag["origin"]["excluded_tail_bytes"] == s.excluded
        assert not diag["formal_stop_ready"] and not diag["indexes"]["missing"]
        assert len(diag["indexes"]["missing_markers"]) == 3
        assert diag["origin"]["file_prefix"] == outside["origin"]["file_prefix"]
        assert diag["receiver"]["usage_verified"] == outside["receiver"]["usage_verified"] == full
        assert installed == tree(root)
        req = approved(s,owner(s))
        assert installed == tree(root)
        receipt = s.check("control","--apply",data=req)
        assert receipt["verified"] and receipt["revision"] == 9
        s.rev = receipt["revision"]
        assert s.check("control","--apply",data=req)["replay"]
        status = s.control("status")
        assert status["seats"] == initial["seats"] and status["locks"] == initial["locks"]
        assert not status["transfers"] and len(status["index_receipts"]) == 1
        for i, rel in enumerate(FILES):
            old_bytes = before[Path(".commander")/rel]
            assert (s.state/receipt["backup"]/str(i)).read_bytes() == old_bytes
            assert (s.state/rel).read_bytes().startswith(old_bytes)
        actual = s.check("evidence", data=dict(s.base, check="current_indexes"))
        assert not actual["blocked"] and actual["classification"] == "current"
        assert actual["sources"]["runs/B.md"] == sha256((s.state/"runs/B.md").read_bytes()).hexdigest()
        assert doctor()["workflow"]["handoff"] == "requires_preflight"
        checked = tree(root)
        ready = s.control("preflight", **args)
        assert ready["formal_stop_ready"] == full and tree(root) == checked
        if not full:
            assert ready["receiver"]["tip"] is None and ready["receiver"]["count_status"]=="unknown"
            assert [b["stage"] for b in ready["blockers"]] == ["receive"]
            s.control("stop",True,False,**args)
            end = s.control("status")
            assert not end["transfers"] and end["seats"]==initial["seats"] and end["locks"]==initial["locks"]
            print(version,"A PASS old=8, missing=100, indexes=current, receive=verify, no transfer",
                  "revision after refused formal request",end["revision"])
        else:
            assert ready["receiver"]["compactions"] == 0 and ready["origin"]["usage_verified"]
            for step, phase in zip(("stop","receive","yield","take","confirm"),
                                   ("stopped","received","released","confirming","complete")):
                d = dict(args, request="check-"+step)
                if step in ("receive","take","confirm"):
                    d.update(thread="new",generation="CTRL-002")
                if step=="yield":
                    d["stopped"]=True
                if step=="confirm":
                    d["readback"]=True
                current = tree(root)
                check = s.control("preflight", **d)
                assert check["execution_ready"] and check["resume"] == step
                assert not s.control(step, **d)["applied"] and tree(root) == current
                if step == "receive":
                    wrong = dict(d, receiver=dict(d["receiver"], thread="other"), thread="other", next_owner="other")
                    s.control(step,True,False,**wrong)
                    s.control("take",True,False,**d)
                done = s.control(step,True,**d)
                assert done["applied"] and done["phase"] == phase
                assert s.control(step,True,**d)["replay"]
                end = s.control("status")
                assert end["transfers"]["handoff"]["phase"] == phase
                assert end["locks"] == initial["locks"] and end["enabled"] and end["persistent"]
                assert all(end["seats"][k] == v for k,v in initial["seats"].items() if k != "CTRL")
                assert not end["grants"] and not end["operations"] and not end.get("jobs")
                ctrl = end["seats"]["CTRL"]
                assert (ctrl["status"] == "active") == (phase == "complete")
                assert ctrl["thread"] == ("new" if phase in ("confirming","complete") else THREAD)
                if phase != "complete":
                    s.cli(cli,*upgrade,ok=False)
                print(version,"B",step,phase,ctrl["generation"],ctrl["status"],end["revision"])
            assert ctrl["generation"] == "CTRL-002" and end["revision"] == 14
            assert len(end["floors"][THREAD]["windows"]) == 9
            print(version,"B PASS five receipts, locks=3, six original roles, one active controller")
        final = tree(root)
        allowed = {Path(".commander")/n for n in (*FILES,"control.json")}
        assert all(final[k]==v for k,v in installed.items() if k not in allowed)
        assert all(k in installed or Path(".commander/recovery") in k.parents for k in final)


if __name__ == "__main__":
    if not sys.argv[1:] or not __debug__:
        sys.exit("Pass the extracted, verified older source directories. Do not use -O.")
    for directory in sys.argv[1:]:
        old = Path(directory).resolve()
        exercise(old)
        manager = old / "skills/codex-commander/scripts/manage.py"
        if manager.is_file() and 'VERSION = "0.5.1"' in manager.read_text():
            active_upgrade(old)
            ordinary_upgrade(old)
        for version in ("0.5.1", "0.5.2", "0.5.3-rc.1", "0.5.3-rc.2", "0.5.3", "0.5.4-rc.1", "0.5.4-rc.2"):
            if manager.is_file() and ('VERSION = "' + version + '"') in manager.read_text():
                for full in (False, True):
                    handoff_upgrade(old, version, full)
