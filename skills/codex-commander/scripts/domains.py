"""Project-only helpers. Codex performs semantic analysis and verifies authority."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import HERE, ROLES, preferences, require, status, validate, verify

GUIDE = ("默认按需求渐进分析。可直接发需求，也可以说「完整分析当前项目」、"
         "「重点分析指定模块」或「查看项目领域」。无需选择。")


def plan(mode, targets, config):
    require(all(t.strip() for t in targets) and (bool(targets) == (mode == "C")),
            "仅 C 需要明确指定领域")
    return {"scope": mode, "targets": targets,
            "guide": None if config.get("guide_shown") else GUIDE,
            "confirm_before_full_analysis": mode == "B",
            "strategy": {"A": "快速识别，随需求深入", "B": "分领域核实全项目并报告覆盖缺口",
                         "C": "只深入指定范围，关联依赖按需只读"}[mode]}


def change(root, state, command, cfg, original, apply):
    if command == "ack-guide":
        cfg["guide_shown"] = True
    elif command == "restore":
        cfg["use_builtin"] = True
        cfg.setdefault("preferences", {})["enabled"] = True
    elif command == "clear":
        cfg.pop("preferences", None)
        cfg.pop("use_builtin", None)
    elif command == "set":
        cfg.pop("use_builtin", None)
        patch = json.load(sys.stdin)
        require(isinstance(patch, dict) and patch, "需要偏好对象")
        dest = cfg.setdefault("preferences", {})
        for key, value in patch.items():
            if key in ("heroes", "styles") and isinstance(value, dict):
                dest.setdefault(key, {}).update(value)
            else:
                dest[key] = value
    else:
        if command == "on":
            cfg.pop("use_builtin", None)
        cfg.setdefault("preferences", {})["enabled"] = command == "on"
    validate(cfg)
    if cfg != json.loads(original):
        from manage import idle
        idle(root)
    if apply and cfg != json.loads(original):
        path = state / "settings.json"
        with TemporaryDirectory(dir=state) as temp:
            pending = Path(temp) / "next"
            pending.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            pending.chmod(0o600)
            require(verify(root) == root and status(root) == "ready" and path.read_bytes() == original,
                    "项目配置已变化，请重新核实")
            pending.replace(path)
        require(json.loads(path.read_bytes()) == cfg, "项目偏好回读异常")
    return {"preview": not apply, "guide_pending": not cfg.get("guide_shown", False),
            "preferences": preferences(cfg)}


def stats(directory, limit, page=1):
    """Read only explicit event lines in run records. No inference from filenames or titles."""
    require(page > 0 and limit > 0, "轮次应为正数")
    records, unclassified = [], []
    for path in sorted(directory.glob("*.md")):
        require(not path.is_symlink() and path.is_file(), "任务记录不是普通文件")
        lines = path.read_text(encoding="utf-8").splitlines()
        rows = [s[len("派单记录 "):] for s in map(str.strip, lines) if s.startswith("派单记录 ")]
        if not rows:
            unclassified.append(path.name)
            continue
        events, dates, errors = {}, [], 0
        for row in rows:
            try:
                d = json.loads(row)
                require(isinstance(d, dict), "记录格式")
                when = date.fromisoformat(d["date"])
                dates.append(when)
                role, task, actor, kind = (d[k] for k in ("role", "task", "id", "kind"))
                require(all(isinstance(v, str) and v.strip() for v in (task, actor, role, kind))
                        and role in ROLES[1:] and kind in ("reuse", "new", "handoff"), "派单字段")
                domain = d.get("domain", "")
                require(isinstance(domain, str), "领域字段")
                key = (role, task, actor if kind == "handoff" else None)
                event = (actor, kind, domain, when)
                if key in events and events[key] != event:
                    events[key] = None
                else:
                    events[key] = event
            except (ValueError, KeyError, TypeError):
                errors += 1
        good = [(k, v) for k, v in events.items() if v]
        if not dates:
            unclassified.append(path.name)
            continue
        records.append((min(dates), path.name, good, errors, len(events) - len(good)))

    selected = sorted(records, reverse=True)[:limit]
    roles, domains, totals = defaultdict(Counter), defaultdict(Counter), Counter()
    created = set()
    issues = {}
    for _, name, rows, errors, conflicts in selected:
        if errors or conflicts:
            issues[name] = {"malformed": errors, "conflicts": conflicts}
        totals["unknown"] += errors + conflicts
        for (role, _, _), (actor, kind, domain, _) in rows:
            roles[role][kind] += 1
            domains[domain or "未标注"][kind] += 1
            totals[kind] += 1
            if kind != "reuse":
                created.add(actor)
    den = totals["reuse"] + totals["new"]
    return {"issues": issues, "runs": [r[1] for r in selected], "unclassified_files": unclassified[10*(page-1):10*page],
            "unclassified_count": len(unclassified), "unclassified_page": page,
            "next_page": page + 1 if len(unclassified) > 10*page else None,
            "classified_count": len(records),
            "totals": totals, "roles": roles, "domains": domains, "created_threads": len(created),
            "reuse_percent": round(100 * totals["reuse"] / den, 2) if den else None}


def main():
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="command", required=True)
    for cmd in ("plan", "show", "stats", "ack-guide", "on", "off", "set", "restore", "clear", "init-index"):
        sub = subs.add_parser(cmd)
        sub.add_argument("--project", default=".")
        if cmd == "plan":
            sub.add_argument("--mode", default="A", choices=["A", "B", "C"])
            sub.add_argument("--target", action="append", default=[])
        elif cmd == "stats":
            sub.add_argument("--page", type=int, default=1)
            sub.add_argument("--last", type=int, default=10)
        elif cmd != "show":
            sub.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    from manage import exclusive
    from contextlib import nullcontext
    root=verify(args.project)
    with exclusive(root) if getattr(args,"apply",False) else nullcontext():
        run(args)


def run(args):
    root = verify(args.project)
    require(status(root) == "ready", "需要先初始化当前项目")
    state = root / ".commander"
    original = (state / "settings.json").read_bytes()
    cfg = validate(json.loads(original))
    if args.command == "plan":
        result = plan(args.mode, args.target, cfg)
    elif args.command == "show":
        result = preferences(cfg)
    elif args.command == "stats":
        result = stats(state / "runs", args.last, args.page)
    elif args.command == "init-index":
        path = state / "domains/index.md"
        missing = not path.exists()
        if args.apply and missing:
            template = (HERE / "assets/domain-index.md").read_bytes()
            path.parent.mkdir(exist_ok=True)
            require(status(root) == "ready", "项目状态异常")
            with path.open("xb") as f:
                f.write(template)
        result = {"preview": not args.apply, "needed": missing, "present": path.is_file()}
    else:
        result = change(root, state, args.command, cfg, original, args.apply)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"停止 · {exc}")
