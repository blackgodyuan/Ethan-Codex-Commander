"""Build a reproducible, explicit-list source archive. Python standard library only."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
TOP = ["README.md", ".gitignore", "commander.py", "package.py",
       "commander-playground/README.md", "tests/test_checks.py", "tests/test_workspace.py",
       "tests/test_management.py"]
SKILL = ["SKILL.md", "agents/openai.yaml", "scripts/checks.py", "scripts/workspace.py", "scripts/manage.py",
         "references/workflow.md", "references/continuity.md", "references/archiving.md",
         "assets/controller-state.md", "assets/roster.md", "assets/overview.md",
         "assets/decisions.md", "assets/settings.json", "assets/run.md", "assets/handoff.md",
         "assets/prd.md"]


def build():
    out = ROOT / "dist"
    if out.is_symlink():
        raise ValueError("dist must be a project directory")
    out.mkdir(exist_ok=True)
    result = out / "codex-commander-0.2.0.zip"
    if result.is_symlink():
        raise ValueError("refusing linked output")
    files = TOP + ["skills/codex-commander/" + name for name in SKILL]
    for name in files:
        source = ROOT / name
        if source.resolve() != source or not source.is_file():
            raise ValueError(name)
    with ZipFile(result, "w") as archive:
        for name in sorted(files):
            entry = ZipInfo("codex-commander/" + name, date_time=(2026, 12, 14, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, (ROOT / name).read_bytes(), compress_type=ZIP_DEFLATED)
    print(sha256(result.read_bytes()).hexdigest(), result.name)


if __name__ == "__main__":
    build()
