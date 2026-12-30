"""Initialize only the project that owns this installation. Never enumerates chats."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid

HERE = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE / "scripts"))
from manage import REL, VERSION, project_dir, snapshot

DOCS = ("controller-state.md", "roster.md", "overview.md", "decisions.md")
DIRS = ("runs", "handoffs", "product")
ROLES = ("CTRL", "PM", "FE", "BE", "QA", "REV", "OPS")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def verify(project):
    root = project_dir(project)
    require(root / REL == HERE, "必须执行本项目安装的副本")
    require(not (root / "AGENTS.override.md").exists(), "项目入口存在覆盖指令")
    require(not list(root.glob(".commander-stage-*")), "安装事务中断，先预览 repair")
    installation = snapshot(root).manifest
    require(installation and installation.get("version") == VERSION, "安装版本异常")
    return root


def preferences(data):
    preset = json.loads((HERE / "assets/preferences.json").read_text(encoding="utf-8"))
    builtin = deepcopy(preset)
    overrides = data.get("preferences", {})
    require(isinstance(overrides, dict) and set(overrides) <= {"enabled", "language", "report", "heroes", "styles"},
            "个人偏好字段异常")
    enabled = overrides.get("enabled", True)
    require(type(enabled) is bool, "个人偏好开关异常")

    def short(value):
        return (isinstance(value, str) and value.strip() and len(value) <= 200
                and "|" not in value and all(c.isprintable() or 0x1F000 <= ord(c) <= 0x1FAFF for c in value))

    for key in ("language", "report"):
        if key in overrides:
            preset[key] = overrides[key]
        require(short(preset[key]), f"偏好内容异常 {key}")
    for key in ("heroes", "styles"):
        extra = overrides.get(key, {})
        require(isinstance(extra, dict) and set(extra) <= set(ROLES), f"偏好岗位异常 {key}")
        preset[key].update(extra)
        require(set(preset[key]) == set(ROLES) and all(short(v) for v in preset[key].values()),
                f"偏好内容异常 {key}")
    require(len(set(preset["heroes"].values())) == len(ROLES), "英雄名称必须唯一")
    use_defaults = data.get("use_builtin", False)
    require(type(use_defaults) is bool, "默认偏好开关异常")
    active = builtin if use_defaults else preset
    return {"enabled": enabled, "source": "builtin" if use_defaults or not overrides else "project",
            "active": active if enabled else {}}


def validate(data):
    require(isinstance(data, dict) and data.get("schema") == 1, "配置版本不可识别")
    roster = data.get("roles")
    require(isinstance(roster, dict) and set(roster) == set(ROLES), "请为主控和六岗配置名称")
    require(all(isinstance(n, str) and n.strip() and "\n" not in n and "|" not in n
                for n in roster.values()) and len(set(roster.values())) == len(ROLES), "岗位名称应唯一且为单行")
    for name, low, high in (("handoff_percent", 71, 100), ("controller_compactions", 0, 10)):
        require(type(data.get(name)) is int and low <= data[name] <= high, f"配置错误 {name}")
    limits = data.get("role_compactions", {})
    require(isinstance(limits, dict) and set(limits) <= set(ROLES[1:])
            and all(type(n) is int and 0 <= n <= 10 for n in limits.values()), "角色压缩配置异常")
    require(type(data.get("guide_shown", False)) is bool, "引导记录异常")
    require(type(data.get("persistent_mode",False)) is bool,"持续模式策略必须为布尔值")
    from work import BUDGETS
    for name,allowed in (("budgets",BUDGETS),("feedback",("wait","read","retry","screenshot"))):
        table=data.get(name,{})
        require(isinstance(table,dict) and all(k in allowed and type(v) is int and v>0
                for k,v in table.items()), "预算或提示配置异常")
    indexes = data.get("required_indexes", ["overview", "memory"])
    require(isinstance(indexes, list) and indexes and all(isinstance(i, str) and i.strip() for i in indexes)
            and len(set(indexes)) == len(indexes), "必查索引配置异常")
    roots = data.get("write_roots", {})
    require(isinstance(roots, dict) and set(roots) <= set(ROLES) and all(
        isinstance(items, list) and all(isinstance(item, str) and item.strip() and not Path(item).is_absolute()
        and ".." not in Path(item).parts and Path(item).parts for item in items) for items in roots.values()),
        "写域配置异常")
    preferences(data)
    return data


def settings(path):
    return validate(json.loads(path.read_text(encoding="utf-8")))


def status(root, recovery=None):
    state = root / ".commander"
    require(not state.is_symlink(), "拒绝使用链接指向的项目记录")
    if not state.exists():
        return "uninitialized"
    require(state.is_dir(), "项目记录路径已被占用")
    for key in DOCS + DIRS + ("settings.json", "identity.json", ".gitignore"):
        f = state / key
        if (recovery in ("status", "doctor", "repair_indexes", "bootstrap_indexes")
                and key in ("overview.md", "controller-state.md") and not f.is_symlink() and not f.exists()):
            # Only a verified journal with this exact original in a checked backup
            # can explain an absent mandatory document. Never relax ordinary entry.
            from pointer_tx import recoverable
            recoverable(state, key, recovery)
            continue
        require(not f.is_symlink() and (f.is_dir() if key in DIRS else f.is_file()),
                f"状态不完整或含链接 {key}，先恢复备份")
    ident = json.loads((state / "identity.json").read_text(encoding="utf-8"))
    require(isinstance(ident, dict) and ident.get("root") == str(root)
            and ident.get("schema") == 1 and uuid.UUID(str(ident.get("instance"))).version == 4,
            "项目记录与本目录不匹配，禁止继承其他项目身份")
    settings(state / "settings.json")
    for name in ("memory", "cursors"):
        child = state / name
        require(not child.is_symlink() and (not child.exists() or child.is_dir()), "记录目录异常")
    folder = state / "domains"
    require(not folder.is_symlink() and (not folder.exists() or folder.is_dir()), "领域目录不安全")
    index = folder / "index.md"
    require(not index.is_symlink() and (not index.exists() or index.is_file()), "领域索引不安全")
    return "ready"


def initialize(root):
    with TemporaryDirectory(dir=root, prefix=".commander-init-") as temp:
        state = Path(temp) / "state"
        state.mkdir(mode=0o700)
        for key in DIRS:
            (state / key).mkdir()
        (state / "domains").mkdir()
        (state / "domains/index.md").write_bytes((HERE / "assets/domain-index.md").read_bytes())
        for key in DOCS + ("settings.json",):
            (state / key).write_bytes((HERE / "assets" / key).read_bytes())
        settings(state / "settings.json")
        identity = {"schema": 1, "instance": str(uuid.uuid4()), "root": str(root)}
        (state / "identity.json").write_text(json.dumps(identity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (state / ".gitignore").write_text("*\n", encoding="utf-8")
        require(status(root) == "uninitialized", "初始化期间状态已变化")
        state.rename(root / ".commander")


def workflow(root):
    """Only structural readiness. Never establish new authority during installation."""
    from indexes import inspect
    from pointer_tx import pending
    from control import read
    state = root / ".commander"
    if not state.exists():
        return dict(close="blocked", handoff="blocked", step="initialize")
    instance = json.loads((state / "identity.json").read_bytes())["instance"]
    cfg = settings(state / "settings.json")
    doc = read(state, instance)
    try:
        result = inspect(state, instance, cfg)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        result = dict(blocked=True, missing=[], errors=[dict(issue=str(exc))], preview=[])
    tx = pending(state)
    gate = "blocked" if tx or result["blocked"] or doc["schema"] != 2 else "requires_preflight"
    return dict(close=gate, handoff=gate, missing=result["missing"], errors=result["errors"],
                classification=result.get("classification", "invalid"), guidance=result.get("guidance"),
                missing_files=result.get("missing_files", []), missing_markers=result.get("missing_markers", []),
                stale=[p["pointer"] for p in result["preview"]], index_pending=tx,
                step="resume_index_transaction" if tx else
                "verify_registry" if doc["schema"] != 2 else
                "review_index_evidence" if result["blocked"] else "verify_task_and_actor")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["doctor", "init"])
    parser.add_argument("--project", default=".")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    require(not args.apply or args.command == "init", "doctor 只读")
    root = verify(args.project)
    result = status(root, args.command)
    if args.command == "init" and result == "uninitialized":
        if args.apply:
            from manage import exclusive,idle
            with exclusive(root):
                idle(root)
                initialize(root)
                result = status(root)
        else:
            print("只读预览 · 将创建 .commander/，无在任主控，不创建会话")
    details = {}
    if result == "ready":
        config = settings(root / ".commander/settings.json")
        prefs = preferences(config)
        from control import read
        ident=json.loads((root/".commander/identity.json").read_bytes())
        control=read(root/".commander",ident["instance"])
        details = {"workflow":workflow(root), "enabled":control["enabled"],"revision":control["revision"],
                   "persistent":control.get("persistent",False),"guide_pending": not config.get("guide_shown", False),
                   "preferences_enabled": prefs["enabled"], "preferences_source": prefs["source"]}
    print(json.dumps({**details, "root": str(root), "version": VERSION, "installation": "verified", "state": result,
                      "offline_uninstall": True,
                      "desktop_threads": "unverified", "context_logs": "unverified",
                      "archive": "unverified"}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"停止 · {exc}")
