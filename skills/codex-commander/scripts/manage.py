"""Project-scoped ownership checks and offline removal, shared with the installer."""
import argparse
from contextlib import contextmanager, nullcontext
import os
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import uuid
from tempfile import mkdtemp
from typing import NamedTuple, Optional

VERSION = "0.5.4"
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


V4 = V3.replace(END, """- 查看本轮 Token、验收差异或任务偏离时按 Skill 的用量与汇报规则，只读核对当前项目证据，不启用调度。
""" + END)


ROUTE = V4.replace("和普通开发均不触发","和未启用持续模式时的普通开发均不触发").replace(END, """- 已明确启用持续模式的项目，后续业务任务先读 Skill 并只读核验 control 状态。停用请求只按本人指令处理。在任、派单、写入及发布分别核验。接续不自动归档。
""" + END)


@contextmanager
def exclusive(root):
    """Serialize cooperating processes without creating a lock file on reads."""
    try:
        import fcntl
    except ImportError:
        raise ValueError("缺少本地目录互斥能力，受控变更暂停")
    fd = os.open(root, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("项目正在写入或不支持目录互斥，只读复核")
        yield
    finally:
        os.close(fd)


def idle(root, *, repairing=False):
    """Stopping scheduling is not proof that an outstanding operation finished."""
    if not repairing:
        check(not list(root.glob(".commander-stage-*")), "有中断的安装事务，先预览 repair")
    state = root / ".commander"
    reg = state / "control.json"
    check(not state.is_symlink() and not reg.is_symlink(), "控制登记路径异常")
    check(not list(state.glob("control-conflict-*.json")), "控制登记冲突，暂缓维护")
    pending = state / "index-pending.json"
    check(not pending.is_symlink() and not pending.exists(), "索引事务待恢复，暂缓维护")
    pending = state / "memory-pending.json"
    check(not pending.is_symlink() and not pending.exists(), "记忆事务待恢复，暂缓维护")
    if not reg.exists():
        legacy = state / "controller-state.md"
        check(not legacy.is_symlink(), "旧版控制索引路径异常")
        if legacy.is_file():
            # Only the two current-status tables in the distributed legacy templates
            # have defined columns. Free-form history must be verified by the operator.
            section = None
            for raw in legacy.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line.startswith("#"):
                    section = line.lstrip("#").strip()
                if section not in ("调度权", "活动需求") or not line.startswith("|"):
                    continue
                cells = [x.strip() for x in line.strip("|").split("|")]
                if cells[0] in ("主控编号", "编号与记录") or set(cells[0]) <= {"-", ":"}:
                    continue
                closed = {"已验收", "已关闭", "已完成", "已交接", "complete", "closed", "done"}
                if section == "调度权":
                    closed.update(("在任", "active", "空闲", "idle"))
                check(len(cells) >= 4 and cells[3].lower() in closed,
                      "旧版调度权或活动需求尚未收尾，先核对在途任务与交接")
        return
    check(not (state / "identity.json").is_symlink(), "实例路径异常")
    doc = json.loads(reg.read_bytes())
    check(doc["schema"] in (1, 2) and doc["instance"] == json.loads(
        (state / "identity.json").read_bytes())["instance"], "控制登记版本或实例不符")
    check(all(a["status"] == "active" for a in doc["seats"].values())
          and all(x["phase"] == "complete" for x in doc["transfers"].values())
          and all(g["active"] is False for g in doc["grants"].values())
          and all(r["state"] == "not_applied" or (r["state"] == "done" and r.get("review"))
                  for r in doc["operations"].values())
          and all(x["state"] in ("done", "cancelled") for key in ("writes", "jobs")
                  for x in doc.get(key, {}).values()),
          "存在未完成交接、未关闭授权、在途操作或未复核记录，暂缓维护")
    if doc["schema"] == 1:
        open_tasks = set()
        for row in doc["history"]:
            if row["action"] in ("write", "dispatch"):
                open_tasks.add(row["task"])
            if row["action"] == "close":
                open_tasks.discard(row["task"])
        check(not open_tasks, "旧版仍有未收尾的派单或写入，先核实并关闭原任务")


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
    require_version = {"legacy": LEGACY, "0.2.0": V2, "0.3.0": V3, "0.4.0": V4, "0.5.0-rc.1": ROUTE,
                       "0.5.0-rc.2": ROUTE, "0.5.0": ROUTE, "0.5.1": ROUTE,
                       "0.5.2-rc.1": ROUTE, "0.5.2-rc.2": ROUTE, "0.5.2": ROUTE,
                       "0.5.3-rc.1": ROUTE, "0.5.3-rc.2": ROUTE, "0.5.3": ROUTE,
                       "0.5.4-rc.1": ROUTE, "0.5.4-rc.2": ROUTE, VERSION: ROUTE}
    check(isinstance(version, str) and version in require_version
          and (version != "legacy" or "version" not in manifest), "无法核实安装版本，停止覆盖")
    known = [block_for(require_version[version], prefix, nl)
             for prefix in (False, True) for nl in ("\n", "\r\n")]
    check(block in known, "安装入口清单异常")
    check(raw.count(block) == 1 and raw.count(BEGIN) == raw.count(END) == 1,
          "入口已变动，请先人工核对")
    return Snapshot(original, manifest)


def checksum(data):
    return sha256(data).hexdigest() if data is not None else None


def publish_file(src, target):
    # link creates only if absent. A late editor can never be overwritten by rename.
    check(src.is_file() and not src.is_symlink(), "待写规则必须是普通文件")
    os.link(src, target)
    src.unlink()


def restore(root, stage, apply):
    """Verify the live tree and backups before moving anything. Preserve conflicts."""
    check(not stage.is_symlink() and stage.is_dir() and not any(x.is_symlink() for x in stage.rglob("*")),
          "恢复路径异常")
    journal = stage / "transaction.json"
    if not journal.exists():
        # A crash during copy/staging precedes all renames. Never discard unidentified backups.
        check(all(x.name in ("new", "next.md", "journal.tmp", "link-test") for x in stage.iterdir()),
              "事务记录缺失且存在未知备份，保留现场，先核对归属")
        snapshot(project_dir(root))
        return "隔离未开始替换的准备目录，保留现场"

    j = json.loads(journal.read_bytes())
    check(j["root"] == str(root) and j["schema"] == 1, "安装事务归属不符")
    dest, guide = root / REL, root / "AGENTS.md"
    old, original = stage / "old", stage / "original.md"

    def manifest(folder):
        if not folder.exists():
            return None
        marker = folder / MANIFEST
        check(marker.is_file() and not marker.is_symlink(), "托管归属不明")
        m = json.loads(marker.read_bytes())
        check(inspect_tree(folder, True) == m["files"], "托管区有变化，停止恢复")
        return m

    def digest(path):
        check(not path.is_symlink(), "规则路径异常")
        return checksum(path.read_bytes() if path.exists() else None)

    project_dir(root)
    current, current_hash = manifest(dest), digest(guide)
    ready = stage / "ready"
    if ready.exists():
        check(current == j["after"] and current_hash == j["guide_after"], "写入后有并发修改，保留现场")
    check(current in (j["before"], j["after"], None)
          and current_hash in (j["guide_before"], j["guide_after"], None),
          "出现新的用户修改，禁止覆盖")
    if current != j["before"] or old.exists():
        check(manifest(old) == j["before"], "旧版托管文件缺失或有改动，保留现场")
    if current_hash != j["guide_before"] or original.exists():
        check(digest(original) == j["guide_before"], "原始规则缺失或有改动，保留现场")
    if apply:
        ready.unlink(missing_ok=True)
        if current != j["before"]:
            if dest.exists():
                interrupted = stage / "interrupted"
                check(not interrupted.exists(), "中断备份已存在")
                dest.rename(interrupted)
                check(manifest(interrupted) == current, "恢复时托管文件变化，保留现场")
            if j["before"]:
                check(not dest.exists(), "托管目录已出现新文件")
                old.rename(dest)
        if current_hash != j["guide_before"]:
            if guide.exists():
                interrupted = stage / "interrupted.md"
                check(not interrupted.exists(), "中断备份已存在")
                guide.rename(interrupted)
                if digest(interrupted) != current_hash:
                    publish_file(interrupted, guide)
                    raise ValueError("恢复时用户规则变化，保留现场")
            if j["guide_before"]:
                publish_file(original, guide)
        # An editor may still hold a descriptor to a moved inode.
        if (stage / "interrupted.md").exists():
            check(digest(stage / "interrupted.md") == j["guide_after"], "回滚中规则被编辑，保留现场")
        if (stage / "interrupted").exists():
            check(manifest(stage / "interrupted") == j["after"], "回滚中托管区被编辑，保留现场")
        restored = snapshot(project_dir(root))
        check(restored.manifest == j["before"] and checksum(restored.guide) == j["guide_before"],
              "恢复核对失败，保留现场")
    return "恢复中断前托管区，保留运行数据与中断现场"


def retire(stage):
    # Cleanup must not look like a live, partially committed transaction on restart.
    done = stage.parent / (".commander-cleanup-" + uuid.uuid4().hex)
    stage.rename(done)
    shutil.rmtree(done, ignore_errors=True)


def replace(root, before, after, source=None, finish=None):
    """Keep both sides of a contested maintenance transaction for manual reconciliation."""
    dest, guide = root / REL, root / "AGENTS.md"
    stage = Path(mkdtemp(dir=root, prefix=".commander-stage-"))
    new, old = stage / "new", stage / "old"
    pending, backup = stage / "next.md", stage / "original.md"
    journal = stage / "transaction.json"
    try:
        if after.manifest:
            shutil.copytree(source, new, symlinks=True)
            if (new / MANIFEST).is_file() and not (new / MANIFEST).is_symlink():
                check(json.loads((new / MANIFEST).read_bytes()) == after.manifest, "恢复清单不匹配")
                (new / MANIFEST).unlink()
            check(inspect_tree(new) == after.manifest["files"], "准备安装时发现源文件变化")
            (new / MANIFEST).write_text(json.dumps(after.manifest, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
        edit = before.guide != after.guide
        if edit and after.guide is not None:
            pending.write_bytes(after.guide)
            if before.guide is not None:
                shutil.copymode(guide, pending)
        idle(root, repairing=True)
        check(snapshot(project_dir(root)) == before, "操作期间项目已变化")
        data = dict(schema=1, root=str(root), before=before.manifest, after=after.manifest,
                    guide_before=checksum(before.guide), guide_after=checksum(after.guide))
        temp = stage / "journal.tmp"
        with temp.open("x", encoding="utf-8") as out:
            json.dump(data, out)
            out.flush()
            os.fsync(out.fileno())
        if edit:
            # Check atomic no-clobber support before moving either live file.
            probe = stage / "link-test"
            os.link(temp, probe)
            probe.unlink()
        temp.rename(journal)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if before.manifest:
            dest.rename(old)
        if after.manifest:
            check(not dest.exists(), "托管目标存在并发修改")
            new.rename(dest)
        if edit:
            if before.guide is not None:
                guide.rename(backup)
                if backup.is_symlink() or backup.read_bytes() != before.guide:
                    publish_file(backup, guide)
                    raise ValueError("替换前规则发生变化，保留原件")
            if after.guide is not None:
                publish_file(pending, guide)
        check(snapshot(project_dir(root)) == after, "写入后回读异常")
        (stage / "ready").touch()
        if finish:
            finish()
        # A second check also detects edits via an open handle on a renamed original.
        restore(root, stage, False)
    except BaseException:
        if journal.exists():
            try:
                restore(root, stage, True)
            except Exception as conflict:
                raise ValueError(f"无法安全回滚，已保留现场 {stage.name}，先预览 repair · {conflict}") from conflict
        retire(stage)
        raise
    retire(stage)


def uninstall(root, apply):
    idle(root)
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
    with exclusive(root) if args.apply else nullcontext():
        uninstall(root, args.apply)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        sys.exit(f"停止 · {exc}")
