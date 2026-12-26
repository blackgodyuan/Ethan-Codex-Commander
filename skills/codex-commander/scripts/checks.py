"""Read-only by default. Never dispatch, send messages, or archive a thread."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import require, settings, status, verify


from runtime import scan, usage
from meter import report, rollup
from work import BUDGETS, memory, next_step, pages, summary
from workspace import ROLES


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
    logs.add_argument("--role", required=True, choices=["controller", "branch", *ROLES[1:]])
    logs.add_argument("--policy", action="store_true", help="read verified role facts from stdin")
    logs.add_argument("--save", action="store_true", help="persist project-local cursor and lock")
    meter = task.add_parser("meter")
    meter.add_argument("--start", type=int, default=0)
    meter.add_argument("--end", type=int)
    for sub in (logs, meter):
        sub.add_argument("--thread", required=True)
        sub.add_argument("files", type=Path, nargs="+")
    brief = task.add_parser("summary")
    brief.add_argument("--kind", choices=BUDGETS, required=True)
    brief.add_argument("--auto", action="store_true", help="pass through short text verbatim")
    brief.add_argument("--start", type=int, default=1)
    note = task.add_parser("memory")
    note.add_argument("--apply", action="store_true")
    for sub in (logs, meter, brief, note, task.add_parser("next"), task.add_parser("candidate"),
                task.add_parser("rollup"),
                task.add_parser("receipt"), task.add_parser("paged-receipt")):
        sub.add_argument("--project", required=True)
    args = parser.parse_args()
    root = verify(args.project)
    require(status(root) == "ready", "先核实项目初始化状态")
    state = root / ".commander"
    instance = json.loads((state / "identity.json").read_bytes())["instance"]
    if args.action == "usage":
        policy = json.load(sys.stdin) if args.policy else {}
        cursor = state / "cursors" / (sha256((instance + ":" + args.thread).encode()).hexdigest() + ".json")
        result = scan(args.files, root, args.thread, args.role, settings(state / "settings.json"),
                      policy, cursor, args.save)
    elif args.action == "meter":
        result = report(args.files, root, args.thread, args.start, args.end)
    elif args.action == "summary":
        text = sys.stdin.read()
        if args.auto and args.start == 1 and len(text.encode()) <= BUDGETS[args.kind]:
            sys.stdout.write(text)
            return
        result = summary(text, args.kind, args.start)
    else:
        data = json.load(sys.stdin)
        if args.action == "candidate":
            result = {"advice": decide(data, root, instance)}
        else:
            require(data["root"] == str(root) and data["instance"] == instance, "项目不匹配")
            if args.action == "memory":
                result = memory(state, instance, data, args.apply)
            elif args.action == "rollup":
                result = rollup(data)
            elif args.action == "next":
                result = {"advice": next_step(data)}
            elif args.action == "paged-receipt":
                old, new = pages(data["before"]), pages(data["after"])
                result = dict(confirmed=receipt(data["id"], old, new), id=data["id"],
                              before={k: len(v) for k, v in old.items()},
                              after={k: len(v) for k, v in new.items()})
            else:
                result = {"confirmed": receipt(data["id"], data["before"], data["after"])}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, AttributeError, EOFError) as exc:
        sys.exit(f"停止 · {exc}")
