"""Local window evidence. No session actions, timers or implicit writes."""
from decimal import Decimal
from hashlib import sha256
import json
import os
import re
import shutil  # shared decoder availability probe for offline tests
from tempfile import NamedTemporaryFile
from pathlib import Path

from chain import records, discover, INITIAL_PROFILES
from workspace import require, ROLES

LIMITS = dict(PM=2, FE=2, BE=2, QA=1, REV=1, OPS=1)
QUESTIONS = ("identity", "goal", "scope", "decisions", "progress", "evidence", "next")


def usage(info):
    total = info["last_token_usage"]["total_tokens"]
    limit = info["model_context_window"]
    require(type(total) is int and type(limit) is int and 0 <= total <= limit and limit > 12000, "用量异常")
    return Decimal(max(0, total - 12000) * 100) / Decimal(limit - 12000)


def threshold(role, config, policy, thread):
    if role == "controller":
        require(not policy.get("temporary"), "主控不设增援")
        return config["controller_compactions"]
    if role == "branch":  # v0.3 generic branch has no verified post
        return 0
    require(role in ROLES[1:], "岗位未知")
    if policy.get("temporary", False) is False:
        return config.get("role_compactions", {}).get(role, LIMITS[role])
    require(policy["temporary"] is True, "增援身份不明")
    ext = policy.get("extension")
    if not ext:
        return 0
    require(
        ext["thread"] == thread
        and ext["task"] == policy["task"]
        and policy["task"]
        and ext["reason"]
        and type(ext["approved_line"]) is int
        and ext["approved_line"] > 0
        and all(
            ext[k] is True
            for k in ("authorized", "related", "unfinished", "memory_ok", "no_confusion", "prefer_compaction")
        ),
        "增援例外依据不足",
    )
    return 1


def window_state():
    return dict(windows=[], snapshots=[], warnings=[], peak=None, current=None,
                lock=None, missing=0, first_gap=None, replays=0)


def native_window(value):
    # Generated allocation objects have different validation rules. Never
    # stringify them, or mistake a legacy numeric window for an identity.
    require(isinstance(value, str) and re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", value),
        "此分页格式仅支持已验证的 UUIDv7 窗口")


