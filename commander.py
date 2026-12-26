"""Install the project skill from a separate checkout. Python 3.9+, standard library."""
import argparse
import json
from pathlib import Path
import sys

SOURCE = Path(__file__).resolve().parent
BUNDLE = SOURCE / "skills" / "codex-commander"
sys.dont_write_bytecode = True
sys.path.insert(0, str(BUNDLE / "scripts"))

from manage import (REL, ROUTE, VERSION, Snapshot, block_for, check, inspect_tree,
                    project_dir, replace, snapshot, uninstall)
import workspace


def plan(root, before, upgrade):
    check(not (root / "AGENTS.override.md").exists(), "存在 AGENTS.override.md，需先核实入口")
    raw = (before.guide or b"").decode("utf-8")
    if before.manifest:
        old = before.manifest["block"]
        bare = raw.replace(old, "", 1)
        had = before.manifest["had_guide"]
        block = block_for(ROUTE, old.startswith(("\n", "\r")), "\r\n" if "\r\n" in old else "\n")
        rendered = raw.replace(old, block, 1)
    else:
        had, bare = before.guide is not None, raw
        block = block_for(ROUTE, bool(raw), "\r\n" if "\r\n" in raw else "\n")
        rendered = raw + block
    check(not any(term in bare for term in ("启用主控模式", "主控协作模式", "$codex-commander", "卸载主控模式")),
          "已有主控入口，请先保留原规则并单独规划迁移")
    files = inspect_tree(BUNDLE)
    check({"SKILL.md", "agents/openai.yaml", "scripts/workspace.py", "scripts/manage.py"} <= files.keys(),
          "Skill 源包不完整")
    guide = rendered.encode("utf-8")
    check(len(guide) <= 32768, "合并后超出默认 32 KiB 指令预算，请先精简或单独配置")
    manifest = {"schema": 1, "version": VERSION, "files": files, "block": block, "had_guide": had}
    after = Snapshot(guide, manifest)
    if before.manifest and before != after:
        check(upgrade, "检测到版本差异，核对后用 install --upgrade 更新")
    return after


def install(root, args):
    before = snapshot(root)
    after = plan(root, before, args.upgrade)
    # Do not adopt an unrelated or partial state when installing in one step.
    fresh = args.init and workspace.status(root) == "uninitialized"
    if fresh:
        workspace.settings(BUNDLE / "assets/settings.json")
    print("执行" if args.apply else "只读预览", "install", VERSION, root)
    if before != after:
        print("更新" if before.manifest else "安装", REL)
        if before.guide != after.guide:
            print("AGENTS.md", "替换托管入口" if before.manifest else "追加托管入口")
    if fresh:
        print("初始化 .commander/ 空白记录，不创建会话。")
    elif before == after:
        print("无需变更")
    if not args.apply:
        return

    def finish():
        if fresh:
            workspace.initialize(root)
        if args.init:
            check(workspace.status(root) == "ready", "初始化后状态异常")

    if before != after:
        replace(root, before, after, source=BUNDLE, finish=finish)
    else:
        check(snapshot(project_dir(root)) == before, "操作期间项目已变化")
        finish()
    print(json.dumps({"version": VERSION, "installation": "verified",
                      "state": "ready" if args.init else "unchecked",
                      "offline_uninstall": True}, ensure_ascii=False))
    print("在目标项目新建会话发送「启用主控模式」。")


def main():
    parser = argparse.ArgumentParser(description=f"Codex Commander {VERSION} · 项目级安装器")
    parser.add_argument("action", choices=["install", "uninstall"])
    parser.add_argument("--project", default=".", help="默认使用当前工作目录，请在项目根目录执行")
    parser.add_argument("--apply", action="store_true", help="实际执行，省略时只读预览")
    parser.add_argument("--init", action="store_true", help="安装后初始化空白记录，保留已有数据并核验")
    parser.add_argument("--upgrade", action="store_true", help="更新未被手动修改的已安装版本")
    args = parser.parse_args()
    root = project_dir(args.project)
    check(root != SOURCE and SOURCE not in root.parents and root not in SOURCE.parents,
          "源码与目标必须是独立目录")
    if args.action == "uninstall":
        check(not args.upgrade and not args.init, "升级和初始化仅适用于 install")
        uninstall(root, args.apply)
    else:
        install(root, args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"停止 · {exc}")
