"""Project-local single-writer register. Never invokes chat, network or deployment APIs."""
from copy import deepcopy
from hashlib import sha256
import json
import os
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile

from runtime import QUESTIONS, scan, fingerprint, history_policy, prior_lock
from workspace import require, ROLES, settings, status
from work import memory


import ledger
import continuation
import handoff
import pointer_tx
from manage import exclusive, idle


def read(state, instance):
    require(not list(state.glob("control-conflict-*.json")), "机器登记有并发冲突，请保留双方只读核对")
    p = state / "control.json"
    require(not p.is_symlink(), "控制登记路径异常")
    if not p.exists():
        return dict(
            schema=2,
            instance=instance,
            revision=0,
            enabled=False,
            seats={},
            transfers={},
            grants={},
            operations={},
            history=[],
            locks={},
        )
    doc = json.loads(p.read_bytes())
    require(doc["schema"] in (1, 2) and doc["instance"] == instance and doc["revision"] > 0, "登记版本或实例不符，只读隔离")
    ids = [x["thread"] for x in doc["seats"].values()]
    require(len(set(ids)) == len(ids), "重复在任")
    return doc


def persist(state, doc):
    p = state / "control.json"
    doc["revision"] += 1
    current = read(state, doc["instance"])
    require(current["revision"] == doc["revision"] - 1, "登记有变化")
    with NamedTemporaryFile(dir=state, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode())
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink()
            raise
    try:
        if not current["revision"]:
            os.link(tmp, p)
        else:
            # Hold the previous inode across the atomic swap. Cooperating
            # writers also hold the directory lock throughout the transaction.
            witness = state / (tmp.name + ".old")
            os.link(p, witness)
            try:
                old = witness.read_bytes()
                require(fingerprint(json.loads(old)) == fingerprint(current) and p.samefile(witness), "登记已变化")
                os.replace(tmp, p)
                if witness.read_bytes() != old:
                    witness.rename(state / ("control-conflict-" + uuid.uuid4().hex + ".json"))
                    raise ValueError("机器登记有并发冲突，已保留双方，停止执行")
            finally:
                witness.unlink(missing_ok=True)
        require(read(state, doc["instance"]) == doc, "状态回读不符，禁止重试操作")
    finally:
        tmp.unlink(missing_ok=True)


def nonempty(d, *fields):
    require(all(isinstance(d.get(k), str) and d[k].strip() for k in fields), "缺少有效字段 " + ",".join(fields))


def cursor(state, instance, thread):
    require(not (state / "cursors").is_symlink(), "游标目录异常")
    return state / "cursors" / (sha256((instance + ":" + thread).encode()).hexdigest() + ".json")


def inspect_actor(root, doc, d, seat, cfg, save=False):
    """Always rescan. A tip alone cannot prove the latest client task."""
    actor = doc["seats"][seat]
    thread = actor["thread"]
    require(d["thread"] == thread and actor["generation"] == d["generation"], "非在任代次")
    if "context" in d:
        require(not actor["temporary"], "临时岗位按原规则核实")
        role = "controller" if seat == "CTRL" else actor["role"]
        return continuation.inspect(root, doc, d, role, cfg)
    require(d.get("latest_verified") is True and d.get("tip") and d.get("files"), "须核对任务最新日志末端")
    prior = doc.get("contexts", {}).get(thread)
    if prior:
        # A full capacity report must not narrow a previously bound inventory.
        observed = continuation.inventory(prior["log_root"], thread)
        require(sorted(map(Path, d["files"])) == sorted(observed), "需覆盖已核实的完整会话范围")
        doc.setdefault("_inventories", []).append((prior["log_root"], thread, observed))
    policy = history_policy(doc, thread, d.get("policy", {}))
    policy.update(task=d.get("task"), temporary=actor["temporary"], expected_tip=d["tip"])
    if actor["temporary"] and policy.get("extension"):
        require(
            policy["extension"]["task"] == actor["task"]
            and policy["extension"].get("valid_now") is True
            and policy["extension"].get("approval"),
            "例外仅限有效期内的原任务",
        )
    role = "controller" if seat == "CTRL" else actor["role"]
    return scan(
        [Path(x) for x in d["files"]],
        root,
        thread,
        role,
        cfg,
        policy,
        cursor(root / ".commander", doc["instance"], thread),
        save,
    )


def remember(doc, thread, result):
    if result.get("context_binding"):
        doc.setdefault("contexts", {})[thread] = result["context_binding"]
    if result.get("history"):
        doc.setdefault("floors", {})[thread] = result["history"]
    if result.get("lock"):
        original = doc["locks"].get(thread)
        chosen = prior_lock(original, result["lock"])
        if original and original != chosen:
            doc.setdefault("lock_history", {}).setdefault(thread, []).append(original)
        doc["locks"][thread] = chosen