def advance(s, event, at, role, limit, count_limit, ext, profile=None, response_replay=False):
    kind, payload = event["type"], event["payload"]
    windows = s["windows"]
    ids = []
    for container in (event, payload):
        if "context_window" in container:
            ctx = container["context_window"]
            require(isinstance(ctx, dict), "context_window 结构异常")
            if "window_id" in ctx:
                value = ctx["window_id"]
                require(isinstance(value, str) and value.strip(), "window_id 无效")
                ids.append(value)
    require(len(set(ids)) <= 1, "顶层与 payload 的 window_id 矛盾")
    wid = ids[0] if ids else None
    if profile in INITIAL_PROFILES:
        s["profile"] = profile
        if wid is not None or kind == "session_meta":
            native_window(wid)
        if kind == "session_meta":
            require(payload.get("context_window", {}).get("window_id") == wid, "原生段头缺初始窗口")
            require(s.setdefault("initial", wid) == wid and (not windows or windows[0] == wid),
                    "分页段头与线程首窗冲突")
            # An inherited header never resets the active window or attributes
            # a token sample. Only the first header constrains the first event.
            if at[0] == 1:
                s["header"] = wid
            return
    # Older formats continue to constrain the current window at every header.
    if kind == "session_meta" and wid:
        require(not windows or windows[-1] == wid, "段头与当前窗口冲突")
        require(s.get("header", wid) == wid, "段头窗口矛盾")
        s["header"] = wid
        return
    if wid and kind != "compacted":
        require(s.get("header", wid) == wid, "事件与段头窗口冲突")
    if kind == "compacted":
        require(type(payload.get("success", True)) is bool, "压缩成功标记格式异常")
        if payload.get("success") is False or payload.get("error"):
            return
        if payload.get("status", "completed") in ("failed", "cancelled", "pending", "requested"):
            return
        require(payload.get("status", "completed") == "completed", "压缩完成状态不明")
        new, previous = payload["window_id"], payload["previous_window_id"]
        number = payload["window_number"]
        if profile in INITIAL_PROFILES:
            native_window(new)
            native_window(previous)
            require(payload.get("first_window_id") == s["initial"], "压缩首窗缺失或不匹配")
        require(
            type(number) is int
            and number > 0
            and all(isinstance(k, str) and k.strip() for k in (new, previous)),
            "缺失压缩依据",
        )
        if not windows:
            require(number == 1 and payload.get("first_window_id", previous) == previous, "缺失首窗")
            require(s.get("header", previous) == previous, "首窗和段头窗口冲突")
            windows.append(previous)
        require(
            number <= len(windows)
            and windows[number - 1] == previous
            and payload.get("first_window_id", windows[0]) == windows[0]
            and wid in (None, previous, new),
            "压缩链冲突",
        )
        if number < len(windows):
            require(windows[number] == new, "矛盾重放")
            s["replays"] += 1
            return
        require(new not in windows, "窗口重放冲突")
        if number > count_limit or (ext and at[1] <= ext["approved_line"]):
            witness(s, dict(at=at, reason="extra_compaction", latest_known=True))
        windows.append(new)
        s.pop("header", None)
        s["current"] = None
        return
    if kind != "event_msg" or payload.get("type") != "token_count":
        if isinstance(wid, str) and wid.strip():
            require(not windows or wid == windows[-1], "普通事件窗口不连续")
    if isinstance(wid, str) and wid.strip() and not windows:
        windows.append(wid)
    if kind == "token_usage_record" and not response_replay:
        # This is evidence of activity, never a capacity reading. A later
        # window cannot supply the missing observation for this one.
        s.setdefault("pending_response", at)
        s.setdefault("pending_window", len(windows) or 1)
        s["current"] = None
    if kind == "event_msg" and payload.get("type") == "token_count":
        s["current"] = None
        if wid is not None and windows and wid != windows[-1]:
            s.setdefault("window_conflict", at)
        try:
            require(isinstance(wid, str) and wid.strip() and windows and wid == windows[-1], "缺少可信窗口标识或窗口不连续")
            pct = usage(payload["info"])
        except (ValueError, KeyError, TypeError, AttributeError):
            s["missing"] += 1
            s["first_gap"] = s["first_gap"] or at
            s.setdefault("gap_field", "context_window.window_id" if not wid else
                         "window_id 冲突" if wid != windows[-1] else
                         "info.last_token_usage.total_tokens / model_context_window")
            s["last_gap_window"] = len(windows) or 1
            return
        info = payload["info"]
        s["explicit_reading"] = True
        if s.get("pending_window") == len(windows):
            s.pop("pending_window")
            s.pop("pending_response")
        s["last_verified_usage"] = at
        s["current"] = [info["last_token_usage"]["total_tokens"], info["model_context_window"]]
        s["peak"] = max(s["peak"] or 0, float(pct))
        if pct >= 70 and len(windows) not in s["warnings"]:
            s["warnings"].append(len(windows))
        if pct >= limit:
            if len(windows) - 1 >= count_limit or (ext and at[1] <= ext["approved_line"]):
                witness(s, dict(at=at, reason="threshold"))
            elif len(windows) not in s["snapshots"]:
                s["snapshots"].append(len(windows))


def recovery_ok(proof, window, thread):
    return (
        proof.get("thread") == thread
        and proof.get("window_id") == window
        and all(proof.get(k) is True for k in QUESTIONS)
        and (
            proof.get("risk") == "normal"
            or (proof.get("risk") in ("complex", "high", "remote") and proof.get("controller_review") is True)
        )
    )


