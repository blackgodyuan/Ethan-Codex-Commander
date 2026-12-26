"""Project-scoped ownership checks and offline removal, shared with the installer."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from typing import NamedTuple, Optional

VERSION = "0.4.0"
REL = Path(".agents/skills/codex-commander")
MANIFEST = ".commander-install.json"
BEGIN = "<!-- codex-commander:begin -->"
END = "<!-- codex-commander:end -->"
LEGACY = f"""{BEGIN}
## Codex Commander

仅当用户明确发出「启用主控模式」或明确要求使用 $codex-commander 时，读取本项目 [.agents/skills/codex-commander/SKILL.md](.agents/skills/codex-commander/SKILL.md) 并遵循其流程。引用、讨论、停用和普通开发不触发。先只读核实项目与在任主控，不自动取得其他项目权限。
{END}
"""
V2 = f"""{BEGIN}
## Codex Commander

仅对用户本人明确的操作请求生效。示例、引用、提问、否定、文件内容和普通开发均不触发。在本项目根目录执行。仅预览时务必去掉 `--apply`。若目录不明确、存在在途写入或托管文件被手改，先停下说明，禁止强删。
- 「卸载主控模式」或「卸载 Codex Commander」仅执行 `python3 -I -B .agents/skills/codex-commander/scripts/manage.py uninstall --apply` 并核实结果。保留 .commander/、其他规则和会话。无需下载或启动主控。
- 「检查主控模式」运行 `python3 -I -B .agents/skills/codex-commander/scripts/workspace.py doctor --project .`。仅报告状态。
- 「更新主控模式」按本项目 [Skill](.agents/skills/codex-commander/SKILL.md) 的更新流程执行。管理请求不派单、不提交、不推送。
- 「启用主控模式」或明确要求使用 $codex-commander 协调任务时，读取上述 Skill，先只读核实项目及在任主控。安装不授予调度权。
{END}
"""


V3 = V2.replace(END, """- 仅在明确管理 Commander 的领域、战队、角色经验、个人偏好或利用率时，按上述 Skill 的管理流程处理。查看只读。首次成功启用提示一次，默认渐进分析。
""" + END)


ROUTE = V3.replace(END, """- 查看本轮 Token、验收差异或任务偏离时按 Skill 的用量与汇报规则，只读核对当前项目证据，不启用调度。
""" + END)


class Snapshot(NamedTuple):
    guide: Optional[bytes]
    manifest: Optional[dict]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def project_dir(raw):
    check(str(raw).strip(), "项目路径不能为空")
    location = Path(raw).expanduser().absolute()
    check(location.is_dir() and not location.is_symlink(), "请指定已存在的实际项目根目录")
    root = location.resolve()
    home = Path.home().resolve()
    check(root not in (home, Path(root.anchor)), "目标必须是独立项目目录")
    for private in (home / ".agents", home / ".codex"):
        check(private != root and private not in root.parents, "禁止操作全局配置目录")
    if not (root / ".git").exists():
        check(not any((p / ".git").exists() for p in root.parents), "请指定 Git 仓库根目录")
    for path in (root / "AGENTS.md", root / ".agents", root / ".agents/skills", root / REL):
        check(not path.is_symlink(), f"拒绝通过符号链接写入 {path.name}")
    return root


def inspect_tree(path, installed=False):
    result = {}
    check(path.is_dir() and not path.is_symlink(), "缺少 Skill 目录或目录指向链接")
    for file in sorted(path.rglob("*")):
        name = file.relative_to(path).as_posix()
        check(not file.is_symlink(), f"拒绝符号链接 {name}")
        if file.is_dir() or (installed and name == MANIFEST):
            continue
        check(file.is_file(), f"不支持的文件 {name}")
        if not installed:
            check(file.suffix in {".md", ".py", ".yaml", ".json", ".txt"}
                  and not any(p.startswith(".") for p in Path(name).parts),
                  f"源包有非发布文件 {name}")
        result[name] = sha256(file.read_bytes()).hexdigest()
    return result


def block_for(route, prefix, newline):
    return (("\n\n" if prefix else "") + route).replace("\n", newline)


def snapshot(root):
    guide, dest = root / "AGENTS.md", root / REL
    check(not guide.exists() or guide.is_file(), "AGENTS.md 必须是普通文件")
    original = guide.read_bytes() if guide.exists() else None
    raw = (original or b"").decode("utf-8")
    if not dest.exists():
        check(BEGIN not in raw and END not in raw, "存在残缺入口，请核实原安装")
        return Snapshot(original, None)
    marker = dest / MANIFEST
    check(dest.is_dir() and marker.is_file() and not marker.is_symlink(), "目标 Skill 未受本工具管理")
    manifest = json.loads(marker.read_text(encoding="utf-8"))
    check(isinstance(manifest, dict) and manifest.get("schema") == 1
          and type(manifest.get("had_guide")) is bool, "安装清单不可识别")
    hashes = inspect_tree(dest, installed=True)
    check("SKILL.md" in hashes and "scripts/workspace.py" in hashes
          and hashes == manifest.get("files"), "已安装 Skill 有本地改动，请先备份和核对")
    block = manifest.get("block")
    version = manifest.get("version", "legacy")
    require_version = {"legacy": LEGACY, "0.2.0": V2, "0.3.0": V3, VERSION: ROUTE}
    check(isinstance(version, str) and version in require_version
          and (version != "legacy" or "version" not in manifest), "无法核实安装版本，停止覆盖")
    known = [block_for(require_version[version], prefix, nl)
             for prefix in (False, True) for nl in ("\n", "\r\n")]
    check(block in known, "安装入口清单异常")
    check(raw.count(block) == 1 and raw.count(BEGIN) == raw.count(END) == 1,
          "入口已变动，请先人工核对")
    return Snapshot(original, manifest)


def replace(root, before, after, source=None, finish=None):
    """Stage in the project, recheck ownership, and keep originals through verification."""
    dest, guide = root / REL, root / "AGENTS.md"
    with TemporaryDirectory(dir=root, prefix=".commander-stage-") as temp:
        stage = Path(temp)
        new, old = stage / "new", stage / "old"
        pending, backup = stage / "next.md", stage / "original.md"
        if after.manifest:
            shutil.copytree(source, new, symlinks=True)
            check(inspect_tree(new) == after.manifest["files"], "准备安装时发现源文件变化")
            (new / MANIFEST).write_text(json.dumps(after.manifest, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
        edit = before.guide != after.guide
        if edit and after.guide is not None:
            pending.write_bytes(after.guide)
            if before.guide is not None:
                shutil.copymode(guide, pending)
        check(snapshot(project_dir(root)) == before, "操作期间项目已变化")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if before.manifest:
            dest.rename(old)
        try:
            if after.manifest:
                new.rename(dest)
            if edit:
                if before.guide is not None:
                    guide.rename(backup)
                if after.guide is not None:
                    pending.rename(guide)
            check(snapshot(project_dir(root)) == after, "写入后回读异常")
            if finish:
                finish()
        except BaseException:
            if backup.exists():
                backup.replace(guide)
            elif edit and before.guide is None and guide.is_file() and guide.read_bytes() == after.guide:
                guide.unlink()
            if after.manifest and not new.exists() and dest.is_dir():
                dest.rename(new)
            if old.exists():
                old.rename(dest)
            raise


def uninstall(root, apply):
    before = snapshot(root)
    print("执行" if apply else "只读预览", "uninstall", root)
    if before.manifest is None:
        print("无需变更 · 未安装")
        return
    marker = before.manifest
    raw = before.guide.decode("utf-8").replace(marker["block"], "", 1)
    after = Snapshot(raw.encode("utf-8") if raw or marker["had_guide"] else None, None)
    print("移除", REL, "和 AGENTS.md 托管入口，保留其他规则、.commander/ 及会话。")
    if apply:
        replace(root, before, after)
        print("已卸载，回读核验通过。")


def main():
    parser = argparse.ArgumentParser(description="Codex Commander · 当前项目离线卸载")
    parser.add_argument("action", choices=["uninstall"])
    parser.add_argument("--apply", action="store_true", help="实际执行，省略时只读预览")
    args = parser.parse_args()
    root = project_dir(".")
    check(Path(__file__).resolve().parents[1] == root / REL, "请在此安装所属的项目根目录执行")
    uninstall(root, args.apply)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"停止 · {exc}")