def eligible(root, doc, d, seat, cfg, inspected=None):
    actor = doc["seats"][seat]
    require(doc["enabled"] and actor["status"] == "active", "模式未启用或已停写")
    require(d.get("identity_verified") is True and d.get("authority_verified") is True, "身份或原始授权待核")
    require(actor["thread"] not in doc["locks"], "旧锁待接续")
    require(not actor["temporary"] or actor["task"] == d["task"], "增援不得跨任务")
    result = inspected or inspect_actor(root, doc, d, seat, cfg, doc.get("_save", False))
    remember(doc, actor["thread"], result)
    if "context" in d:
        continuation.local(d, actor, result)
        return actor
    action = result["action"]
    if d.get("action") == "accept":
        require(result.get("chain") == "verified_prefix" and result.get("window_chain") == "verified"
                and result.get("usage_verified") is True and result.get("count_status") == "exact"
                and not result.get("missing_usage") and not result.get("recovery_required")
                and d.get("tip") and result.get("tip") == d["tip"] and d.get("latest_verified") is True,
                action + " · 接收须核实全部用量归属、窗口恢复与最新末端")
    note = (
        d.get("action") == "memory"
        and d.get("handoff_only") is True
        and action in ("compact_pending", "plan_continuity", "current_only", "short_only", "small", "medium")
        and not result.get("recovery_required")
    )
    require(
        note or action in ("prefer", "medium", "small", "short_only", "continue", "snapshot"),
        action + " · " + (result.get("reason") or "核实恢复或接续"),
    )
    policy = d.get("policy", {})
    if not note and action in ("small", "short_only", "medium"):
        require(d.get("size") == "small" or (action == "medium" and d.get("size") == "medium"), "任务超出当前容量")
    if result["compactions"]:
        proof = policy["recovery"]
        require(
            proof.get("task") == d["task"]
            and proof.get("version") == d["version"]
            and proof.get("generation") == actor["generation"],
            "恢复依据与任务版本不符",
        )
        if d.get("action") in ("intent", "release"):
            require(proof.get("controller_review") is True, "放行前须复核恢复证据")
    estimate, reserve = policy.get("estimate"), policy.get("reserve")
    require(
        type(estimate) is int
        and estimate >= 0
        and type(reserve) is int
        and reserve > 0
        and (note or estimate + reserve < result["remaining"]),
        "须核实任务预算与交接预留",
    )
    return actor


def fresh(doc, thread, handoff_key=None):
    require(
        all(s["thread"] != thread for s in doc["seats"].values())
        and all(t["old"] != thread and t.get("receiver") != thread for t in doc["transfers"].values())
        and all(k == handoff_key or t.get("appointment", {}).get("receiver") != thread
                for k, t in doc["transfers"].items())
        and thread not in doc.get("retired", {}) and thread not in doc["locks"],
        "会话在任、已交出或已被指定",
    )


def seven(d):
    require(all(d.get("checks", {}).get(k) is True for k in QUESTIONS), "七项恢复未核实")
    nonempty(d, "task", "version", "evidence", "next_owner")


def transfer(doc, d, seat):
    """Only administrative receipts here. No new work or grant inheritance."""
    action, key = d["action"], d["handoff"]
    nonempty(d, "handoff", "thread", "generation", "approval")
    actor = doc["seats"][seat]
    if action == "stop":
        require(
            key not in doc["transfers"]
            and actor["status"] == "active"
            and actor["thread"] == d["thread"]
            and actor["generation"] == d["generation"],
            "原代次或交接号冲突",
        )
        nonempty(d, "reason", "task", "version", "evidence", "next_owner", "boundaries", "rollback")
        pending = sorted(k for k, v in doc["operations"].items() if v["state"] == "unknown")
        require(d["pending"] == pending and d.get("inflight_checked") is True, "在途事项未核实")
        actor["status"] = "stopped"
        doc["transfers"][key] = dict(
            seat=seat,
            old=actor["thread"],
            generation=actor["generation"],
            phase="stopped",
            **{
                k: d[k]
                for k in (
                    "task",
                    "version",
                    "approval",
                    "reason",
                    "evidence",
                    "next_owner",
                    "boundaries",
                    "pending",
                    "rollback",
                )
            },
        )
        return
    t = doc["transfers"][key]
    require(t["seat"] == seat and all(t[k] == d[k] for k in ("task", "version", "approval")), "交接范围变化")
    if action == "receive":
        require(t["phase"] == "stopped" and d.get("receiver_authorized") is True, "接收方尚未授权或已指定")
        seven(d)
        fresh(doc, d["thread"], key)
        if actor["role"] in ("REV", "QA"):
            require(
                d.get("independent") is True
                and isinstance(d.get("implementers"), list)
                and d["thread"] not in d["implementers"],
                "接收者不独立",
            )
        if t["pending"] or d.get("high_risk"):
            require(d.get("external_checked") is True, "外部状态需核查")
        used = [x["generation"] for x in doc["seats"].values()] + [
            x["new_generation"] for x in doc["transfers"].values() if "new_generation" in x
        ]
        number = max(int(g.split("-")[-1]) for g in used if g.startswith(actor["role"] + "-"))
        nxt = "%s-%03d" % (actor["role"], number + 1)
        require(
            d["generation"] == nxt and all(x.get("new_generation") != nxt for x in doc["transfers"].values()),
            "接收代次冲突",
        )
        t.update(receiver=d["thread"], new_generation=nxt, phase="received", receipt=d["evidence"])
    elif action == "yield":
        require(
            t["phase"] == "received"
            and t["old"] == d["thread"]
            and t["generation"] == d["generation"]
            and d.get("stopped") is True,
            "未确认原人停写或只读接收",
        )
        for grant in doc["grants"].values():
            if (
                grant["thread"] == t["old"]
                or grant.get("recipient_thread") == t["old"]
                or grant["controller"] == t["old"]
            ):
                grant["active"] = False
        actor["status"] = "released"
        t["phase"] = "released"
    else:
        require(t["receiver"] == d["thread"] and t["new_generation"] == d["generation"], "非指定接收人")
        if action == "take":
            require(t["phase"] == "released" and actor["status"] == "released", "原人未释放")
            actor.update(thread=t["receiver"], generation=t["new_generation"], status="confirming")
            t["phase"] = "confirming"
        else:
            require(
                action == "confirm"
                and t["phase"] == "confirming"
                and actor["thread"] == d["thread"]
                and actor["generation"] == d["generation"]
                and d.get("readback") is True,
                "接管回读不符",
            )
            seven(d)
            actor["status"] = "active"
            t["phase"] = "complete"