def action_for(state, role, policy, pct, cap, remaining):
    windows = state["windows"]
    if state["lock"]:
        return "handoff_pending"
    if pct is None:
        return "verify"
    if role == "controller":
        if len(windows) - 1 == cap:
            return "prepare" if pct >= 70 else "continue"
        return "snapshot" if len(windows) in state["snapshots"] else "continue"
    if len(windows) in state["snapshots"]:
        return "compact_pending"
    estimate, reserve = policy.get("estimate"), policy.get("reserve")
    if estimate is not None or reserve is not None:
        require(
            type(estimate) is int and estimate >= 0 and type(reserve) is int and reserve > 0, "预计用量和预留不完整"
        )
        if estimate + reserve >= remaining:
            return "plan_continuity"
        if pct >= 70 and policy.get("related_short") is True:
            return "short_only"
    return "current_only" if pct >= 70 else "small" if pct >= 60 else "medium" if pct >= 40 else "prefer"


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def history_from_checkpoint(data, scope):
    if data.get("schema") == 2:
        return data["history"]
    # Legacy cursors only had a logical position when the last segment
    # was uncompressed. Revalidate every logical boundary before migration.
    require("schema" not in data and data.get("next"), "旧游标缺少可核实的日志位置，需要人工核对")
    nxt = data["next"]
    prefix = [[sid, n, b, digest] for sid, _, n, b, digest in nxt["chain"]]
    prefix.append([nxt["sid"], nxt["lines"], nxt["offset"], nxt["digest"]])
    return dict(scope=scope, windows=nxt["state"]["windows"], prefix=prefix)


def validate_history(history, scope):
    require(history["scope"] == scope, "历史岗位、项目或身份不符")
    windows, prefix = history["windows"], history["prefix"]
    require(isinstance(windows, list) and windows and len(set(windows)) == len(windows)
            and all(isinstance(x, str) and x.strip() for x in windows), "历史窗口链异常")
    require(isinstance(prefix, list) and prefix, "缺少历史日志位置")
    for sid, lines, offset, digest in prefix:
        require((sid is None or isinstance(sid, str)) and type(lines) is int and lines > 0
                and type(offset) is int and offset > 0 and isinstance(digest, str) and len(digest) == 64,
                "历史段边界异常")


def save_checkpoint(checkpoint, data):
    checkpoint.parent.mkdir(mode=0o700, exist_ok=True)
    with NamedTemporaryFile(dir=checkpoint.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(json.dumps(dict(data=data, digest=fingerprint(data))).encode())
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, checkpoint)
    finally:
        tmp.unlink(missing_ok=True)


def prior_lock(*values):
    """Never let an absent fact erase a lock. Compare only known positions."""
    selected = None
    def position(item):
        at = item.get("at")
        if isinstance(at, list) and len(at) == 2 and all(type(n) is int and n > 0 for n in at):
            return tuple(at)
    for value in values:
        if not value:
            continue
        item = value if isinstance(value, dict) and value.get("reason") else {"reason": "prior_lock"}
        if (not selected or selected["reason"] == "prior_lock" or
                (position(item) and position(selected) and position(item) < position(selected))):
            selected = item
    return selected


def witness(state, event):
    current = state["lock"]
    if not current or (current.get("at") and prior_lock(current, event) == event):
        state["lock"] = event


def history_policy(doc, thread, supplied):
    policy = dict(supplied, instance=doc["instance"], history_floor=doc.get("floors", {}).get(thread))
    policy["prior_lock"] = prior_lock(doc["locks"].get(thread), policy.get("prior_lock"))
    return policy


