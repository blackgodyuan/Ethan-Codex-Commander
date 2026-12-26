"""Local window evidence. No session actions, timers or implicit writes."""
from contextlib import contextmanager
from decimal import Decimal
from hashlib import sha256
import json
import os
import shutil
import subprocess
from tempfile import NamedTemporaryFile

from workspace import require, ROLES

LIMITS = dict(PM=2, FE=2, BE=2, QA=1, REV=1, OPS=1)
QUESTIONS = ("identity", "goal", "scope", "decisions", "progress", "evidence", "next")


def usage(info):
    total = info["last_token_usage"]["total_tokens"]
    limit = info["model_context_window"]
    require(type(total) is int and type(limit) is int and 0 <= total <= limit
            and limit > 12000, "用量异常")
    return Decimal(max(0, total - 12000) * 100) / Decimal(limit - 12000)


@contextmanager
def decoded(stream):
    # Validate the whole frame sequence. Some streaming bindings silently
    # accept a truncated last frame. Use a decoder with a checked exit code.
    tool = shutil.which("zstd")
    require(tool, "缺少 zstd 命令，未安装依赖")
    with subprocess.Popen([tool, "-dcq"], stdin=stream, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            yield proc.stdout
        finally:
            proc.stdout.close()
        require(proc.wait() == 0, "压缩段损坏")


def records(paths, root, thread, cursor=None, end=None):
    """Validate every identity. Only skip parsing a proven unchanged prefix."""
    require(paths and thread, "缺会话日志")
    seen = set()
    lines = 0
    for idx, path in enumerate(paths, 1):
        require(not path.is_symlink() and path.is_file(), "日志不可用")
        with path.open("rb") as raw:
            st = os.fstat(raw.fileno())
            key = (st.st_dev, st.st_ino)
            require(key not in seen, "日志段重复")
            seen.add(key)
            compressed = os.pread(raw.fileno(), 4, 0) == b"\x28\xb5\x2f\xfd" or path.suffix == ".zst"
            stream = decoded(raw) if compressed else raw
            with stream as source:
                position = 0
                digest = sha256()
                if cursor is not None:
                    checkpoint = cursor.get("previous")
                    if (not compressed and checkpoint and checkpoint["file"] == list(key)
                            and st.st_size >= checkpoint["offset"]):
                        remaining = checkpoint["offset"]
                        while remaining:
                            block = raw.read(min(remaining, 1 << 20))
                            require(block, "日志读取时发生变化")
                            remaining -= len(block)
                            digest.update(block)
                        if digest.hexdigest() == checkpoint["digest"]:
                            position = checkpoint["lines"]
                            cursor["resumed"] = True
                            cursor["state"] = checkpoint["state"]
                        else:
                            digest = sha256()
                            raw.seek(0)
                for line in source:
                    require(line.endswith(b"\n"), "日志尾行未完成")
                    position += 1
                    if cursor is not None:
                        digest.update(line)
                        cursor["at"] = [idx, position]
                    ev = json.loads(line)
                    require(isinstance(ev, dict) and isinstance(ev.get("payload"), dict)
                            and isinstance(ev.get("type"), str), "日志事件格式异常")
                    meta = ev["payload"]
                    if position == 1:
                        from pathlib import Path
                        require(ev["type"] == "session_meta" and meta["id"] == thread
                                and Path(meta["cwd"]).resolve() == root, "项目或会话不匹配")
                        require(not meta.get("forked_from") and not meta.get("forked_from_id"),
                                "分叉需独立核实")
                    else:
                        require(ev["type"] != "session_meta", "混入其他会话")
                    lines += 1
                    yield ev
                    if lines == end:
                        if compressed:
                            # Drain even for bounded queries to validate the final frame.
                            while source.read(65536):
                                pass
                        return
                require(position, "空日志")
                now = os.fstat(raw.fileno())
                require(now.st_size == st.st_size and now.st_mtime_ns == st.st_mtime_ns
                        and path.stat() == now, "日志读取时发生变化")
                if cursor is not None:
                    cursor["at"] = [idx, position]
                    if not compressed and len(paths) == 1:
                        cursor["next"] = dict(file=list(key), offset=st.st_size,
                                              digest=digest.hexdigest(), lines=position)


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
    require(ext["thread"] == thread and ext["task"] == policy["task"] and policy["task"]
            and ext["reason"] and type(ext["approved_line"]) is int and ext["approved_line"] > 0
            and all(ext[k] is True for k in ("authorized", "related", "unfinished", "memory_ok",
                                             "no_confusion", "prefer_compaction")), "增援例外依据不足")
    return 1


def advance(s, event, at, role, limit, count_limit, ext):
    kind, payload = event["type"], event["payload"]
    windows = s["windows"]
    wid = (event.get("context_window") or {}).get("window_id")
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
            return
        require(new not in windows, "窗口重放冲突")
        if (number > count_limit or (ext and at[1] <= ext["approved_line"])) and not s["lock"]:
            s["lock"] = dict(at=at, reason="extra_compaction")
        windows.append(new)
        s["current"] = None
    elif kind == "event_msg" and payload.get("type") == "token_count":
        require(wid and windows and wid == windows[-1], "缺少可信窗口标识，仅可单独统计")
        info = payload["info"]
        pct = usage(info)
        s["current"] = [info["last_token_usage"]["total_tokens"], info["model_context_window"]]
        s["peak"] = max(s["peak"], float(pct))
        if pct >= 70 and len(windows) not in s["warnings"]:
            s["warnings"].append(len(windows))
        if pct >= limit:
            if len(windows) - 1 >= count_limit or (ext and at[1] <= ext["approved_line"]):
                if not s["lock"]:
                    s["lock"] = dict(at=at, reason="threshold")
            elif len(windows) not in s["snapshots"]:
                s["snapshots"].append(len(windows))


def recovery_ok(proof, window, thread):
    return (proof.get("thread") == thread and proof.get("window_id") == window
            and all(proof.get(k) is True for k in QUESTIONS)
            and (proof.get("risk") == "normal" or
                 (proof.get("risk") in ("complex", "high", "remote")
                  and proof.get("controller_review") is True)))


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
        require(type(estimate) is int and estimate >= 0 and type(reserve) is int and reserve > 0,
                "预计用量和预留不完整")
        if estimate + reserve >= remaining:
            return "plan_continuity"
        if pct >= 70 and policy.get("related_short") is True:
            return "short_only"
    return "current_only" if pct >= 70 else "small" if pct >= 60 else "medium" if pct >= 40 else "prefer"


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def scan(paths, root, thread, role, config, policy=None, checkpoint=None, save=False):
    policy = {} if policy is None else policy
    s = dict(windows=[], snapshots=[], warnings=[], peak=0, current=None, lock=None)
    cursor = {"state": s}
    try:
        require(isinstance(policy, dict), "缺少策略对象")
        if policy.get("prior_lock") or policy.get("memory_failed"):
            s["lock"] = {"reason": "prior_lock" if policy.get("prior_lock") else "memory_failed"}
        cap = threshold(role, config, policy, thread)
        limit = config["handoff_percent"]
        ext = policy.get("extension") if policy.get("temporary") and cap else None
        if policy.get("extension") and ext is None:
            raise ValueError("不适用的增援例外")
        require(not ext or len(paths) == 1, "增援例外需要核对单段位置")
        signature = fingerprint([str(root), thread, role, cap, limit, ext])
        cursor_error = False
        if checkpoint:
            require(not checkpoint.is_symlink(), "游标路径异常")
            if checkpoint.exists():
                try:
                    stored = json.loads(checkpoint.read_bytes())
                    old = stored["data"]
                    require(stored["digest"] == fingerprint(old) and old["thread"] == thread,
                            "游标异常，保留锁定并完整复核")
                    if old.get("lock"):
                        s["lock"] = old["lock"]
                    if len(paths) == 1 and old["signature"] == signature and not s["lock"]:
                        cursor["previous"] = old.get("next")
                except (KeyError, TypeError, ValueError, OSError, AttributeError):
                    cursor_error = True
        for event in records(paths, root, thread, cursor):
            advance(cursor["state"], event, cursor["at"], role, limit, cap, ext)
        s = cursor["state"]
        windows = s["windows"]
        require(not cursor_error, "游标异常，已回扫，保留原锁定并核实历史")
        require(windows, "缺少窗口标识")
        pct = remaining = None
        if s["current"]:
            total, size = s["current"]
            pct = usage(dict(last_token_usage=dict(total_tokens=total), model_context_window=size))
            remaining = Decimal((size - 12000) * limit) / 100 + 12000 - total
        if (role not in ("controller", "branch") and len(windows) in s["snapshots"]
                and policy.get("can_compact") is False and not s["lock"]):
            s["lock"] = dict(reason="no_compaction_path", at=cursor["at"])
        action = action_for(s, role, policy, pct, cap, remaining)
        needs_recovery = len(windows) > 1 and not recovery_ok(policy.get("recovery", {}), windows[-1], thread)
        if needs_recovery and action not in ("verify", "handoff_pending"):
            action = "verify_recovery"
        if save and checkpoint:
            nxt = cursor.get("next")
            if nxt:
                nxt["state"] = s
            data = dict(thread=thread, signature=signature, next=nxt, lock=s["lock"])
            checkpoint.parent.mkdir(mode=0o700, exist_ok=True)
            with NamedTemporaryFile(dir=checkpoint.parent, delete=False) as f:
                f.write(json.dumps(dict(data=data, digest=fingerprint(data))).encode())
            os.replace(f.name, checkpoint)
        return dict(action=action, recovery_required=needs_recovery, compactions=len(windows)-1, window=len(windows),
                    window_id=windows[-1], cap=cap, percent=None if pct is None else float(round(pct, 3)),
                    remaining=None if remaining is None else int(remaining), peak=round(s["peak"], 3),
                    snapshots=s["snapshots"], warnings=s["warnings"], lock=s["lock"],
                    last_line=cursor["at"], incremental=cursor.get("resumed", False))
    except (KeyError, ValueError, AttributeError, TypeError, OSError, EOFError, OverflowError) as exc:
        reason = str(exc) if type(exc) is ValueError else "格式或读取异常"
        return dict(action="verify", percent=None, compactions=None, reason=reason,
                    check_at=cursor.get("at"), preserve_prior_lock=True,
                    observed_lock=cursor["state"].get("lock"))
