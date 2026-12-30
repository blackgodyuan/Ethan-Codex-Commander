"""Install the project skill from a separate checkout. Python 3.9+, standard library."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys
import shutil
from tempfile import TemporaryDirectory
import uuid

SOURCE = Path(__file__).resolve().parent
BUNDLE = SOURCE / "skills" / "codex-commander"
sys.dont_write_bytecode = True
sys.path.insert(0, str(BUNDLE / "scripts"))

from manage import (
    REL,
    ROUTE,
    VERSION,
    Snapshot,
    block_for,
    check,
    inspect_tree,
    project_dir,
    replace,
    snapshot,
    uninstall,
    exclusive,
    idle,
    restore,
)
import workspace
from entry_rules import check_entries


SKILL = [
    "SKILL.md",
    "agents/openai.yaml",
    "scripts/checks.py",
    "scripts/workspace.py",
    "scripts/manage.py",
    "scripts/entry_rules.py",
    "references/workflow.md",
    "references/continuity.md",
    "references/archiving.md",
    "assets/controller-state.md",
    "assets/roster.md",
    "assets/overview.md",
    "assets/decisions.md",
    "assets/settings.json",
    "assets/run.md",
    "assets/handoff.md",
    "assets/prd.md",
    "assets/domain-index.md",
    "assets/domain.md",
    "assets/preferences.json",
    "references/domains.md",
    "scripts/domains.py",
    "assets/memory.md",
    "references/tools.md",
    "scripts/runtime.py",
    "scripts/continuation.py",
    "scripts/meter.py",
    "scripts/work.py",
    "scripts/chain.py",
    "scripts/control.py",
    "scripts/indexes.py",
    "scripts/pointer_tx.py",
    "scripts/bootstrap.py",
    "scripts/handoff.py",
    "scripts/ledger.py",
    "scripts/evidence.py",
    "references/control.md",
    "references/handoff-check.md",
    "assets/release.md",
]


def recovery(root, before):
    """Retain exact prior managed files locally. Historical data is never rewritten."""
    state = root / ".commander"
    dest = state / "recovery"
    check(not dest.is_symlink(), "恢复目录不能指向链接")
    dest.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=dest) as tmp:
        saved = Path(tmp) / "copy"
        saved.mkdir(mode=0o700)
        (saved / "AGENTS.md").write_bytes(before.guide)
        shutil.copytree(root / REL, saved / REL, symlinks=True)
        names = ["identity.json", "settings.json"]
        if (state / "control.json").exists():
            names.append("control.json")
        for name in names:
            check(not (state / name).is_symlink(), "恢复点原文件含链接")
            data = (state / name).read_bytes()
            (saved / name).write_bytes(data)
            check((saved / name).read_bytes() == data, "恢复点配置校验失败")
        check(snapshot(saved) == before, "恢复点文件校验失败")
        target = dest / uuid.uuid4().hex
        saved.rename(target)
        print("旧版入口、Skill、配置及已有控制登记恢复点", target.relative_to(root))


def plan(root, before, upgrade):
    check(not (root / "AGENTS.override.md").exists(), "存在 AGENTS.override.md，需先核实入口")
    raw = (before.guide or b"").decode("utf-8")
    if before.manifest:
        old = before.manifest["block"]
        had = before.manifest["had_guide"]
        block = block_for(ROUTE, old.startswith(("\n", "\r")), "\r\n" if "\r\n" in old else "\n")
        rendered = raw.replace(old, block, 1)
    else:
        had = before.guide is not None
        block = block_for(ROUTE, bool(raw), "\r\n" if "\r\n" in raw else "\n")
        rendered = raw + block
    check_entries(raw, before.manifest)
    files = inspect_tree(BUNDLE)
    check(set(SKILL) == set(files), "Skill 源包与发布清单不一致")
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
    state = workspace.status(root)
    fresh = args.init and state == "uninitialized"
    workspace.settings(BUNDLE / "assets/settings.json")
    print("执行" if args.apply else "只读预览", "install", VERSION, root)
    print("workflow", json.dumps(workspace.workflow(root), ensure_ascii=False))
    if state == "ready" and not (root / ".commander/control.json").exists():
        print("缺少机器登记。已核对旧版标准状态表，历史文本、实际在途任务及接续需由维护者核实。")
    if before != after:
        old_files = (before.manifest or {}).get("files", {})
        print(
            "托管差异",
            sorted(
                k
                for k in set(old_files) | set(after.manifest["files"])
                if old_files.get(k) != after.manifest["files"].get(k)
            ),
        )
        print("control.json schema 2。既有 schema 1 保留只读，核实后单独授权 upgrade_registry 迁移。")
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
        if before.manifest and before.manifest.get("version") != VERSION and state == "ready":
            recovery(root, before)
        replace(root, before, after, source=BUNDLE, finish=finish)
    else:
        check(snapshot(project_dir(root)) == before, "操作期间项目已变化")
        finish()
    details = {}
    if args.init:
        prefs = workspace.preferences(workspace.settings(root / ".commander/settings.json"))
        details = {"preferences_enabled": prefs["enabled"], "preferences_source": prefs["source"]}
    print(
        json.dumps(
            {
                **details,
                "version": VERSION,
                "installation": "verified",
                "state": "ready" if args.init else "unchecked",
                "offline_uninstall": True,
            },
            ensure_ascii=False,
        )
    )
    print("在目标项目新建会话发送「启用主控模式」。")


def repair(root, apply):
    stages = list(root.glob(".commander-stage-*"))
    check(len(stages) == 1, "须有唯一待核的安装事务")
    idle(root, repairing=True)
    stage = stages[0]
    print(restore(root, stage, apply), stage.name)
    if apply:
        stage.rename(root / (".commander-repaired-" + uuid.uuid4().hex))


def rollback(root, point, apply):
    check(point and uuid.UUID(point).hex == point, "请指定 recovery 下的恢复点 ID")
    state = root / ".commander"
    saved = state / "recovery" / point
    check(
        saved.resolve() == saved and saved.is_dir() and not any(x.is_symlink() for x in saved.rglob("*")),
        "恢复点路径不符",
    )
    check(workspace.status(root) == "ready", "实例异常")
    before, old = snapshot(root), snapshot(saved)
    check(
        before.manifest
        and old.manifest
        and (saved / "identity.json").read_bytes() == (state / "identity.json").read_bytes(),
        "实例或恢复点不符",
    )
    check(before.manifest["version"] == VERSION, "当前版本不符")
    block = before.manifest["block"].encode()
    guide = before.guide.replace(block, old.manifest["block"].encode(), 1)
    print("仅恢复托管程序与入口，保留当前记录。目标", old.manifest.get("version", "legacy"))
    if (
        (state / "control.json").exists()
        or (saved / "control.json").exists()
        or (state / "cursors").exists()
        or (state / "settings.json").read_bytes() != (saved / "settings.json").read_bytes()
    ):
        print("只读隔离 · 有控制登记、游标或配置变化，旧版可能无法识别")
        check(not apply, "禁止激活旧程序，保留当前运行状态")
        return
    if apply:
        replace(root, before, Snapshot(guide, old.manifest), source=saved / REL)
        print("已回读恢复后的安装清单，历史记录未回写")


def main():
    parser = argparse.ArgumentParser(description=f"Codex Commander {VERSION} · 项目级安装器")
    parser.add_argument("action", choices=["install", "uninstall", "repair", "rollback", "preflight"])
    parser.add_argument("--project", default=".", help="默认使用当前工作目录，请在项目根目录执行")
    parser.add_argument("--apply", action="store_true", help="实际执行，省略时只读预览")
    parser.add_argument("--init", action="store_true", help="安装后初始化空白记录，保留已有数据并核验")
    parser.add_argument("--upgrade", action="store_true", help="更新未被手动修改的已安装版本")
    parser.add_argument("--point")
    args = parser.parse_args()
    root = project_dir(args.project)
    check(root != SOURCE and SOURCE not in root.parents and root not in SOURCE.parents, "源码与目标必须是独立目录")
    check(not args.point or args.action == "rollback", "恢复点只用于 rollback")
    check(args.action == "install" or not (args.init or args.upgrade), "升级和初始化仅适用于 install")
    if args.action == "preflight":
        check(not args.apply, "安装外诊断只读")
        check(not (root / "AGENTS.override.md").exists(), "项目入口存在覆盖指令")
        manifest = snapshot(root).manifest
        check(manifest and manifest.get("version") in ("0.5.1", "0.5.2", "0.5.3-rc.1", "0.5.3-rc.2", "0.5.3", "0.5.4-rc.1", "0.5.4-rc.2", VERSION),
              "只支持完整的 v0.5.1、v0.5.2、v0.5.3-rc.1、v0.5.3-rc.2、v0.5.3、v0.5.4-rc.1、v0.5.4-rc.2 或本版")
        from control import execute
        request = json.load(sys.stdin)
        check(request["action"] == "preflight", "只接受预检")
        print(json.dumps(execute(root, request["instance"], request), ensure_ascii=False))
        return
    with exclusive(root) if args.apply else nullcontext():
        if args.action == "repair":
            repair(root, args.apply)
            return
        idle(root)
        if args.action == "uninstall":
            uninstall(root, args.apply)
        elif args.action == "rollback":
            rollback(root, args.point, args.apply)
        else:
            install(root, args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        sys.exit(f"停止 · {exc}")
