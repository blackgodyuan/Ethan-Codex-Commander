"""Local continuity from completed transitions. Never invent a capacity reading."""
from hashlib import sha256
from pathlib import Path
import re

from chain import identity, DESKTOP_PROFILE
from workspace import require

LOCAL = {"accept", "dispatch", "write", "sign", "memory", "freeze", "close", "grant",
         "revoke", "maintain_memory_index", "feedback"}


def inventory(folder, thread):
    """Only the named session under an explicitly approved flat or YYYY/MM/DD root."""
    base = Path(folder)
    require(base.is_absolute() and base.parent != base and base.is_dir() and base.resolve() == base
            and re.fullmatch(r"[a-f0-9-]{36}", thread), "须核对完整会话根目录和真实线程")
    require(not re.search(r"/\d{4}(?:/\d{2}){0,2}$", str(base)), "请授权完整日志根，禁止仅核对某年、月或日")
    paths = {}
    dirs = [base]
    for width in (4, 2, 2, 0):
        following = []
        for parent in dirs:
            for path in parent.iterdir():
                if width and len(path.name) == width and path.name.isdigit():
                    require(not path.is_symlink() and path.is_dir(), "分页日期目录异常")
                    following.append(path)
                if thread in path.name and path.name.startswith("rollout-"):
                    require(parent == base or not width, "分页层级不明")
                    require(path.name.endswith((".jsonl", ".jsonl.zst")), "分页文件未就绪")
                    paths[path] = identity(path)
        dirs = following
    require(paths, "授权范围内没有匹配的原始会话")
    return paths


def observe(state, event, replay, limit):
    kind, p = event["type"], event["payload"]
    tag = p.get("type") if kind == "event_msg" else kind
    if kind == "event_msg" and tag == "token_count":
        from runtime import usage
        try:
            state["high"] = usage(p["info"]) >= limit
        except (KeyError, ValueError, TypeError, AttributeError):
            state.pop("high", None)
        return
    if kind == "compacted":
        state.pop("high", None)
        state["pending"] = p.get("status") in ("requested", "pending")
        return
    if kind == "event_msg" and tag in ("turn_context", "token_usage_record"):
        return
    if tag not in ("task_started", "turn_context", "token_usage_record", "task_complete",
                   "turn_aborted", "task_aborted", "turn_cancelled"):
        if p.get("turn_id") and p["turn_id"] != state.get("turn_id"):
            state["phase"] = "unknown"
        return
    if kind == "token_usage_record" and replay:
        return
    turn = p.get("turn_id")
    if not isinstance(turn, str) or not turn.strip():
        state["phase"] = "unknown"
        return
    if tag in ("task_started", "turn_context", "token_usage_record"):
        state.update(turn_id=turn, phase="active")
    elif tag == "task_complete" and state.get("turn_id") == turn and state.get("phase") == "active":
        state["phase"] = "complete"
    else:
        state["phase"] = "unknown"


def policy_key(cfg, role):
    from runtime import LIMITS
    return [cfg["handoff_percent"], cfg["controller_compactions"] if role == "controller"
            else cfg.get("role_compactions", {}).get(role, LIMITS[role])]


def measure(root, doc, thread, role, cfg, policy, context, files=None, verify=False):
    from control import cursor
    from runtime import fingerprint, history_policy, scan
    require(isinstance(context, dict) and set(context) <= {"log_root", "turn_id", "phase", "anchor"}
            and context.get("phase") in ("active", "complete")
            and isinstance(context.get("turn_id"), str) and context["turn_id"].strip(),
            "须独立核实当前轮次和活动状态")
    require(role != "branch" and policy.get("temporary", False) is False and not policy.get("extension"),
            "临时、增援或身份不明仍按原策略")
    folder = context["log_root"]
    before = inventory(folder, thread)
    if files is not None:
        require(isinstance(files, list) and sorted(map(Path, files)) == sorted(before),
                "原始分段清单不完整或有多余文件")
    binding = dict(log_root=folder, role=role, limits=policy_key(cfg, role))
    prior = doc.get("contexts", {}).get(thread)
    require(not prior or prior == binding, "已登记会话目录、身份或历史额度不一致")
    facts = history_policy(doc, thread, policy)
    out = scan(sorted(before), root, thread, role, cfg, facts, cursor(root/".commander", doc["instance"], thread),
               counted=True)
    require(out.get("profile") == DESKTOP_PROFILE and out.get("chain") == "verified_prefix"
            and out.get("count_status") == "exact", out.get("reason") or "不支持该会话结构")
    require(before == inventory(folder, thread), "核验期间日志集合或文件已变化")
    activity = out.pop("activity")
    require(not activity.get("pending") and all(activity.get(k) == context[k] for k in ("turn_id", "phase")),
            "最新轮次或活动状态不匹配，检查跨日续段及未完成压缩")
    proof = {k: context[k] for k in ("log_root", "turn_id", "phase")}
    proof["anchor"] = fingerprint(["count-v1", doc["instance"], str(root), thread, binding, proof,
                                   out["file_prefix"], sorted((str(p), v) for p, v in before.items())])
    require(not verify or proof == context, "会话已变化，请重新读取当前轮次和完整清单")
    out.update(context=proof, context_binding=binding, count_action=(
        "handoff_only" if out["lock"] or out["compactions"] >= out["cap"]
        else "verify_recovery" if out["recovery_required"] else "check_local_authority"))
    if out["usage_verified"]:
        out["capacity_advice"] = "warning" if out["percent"] >= 70 else "observed"
    else:
        out["capacity_advice"] = "unverified_high" if activity.get("high") else "unknown"
    if not out["usage_verified"] or out.get("missing_usage"):
        out["remedy"] = "保留用量缺口。按实证次数、恢复状态和授权单独核实可恢复本地步骤"
    if verify:
        doc.setdefault("_inventories", []).append((folder, thread, before))
    return out


