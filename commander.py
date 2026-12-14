"""Project-only installer. All changes require --apply. Python >= 3.9."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parent
BUNDLE = SOURCE / "skills" / "codex-commander"
REL = Path(".agents/skills/codex-commander")
MANIFEST = ".commander-install.json"
BEGIN = "<!-- codex-commander:begin -->"
END = "<!-- codex-commander:end -->"
ROUTE = f"""{BEGIN}
## Codex Commander

仅当用户明确发出「启用主控模式」或明确要求使用 $codex-commander 时，读取本项目 [.agents/skills/codex-commander/SKILL.md](.agents/skills/codex-commander/SKILL.md) 并遵循其流程。引用、讨论、停用和普通开发不触发。先只读核实项目与在任主控，不自动取得其他项目权限。
{END}
"""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def inspect_tree(path, installed=False):
    result = {}
    for file in sorted(path.rglob("*")):
        name = file.relative_to(path).as_posix()
        check(not file.is_symlink(), f"拒绝符号链接 {name}")
        if file.is_dir() or (installed and name == MANIFEST):
            continue
        check(file.is_file(), f"不支持的文件 {name}")
        if not installed:
            check(name != MANIFEST and file.suffix in {".md", ".py", ".yaml", ".json", ".txt"}
                  and not any(p.startswith(".") for p in Path(name).parts),
                  f"源包有非发布文件 {name}")
        result[name] = digest(file.read_bytes())
    return result


def project_dir(raw):
    location = Path(raw).expanduser().absolute()
    check(location.is_dir() and not location.is_symlink(), "请指定已存在的实际项目根目录")
    root = location.resolve()
    home = Path.home().resolve()
    check(root not in (home, Path(root.anchor), SOURCE) and SOURCE not in root.parents
          and root not in SOURCE.parents, "目标必须是独立项目目录")
    for private in (home / ".agents", home / ".codex"):
        check(private != root and private not in root.parents, "禁止安装到全局配置目录")
    if not (root / ".git").exists():
        check(not any((p / ".git").exists() for p in root.parents), "请指定 Git 仓库根目录")
    for path in (root / "AGENTS.md", root / ".agents", root / ".agents/skills", root / REL):
        check(not path.is_symlink(), f"拒绝通过符号链接写入 {path.name}")
    return root


def plan(root, action, upgrade):
    dest = root / REL
    guide = root / "AGENTS.md"
    original = guide.read_bytes() if guide.exists() else None
    raw = (original or b"").decode("utf-8")
    exists = dest.exists()
    if action == "install":
        check(not (root / "AGENTS.override.md").exists(), "存在 AGENTS.override.md，需先核实入口")
    if exists:
        marker = dest / MANIFEST
        check(dest.is_dir() and marker.is_file() and not marker.is_symlink(), "目标 Skill 未受本工具管理")
        installed = json.loads(marker.read_text(encoding="utf-8"))
        check(isinstance(installed, dict) and installed.get("schema") == 1
              and type(installed.get("had_guide")) is bool, "安装清单不可识别")
        check(inspect_tree(dest, True) == installed.get("files"), "已安装 Skill 有本地改动，请先备份和核对")
        block = installed.get("block")
        check(isinstance(block, str) and block in (ROUTE, "\n\n" + ROUTE,
              ROUTE.replace("\n", "\r\n"), ("\n\n" + ROUTE).replace("\n", "\r\n")),
              "安装入口清单异常")
        check(raw.count(block) == 1 and raw.count(BEGIN) == raw.count(END) == 1, "入口已变动，请先人工核对")
        bare = raw.replace(block, "", 1)
        had = installed["had_guide"]
    else:
        check(BEGIN not in raw and END not in raw, "存在残缺入口，请核实原安装")
        if action == "uninstall":
            return None
        had, bare = original is not None, raw
        block = ("\n\n" if raw else "") + ROUTE
        if "\r\n" in raw:
            block = block.replace("\n", "\r\n")
    if action == "uninstall":
        after = bare.encode("utf-8") if bare or had else None
        return (original, after, None)
    check(not any(term in bare for term in ("启用主控模式", "主控协作模式", "$codex-commander")),
          "已有主控入口，请先保留原规则并单独规划迁移")
    check(BUNDLE.is_dir() and not BUNDLE.is_symlink(), "缺少 Skill 源文件")
    files = inspect_tree(BUNDLE)
    check({"SKILL.md", "agents/openai.yaml", "scripts/workspace.py"} <= files.keys(), "Skill 源包不完整")
    after = (raw if exists else raw + block).encode("utf-8")
    check(len(after) <= 32768, "合并后超出默认 32 KiB 指令预算，请先精简或单独配置")
    manifest = {"schema": 1, "files": files, "block": block, "had_guide": had}
    if exists:
        if manifest == installed:
            return None
        check(upgrade, "检测到版本差异，核对后用 install --upgrade 更新")
    return (original, after, manifest)


def apply(root, action, upgrade, expected):
    dest, guide = root / REL, root / "AGENTS.md"
    before, after, manifest = expected
    with TemporaryDirectory(dir=root, prefix=".commander-stage-") as staging:
        stage = Path(staging)
        if manifest:
            new = stage / "new"
            shutil.copytree(BUNDLE, new, symlinks=True)
            check(inspect_tree(new) == manifest["files"], "准备安装时发现源文件变化")
            (new / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pending = stage / "AGENTS.md"
        if after is not None and before != after:
            pending.write_bytes(after)
            if before is not None:
                shutil.copymode(guide, pending)
        check(project_dir(root) == root and plan(root, action, upgrade) == expected, "预览后目标发生变化")
        dest.parent.mkdir(parents=True, exist_ok=True)
        backup = stage / "previous"
        if dest.exists():
            dest.rename(backup)
        installed = False
        try:
            if manifest:
                new.rename(dest)
                installed = True
            if before != after:
                if after is None:
                    guide.unlink()
                else:
                    os.replace(pending, guide)
        except BaseException:
            if installed:
                dest.rename(new)
            if backup.exists():
                backup.rename(dest)
            raise


def main():
    parser = argparse.ArgumentParser(description="Codex Commander 0.1.0 · 项目级安装器")
    parser.add_argument("action", choices=["install", "uninstall"])
    parser.add_argument("--project", required=True)
    parser.add_argument("--apply", action="store_true", help="实际执行，省略时只读预览")
    parser.add_argument("--upgrade", action="store_true", help="将受管理且未修改的版本更新到当前包")
    args = parser.parse_args()
    check(not args.upgrade or args.action == "install", "升级仅适用于 install")
    root = project_dir(args.project)
    result = plan(root, args.action, args.upgrade)
    if not result:
        print("无需变更", root)
        return
    print("执行" if args.apply else "只读预览", args.action, root)
    print("Skill", REL)
    if result[0] != result[1]:
        print("AGENTS.md", "追加触发段" if args.action == "install" else "移除托管入口")
    print("保留 .commander/ 运行记录。")
    if args.apply:
        apply(root, args.action, args.upgrade, result)
        print("完成")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"停止 · {exc}")
