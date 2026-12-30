"""Read-only by default. Never dispatch, send messages, or archive a thread."""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import require, settings, status, verify


from runtime import scan, usage, discover
from control import execute, exclusive, cursor, read, remember, persist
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
    meter.add_argument("--detail", action="store_true")
    for sub in (logs, meter):
        sub.add_argument("--thread", required=True)
        sub.add_argument("--log-root", type=Path)
        sub.add_argument("--date", action="append")
        sub.add_argument("files", type=Path, nargs="*")
    brief = task.add_parser("summary")
    brief.add_argument("--kind", choices=BUDGETS, required=True)
    brief.add_argument("--auto", action="store_true", help="pass through short text verbatim")
    brief.add_argument("--start", type=int, default=1)
    ctl = task.add_parser("control")
    ctl.add_argument("--apply", action="store_true")
    note = task.add_parser("memory")
    note.add_argument("--apply", action="store_true")
    for sub in (logs, meter, brief, note, ctl, task.add_parser("next"), task.add_parser("candidate"),
                task.add_parser("rollup"), task.add_parser("evidence"), task.add_parser("feedback"),
                task.add_parser("receipt"), task.add_parser("paged-receipt")):
        sub.add_argument("--project", required=True)
    args = parser.parse_args()
    root = verify(args.project)
    data = json.load(sys.stdin) if args.action == "control" else None
    recovery = data.get("action") if isinstance(data, dict) else None
    state = root / ".commander"
    if args.action == "control" and args.apply:
        # execute checks status and the on-disk instance inside exclusive().
        # A second, unlocked snapshot can see files mid-move during bootstrap.
        instance = data["instance"]
    else:
        require(status(root, recovery) == "ready", "先核实项目初始化状态")
        instance = json.loads((state / "identity.json").read_bytes())["instance"]
    if args.action in ("usage","meter"):
        if args.log_root or args.date:
            require(args.log_root and args.date and not args.files, "指定日志根和日期，或明确文件清单")
            doc=read(state,instance)
            require(any(a["thread"]==args.thread for a in doc["seats"].values()) or
                    any(t["old"]==args.thread for t in doc["transfers"].values()), "发现模式仅查已登记线程")
            args.files = discover(args.log_root,args.date,args.thread)
        require(args.files or (args.action == "usage" and args.policy), "缺少已授权文件清单")
    if args.action == "usage":
        policy = json.load(sys.stdin) if args.policy else {}
        policy["instance"] = instance
        def inspect():
            doc = read(state,instance)
            from runtime import history_policy
            policy.update(history_policy(doc, args.thread, policy))
            if args.save:
                from pointer_tx import pending
                require(not pending(state), "索引事务未完成")
                require(doc["schema"] == 2 and not (state/"memory-pending.json").exists(), "旧登记或未完成事务")
            if args.save:
                actor = doc["seats"][policy["seat"]]
                expected = "controller" if actor["role"]=="CTRL" else actor["role"]
                require(doc["enabled"] and actor["status"]=="active" and expected==args.role
                        and actor["thread"]==args.thread and actor["generation"]==policy["generation"]
                        and actor["temporary"]==policy.get("temporary",False)
                        and policy.get("authorized") is True and policy.get("identity_verified") is True,
                        "仅授权在任者可保存检查点")
            if "context" in policy:
                from continuation import measure
                require(not args.save and not args.log_root, "次数核实仅读取已授权完整目录，不写用量游标")
                return measure(root, doc, args.thread, args.role, settings(state/"settings.json"), policy,
                               policy["context"], args.files or None)
            require(args.files, "缺少已授权文件清单")
            result = scan(args.files, root, args.thread, args.role, settings(state/"settings.json"),
                          policy, cursor(state, instance, args.thread), args.save)
            if args.save:
                previous = (doc.get("floors", {}).get(args.thread), doc["locks"].get(args.thread))
                remember(doc, args.thread, result)
                if previous != (doc.get("floors", {}).get(args.thread), doc["locks"].get(args.thread)):
                    persist(state, doc)
                result["revision"] = doc["revision"]
            return result
        if args.save:
            with exclusive(root):
                result = inspect()
        else:
            result = inspect()
    elif args.action == "meter":
        doc = read(state, instance)
        floor = doc.get("floors", {}).get(args.thread)
        result = report(args.files, root, args.thread, args.start, args.end, instance, args.detail,
                        anchors=[floor["prefix"]] if floor else None)
    elif args.action == "summary":
        budgets = dict(BUDGETS,**settings(state/"settings.json").get("budgets",{}))
        text = sys.stdin.read()
        if args.auto and args.start == 1 and len(text.encode()) <= budgets[args.kind]:
            sys.stdout.write(text)
            return
        result = summary(text, args.kind, args.start, budgets)
    else:
        if args.action != "control":
            data = json.load(sys.stdin)
        if args.action == "candidate":
            result = {"advice": decide(data, root, instance)}
        else:
            require(data["root"] == str(root) and data["instance"] == instance, "项目不匹配")
            if args.action=="feedback":
                from work import efficiency
                result=efficiency(data,settings(state/"settings.json"))
            elif args.action=="evidence":
                if data.get("check") == "current_indexes":
                    from indexes import inspect
                    result = inspect(state, instance, settings(state / "settings.json"))
                    if result["classification"] == "pending":
                        result["blocked"] = True
                    if "candidates" in data:
                        from bootstrap import candidates
                        result["candidates"] = candidates(state, data["candidates"], instance)
                else:
                    from evidence import evaluate
                    result=evaluate(data,settings(state/"settings.json"))
            elif args.action=="control":
                result = execute(root,instance,data,args.apply)
            elif args.action=="memory":
                if args.apply:
                    result = execute(root,instance,dict(data,action="memory"),True)
                else:
                    result = memory(state,instance,data)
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
        print(json.dumps(dict(eligible=False,applied=None,status="blocked",
                              reason=str(exc),next="核实状态、证据与授权后再评估"),ensure_ascii=False))
        sys.exit(2)