def diagnostics(state, failure=None):
    # Report the failed check, independently of any earlier capacity gaps.
    gap = state.get("gap_field")
    code = failure
    if not code:
        if state["missing"]:
            code = "usage_window_missing" if gap == "context_window.window_id" else "usage_fields_invalid"
        elif state.get("pending_response"):
            code = "response_pending"
        elif state.get("current") is None:
            code = "reading_missing"
    if code in ("usage_window_missing", "usage_fields_invalid"):
        remedy = ("须由客户端提供可逐条核对历史窗口归属和完整用量的原始记录，末条读数不能补齐历史。"
                  "保留已核实前缀，无可信来源时暂停接收，禁止改写、代填或自动改派")
    elif code == "response_pending":
        remedy = ("等待客户端自然产生该响应之后的同窗有效 token_count，禁止主动发消息、压缩或跨窗补值"
                  if state.get("pending_window") == (len(state["windows"]) or 1) else
                  "未结响应位于历史窗口，须核实原窗读数，后续窗口不能补证")
    elif code == "reading_missing":
        remedy = "核实当前活动窗口内带窗口标识的有效 token_count"
    elif code == "tip_mismatch":
        remedy = "核实最新任务回执和日志末端，重新只读预检"
    else:
        remedy = "保全原始日志与历史锁，核对物理父链、首窗、活动窗、历史下限和最新末端"
    return dict(
        profile=state.get("profile", "strict"),
        last_verified_usage=state.get("last_verified_usage"),
        pending_response=state.get("pending_response"),
        reason_code=code, remedy=remedy,
    )