SCOPE = ("task", "environment", "version", "operation", "target")
LOCAL = ("dispatch", "accept", "recover", "write", "memory", "release", "sign")
EXTERNAL = ("commit", "merge", "push", "deploy", "migrate", "update_record", "external_verify")


def scope(d):
    nonempty(d, *SCOPE)
    return {k: d[k] for k in SCOPE}


def verify_reviewer(root, doc, d, cfg, reviewer, operator):
    proof = d.get("reviewer_proof", {})
    require("context" not in proof, "外部复核须原完整证据")
    seat = next((k for k, v in doc["seats"].items() if v["thread"] == reviewer), None)
    require(
        seat and seat != "CTRL" and reviewer != operator and proof.get("thread") == reviewer, "指定在任的独立复核人"
    )
    actor = eligible(root, doc, dict(proof, task=d["task"], version=d["version"], action="accept"), seat, cfg)
    entry = doc.get("candidates", {}).get(ledger.key(d))
    require(not entry or reviewer not in entry["base"]["implementers"], "实现人不能独立复核")
    return dict(thread=reviewer, generation=actor["generation"])


def require_free_generation(doc, role):
    # Pending stop already names the next generation. Do not let a second seat
    # or a new registration consume that number before receive records it.
    require(not any(t["phase"] == "stopped" and doc["seats"][t["seat"]]["role"] == role
                    for t in doc["transfers"].values()), "同岗已有未接收代次，先完成接收登记")


def role_switch(root, doc, d, cfg, seat):
    """Validate the actual indexes and the designated role at EVERY stage."""
    action, key = d["action"], d["handoff"]
    actor = doc["seats"][seat]
    require(not any(t["seat"] == "CTRL" and t["phase"] != "complete"
                    for t in doc["transfers"].values()), "主控正在交接，暂停其他正式移交")
    ledger.verify_indexes(root, d, cfg)
    proof = d["receiver"]
    nonempty(proof, "thread", "generation")
    who, generation = proof["thread"], proof["generation"]
    if action == "stop":
        require_free_generation(doc, actor["role"])
        require(who == d["next_owner"], "非指定接收人")
        # Prove the immediately following receive, without mutating the real seat.
        trial = deepcopy(doc)
        transfer(trial, d, seat)
        transfer(trial, dict(d, action="receive", thread=who, generation=generation), seat)
    else:
        t = doc["transfers"][key]
        require(t["seat"] == seat and who == t["next_owner"]
                and d.get("next_owner", who) == who
                and (not t.get("appointment") or
                     t["appointment"] == dict(receiver=who, new_generation=generation)),
                "接收人或代次变化")
        if action == "receive":
            require((who, generation) == (d["thread"], d["generation"]), "接收人身份不符")
        else:
            require((who, generation) == (t["receiver"], t["new_generation"]), "缺少指定接收方材料")
    counted = "context" in proof
    if counted:
        require(not actor["temporary"] and not d.get("high_risk"), "仅常驻普通本地接续")
        require(d.get("inflight_checked") is True and d.get("receiver_authorized") is True, "在途或任命待核")
        seven(d)
        nonempty(d["references"], *QUESTIONS)
        handoff.quiet(root, doc, d)
        origin = d["origin"]
        prior = actor if action == "stop" else dict(thread=t["old"], generation=t["generation"])
        require(origin["thread"] == prior["thread"] and origin["generation"] == prior["generation"],
                "原岗身份或代次变化")
        seen = continuation.inspect(root, doc, origin, actor["role"], cfg)
        remember(doc, origin["thread"], seen)
        if action != "stop":
            require(all(d[k] == t[k] for k in ("boundaries", "rollback", "next_owner"))
                    and t.get("counted") and t["policy_digest"] == fingerprint(cfg)
                    and t["index_digest"] == fingerprint(d["index"]), "交接模式、指针或策略变化")
        doc.setdefault("_inventories", [])
    elif action != "stop":
        require(not t.get("counted"), "同一交接须保持原核验方式")
    shadow = dict(doc, seats=dict(doc["seats"]), _save=False)
    shadow["seats"][seat] = dict(actor, thread=who, generation=generation, status="active")
    shadow["floors"] = doc.setdefault("floors", {})
    eligible(root, shadow, dict(proof, task=d["task"], version=d["version"], action="accept"), seat, cfg)
    if actor["role"] in ("QA", "REV"):
        entry = doc.get("candidates", {}).get(ledger.key(d))
        if entry:
            require(who not in entry["base"]["implementers"], "实现者不可接任")
    old = actor["thread"] if action == "stop" else t["old"]
    require(not any(x["thread"] == old and x["state"] == "active"
                    for name in ("writes", "jobs") for x in doc.get(name, {}).values()),
            "原代在途任务未安全结清")
    pending = sorted(k for k, v in doc["operations"].items() if v["state"] == "unknown")
    require(pending == d.get("pending", []) and (not pending or d.get("external_checked") is True),
            "重新核实在途操作")
    transfer(doc, d, seat)
    if action == "stop":
        doc["transfers"][key]["appointment"] = dict(receiver=who, new_generation=generation)
        if counted:
            doc["transfers"][key].update(counted=True, policy_digest=fingerprint(cfg),
                                          index_digest=fingerprint(d["index"]))
    return {"phase": doc["transfers"][key]["phase"]}