def recheck(doc):
    for folder, thread, seen in doc.pop("_inventories", []):
        require(seen == inventory(folder, thread), "操作期间日志集合变化，重新核对")


def inspect(root, doc, person, role, cfg):
    require(all(person.get(k) is True for k in ("latest_verified", "identity_verified", "authority_verified")),
            "缺身份、批准或最新性依据")
    policy = person.get("policy", {})
    require(policy.get("history_verified") is True and not person.get("tip"),
            "须核实历史策略、旧锁和会话，不能混用容量末端")
    return measure(root, doc, person["thread"], role, cfg, policy, person["context"], person.get("files"), True)


def local(d, actor, result):
    require(not actor["temporary"] and not d.get("high_risk") and d["action"] in LOCAL
            and d.get("environment", "local") == "local", "仅限可恢复的本地任务")
    if d["action"] == "grant":
        require(d["operation"] in ("accept", "dispatch", "memory", "sign", "write"), "外部和放行须原完整证据")
    p = d.get("policy", {})
    require(p.get("can_compact") is True and not p.get("memory_failed") and not result.get("lock")
            and result.get("count_action") == "check_local_authority",
            "核对压缩路径、历史锁、次数上限和七项恢复")
    if result["compactions"]:
        rec = p["recovery"]
        require(rec.get("risk") == "normal" and rec["task"] == d["task"]
                and rec["generation"] == actor["generation"] and rec["version"] == d["version"],
                "压缩恢复必须绑定原任务、版本和代次")
    require(len(result["history"]["windows"]) not in result["snapshots"],
            "已核实达到本窗交接线，请先保存进度")


def file_state(root, target):
    from ledger import path
    dest = root / path(target)
    require(dest.resolve() == dest and not dest.is_symlink(), "写入路径变化")
    if not dest.exists():
        return "absent"
    stamp = identity(dest)
    require(dest.stat().st_nlink == 1, "不支持多硬链接目标")
    digest = sha256()
    with dest.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            digest.update(block)
    require(identity(dest) == stamp and dest.resolve() == dest, "回读期间目标变化")
    return digest.hexdigest()


def before_write(root, target, change):
    require(isinstance(change, dict) and set(change) == {"before", "after"}
            and change["before"] == file_state(root, target)
            and re.fullmatch("[0-9a-f]{64}", change["after"]) and change["after"] != change["before"],
            "须先在独立位置准备单文件结果，核对变更前及预期 SHA-256")
    return change


def generation_basis(doc, seat):
    actor = doc["seats"][seat]
    thread = actor["thread"]
    require(actor["status"] == "active" and thread not in doc["locks"] and not actor["temporary"],
            "授权中的在任身份或锁已变化")
    return [thread, actor["generation"], doc["floors"][thread]["windows"]]


def grant_terms(root, doc, d):
    receiver = d["target"] if d["operation"] == "dispatch" else d["to"]
    counted = "context" in d
    supplied = d.get("recipient") or {}
    if receiver != "CTRL":
        require(counted == ("context" in supplied), "主控和受派方须使用同一核验方式")
    if not counted:
        return {}
    extra = dict(count_basis={k: generation_basis(doc, k) for k in ("CTRL", receiver)})
    if d["operation"] == "write":
        extra["change"] = before_write(root, d["target"], d.get("change"))
    return extra


def validate_use(root, doc, d, grant, cfg):
    from control import eligible
    basis = grant.get("count_basis")
    require(bool(basis) == ("context" in d), "不得更换授权核验方式")
    if not basis:
        require(d["action"] != "dispatch" or "context" not in d["recipient"], "派单凭据不一致")
        return
    if d["seat"] != "CTRL":
        proof = d.get("controller", {})
        require("context" in proof, "须复核授权主控最新会话")
        eligible(root, doc, dict(proof, task=d["task"], version=d["version"], action="accept"), "CTRL", cfg)
    if d["action"] == "dispatch":
        # Its live history is checked again after recipient validation.
        require("context" in d["recipient"], "须复核接单人最新会话")
    require(all(generation_basis(doc, k) == saved for k, saved in basis.items()),
            "授权后发生压缩或换代，撤销原许可后重新核验")
    if d["action"] == "write":
        before_write(root, d["target"], grant["change"])


def verify_finish(root, doc, d):
    if "write" not in d or "job" in d:
        return
    row = doc["writes"][d["write"]]
    if "change" in row:
        expected = row["change"]["before" if d.get("cancelled") is True else "after"]
        require(file_state(root, row["target"]) == expected, "目标与预期结果不符，保留在途记录，禁止重放")
