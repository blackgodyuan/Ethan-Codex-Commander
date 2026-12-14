"""Initialize only the project that owns this installation. Never enumerates chats."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid

HERE = Path(__file__).resolve().parents[1]
DOCS = ("controller-state.md", "roster.md", "overview.md", "decisions.md")
DIRS = ("runs", "handoffs", "product")
ROLES = ("CTRL", "PM", "FE", "BE", "QA", "REV", "OPS")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def verify(project):
    root = Path(project).expanduser().absolute()
    require(root.is_dir() and not root.is_symlink(), "项目路径无效")
    root = root.resolve()
    dest = root / ".agents/skills/codex-commander"
    require(dest == HERE and not any(p.is_symlink() for p in (dest, dest.parent, dest.parent.parent)),
            "必须执行本项目安装的副本")
    marker = dest / ".commander-install.json"
    require(marker.is_file() and not marker.is_symlink(), "缺少安装清单")
    data = json.loads(marker.read_text(encoding="utf-8"))
    require(isinstance(data, dict) and data.get("schema") == 1, "安装清单异常")
    hashes = {}
    for file in dest.rglob("*"):
        require(not file.is_symlink(), "Skill 包含符号链接")
        if file.is_file() and file != marker:
            hashes[file.relative_to(dest).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    require(hashes == data.get("files"), "安装内容发生变化，请核实来源")
    guide = root / "AGENTS.md"
    require(guide.is_file() and not guide.is_symlink() and not (root / "AGENTS.override.md").exists()
            and guide.read_bytes().decode("utf-8").count(data["block"]) == 1, "项目入口异常")
    return root


def settings(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict) and data.get("schema") == 1, "配置版本不可识别")
    roster = data.get("roles")
    require(isinstance(roster, dict) and set(roster) == set(ROLES), "请为主控和六岗配置名称")
    require(all(isinstance(n, str) and n.strip() and "\n" not in n and "|" not in n
                for n in roster.values()) and len(set(roster.values())) == len(ROLES), "岗位名称应唯一且为单行")
    for name, low, high in (("handoff_percent", 71, 100), ("controller_compactions", 0, 10)):
        require(type(data.get(name)) is int and low <= data[name] <= high, f"配置错误 {name}")
    return data


def status(root):
    state = root / ".commander"
    require(not state.is_symlink(), "拒绝使用链接指向的项目记录")
    if not state.exists():
        return "uninitialized"
    require(state.is_dir(), "项目记录路径已被占用")
    for key in DOCS + DIRS + ("settings.json", "identity.json", ".gitignore"):
        f = state / key
        require(not f.is_symlink() and (f.is_dir() if key in DIRS else f.is_file()),
                f"状态不完整或含链接 {key}，先恢复备份")
    ident = json.loads((state / "identity.json").read_text(encoding="utf-8"))
    require(isinstance(ident, dict) and ident.get("root") == str(root)
            and ident.get("schema") == 1 and uuid.UUID(str(ident.get("instance"))).version == 4,
            "项目记录与本目录不匹配，禁止继承其他项目身份")
    settings(state / "settings.json")
    return "ready"


def initialize(root):
    with TemporaryDirectory(dir=root, prefix=".commander-init-") as temp:
        state = Path(temp) / "state"
        state.mkdir(mode=0o700)
        for key in DIRS:
            (state / key).mkdir()
        for key in DOCS + ("settings.json",):
            (state / key).write_bytes((HERE / "assets" / key).read_bytes())
        settings(state / "settings.json")
        identity = {"schema": 1, "instance": str(uuid.uuid4()), "root": str(root)}
        (state / "identity.json").write_text(json.dumps(identity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (state / ".gitignore").write_text("*\n", encoding="utf-8")
        require(status(root) == "uninitialized", "初始化期间状态已变化")
        state.rename(root / ".commander")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["doctor", "init"])
    parser.add_argument("--project", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    require(not args.apply or args.command == "init", "doctor 只读")
    root = verify(args.project)
    result = status(root)
    if args.command == "init" and result == "uninitialized":
        if args.apply:
            initialize(root)
            result = status(root)
        else:
            print("只读预览 · 将创建 .commander/，无在任主控，不创建会话")
    print(json.dumps({"root": str(root), "installation": "verified", "state": result,
                      "desktop_threads": "unverified", "context_logs": "unverified",
                      "archive": "unverified"}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"停止 · {exc}")
