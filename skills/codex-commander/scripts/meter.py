"""Deduplicated per-response accounting, separate from window eligibility."""
from workspace import require

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")


def counts(usage):
    result = {k: usage.get(k) for k in FIELDS}
    for k, value in result.items():
        if k == "cached_input_tokens" and value is None:
            continue
        require(type(value) is int and value >= 0, "用量字段缺失或异常")
    require(result["input_tokens"] + result["output_tokens"] == result["total_tokens"]
            and (result["cached_input_tokens"] or 0) <= result["input_tokens"], "用量无法对账")
    return result


def delta(end, start):
    d = {k: None if None in (end[k], start[k]) else end[k] - start[k] for k in FIELDS}
    return counts(d)


def combine(values):
    values = list(values)
    if not values:
        return None
    result = {k: sum(v[k] for v in values) if all(v[k] is not None for v in values)
              else None for k in FIELDS}
    cache = result["cached_input_tokens"]
    result["uncached_input_tokens"] = None if cache is None else result["input_tokens"] - cache
    return result


def report(paths, root, thread, start, end=None):
    """One caller-verified contiguous interval (exclusive start, inclusive end)."""
    from runtime import records
    require(start >= 0 and (end is None or end > start), "区间错误")
    responses, snapshots = {}, []
    gaps = set()
    last = None
    i = 0
    for i, event in enumerate(records(paths, root, thread, end=end), 1):
        kind, p = event["type"], event["payload"]
        if kind == "token_usage_record":
            key = p.get("response_id")
            require(p.get("thread_id", thread) == thread and isinstance(key, str) and key,
                    "响应身份未知")
            value = counts(p["usage"])
            if key in responses:
                require(responses[key][1] == value, "重复响应冲突")
            else:
                responses[key] = (i, value)
        elif kind == "event_msg" and p.get("type") == "token_count":
            try:
                cur = counts(p["info"]["total_token_usage"])
                if cur != last:
                    if last is not None:
                        step = delta(cur, last)
                        if i > start and p["info"].get("last_token_usage"):
                            recent = counts(p["info"]["last_token_usage"])
                            if any(step[k] != recent[k] for k in FIELDS if k != "cached_input_tokens"):
                                gaps.add("存在未分段用量")
                    last = cur
                    snapshots.append((i, cur))
            except (ValueError, TypeError, KeyError, AttributeError):
                gaps.add("累计读数不连续")
        elif kind == "compacted" and i > start:
            if not responses:
                gaps.add("压缩用量覆盖待核")
    require(i >= start and (not end or i >= end), "区间超出日志")
    included = [v for n, v in responses.values() if n > start]
    before = [v for n, v in snapshots if n <= start]
    after = [v for n, v in snapshots if n > start]
    measured = None
    boundary = max((n for n, _ in snapshots if n <= start), default=0)
    pending = any(boundary < n <= start for n, _ in responses.values())
    if pending:
        gaps.add("起点跨未配对响应，不能用累计差额")
    elif after:
        if start and not before:
            gaps.add("缺起始累计值")
        elif "累计读数不连续" not in gaps:
            measured = delta(after[-1], before[-1]) if before else after[-1]
    if included:
        total = combine(included)
        if not measured or not total or total["total_tokens"] != measured["total_tokens"]:
            gaps.add("逐响应与累计覆盖不同，已单列累计口径")
        source = "responses"
    else:
        total = measured
        source = "cumulative"
    if not total:
        gaps.add("无可归属的完整用量")
    if total and total["cached_input_tokens"] is None:
        gaps.add("缓存输入未知")
    if total:
        total = total.copy()
        total["uncached_input_tokens"] = (None if total["cached_input_tokens"] is None
                                           else total["input_tokens"] - total["cached_input_tokens"])
    return {"start": start, "end": i, "source": source, "tokens": total, "coverage": sorted(gaps),
            "responses": len(included) if included else None,
            "snapshots": len(after), "cumulative_crosscheck": measured and measured["total_tokens"]}


def rollup(data):
    """Group confirmed per-run ledger entries. Never infer ownership from timestamps."""
    from workspace import ROLES
    actors, stages, ranges, valid, unknown = {}, {}, {}, [], []
    require(isinstance(data["entries"], list) and data["run"], "缺用量区间")
    for i, row in enumerate(data["entries"], 1):
        require(row["run"] == data["run"], "混入其他需求")
        if row.get("attributed") is not True or row.get("tokens") is None:
            unknown.append(i)
            continue
        role, stage, thread = row["role"], row["stage"], row["thread"]
        start, end = row["start"], row["end"]
        require(role in ROLES and thread and stage and type(start) is int
                and type(end) is int and 0 <= start < end, "归属信息不完整")
        intervals = ranges.setdefault(thread, [])
        require(all(end <= a or start >= b for a, b in intervals), "同会话归属区间重叠")
        intervals.append((start, end))
        v = counts(row["tokens"])
        if row.get("coverage") or v["cached_input_tokens"] is None:
            unknown.append(i)
        valid.append(v)
        actors.setdefault(role, []).append(v)
        stages.setdefault(stage, []).append(v)
    return dict(run=data["run"], measured_intervals=len(valid), incomplete_rows=unknown,
                measured=combine(valid), roles={k: combine(v) for k, v in actors.items()},
                stages={k: combine(v) for k, v in stages.items()})
