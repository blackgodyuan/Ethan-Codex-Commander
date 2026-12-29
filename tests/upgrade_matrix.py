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
        assert doctor["version"] == "0.5.2" and guide.read_bytes().startswith(note)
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
            assert doctor["version"] == "0.5.2" and doctor["revision"] == 8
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
