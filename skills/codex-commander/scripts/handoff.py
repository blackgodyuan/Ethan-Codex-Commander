"""One checker for preview, pre-stop admission and every subsequent controller step."""
from copy import deepcopy
from pathlib import Path

import indexes
import ledger
from manage import idle
from runtime import fingerprint, QUESTIONS, scan, history_policy
from workspace import require

NEXT = {"active": "stop", "stopped": "receive", "received": "yield", "released": "take",
        "confirming": "confirm", "complete": None}
TERMS = ("handoff", "approval", "task", "version", "boundaries", "rollback", "next_owner")


def appointment(doc, d, t):
    from control import nonempty, fresh
    require(doc["schema"] == 2 and doc["enabled"] and d["seat"] == "CTRL", "核实主控模式和登记版本")
    require(type(d.get("revision")) is int and d["revision"] == doc["revision"], "修订已变")
    require(all(d.get(k) is True for k in ("authorized", "identity_verified", "authority_verified",
                                           "receiver_authorized", "inflight_checked")), "核实双方身份、原授权与在途状态")
    nonempty(d, *TERMS, "thread", "generation", "evidence", "reason")
    require(doc.get("latest", {}).get(d["task"], d["version"]) == d["version"], "非登记版本")
    old, new = d["origin"], d["receiver"]
    for person in (old, new):
        nonempty(person, "thread", "generation")
        require(person.get("identity_verified") is True and person.get("authority_verified") is True,
                "双方身份或授权缺失")
    require(new["thread"] == d["next_owner"] and old["thread"] != new["thread"], "唯一接收人不符")
    current = doc["seats"]["CTRL"]
    phase = t["phase"] if t else "active"
    expected = new if phase in ("confirming", "complete") else old
    require(current["role"] == "CTRL" and not current["temporary"]
            and current["status"] == {"received": "stopped", "complete": "active"}.get(phase, phase)
            and all(current[k] == expected[k] for k in ("thread", "generation")), "在任身份或交接阶段冲突")
    require((d["thread"], d["generation"]) in [(p["thread"], p["generation"]) for p in (old, new)],
            "请求人不是交接双方")
    if t:
        require(t["seat"] == "CTRL" and t["old"] == old["thread"] and t["generation"] == old["generation"]
                and all(d[k] == t[k] for k in TERMS if k != "handoff"), "原交接范围、接收人或授权变化")
        if "receiver" in t:
            require(t["receiver"] == new["thread"] and t["new_generation"] == new["generation"], "非原接收人")
    if not t or "receiver" not in t:
        fresh(doc, new["thread"], d["handoff"])
        used = [current["generation"]] + [row["new_generation"] for row in doc["transfers"].values()
                                           if row["seat"] == "CTRL" and "new_generation" in row]
        require(new["generation"] == "CTRL-%03d" % (max(int(x.split("-")[-1]) for x in used) + 1),
                "下一代次不符")
    if d.get("action") in ("stop", "receive", "yield", "take", "confirm"):
        require(d["action"] == NEXT[phase], "交接阶段不符")
        caller = old if d["action"] in ("stop", "yield") else new
        require(d["thread"] == caller["thread"] and d["generation"] == caller["generation"], "非本步执行人")
    binding = dict(instance=doc["instance"], old=old["thread"], generation=old["generation"],
                   receiver=new["thread"], new_generation=new["generation"],
                   **{k: d[k] for k in TERMS})
    require(type(d.get("high_risk", False)) is bool, "风险标记须为布尔值")
    if d.get("high_risk"):
        binding["high_risk"] = True
    for row in doc["history"]:
        if row.get("action") == "repair_indexes" and row["plan"]["binding"]["handoff"] == d["handoff"]:
            original = t.get("reassignment", {}).get("previous", binding) if t else binding
            require(row["plan"]["binding"] == original, "原索引批准绑定的交接双方或范围已变")
    if t and "appointment" in t:
        require(t["appointment"] == binding, "已绑定的接收人或批准范围变化")
    return binding


def quiet(root, doc, d, resume_indexes=False):
    state = root / ".commander"
    for name in ("memory-pending.json", "index-pending.json"):
        if resume_indexes and name == "index-pending.json":
            continue
        path = state / name
        require(not path.exists() and not path.is_symlink(), "事务待核 " + name)
    require(not list(root.glob(".commander-stage-*")), "安装中断")
    require(not any(k != d["handoff"] and row["phase"] != "complete"
                    for k, row in doc["transfers"].items()), "另有交接未完成")
    require(not any(g["active"] for g in doc["grants"].values()), "存在未关闭授权")
    require(not any(r["state"] not in ("done", "cancelled")
                    for group in ("writes", "jobs") for r in doc.get(group, {}).values()), "在途任务或写入未结清")
    require(d.get("pending") == [] and all(r["state"] == "not_applied" or
            (r["state"] == "done" and r.get("review")) for r in doc["operations"].values()),
            "未知外部操作或缺少复核，先查回执，禁止重放")