def transition(root, doc, d, cfg, apply):
    action = d["action"]
    nonempty(d, "approval")
    require(d.get("authorized") is True and d.get("identity_verified") is True, "缺少授权或身份")
    if action == "upgrade_registry":
        require(
            doc["schema"] == 1
            and d.get("history_verified") is True
            and d.get("user_request") is True
            and d.get("authority_verified") is True,
            "旧登记升级须显式核实",
        )
        idle(root)
        nonempty(d, "evidence")
        doc["legacy_digest"] = fingerprint({k: v for k, v in doc.items() if k != "_save"})
        doc["schema"] = 2
        return {"schema": 2, "old_signatures_reusable": False, "legacy_digest": doc["legacy_digest"]}
    require(doc["schema"] == 2, "旧登记只读，先核对并显式迁移")
    if action == "mode":
        require(type(d["enabled"]) is bool and d.get("user_request") is True, "启停须本人指令")
        doc["enabled"] = d["enabled"]
        doc["persistent"] = d["enabled"] and cfg.get("persistent_mode", False) is True
        if not d["enabled"]:
            for row in doc["grants"].values():
                row["active"] = False
        return {}
    if action == "close":
        require(
            d.get("authority_verified") is True and d["seat"] == "CTRL" and d.get("accepted") is True,
            "仅已验收任务收尾",
        )
        eligible(root, doc, d, "CTRL", cfg)
        ledger.close(root, doc, d, cfg)
        for row in doc["grants"].values():
            if not doc.get("persistent") or row["scope"]["task"] == d["task"]:
                row["active"] = False
        if not doc.get("persistent"):
            doc["enabled"] = False
        return {}
    seat = d["seat"]
    nonempty(d, "thread", "seat", "generation")
    if action == "register":
        role = d["role"]
        require_free_generation(doc, role)
        temporary = d.get("temporary", False)
        require(
            type(temporary) is bool
            and role in ROLES
            and doc["enabled"]
            and seat not in doc["seats"]
            and (seat == role if not temporary else role != "CTRL" and seat.startswith(role + ":")),
            "岗位或模式不符",
        )
        require(
            d["history_verified"] is True
            and d.get("authority_verified") is True
            and type(d["number"]) is int
            and d["number"] > 0
            and d["generation"] == "%s-%03d" % (role, d["number"])
            and not any(x["generation"] == d["generation"] for x in doc["seats"].values())
            and not any(
                x["new_generation"] == d["generation"]
                for x in doc["transfers"].values()
                if "new_generation" in x
            ),
            "核对旧登记、代次、授权和历史锁",
        )
        require(type(d.get("locked")) is bool, "原锁未知")
        fresh(doc, d["thread"])
        if temporary:
            nonempty(d, "task")
        require(
            all(
                d["number"] > int(a["generation"].split("-")[-1])
                for a in doc["seats"].values()
                if a["role"] == role
            ),
            "代次须递增",
        )
        doc["seats"][seat] = dict(
            role=role,
            thread=d["thread"],
            generation=d["generation"],
            status="active",
            temporary=temporary,
            task=d.get("task"),
        )
        if d["locked"]:
            doc["locks"][d["thread"]] = dict(reason="historical", evidence=d["approval"])
        return {}
    require(d.get("authority_verified") is True, "缺原始批准依据")
    owner = doc["seats"][seat]
    require(not owner["temporary"] or owner["task"] == d["task"], "增援不得跨任务")
    if action == "replace_exhausted":
        return handoff.replace_exhausted(root, doc, d, cfg, apply)
    if action == "reassign_receiver":
        return handoff.reassign(root, doc, d, cfg, apply)
    if action in ("stop", "receive", "yield", "take", "confirm"):
        require(doc.get("latest", {}).get(d["task"], d["version"]) == d["version"], "交接版本不是当前登记版本")
        require(doc["enabled"], "未启用")
        if seat == "CTRL":
            if action == "stop" and not apply and not d.get("receiver"):
                transfer(doc, d, seat)
                return dict(phase="stopped", ready=False, preview_only=True)
            report = handoff.check(root, doc, d, cfg, formal=apply)
            require(report["ready"], "交接预检未通过 " + " / ".join(x["reason"] for x in report["blockers"]))
            require(report["execution_ready"] and (action != "stop" or report["formal_stop_ready"]),
                    "当前执行人或正式停写条件不满足")
            require(report["next_action"] == action, "交接阶段不符")
            transfer(doc, d, seat)
            tx = doc["transfers"][d["handoff"]]
            tx["appointment"] = report["appointment"]
            if "context" in d["receiver"]:
                tx["counted"] = True
            tx["index_digest"] = report["indexes"]["digest"]
            tx["policy_digest"] = fingerprint(cfg)
            tx.setdefault("references", {})[action] = d["references"]
            return dict(phase=tx["phase"], ready=True)
        return role_switch(root, doc, d, cfg, seat)
    if action == "reassign_review":
        row = doc["operations"][d["key"]]
        require(
            seat == "CTRL"
            and row["state"] == "done"
            and "review" not in row
            and row["scope"] == scope(d)
            and d["attempt_id"] == row["attempt_id"]
            and d.get("review_authorized") is True
            and d["approval"] != doc["grants"][row["grant"]]["approval"],
            "仅重新授权当前未复核的已执行操作",
        )
        nonempty(d, "reason", "reviewer")
        eligible(root, doc, d, seat, cfg)
        replacement = verify_reviewer(root, doc, d, cfg, d["reviewer"], row["actor"])
        require(replacement != row["reviewer"], "复核人未变")
        row.setdefault("assignments", []).append(
            dict(previous=row["reviewer"], reason=d["reason"], approval=d["approval"])
        )
        row["reviewer"] = replacement
        return dict(review_pending=True)
    if action == "review_operation":
        row = doc["operations"][d["key"]]
        require(
            row["state"] == "done" and scope(d) == row["scope"] and d.get("verified_readback") is True,
            "外部操作结果未核实",
        )
        nonempty(d, "evidence")
        require(
            row["actor"] != d["thread"]
            and row["reviewer"] == dict(thread=d["thread"], generation=d["generation"]),
            "不能自签或越权签收",
        )
        eligible(root, doc, d, seat, cfg)
        require(
            "review" not in row
            and row.get("attempt_id") == d.get("attempt_id")
            and d["evidence"] not in doc.get("readbacks", {}),
            "已有签收、缺少独立证据或尝试不符",
        )
        doc.setdefault("readbacks", {})[d["evidence"]] = row["attempt_id"]
        row["review"] = dict(thread=d["thread"], evidence=d["evidence"])
        return {"reviewed": True}
    if action == "reconcile":
        row = doc["operations"][d["key"]]
        require(
            row["scope"] == scope(d)
            and row["state"] == "unknown"
            and d["result"] in ("done", "not_applied")
            and d.get("verified_readback") is True,
            "先查外部状态",
        )
        nonempty(d, "evidence")
        require(
            doc["seats"][seat]["thread"] == d["thread"]
            and doc["seats"][seat]["generation"] == d["generation"]
            and doc["seats"][seat]["status"] == "active",
            "旧代不得改写回执",
        )
        require(
            d["thread"] in (row["actor"], doc["seats"]["CTRL"]["thread"])
            or d.get("reconciliation_authorized") is True,
            "未获核查本操作的权限",
        )
        ledger.readback(doc, d, row)
        row.update(state=d["result"], evidence=d["evidence"])
        return {"state": row["state"]}
    if action == "finish":
        actor = doc["seats"][seat]
        require(
            actor["thread"] == d["thread"]
            and actor["generation"] == d["generation"]
            and actor["status"] in ("active", "stopped"),
            "旧代不得确认",
        )
        continuation.verify_finish(root, doc, d)
        return ledger.finish(doc, d)
    if action == "revoke" and "withdrawal_approval" in d:
        # Subtraction only. No authority to finish work or erase an existing lock.
        nonempty(d, "withdrawal_approval", "evidence")
        g = doc["grants"][d["grant"]]
        require(seat == "CTRL" and owner["thread"] == d["thread"] == g["controller"]
                and owner["generation"] == d["generation"] == g["count_basis"]["CTRL"][1]
                and owner["status"] == "active" and doc["enabled"] and g["scope"] == scope(d)
                and g["active"] and g["approval"] == d["approval"] != d["withdrawal_approval"]
                and d.get("user_request") is True and d.get("unused_verified") is True
                and g["scope"]["operation"] in LOCAL and g["scope"]["environment"] == "local"
                and d["grant"] not in doc.get("writes", {})
                and not any(r["state"] == "unknown" for r in doc["operations"].values()),
                "仅原在任主控可按独立批准撤回同范围未消费的本地许可")
        observed = continuation.inspect(root, doc, d, "controller", cfg)
        require(observed["compactions"] >= observed["cap"], "未到限请按原路径撤销")
        remember(doc, d["thread"], observed)
        g.update(active=False, withdrawal=dict(approval=d["withdrawal_approval"], evidence=d["evidence"]))
        return dict(eligible=False, withdrawn=True)
    actor = eligible(root, doc, d, seat, cfg)
    if action == "feedback":
        from work import record_feedback

        return record_feedback(doc, d, cfg)
    nonempty(d, "task", "version")
    require(ledger.key(d) not in doc.get("closed", {}), "该任务版本已收尾")
    if action == "freeze":
        require(seat == "CTRL", "仅主控冻结范围")
        return ledger.freeze(doc, d)
    fields = scope(d)
    nonempty(d, "grant")
    grants = doc["grants"]
    if action == "grant":
        require(seat == "CTRL" and d["grant"] not in grants, "仅在任主控登记新授权")
        target = doc["seats"][d["to"]]
        require(target["status"] == "active" and target["thread"] not in doc["locks"], "目标已停接")
        if d["to"] != seat:
            target_proof = dict(
                d["recipient"],
                task=d["task"],
                version=d["version"],
                action="memory" if d["operation"] == "memory" else "accept",
                handoff_only=d.get("handoff_only") is True,
            )
            eligible(root, doc, target_proof, d["to"], cfg)
        require(d["operation"] in LOCAL + EXTERNAL, "未知动作")
        require(d["operation"] in EXTERNAL or d["environment"] == "local", "本地任务不能延伸到外部")
        extra = {}
        if d["operation"] == "memory":
            extra["handoff_only"] = d.get("handoff_only") is True
        if d["operation"] == "write":
            ledger.check_write(root, doc, d, cfg, target)
            extra["administrative"] = d.get("administrative") is True
        if d["operation"] in ("dispatch", "release"):
            require(d["to"] == "CTRL", "仅主控调度")
        if d["operation"] == "dispatch":
            receiver = doc["seats"][d["target"]]
            nonempty(d, "unit")
            eligible(
                root,
                doc,
                dict(d["recipient"], task=d["task"], version=d["version"], action="accept"),
                d["target"],
                cfg,
            )
            extra.update(
                recipient_thread=receiver["thread"],
                recipient_generation=receiver["generation"],
                unit=d["unit"],
            )
        if d["operation"] in EXTERNAL:
            require(d.get("external_approval") is True, "缺少单项外部授权")
            nonempty(d, "reviewer", "rollback", "stop_condition")
            require(d["reviewer"] != target["thread"], "操作人不能复核本人")
            if target["role"] != "OPS":
                require(
                    target["role"] == "CTRL"
                    or (d["operation"] == "update_record" and target["role"] in ("QA", "PM"))
                    or (d["operation"] == "external_verify" and target["role"] == "QA"),
                    "未授予该岗位执行职责",
                )
            if target["role"] == "CTRL":
                nonempty(d, "exception", "minimal_step", "review_gap")
            extra.update(ledger.external_grant(doc, d, fields))
            extra["retry_of"] = d.get("retry_of")
        if d["operation"] == "memory":
            require(doc.setdefault("latest", {}).get(d["task"], d["version"]) == d["version"], "记忆任务版本过时")
            doc["latest"].setdefault(d["task"], d["version"])
        else:
            latest = doc.setdefault("latest", {}).get(d["task"])
            require(
                latest in (None, d["version"])
                or (
                    ledger.key(d) not in doc.get("candidates", {})
                    and not any(
                        x["state"] == "active" and x["task"] == d["task"]
                        for name in ("writes", "jobs")
                        for x in doc.get(name, {}).values()
                    )
                    and all(not g["active"] or g["scope"]["task"] != d["task"] for g in grants.values())
                ),
                "已有其他活动版本",
            )
            doc["latest"][d["task"]] = d["version"]
        extra.update(continuation.grant_terms(root, doc, d))
        grants[d["grant"]] = dict(
            **extra,
            scope=fields,
            thread=target["thread"],
            generation=target["generation"],
            controller=actor["thread"],
            approval=d["approval"],
            active=True,
            release={
                k: d.get(k)
                for k in ("reviewer", "rollback", "stop_condition", "exception", "minimal_step", "review_gap")
            },
        )
        return {}
    grant = grants[d["grant"]]
    if action == "revoke":
        require(seat == "CTRL" and grant["scope"] == fields, "无权撤回")
        grant["active"] = False
        return {}
    require(
        grant["scope"] == fields
        and grant["thread"] == actor["thread"]
        and grant["active"]
        and grant["generation"] == actor["generation"]
        and grant["approval"] == d["approval"],
        "授权范围、人员或代次不符",
    )
    require(
        action == "intent" and d["operation"] in EXTERNAL or action in LOCAL and action == d["operation"],
        "动作不可代用",
    )
    require(doc.get("latest", {}).get(d["task"]) == d["version"], "非当前任务版本")
    continuation.validate_use(root, doc, d, grant, cfg)
    if action in ("write", "accept"):
        ctrl = doc["seats"]["CTRL"]
        require(
            ctrl["status"] == "active"
            and grant["controller"] == ctrl["thread"]
            and ctrl["thread"] not in doc["locks"],
            "主控已停接，暂停新操作",
        )
    if action == "accept":
        job = doc.get("jobs", {}).get(d.get("job"))
        require(
            job
            and ledger.same_version(job, d)
            and job["unit"] == d["target"]
            and job["state"] == "active"
            and job["generation"] == actor["generation"]
            and job["thread"] == actor["thread"]
            and not job.get("accepted"),
            "缺少当前代次的有效派单或已经接单",
        )
        if actor["role"] == "QA":
            entry = ledger.candidate(doc, d)
            require(
                not entry.get("invalid")
                and ledger.matches_test(entry["base"]["tests"][job["unit"]], d.get("test", {})),
                "接单前重新核实构建",
            )
        job["accepted"] = d["grant"]
    if action == "sign":
        result = ledger.sign(doc, d, actor)
        grant["active"] = False
        return result
    if action == "intent":
        require(d.get("release_verified") is True, "缺少独立发布清单或放行核实")
        ctrl = dict(d["controller"], task=d["task"], version=d["version"], action="release")
        require(eligible(root, doc, ctrl, "CTRL", cfg)["thread"] == grant["controller"], "主控已更换，重新核实放行")
        reviewer = verify_reviewer(root, doc, d, cfg, grant["release"]["reviewer"], d["thread"])
        result = ledger.intent(doc, d, fields, grant)
        doc["operations"][result["key"]]["reviewer"] = reviewer
        return result
    if action in ("dispatch", "release"):
        require(seat == "CTRL", "主控职责")
    if action == "dispatch":
        recipient = dict(d["recipient"], task=d["task"], version=d["version"], action="accept")
        receiver = eligible(root, doc, recipient, d["target"], cfg)
        require(
            receiver["thread"] == grant["recipient_thread"]
            and receiver["generation"] == grant["recipient_generation"]
            and grant["unit"] == d.get("unit"),
            "派单接收代次或工作项已变",
        )
        if "count_basis" in grant:
            require(continuation.generation_basis(doc, d["target"]) == grant["count_basis"][d["target"]],
                    "派单后接收人已压缩或换代")
        result = ledger.dispatch(doc, d, receiver)
        grant["active"] = False
        return result
    if action == "write":
        ledger.check_write(root, doc, dict(d, administrative=grant["administrative"]), cfg, actor)
        grant["active"] = False
        doc.setdefault("writes", {})[d["grant"]] = dict(
            fields, state="active", thread=d["thread"], role=actor["role"],
            **({"change": grant["change"]} if "change" in grant else {})
        )
        if seat != "CTRL":
            for entry in doc.get("candidates", {}).values():
                entry["invalid"] = True
        return dict(eligible=True, write=d["grant"])
    if action == "memory":
        require(not grant.get("handoff_only") or d.get("handoff_only") is True, "交接专用授权不能扩大")
        require(actor["role"] == d["role"] and actor["temporary"] == d["temporary"], "记忆身份不符")
        result = memory(root / ".commander", doc["instance"], d, False)
        require(result["file"] == d["target"], "超出记忆目录")
        require(d.get("owner_verified") is True and d["previous"] == result["previous"], "记忆版本不符")
        grant["active"] = False
        return result
    grant["active"] = False
    return {"eligible": True}