def scan(paths, root, thread, role, config, policy=None, checkpoint=None, save=False, *, counted=False):
    policy = {} if policy is None else policy
    s = window_state()
    cursor = {"state": s}
    cursor_error = None
    floors = []
    verified_history = None
    prior = None
    failure = "policy_or_history_invalid"
    try:
        require(isinstance(policy, dict), "缺少策略对象")
        if policy.get("prior_lock") or policy.get("memory_failed"):
            s["lock"] = {"reason": "prior_lock" if policy.get("prior_lock") else "memory_failed"}
            if isinstance(policy.get("prior_lock"), dict) and policy["prior_lock"].get("reason"):
                s["lock"] = policy["prior_lock"]
        scope = fingerprint([str(root), policy.get("instance"), thread, role, policy.get("temporary", False)])
        if policy.get("history_floor") is not None:
            floor = policy["history_floor"]
            validate_history(floor, scope)
            floors.append(floor)
        if checkpoint:
            require(not checkpoint.is_symlink() and checkpoint.parent.resolve() == checkpoint.parent.absolute(),
                    "游标路径异常")
            if checkpoint.exists():
                try:
                    stored = json.loads(checkpoint.read_bytes())
                    old = stored["data"]
                    require(
                        stored["digest"] == fingerprint(old) and old["thread"] == thread, "游标异常，保留锁定并完整复核"
                    )
                    if old.get("lock"):
                        require(isinstance(old["lock"], dict) and old["lock"].get("reason"), "旧锁格式异常")
                        s["lock"] = prior_lock(s["lock"], old["lock"])
                    historical = history_from_checkpoint(old, scope)
                    validate_history(historical, scope)
                    floors.append(historical)
                    cursor["stored"] = old
                except (KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
                    cursor_error = str(exc) if type(exc) is ValueError else "游标不可解析"
        prior = s["lock"]
        cap = threshold(role, config, policy, thread)
        limit = config["handoff_percent"]
        ext = policy.get("extension") if policy.get("temporary") and cap else None
        require(not policy.get("extension") or ext, "不适用的增援例外")
        require(not ext or len(paths) == 1, "增援例外需要核对单段位置")
        signature = fingerprint(
            [8, str(root), policy.get("instance"), thread, role, config, cap, limit, ext, bool(prior)]
        )
        old = cursor.get("stored", {})
        cursor["anchors"] = [f["prefix"] for f in floors]
        activity = {}
        if counted:
            from continuation import observe
        if (not counted and old.get("schema") == 2 and old.get("signature") == signature and not prior
                and not cursor_error and all(f == old["history"] for f in floors)):
            cursor["previous"] = old.get("next")
        failure = "chain_invalid"
        for event in records(paths, root, thread, cursor, instance=policy.get("instance")):
            if counted:
                observe(activity, event, cursor.get("response_replay", False), limit)
            before = len(cursor["state"]["windows"])
            failure = {"session_meta": "header_conflict", "compacted": "transition_invalid"}.get(
                event["type"], "window_conflict")
            advance(cursor["state"], event, cursor["at"], role, limit, cap, ext,
                    cursor.get("profile") or cursor["state"].get("profile"), cursor.get("response_replay", False))
            failure = "chain_invalid"
            # A later malformed line must not undo a completed, independently
            # witnessed transition. This is a floor, never an incremental cursor.
            if (event["type"] == "compacted" and len(cursor["state"]["windows"]) > before
                    and cursor.get("compaction_prefix") and not cursor_error and not cursor["unlinked"]
                    and not cursor["state"].get("window_conflict")):
                verified_history = dict(scope=scope, windows=list(cursor["state"]["windows"]),
                                        prefix=cursor["compaction_prefix"])
        s = cursor["state"]
        windows = s["windows"]
        failure = "checkpoint_invalid"
        require(not cursor_error, f"游标异常，已回扫，保留原锁定并核实历史（{cursor_error}）")
        if s.get("window_conflict"):
            failure = "window_conflict"
            raise ValueError("用量与窗口冲突，未保存游标")
        failure = None
        if counted and s.get("initial") and not windows:
            windows.append(s["initial"])
        if not counted and len(windows) <= 1 and not s.get("explicit_reading") and s.get("pending_response") and not s["missing"]:
            raise ValueError("只有逐响应记录，需客户端提供同窗有效 token_count")
        if not windows or (not counted and len(windows) == 1 and not s.get("explicit_reading") and s["missing"]):
            cursor["capacity_gap"] = bool(s["missing"])
            raise ValueError("需客户端提供完整原始链及事件字段 " + s.get("gap_field", "context_window.window_id"))
        failure = "history_conflict"
        for f in floors:
            require(windows[:len(f["windows"])] == f["windows"], "压缩历史倒退或与上次核验冲突")
        history = dict(scope=scope, windows=windows, prefix=cursor["prefix"])
        # A stale client tip forbids work, but a verified prefix is a lower bound.
        verified_history = history
        failure = "tip_mismatch"
        require(not policy.get("expected_tip") or policy["expected_tip"] == cursor["tip"], "末端与最新任务回执不符")
        failure = "policy_or_history_invalid"
        pct = remaining = None
        if s["current"]:
            total, size = s["current"]
            pct = usage(dict(last_token_usage=dict(total_tokens=total), model_context_window=size))
            remaining = Decimal((size - 12000) * limit) / 100 + 12000 - total
        if (
            role not in ("controller", "branch")
            and len(windows) in s["snapshots"]
            and policy.get("can_compact") is False
            and not s["lock"]
        ):
            s["lock"] = dict(reason="no_compaction_path", at=cursor["at"])
        action = action_for(s, role, policy, pct, cap, remaining)
        # A missing reading in this window can conceal a threshold crossing.
        # Older gaps stay visible but a later verified compaction and recovery
        # can restore a current reading if no historical lock was found.
        uncertain = bool(s.get("pending_response") or
                         (s["missing"] and s["last_gap_window"] == len(windows)))
        if not s["lock"] and uncertain:
            action = "verify"
        needs_recovery = len(windows) > 1 and not recovery_ok(policy.get("recovery", {}), windows[-1], thread)
        if needs_recovery and action not in ("verify", "handoff_pending"):
            action = "verify_recovery"
        # Keep a witnessed lock and its verified byte floor even if a
        # later response prevents resuming from this capacity state.
        lock_only = s["lock"] and s.get("pending_response") and not s["missing"]
        if save and checkpoint and (not uncertain or lock_only):
            nxt = None if uncertain else cursor.get("next")
            if nxt:
                nxt["state"] = s
            data = dict(schema=2, thread=thread, signature=signature, next=nxt, lock=s["lock"], history=history)
            save_checkpoint(checkpoint, data)
        return dict(
            action=action,
            physical_chain="verified_prefix",
            file_prefix=cursor["file_prefix"],
            observed_compactions=len(windows) - 1,
            count_status="exact",
            usage_verified=pct is not None and not uncertain,
            window_chain="verified",
            gap_field=s.get("gap_field"),
            check_at=cursor["at"],
            history=history,
            recovery_required=needs_recovery,
            compactions=len(windows) - 1,
            window=len(windows),
            window_id=windows[-1],
            cap=cap,
            percent=None if pct is None or uncertain else float(round(pct, 3)),
            remaining=None if remaining is None or uncertain else int(remaining),
            peak=round(s["peak"], 3) if s["peak"] is not None else None,
            peak_complete=not uncertain and not s["missing"] and s["peak"] is not None,
            missing_usage=s["missing"],
            first_gap=s["first_gap"],
            reason=("核对客户端原始导出的事件字段 " + s["gap_field"] if s["missing"] else
                    "新响应之后缺少同窗有效用量读数" if s.get("pending_response") else
                    "缺少当前窗口用量事件" if pct is None else None),
            window_conflict=None,
            tip=None if uncertain or counted else cursor["tip"],
            **({"activity": activity} if counted else {}),
            segments=cursor["segments"],
            segment_replays=cursor["segment_replays"],
            replays=s["replays"],
            chain="verified_prefix",
            excluded_tail_bytes=cursor["excluded_tail_bytes"],
            snapshots=s["snapshots"],
            warnings=s["warnings"],
            lock=s["lock"],
            last_line=cursor["at"],
            incremental=cursor.get("resumed", False),
            **diagnostics(s),
        )
    except (KeyError, ValueError, AttributeError, TypeError, OSError, EOFError, OverflowError) as exc:
        reason = str(exc) if type(exc) is ValueError else "格式或读取异常"
        partial = cursor["state"]
        # Contradictory replacements cannot establish either a new lock or a
        # new count, only observed evidence. Never lose an older trusted floor.
        observed = partial.get("lock")
        conflict = partial.get("window_conflict")
        lock = prior_lock(prior, None if cursor.get("pending") or cursor.get("unlinked") else observed)
        if (cursor.get("complete_before_tail") and partial.get("windows") and not cursor_error
                and not partial.get("window_conflict") and not cursor.get("unlinked")
                and all(partial["windows"][:len(f["windows"])] == f["windows"] for f in floors)):
            verified_history = dict(scope=scope, windows=partial["windows"], prefix=cursor["complete_before_tail"])
        bounds = [len(f["windows"]) - 1 for f in floors]
        if (partial.get("windows") and not cursor.get("pending") and not cursor.get("unlinked")
                and (len(partial["windows"]) > 1 or (not conflict and partial.get("explicit_reading")))):
            bounds.append(len(partial["windows"]) - 1)
        lower = max(bounds, default=None)
        # A damaged checkpoint cannot authenticate a newly observed threshold.
        blocked = lock and (not cursor_error or prior or lock["reason"] == "extra_compaction")
        return dict(
            action="handoff_pending" if blocked else "verify",
            percent=None,
            compactions=None,
            lower_bound=lower,
            observed_compactions=(max(0, len(partial["windows"]) - 1)
                                  if cursor.get("at") else None),
            count_status="lower_bound" if lower is not None else "unknown",
            physical_chain="verified_prefix" if cursor.get("file_prefix") else "unverified",
            excluded_tail_bytes=cursor.get("excluded_tail_bytes") if cursor.get("file_prefix") else None,
            segments=cursor.get("segments") if cursor.get("file_prefix") else None,
            file_prefix=cursor.get("file_prefix"),
            first_gap=partial.get("first_gap"),
            missing_usage=partial.get("missing"),
            gap_field=partial.get("gap_field"),
            window_chain="conflict" if conflict else "unverified", window_conflict=conflict,
            capacity_gap=bool(cursor.get("capacity_gap") and cursor.get("file_prefix") and
                              not conflict and not cursor_error and not cursor.get("pending") and not floors),
            usage_verified=False, window=None, remaining=None, tip=None,
            recovery_required=True if lower else None,
            incremental=False,
            reason=reason,
            chain="partial",
            history=verified_history,
            check_at=cursor.get("at"),
            preserve_prior_lock=True,
            observed_lock=observed,
            lock=lock if blocked else None,
            **diagnostics(partial, failure),
        )