def evidence(root, doc, person, cfg):
    from control import cursor
    thread = person["thread"]
    files = person.get("files")
    require(isinstance(files, list) and files, "需授权的日志清单")
    policy = history_policy(doc, thread, person.get("policy", {}))
    policy.update(temporary=False, expected_tip=person.get("tip"))
    return scan([Path(f) for f in files], root, thread, "controller", cfg, policy,
                cursor(root / ".commander", doc["instance"], thread))


def check(root, doc, d, cfg, formal=False):
    from control import eligible, remember, seven, nonempty
    t = doc["transfers"].get(d["handoff"])
    phase = t["phase"] if t else "active"
    out = dict(phase=phase, revision=doc["revision"], next_action=NEXT[phase], applied=False,
               written=False, eligible=False, locks=doc["locks"], blockers=[], indexes=None)
    errors = out["blockers"]
    def issue(stage, owner, where, why, remedy):
        details = {}
        if where in ("origin", "receiver") and where in out:
            item = out[where]
            details = {k: item.get(k) for k in ("check_at", "last_verified_usage", "first_gap", "gap_field", "pending_response")}
            if item.get("missing_usage") or item.get("pending_response"):
                remedy = item["remedy"]
        errors.append(dict(stage=stage, owner=owner, source=where, reason=str(why), remedy=remedy, **details))

    try:
        idle(root)
        out["maintenance"] = "idle"
    except ValueError as exc:
        out["maintenance"] = str(exc)
    try:
        out["appointment"] = appointment(doc, d, t)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        issue("stop", "双方", "control.json", exc, "回读原交接号、在任、下一代与用户指定范围")
    try:
        quiet(root, doc, d)
    except (ValueError, KeyError, TypeError) as exc:
        issue("stop", "原主控", "control.json", exc, "核实未结事项，先完成事务或核对回执")
    for name, stage, owner in (("origin", "stop", "原主控"), ("receiver", "receive", "接收人")):
        try:
            person = d[name]
            readout = out[name] = evidence(root, doc, person, cfg)
            thread = person["thread"]
            was_locked = thread in doc["locks"]
            if formal and "appointment" in out:
                remember(doc, thread, readout)
            # A locked origin may attest only the handoff record with a verified prefix.
            # Never pass this administrative exception to receiver eligibility.
            origin_only = (name == "origin" and was_locked and not person.get("tip")
                           and readout.get("file_prefix") and person.get("file_prefix") == readout["file_prefix"])
            require(readout.get("chain") == "verified_prefix" and readout.get("window_chain") == "verified"
                    and not readout.get("window_conflict")
                    and person.get("file_prefix", readout["file_prefix"]) == readout["file_prefix"]
                    and person.get("latest_verified") is True and
                    (origin_only or (person.get("tip") and person["tip"] == readout.get("tip"))),
                    readout.get("reason") or "缺最新末端证据")
            if name == "receiver":
                require(not readout.get("missing_usage"), "接收人存在未核实的历史用量缺口")
                shadow = deepcopy(doc)
                shadow["_save"] = False
                shadow["seats"]["CTRL"].update(thread=thread, generation=person["generation"], status="active")
                eligible(root, shadow, dict(person, action="accept", task=d["task"], version=d["version"]),
                         "CTRL", cfg, inspected=readout)
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
            issue(stage, owner, name, exc, "核对完整日志与最新末端，缺事件窗口标识时由客户端补证")
    try:
        seven(d)
        nonempty(d["references"], *QUESTIONS)
        if d.get("high_risk"):
            require(d.get("external_checked") is True, "须复核外部状态")
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        issue("receive", "接收人", "references", exc, "逐项核对七问和依据")
    try:
        actual = out["indexes"] = indexes.inspect(root / ".commander", doc["instance"], cfg)
        ledger.verify_indexes(root, d, cfg, actual)
        if t and "index_digest" in t:
            require(t["index_digest"] == actual["digest"], "当前指针、权威文件或必查范围已变")
            require(t["policy_digest"] == fingerprint(cfg), "交接期间配置变化，先核实原策略")
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        issue((NEXT[phase] or "confirm") if t else "take/confirm", "原主控与用户", "current_indexes", exc,
              "先核实权威结论和实际索引，正式停写后禁止修写")
    stages = {x["stage"] for x in errors}
    out["can_stop"] = "stop" not in stages
    out["can_receive"] = out["can_stop"] and "receive" not in stages and (not t or not errors)
    out["can_yield"] = out["can_receive"] and phase in ("received", "released", "confirming", "complete")
    out["can_switch"] = not errors and phase in ("released", "confirming", "complete")
    out["ready"] = not errors and phase != "complete"
    # Either party may inspect the workflow. Separately check whether this
    # caller could perform the next step with exactly the supplied evidence.
    out.update(execution_ready=False, execution_blockers=[])
    if NEXT[phase]:
        actor = d.get("origin" if NEXT[phase] in ("stop", "yield") else "receiver")
        if isinstance(actor, dict):
            out["executor"] = {k: actor.get(k) for k in ("thread", "generation")}
    if out["ready"]:
        from control import transfer
        step = NEXT[phase]
        try:
            transfer(deepcopy(doc), dict(d, action=step), "CTRL")
            out["execution_ready"] = True
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            out["execution_blockers"].append(dict(stage=step, reason=str(exc)))
    out["formal_stop_ready"] = out["execution_ready"] and phase == "active"
    out["resume"] = NEXT[phase] if out["ready"] else None
    if phase == "stopped" and "receive" in stages:
        out.update(recovery="verify_receiver", remedy="保持停写与原任命，补齐真实证据后原号预检")
        receiver = out.get("receiver", {})
        gap = receiver.get("first_gap")
        floor = doc.get("floors", {}).get(t["next_owner"], {}).get("prefix", [])
        if (gap and receiver.get("chain") == "verified_prefix" and gap[0] <= len(floor)
                and gap[1] <= floor[gap[0]-1][1]):
            out.update(recovery="preserve_history",
                       remedy="缺口已在登记的历史前缀内。保持停写，禁止重写或替换历史，等待单独核准的恢复方案")
    if phase == "stopped" and t["next_owner"] in doc["locks"]:
        out["recovery"] = "receiver_locked"
        out["remedy"] = "保留原任命、停写与锁，须由用户单独核实新的唯一接收人"
    return out


