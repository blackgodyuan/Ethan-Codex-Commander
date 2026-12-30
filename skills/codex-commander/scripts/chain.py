"""Read only named files or an explicitly scoped date index. Never follow parent paths."""
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from workspace import require


@contextmanager
def decoded(stream):
    # Validate the whole frame sequence. Some streaming bindings silently
    # accept a truncated last frame. Use a decoder with a checked exit code.
    tool = shutil.which("zstd")
    require(tool, "缺少 zstd 命令，未安装依赖")
    with subprocess.Popen(
        [tool, "-dcq"], stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as proc:
        try:
            yield proc.stdout
        finally:
            proc.stdout.close()
        require(proc.wait() == 0, "压缩段损坏")


def discover(directory, dates, thread):
    """No recursion. The caller supplies authorized YYYY-MM-DD partitions."""
    base = Path(directory)
    require(
        base.is_absolute()
        and base.resolve() == base
        and base.is_dir()
        and base.parent != base
        and dates
        and len(set(dates)) == len(dates)
        and re.fullmatch(r"[\w-]+", thread),
        "日志范围不明",
    )
    pattern = re.compile(r"(?:^|-)" + re.escape(thread) + r"(?:[-_.][\w.-]*)?\.jsonl(?:\.zst)?$")
    result = []
    for day in dates:
        d = date.fromisoformat(day)
        folder = base / d.strftime("%Y/%m/%d")
        require(folder.resolve() == folder and folder.is_dir(), "授权日期目录缺失或指向链接")
        for p in sorted(folder.iterdir()):
            if pattern.search(p.name):
                result.append(p)
    require(result, "指定日期未找到候选")
    return result


def parse(line):
    require(line.endswith(b"\n"), "日志尾行未完成")
    def unique(items):
        require(len(items) == len(dict(items)), "日志存在冲突字段")
        return dict(items)
    e = json.loads(line, object_pairs_hook=unique)
    require(
        isinstance(e, dict) and isinstance(e.get("payload"), dict) and isinstance(e.get("type"), str),
        "日志事件格式异常",
    )
    return e


def identity(path):
    require(path.resolve() == path.absolute() and path.is_file(), "日志不可用或路径含链接")
    st = path.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


@contextmanager
def opened(path, stamp):
    with path.open("rb") as raw:
        st = os.fstat(raw.fileno())
        require([st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns] == stamp, "日志打开前发生变化")
        packed = os.pread(raw.fileno(), 4, 0) == b"\x28\xb5\x2f\xfd" or path.suffix == ".zst"
        with decoded(raw) if packed else raw as stream:
            yield stream, packed
            if packed:
                while stream.read(65536):
                    pass


INITIAL_PROFILE = "codex-rust-0.180.0-paginated"
DESKTOP_PROFILE = "codex-desktop-0.180.0-alpha.5.1-paginated"
INITIAL_PROFILES = (INITIAL_PROFILE, DESKTOP_PROFILE)
UUID_TEXT = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def header_profile(meta):
    # SessionMeta.context_window is initial in this producer. Do not infer
    # the format by looking for a disagreement with the active window.
    if meta.get("cli_version") == "0.180.0-alpha.5.1":
        require(meta.get("history_mode") == "paginated" and meta.get("originator") == "Codex Desktop",
                "未核实的 Desktop 分页来源")
        return DESKTOP_PROFILE
    if meta.get("history_mode") == "paginated" and meta.get("cli_version") == "0.180.0":
        return INITIAL_PROFILE
    return None


def rollout_ids(heads, thread):
    """Only named, single-root paginated histories. Never follow a header path."""
    profiles = {header_profile(h["payload"]) for h in heads.values()}
    require(len(profiles) == 1, "分页日志来源或版本混用")
    if profiles == {None}:
        return {}
    require(re.fullmatch(UUID_TEXT, thread), "原生线程 ID 格式不符")
    ids = {}
    for path, head in heads.items():
        meta = head["payload"]
        require(meta.get("session_id") == thread
                and not meta.get("attached_thread") and "subagent_history_start_ordinal" not in meta
                and "forked_from_ordinal_exclusive" not in meta, "异源、继承或不完整的分页历史")
        match = re.fullmatch(r"rollout-\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-" + re.escape(thread)
                             + r"(?:_(" + UUID_TEXT + r"))?\.jsonl(?:\.zst)?", path.name)
        require(match, "无法核对原生物理段身份，需客户端原始文件清单")
        if DESKTOP_PROFILE in profiles:
            require(bool(match.group(1)) == bool(head.get("ordinal")), "首段或续段物理后缀不符")
        rid = match.group(1) or thread
        require(rid not in ids.values() and (not head.get("ordinal") or rid != thread),
                "物理段身份重复或续段身份不明")
        ids[path] = rid
    return ids


def native_order(heads, stamps, thread):
    """Ordinal includes the segment header. Offsets count decoded bytes in the parent."""
    starts, bases = {}, {}
    ids = rollout_ids(heads, thread)
    for path, header in heads.items():
        meta, start = header["payload"], header.get("ordinal")
        require(type(start) is int and start >= 0 and start not in starts, "首段或续段序号缺失、重复或分叉")
        require("segment_id" not in meta and "parent" not in meta, "两种父链不可混用")
        starts[start] = path
        if not start:
            require("history_base" not in meta, "首段不能有父段")
            continue
        base = meta.get("history_base")
        require(isinstance(base, dict) and isinstance(base.get("thread_id"), str)
                and type(base.get("end_ordinal_exclusive")) is int and base["end_ordinal_exclusive"] == start
                and type(base.get("end_byte_offset")) is int and base["end_byte_offset"] > 0,
                "原生父段线程、排他上界或字节位置无效")
        require(set(base) <= {"thread_id", "end_ordinal_exclusive", "end_byte_offset", "prefix_sha256",
                              "offset_basis"} and base.get("offset_basis", "parent_decoded_bytes") ==
                "parent_decoded_bytes", "未知父段边界语义")
        bases[start] = base
    require(0 in starts, "缺少原生父链首段")
    sequence = sorted(starts)
    # A second possible parent, including a discarded suffix of an ancestor,
    # must not be silently resolved by sorting or by preferring the newest file.
    parents = {end: [] for end in bases}
    for start in sequence[:-1]:
        path = starts[start]
        possible = {n for n in bases if n > start}
        max_size = max(bases[n]["end_byte_offset"] for n in possible)
        size, digest = 0, sha256()
        with opened(path, stamps[path]) as (stream, _):
            for number, line in enumerate(stream, start + 1):
                size += len(line)
                if size > max_size or not line.endswith(b"\n"):
                    break
                digest.update(line)
                if number in possible and size == bases[number]["end_byte_offset"]:
                    parents[number].append((start, size, digest.hexdigest()))
                if size == max_size:
                    break
    order = []
    for i, start in enumerate(sequence):
        cut = None
        if i + 1 < len(sequence):
            end = sequence[i + 1]
            require(len(parents[end]) == 1 and parents[end][0][0] == start, "父段缺失、截点不符或候选不唯一")
            require(bases[end]["thread_id"] == ids.get(starts[start], thread),
                    "直接父段身份与物理日志不符")
            _, offset, digest = parents[end][0]
            require(bases[end].get("prefix_sha256", digest) == digest, "父段前缀摘要不符")
            cut = dict(lines=end - start, offset=offset, digest=digest)
        order.append((starts[start], ("ordinal-" + str(start)) if start else None, cut))
    return order


def arrange(paths, root, thread, instance):
    require(paths and thread, "缺会话日志")
    parts, stamps, seen, heads = {}, {}, set(), {}
    for p in paths:
        stamp = stamps[p] = identity(p)
        key = tuple(stamp[:2])
        require(key not in seen, "日志段重复")
        seen.add(key)
        with opened(p, stamp) as (source, _):
            head = parse(source.readline())
        heads[p] = head
        meta = head["payload"]
        require("history_base" not in head, "父段字段位置异常")
        require(
            head["type"] == "session_meta"
            and meta.get("id") == thread
            and Path(meta["cwd"]).is_absolute()
            and Path(meta["cwd"]).resolve() == root,
            "项目或会话不匹配",
        )
        require(not instance or meta.get("instance", instance) == instance, "项目实例不符")
        require(
            not any(meta.get(k) for k in ("forked_from", "forked_from_id", "forked_from_thread_id")),
            "分叉需独立核实",
        )
        require(
            type(meta.get("format_version", 1)) is int
            and meta.get("format_version", 1) == 1
            and not any(
                k in meta
                for k in (
                    "parent_id",
                    "parent_segment_id",
                    "continuation",
                    "resumed_from",
                    "parent_thread_id",
                )
            ),
            "未知日志格式或续段标识，需适配",
        )
        sid = meta.get("segment_id")
        parent = meta.get("parent")
        require(sid is None or (isinstance(sid, str) and sid.strip()), "段 ID 无效")
        require(parent is None or sid, "缺段 ID")
        if sid in parts:
            # Same physical path is never allowed twice. Equal independent copies
            # of an explicitly named segment may be replayed by an export.
            def file_hash(path):
                digest = sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        digest.update(block)
                return digest.digest()

            require(file_hash(p) == file_hash(parts[sid][0]), "同一段 ID 存在矛盾来源")
            continue
        parts[sid if sid is not None else len(parts)] = (p, parent, meta.get("instance"))
    require(len({row[2] for row in parts.values()}) == 1, "段实例不一致")
    if any(header_profile(h["payload"]) for h in heads.values()):
        require(all("ordinal" in h and "segment_id" not in h["payload"] for h in heads.values()),
                "分页日志缺少全局序号或混用显式父链")
    if any("history_base" in h["payload"] or ("ordinal" in h and h["payload"].get("segment_id") is None)
           for h in heads.values()):
        return native_order(heads, stamps, thread), stamps, False
    if all(type(k) is int for k in parts):
        return [(p, None, None) for p in paths], stamps, len(paths) > 1
    require(all(isinstance(k, str) for k in parts), "缺少接续元数据")
    children = {}
    for sid, (_, parent, _) in parts.items():
        if parent is None:
            continue
        require(isinstance(parent, dict) and parent.get("segment_id") in parts, "缺失父段")
        prev = parent["segment_id"]
        require(parent.get("thread_id", thread) == thread and prev not in children, "跨线程父段或多末端")
        require(all(type(parent.get(k)) is int and parent[k] > 0 for k in ("lines", "offset")), "缺少父段完整截点")
        children[prev] = (sid, parent)
    heads = [k for k, v in parts.items() if v[1] is None]
    require(len(heads) == 1, "活动链首段不唯一或循环")
    order = []
    sid = heads[0]
    while sid is not None:
        child, cut = children.get(sid, (None, None))
        order.append((parts[sid][0], sid, cut))
        sid = child
    require(len(order) == len(parts), "存在断链或循环")
    return order, stamps, False


def records(paths, root, thread, cursor=None, end=None, instance=None):
    """Count header lines too. Check logical and decoded-byte boundaries together."""
    c = cursor if cursor is not None else {}
    order, stamps, legacy = arrange(paths, root, thread, instance)
    c.update(
        unlinked=legacy, segments=len(order), segment_replays=len(paths) - len(order), excluded_tail_bytes=0
    )
    require(not legacy, "多段缺父链，不能推算先后或保存新锁")
    # A floor contains decoded byte positions and digests, independent of file
    # identity. A checked full copy may rotate, but it must keep the same past.
    anchors = c.get("anchors", [])
    pending = sum(len(prefix) for prefix in anchors)
    c["pending"] = pending
    require(all(len(prefix) <= len(order) for prefix in anchors), "缺少曾核实的日志末段")
    proof = []
    total = 0
    responses = {}
    for idx, (path, sid, cut) in enumerate(order, 1):
        stamp = stamps[path]
        positions = {}
        for prefix in anchors:
            if idx <= len(prefix):
                segment, lines, offset, digest = prefix[idx-1]
                require(segment == sid, "历史段标识或顺序不一致")
                if idx < len(prefix):
                    require(cut and (lines, offset) == (cut["lines"], cut["offset"]), "已核实的父段边界变化")
                positions.setdefault(lines, []).append((offset, digest))

        def verify_prefix():
            for size, expected in positions.pop(pos, ()):
                require(offset == size and digest.hexdigest() == expected, "历史日志前缀变化，不能确认接续")
                c["pending"] -= 1

        with opened(path, stamp) as (source, packed):
            offset = pos = 0
            digest = sha256()
            prev = c.get("previous")
            if (
                idx == len(order)
                and not packed
                and prev
                and prev["file"] == stamp[:2]
                and prev["chain"] == proof
                and prev["sid"] == sid
                and 0 < prev["offset"] <= stamp[2]
            ):
                remaining = prev["offset"]
                while remaining:
                    block = source.read(min(remaining, 1 << 20))
                    require(block, "前缀读取异常")
                    digest.update(block)
                    remaining -= len(block)
                if digest.hexdigest() == prev["digest"]:
                    offset, pos = prev["offset"], prev["lines"]
                    c["ordinal"] = prev.get("ordinal", False)
                    responses = dict(prev.get("response_digests", {}))
                    c.update(resumed=True, state=prev["state"])
                    if prev.get("profile"):
                        c["profile"] = prev["profile"]
                    total += pos
                    verify_prefix()
                else:
                    digest = sha256()
                    source.seek(0)
            while not cut or pos < cut["lines"]:
                line = source.readline()
                if not line:
                    break
                pos += 1
                offset += len(line)
                require(not cut or offset <= cut["offset"], "父段截点不在完整行边界")
                if (not line.endswith(b"\n") and not cut and not packed and not c.get("pending")
                        and pos > 1 and identity(path) == stamp):
                    c["complete_before_tail"] = [[k,n,o,h] for k,_,n,o,h in proof] + [
                        [sid, pos-1, offset-len(line), digest.hexdigest()]]
                event = parse(line)
                if total == 0:
                    c["ordinal"] = "ordinal" in event
                if "ordinal" in event:
                    require(c.get("ordinal"), "全局序号缺首段起点")
                if c.get("ordinal"):
                    require(type(event.get("ordinal")) is int and event["ordinal"] == total, "全局序号不连续")
                require(event.get("thread_id", thread) == thread, "跨线程事件")
                if instance:
                    require(event["payload"].get("instance", instance) == instance, "事件实例不符")
                require((event["type"] == "session_meta") == (pos == 1), "混入其他会话")
                if pos == 1:
                    c["profile"] = header_profile(event["payload"])
                if c.get("profile"):
                    require(event["payload"].get("session_id", thread) == thread, "跨会话事件")
                    require(not (event["type"] == "event_msg" and
                                 event["payload"].get("type") == "thread_rolled_back"),
                            "存在未支持的回退记录，需核实有效历史")
                require(event["payload"].get("thread_id", thread) == thread, "跨线程事件")
                if event["type"] == "token_usage_record":
                    payload = event["payload"]
                    rid = payload.get("response_id")
                    c["response_replay"] = False
                    if isinstance(rid, str) and rid and "usage" in payload:
                        key = sha256(rid.encode()).hexdigest()
                        value = sha256(json.dumps(payload["usage"], sort_keys=True).encode()).hexdigest()
                        c["response_replay"] = bool(rid.strip()) and key in responses
                        require(responses.setdefault(key, value) == value, "重复响应冲突")
                digest.update(line)
                verify_prefix()
                total += 1
                c["at"] = [idx, pos]
                if event["type"] == "compacted" and not c.get("pending") and not cut:
                    c["compaction_prefix"] = [[k,n,o,h] for k,_,n,o,h in proof] + [
                        [sid, pos, offset, digest.hexdigest()]]
                if end is None or total <= end:
                    yield event
                if end and total >= end and idx == len(order) and not c["pending"]:
                    break
            require(not positions, "历史前缀被截断，缺少已核实的位置")
            require(pos and (not cut or (offset == cut["offset"] and pos == cut["lines"])), "父段截点不符或缺少完整记录")
            if cut and "digest" in cut:
                require(digest.hexdigest() == cut["digest"], "读取时父段前缀发生变化")
            if cut:
                if packed:
                    for block in iter(lambda: source.read(65536), b""):
                        c["excluded_tail_bytes"] += len(block)
                else:
                    c["excluded_tail_bytes"] += stamp[2] - offset
            if idx == len(order) and not packed:
                c["next"] = dict(
                    file=stamp[:2],
                    sid=sid,
                    chain=list(proof),
                    offset=offset,
                    digest=digest.hexdigest(),
                    lines=pos, ordinal=c.get("ordinal", False), response_digests=responses,
                    profile=c.get("profile"),
                )
            proof.append([sid, stamp[:2], pos, offset, digest.hexdigest()])
            c["at"] = [idx, pos]
    require(all(identity(p) == stamps[p] for p in paths), "读取时日志发生变化")
    c["tip"] = sha256(json.dumps(proof).encode()).hexdigest()
    c["lines"] = total
    c["file_prefix"] = dict(lines=total, segments=len(proof), sha256=sha256(
        json.dumps([[sid, n, b, h] for sid, _, n, b, h in proof]).encode()).hexdigest())
    c["prefix"] = [[sid, pos, offset, digest] for sid, _, pos, offset, digest in proof]