def execute(root, instance, d, apply=False):
    state = root / ".commander"
    require(d["root"] == str(root) and d["instance"] == instance, "实例不符")

    def run():
        require(
            status(root, d["action"]) == "ready"
            and json.loads((state / "identity.json").read_bytes())["instance"] == instance,
            "实例已变化",
        )
        cfg = settings(state / "settings.json")
        doc = read(state, instance)
        if d["action"] == "status":
            require(not apply, "状态只读")
            return dict(
                {k: v for k, v in doc.items() if k != "history"},
                memory_pending=(state / "memory-pending.json").exists(),
                index_pending=pointer_tx.pending(state),
                index_receipts=[{k: r[k] for k in ("transaction", "request", "maintenance_approval", "thread",
                                                      "executor", "action", "overlimit_approval") if k in r}
                                for r in doc["history"] if r.get("action") in
                                ("repair_indexes", "maintain_memory_index", "bootstrap_indexes")],
            )
        if d["action"] == "preflight":
            require(not apply, "预检只读")
            if d.get("seat") == "CTRL":
                return handoff.check(root, doc, d, cfg)
            phase = doc["transfers"].get(d["handoff"], {}).get("phase", "active")
            step = handoff.NEXT[phase]
            report = dict(phase=phase, revision=doc["revision"], next_action=step, applied=False,
                          ready=False, execution_ready=False, formal_stop_ready=False, resume=None, blockers=[])
            if step:
                try:
                    require(d["revision"] == doc["revision"] and not pointer_tx.pending(state)
                            and not (state / "memory-pending.json").exists(), "修订或事务待核")
                    transition(root, deepcopy(doc), dict(d, action=step), cfg, False)
                    report.update(ready=True, execution_ready=True, resume=step, formal_stop_ready=step == "stop")
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                    report["blockers"].append(dict(stage=step, reason=str(exc)))
            return report
        if d["action"] == "bootstrap_indexes":
            from bootstrap import execute as bootstrap
            return bootstrap(root, doc, d, cfg, apply)
        if d["action"] in ("repair_indexes", "maintain_memory_index"):
            return pointer_tx.repair(root, doc, d, cfg, apply)
        require(not pointer_tx.pending(state), "索引事务未完成，先核实原操作与批准")
        if d["action"] == "repair_memory":
            return repair_memory(state, doc, d, apply)
        require(
            not (state / "memory-pending.json").exists() and not (state / "memory-pending.json").is_symlink(),
            "记忆事务未完成，先预览 repair_memory",
        )
        nonempty(d, "request")
        signature = fingerprint({k: v for k, v in d.items() if k != "revision"})
        step = (
            fingerprint({k: v for k, v in d.items() if k not in ("revision", "request")})
            if d["action"] in ("stop", "receive", "yield", "take", "confirm") and d.get("handoff")
            else None
        )
        for row in doc["history"]:
            if step and row.get("step") == step:
                return dict(
                    replay=True,
                    revision=doc["revision"],
                    eligible=False,
                    phase=doc["transfers"][d["handoff"]]["phase"],
                )
            if d["request"] == row["request"]:
                require(row["digest"] == signature, "请求号冲突")
                return dict(
                    replay=True,
                    revision=doc["revision"],
                    eligible=False,
                    phase=doc["transfers"].get(d.get("handoff"), {}).get("phase"),
                )
        require(type(d["revision"]) is int and d["revision"] == doc["revision"], "登记版本已变，重新回读")
        original = deepcopy(doc)
        doc["_save"] = apply
        try:
            result = transition(root, doc, d, cfg, apply)
            continuation.recheck(doc)
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            facts = ("locks", "floors", "lock_history", "contexts")
            if apply and any(original.get(k) != doc.get(k) for k in facts):
                original.update({k: doc[k] for k in facts if k in doc})
                persist(state, original)
            raise
        doc.pop("_save")
        if apply:
            doc["history"].append(
                dict(
                    request=d["request"],
                    digest=signature,
                    step=step,
                    action=d["action"],
                    approval=d["approval"],
                    thread=d.get("thread"),
                    task=d.get("task"),
                )
            )
            if d["action"] == "memory":
                journal_memory(state, original, doc, d, result)
            else:
                persist(state, doc)
        return dict(result, applied=apply, revision=doc["revision"], external_executed=False)

    if not apply:
        return run()
    with exclusive(root):
        require(not list(root.glob(".commander-stage-*")), "安装中断，禁止业务写入")
        return run()