def reassign(root, doc, d, cfg, apply):
    """One administrative change, before receipt. No release, seat switch or new grant."""
    from control import nonempty, remember
    nonempty(d, "handoff", "previous_receiver", "next_owner")
    current = doc["transfers"][d["handoff"]]
    original = current["appointment"]
    previous = d["previous_receiver"]
    require(current["seat"] == d["seat"] == "CTRL" and current["phase"] == "stopped"
            and "receiver" not in current and "reassignment" not in current
            and d["thread"] == current["old"] and d["generation"] == current["generation"]
            and previous == original["receiver"] == current["next_owner"] and previous in doc["locks"]
            and d["next_owner"] != previous and d["receiver"]["generation"] == original["new_generation"],
            "仅停写且未释放的原主控可对已锁定的原接收人改派一次")
    proof = d["previous_proof"]
    require(proof["thread"] == previous and proof["generation"] == original["new_generation"]
            and proof.get("latest_verified") is True and proof.get("identity_verified") is True
            and proof.get("authority_verified") is True and proof.get("files"),
            "须核实原指定接收人的最新真实日志")
    observed = scan([Path(p) for p in proof["files"]], root, previous, "controller", cfg,
                    dict(instance=doc["instance"], history_floor=doc.get("floors", {}).get(previous)))
    actual, recorded = observed.get("lock"), doc["locks"][previous]
    require(observed.get("chain") == "verified_prefix" and actual
            and actual["reason"] in ("threshold", "extra_compaction")
            and (not recorded.get("at") or all(actual.get(k) == recorded.get(k) for k in ("reason", "at"))
                 or (isinstance(recorded["at"], list) and len(recorded["at"]) == 2
                     and all(type(n) is int and n > 0 for n in recorded["at"]) and actual["at"] < recorded["at"]))
            and observed.get("file_prefix") == proof.get("file_prefix"), "原接收人锁与实测不一致")
    trial = deepcopy(doc)
    changed = trial["transfers"][d["handoff"]]
    changed["next_owner"] = d["next_owner"]
    changed["appointment"] = dict(original, receiver=d["next_owner"], next_owner=d["next_owner"])
    changed["reassignment"] = dict(previous=original)
    report = check(root, trial, d, cfg)
    require(report["resume"] == "receive", "新指定人或原授权未核实 " +
            " / ".join(x["reason"] for x in report["blockers"]))
    plan = dict(previous=original, appointment=changed["appointment"], revision=doc["revision"],
                lock=recorded, verified_lock=actual, previous_prefix=observed["file_prefix"], indexes=report["indexes"]["digest"],
                origin=report["origin"]["file_prefix"], receiver=report["receiver"]["file_prefix"],
                request=d["request"], references=d["references"])
    digest = fingerprint(plan)
    if apply:
        nonempty(d, "reassignment_approval")
        require(d.get("user_request") is True and d["reassignment_approval"] != d["approval"]
                and d.get("transaction") == digest, "需用户单独批准本次改派预览")
        changed["reassignment"].update(approval=d["reassignment_approval"], transaction=digest, plan=plan)
        doc["transfers"][d["handoff"]] = changed
        for field in ("origin", "receiver"):
            remember(doc, d[field]["thread"], report[field])
    return dict(phase="stopped", transaction=digest, plan=plan, eligible=False, next_action="receive")
