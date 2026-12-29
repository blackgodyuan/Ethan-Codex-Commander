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
        assert doctor["version"] == "0.5.1" and guide.read_bytes().startswith(note)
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
        print(old.name, "PASS line 7 conflict/ref, preview, upgrade, preserve preferences/roles/locks/history, re-install, rollback, old doctor, isolate")


if __name__ == "__main__":
    if not sys.argv[1:] or not __debug__:
        sys.exit("Pass the extracted, verified older source directories. Do not use -O.")
    for directory in sys.argv[1:]:
        exercise(Path(directory).resolve())