def journal_memory(state, original, updated, request, result):
    """Commit only if both the previous content and registry are still the expected ones."""
    path = state / "memory-pending.json"
    tx = dict(
        instance=original["instance"],
        before=fingerprint(original),
        updated=updated,
        file=result["file"],
        previous=result["previous"],
        expected=result["expected"],
        backup="memory/." + uuid.uuid4().hex + ".previous",
    )
    with NamedTemporaryFile(dir=state, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(json.dumps({"tx": tx, "digest": fingerprint(tx)}).encode())
            f.flush()
            os.fsync(f.fileno())
            os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    backup = state / tx["backup"]
    memory(state, original["instance"], request, True, journal_backup=backup)
    persist(state, updated)
    target = state / result["file"]
    require(
        target.resolve() == target and sha256(target.read_bytes()).hexdigest() == result["expected"],
        "登记后记忆有并发修改，保留事务",
    )
    retire_backup(backup, tx)
    path.unlink()


def retire_backup(backup, tx):
    require(not backup.is_symlink(), "记忆备份路径异常")
    if backup.exists():
        require(sha256(backup.read_bytes()).hexdigest() == tx["previous"], "记忆备份出现改动，保留现场")
        backup.unlink()


def repair_memory(state, doc, d, apply):
    path = state / "memory-pending.json"
    require(not path.is_symlink() and path.is_file(), "没有可信的待恢复事务")
    data = json.loads(path.read_bytes())
    tx = data["tx"]
    require(fingerprint(tx) == data["digest"] and tx["instance"] == doc["instance"], "记忆事务不符")
    rel = ledger.path(tx["file"])
    target = state / rel
    require(rel.parts[0] == "memory" and len(rel.parts) == 2 and target.resolve() == target, "记忆路径异常")
    backup = state / ledger.path(tx["backup"])
    require(
        backup.parent == target.parent
        and backup.name.startswith(".")
        and backup.name.endswith(".previous")
        and backup.resolve() == backup,
        "备份路径异常",
    )
    if backup.exists():
        require(sha256(backup.read_bytes()).hexdigest() == tx["previous"], "记忆备份出现改动，保留现场")
    current = sha256(target.read_bytes()).hexdigest() if target.is_file() else None
    proposed = tx["updated"]
    committed = doc == dict(proposed, revision=proposed["revision"] + 1)
    require(committed or fingerprint(doc) == tx["before"], "控制登记已变化，保留双方待核")
    if not target.exists() and backup.is_file() and not committed:
        action = "restore"
    elif current == tx["expected"]:
        action = "verified" if committed else "complete"
    else:
        require(
            not committed and current == tx["previous"] and not (current is None and target.exists()),
            "记忆出现第三方改动，保留双方待核",
        )
        action = "aborted"
    if apply:
        require(
            d.get("authorized") is True
            and d.get("identity_verified") is True
            and d.get("authority_verified") is True
            and d.get("revision") == doc["revision"]
            and d.get("transaction") == data["digest"]
            and d.get("approval"),
            "核对原始批准和恢复预览",
        )
        if action == "restore":
            os.link(backup, target)
            current = tx["previous"]
        elif action == "complete":
            persist(state, proposed)
        require(
            target.resolve() == target
            and (sha256(target.read_bytes()).hexdigest() if target.exists() else None) == current,
            "恢复期间记忆有并发修改，保留事务",
        )
        retire_backup(backup, tx)
        path.unlink()
    return dict(applied=apply, resolution=action, transaction=data["digest"], file=tx["file"])
