"""Read-only calculations. Never dispatch, send messages, or archive a thread."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import require, settings, status, verify


def usage(info):
    total = info["last_token_usage"]["total_tokens"]
    limit = info["model_context_window"]
    require(type(total) is int and type(limit) is int and 0 <= total <= limit
            and limit > 12000, "用量异常")
    return Decimal(max(0, total - 12000) * 100) / Decimal(limit - 12000)


def _window(event):
    return (event.get("context_window") or {}).get("window_id")


def scan(paths, root, thread, role, config):
    """Scan complete same-ID segments in caller-verified order. No partial resume."""
    limit = config["handoff_percent"]
    count_limit = config["controller_compactions"]
    windows, snapshots, seen = [], [], set()
    current = None
    locked = None
    offset = None
    try:
        require(bool(paths) and bool(thread) and role in ("controller", "branch"), "参数不完整")
        for segment, path in enumerate(paths, 1):
            require(path.is_file() and not path.is_symlink(), "日志不可用")
            key = (path.stat().st_dev, path.stat().st_ino)
            require(key not in seen, "重复日志段")
            seen.add(key)
            length = 0
            with path.open("rb") as source:
                for line, data in enumerate(source, 1):
                    offset = [segment, line]
                    length = line
                    require(data.endswith(b"\n"), "日志写入中")
                    event = json.loads(data)
                    kind, payload = event["type"], event.get("payload") or {}
                    if line == 1:
                        require(kind == "session_meta" and payload["id"] == thread
                                and Path(payload["cwd"]).resolve() == root, "会话或项目不匹配")
                        require(not payload.get("forked_from_id") and not payload.get("forked_from"),
                                "分叉历史需人工核实")
                    else:
                        require(kind != "session_meta", "日志混入其他会话")
                    wid = _window(event)
                    if wid is not None:
                        require(isinstance(wid, str) and wid, "窗口标识缺失")
                        if not windows:
                            require(kind != "compacted", "缺失首窗")
                            windows.append(wid)
                        if kind != "compacted":
                            require(wid == windows[-1], "窗口不连续")
                    if kind == "compacted":
                        new = payload["window_id"]
                        require(windows and isinstance(new, str) and new, "缺失压缩依据")
                        replay = new == windows[-1]
                        require(not replay or len(windows) > 1, "首窗标识冲突")
                        previous = windows[-2] if replay else windows[-1]
                        number = len(windows) - int(replay)
                        require(payload.get("previous_window_id", previous) == previous
                                and payload.get("window_number", number) == number
                                and payload.get("first_window_id", windows[0]) == windows[0]
                                and wid in (None, previous, new), "压缩链冲突")
                        if replay:
                            continue
                        require(new not in windows, "窗口重放冲突")
                        windows.append(new)
                        current = None
                        if role == "controller" and number > count_limit and not locked:
                            locked = {"at": offset, "reason": "extra_compaction"}
                    elif kind == "event_msg" and payload.get("type") == "token_count":
                        require(bool(windows), "用量缺失窗口标识")
                        current = usage(payload["info"])
                        if current >= limit:
                            if role == "branch" or len(windows) - 1 >= count_limit:
                                if not locked:
                                    locked = {"at": offset, "reason": "threshold"}
                            elif len(windows) not in snapshots:
                                snapshots.append(len(windows))
            require(length > 0, "空日志")
        require(windows, "缺少窗口")
    except (KeyError, ValueError, AttributeError, TypeError, OSError, OverflowError):
        return {"action": "verify", "percent": None, "compactions": None,
                "check_at": offset, "preserve_prior_lock": True, "observed_lock": locked}
    if locked:
        action = "handoff_pending"
    elif current is None:
        action = "verify"
    elif role == "controller":
        if len(windows) - 1 == count_limit:
            action = "prepare" if current >= 70 else "continue"
        else:
            action = "snapshot" if current >= limit else "continue"
    else:
        action = ("current_only" if current >= 70 else "small" if current >= 60
                  else "medium" if current >= 40 else "prefer")
    return {"action": action, "compactions": len(windows) - 1, "window": len(windows),
            "percent": None if current is None else float(round(current, 3)),
            "snapshots": snapshots, "lock": locked, "last_line": offset}


def decide(candidate, root, instance):
    """Evaluate one role only. Any missing evidence means hold."""
    required = ("authorized", "controller_verified", "stopped", "work_closed_or_transferred",
                "descendants_clear", "no_pending_input", "dependencies_clear",
                "knowledge_saved", "links_preserved", "identity_verified", "fresh_readback")
    if not isinstance(candidate, dict):
        return "hold"
    actor = candidate.get("id")
    if (not isinstance(actor, str) or not actor.strip() or candidate.get("root") != str(root)
            or candidate.get("instance") != instance):
        return "hold"
    protected = candidate.get("protected")
    if (not isinstance(protected, list) or not protected or actor in protected
            or not all(isinstance(i, str) and i.strip() for i in protected)):
        return "hold"
    if not all(candidate.get(k) is True for k in required):
        return "hold"
    kind = candidate.get("kind")
    if kind == "old":
        successor = candidate.get("successor")
        if (not isinstance(successor, str) or not successor.strip() or successor == actor
                or candidate.get("handoff_verified") is not True):
            return "hold"
    elif kind == "temporary":
        if (candidate.get("delivered") is not True or candidate.get("needs_original") is not False
                or candidate.get("domain_locked") is not False
                or candidate.get("ongoing_domain_need") is not False):
            return "hold"
    else:
        return "hold"
    return "eligible"


def receipt(target, before, after):
    def check_pair(pair):
        active, archived = pair["active"], pair["archived"]
        for items in (active, archived):
            require(isinstance(items, list) and all(isinstance(t, str) and t.strip() for t in items)
                    and len(set(items)) == len(items), "列表无效")
        require(set(active).isdisjoint(archived), "列表重叠")
        return set(active), set(archived)
    try:
        old, past = check_pair(before)
        now, history = check_pair(after)
        return target in old and now == old - {target} and history == past | {target}
    except (KeyError, ValueError, TypeError):
        return False


def main():
    parser = argparse.ArgumentParser()
    task = parser.add_subparsers(dest="action", required=True)
    logs = task.add_parser("usage")
    logs.add_argument("--thread", required=True)
    logs.add_argument("--role", required=True, choices=["controller", "branch"])
    logs.add_argument("files", type=Path, nargs="+")
    for sub in (logs, task.add_parser("candidate"), task.add_parser("receipt")):
        sub.add_argument("--project", required=True)
    args = parser.parse_args()
    root = verify(args.project)
    require(status(root) == "ready", "先核实项目初始化状态")
    state = root / ".commander"
    if args.action == "usage":
        result = scan(args.files, root, args.thread, args.role, settings(state / "settings.json"))
    else:
        data = json.load(sys.stdin)
        instance = json.loads((state / "identity.json").read_text(encoding="utf-8"))["instance"]
        if args.action == "candidate":
            result = {"advice": decide(data, root, instance)}
        else:
            require(data["root"] == str(root) and data["instance"] == instance, "项目不匹配")
            result = {"confirmed": receipt(data["id"], data["before"], data["after"])}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"停止 · {exc}")
