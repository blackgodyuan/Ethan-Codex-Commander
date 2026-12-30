"""Build a reproducible, explicit-list source archive. Python standard library only."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from commander import SKILL, VERSION

ROOT = Path(__file__).resolve().parent

TOP = [
    "CHANGELOG.md",
    "tests/test_domains.py",
    "README.md",
    ".gitignore",
    "commander.py",
    "package.py",
    "commander-playground/README.md",
    "tests/test_checks.py",
    "tests/test_workspace.py",
    "tests/test_management.py",
    "tests/test_entry_rules.py",
    "tests/test_runtime.py",
    "tests/test_upgrade.py",
    "tests/test_chain.py",
    "tests/test_control.py",
    "tests/test_handoff.py",
    "tests/test_handoff_053.py",
    "tests/test_desktop_054.py",
    "tests/test_counted.py",
    "tests/test_continuity_052.py",
    "tests/test_gates_rc2.py",
    "tests/test_maintenance_rc2.py",
    "tests/test_history_rc2.py",
    "tests/test_meter_rc2.py",
    "tests/test_evidence.py",
    "tests/test_lifecycle.py",
    "tests/upgrade_matrix.py",
    "benchmark.py",
]


def build():
    out = ROOT / "dist"
    if out.is_symlink():
        raise ValueError("dist must be a project directory")
    out.mkdir(exist_ok=True)
    result = out / f"codex-commander-{VERSION}.zip"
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
    digest = sha256(result.read_bytes()).hexdigest()
    checksum = result.with_suffix(".zip.sha256")
    if checksum.is_symlink():
        raise ValueError("refusing linked checksum")
    checksum.write_text(f"{digest}  {result.name}\n", encoding="ascii")
    print(digest, result.name)


if __name__ == "__main__":
    build()
