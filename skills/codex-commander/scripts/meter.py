"""Deduplicated per-response accounting, separate from window eligibility."""
from workspace import require
from runtime import advance, fingerprint, window_state

METER_VERSION = 7
COUNTER_GAP = "累计读数不连续"
FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")


def counts(usage):
    result = {k: usage.get(k) for k in FIELDS}
    for k, value in result.items():
        if k == "cached_input_tokens" and value is None:
            continue
        require(type(value) is int and value >= 0, "用量字段缺失或异常")
    require(
        result["input_tokens"] + result["output_tokens"] == result["total_tokens"]
        and (result["cached_input_tokens"] or 0) <= result["input_tokens"],
        "用量无法对账",
    )
    reasoning = usage.get("reasoning_output_tokens")
    if reasoning is not None:
        require(type(reasoning) is int and 0 <= reasoning <= result["output_tokens"], "推理用量异常")
        result["reasoning_output_tokens"] = reasoning
    return result


def delta(end, start):
    d = {k: None if None in (end[k], start[k]) else end[k] - start[k] for k in FIELDS}
    if all("reasoning_output_tokens" in x for x in (end, start)):
        d["reasoning_output_tokens"] = end["reasoning_output_tokens"] - start["reasoning_output_tokens"]
    return counts(d)


def combine(values):
    values = list(values)
    if not values:
        return None
    result = {k: sum(v[k] for v in values) if all(v[k] is not None for v in values) else None for k in FIELDS}
    if all("reasoning_output_tokens" in v for v in values):
        result["reasoning_output_tokens"] = sum(v["reasoning_output_tokens"] for v in values)
    cache = result["cached_input_tokens"]
    result["uncached_input_tokens"] = None if cache is None else result["input_tokens"] - cache
    return result


def cache_digest(entry):
    try:
        state = entry["state"]
        return fingerprint(dict(entry, state=dict(state, gaps=sorted(state["gaps"]))))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def report(paths, root, thread, start, end=None, instance=None, detail=False, cache=None, anchors=None):
    """Optional caller-owned in-memory cache. No log text, no implicit disk writes."""
    from chain import records
    from copy import deepcopy

    require(type(start) is int and start >= 0 and (end is None or (type(end) is int and end > start)), "区间错误")
    sig = fingerprint([METER_VERSION, str(root), instance, thread])
    data = dict(responses={}, snapshots=[], gaps=set(), replays=[], compactions=[], lines=0,
                prefixes=[(0, sig)], known={})
    c = {"state": data, "anchors": anchors or []}
    if (cache and not anchors and end is None and cache.get("signature") == sig and cache.get("digest")
            and cache_digest(cache.get("next")) == cache["digest"]):
        c["previous"] = deepcopy(cache.get("next"))
    try:
        for event in records(paths, root, thread, c, end=end, instance=instance):
            data = c["state"]
            data["lines"] += 1
            i = data["lines"]
            kind, p = event["type"], event["payload"]
            replayed_transition = False
            if c.get("profile"):
                if "window_state" not in data:
                    data["window_state"] = window_state()
                state = data["window_state"]
                before = state["replays"]
                advance(state, event, c["at"], None, 100, 0, None, c["profile"], c.get("response_replay", False))
                replayed_transition = state["replays"] != before
                require(not state.get("window_conflict"), "用量窗口冲突")
            # Bind cuts to the same accounting history, without exporting client
            # message text, thread contents, paths or individual response IDs.
            prefixes = data["prefixes"]
            prefixes.append((i, fingerprint([prefixes[-1][1], i, event])))
            if kind == "token_usage_record":
                key = p.get("response_id")
                require(isinstance(key, str) and key.strip(), "响应身份未知")
                value = counts(p["usage"])
                responses = data["responses"]
                if key in responses:
                    require(responses[key][1] == value, "重复响应冲突")
                    data["replays"].append(i)
                else:
                    responses[key] = (i, value)
            elif kind == "event_msg" and p.get("type") == "token_count":
                snapshots = data["snapshots"]
                try:
                    cur = counts(p["info"]["total_token_usage"])
                    for field, value in cur.items():
                        if value is not None:
                            require(value >= data["known"].get(field, 0), COUNTER_GAP)
                            data["known"][field] = value
                    if snapshots:
                        last = snapshots[-1][1]
                        step = delta(cur, last)
                        if last != cur and p["info"].get("last_token_usage"):
                            recent = counts(p["info"]["last_token_usage"])
                            if any(step[k] != recent[k] for k in step.keys() & recent.keys()
                                   if step[k] is not None and recent[k] is not None):
                                data["gaps"].add((i, "存在未分段用量"))
                    snapshots.append((i, cur))
                except (ValueError, TypeError, KeyError, AttributeError):
                    data["gaps"].add((i, COUNTER_GAP))
            elif (kind == "compacted" and not replayed_transition and p.get("status", "completed") == "completed"
                  and p.get("success", True) is True and not p.get("error")):
                data["compactions"].append(i)
        data = c["state"]
        require(not c["unlinked"], "多段缺父链，不能合并计量")
        if cache is not None and end is None and c.get("next"):
            nxt = dict(c["next"], state=deepcopy(data))
            cache.update(signature=sig, next=nxt, digest=cache_digest(nxt))
    except (ValueError, TypeError, KeyError, OSError, AttributeError) as error:
        return dict(
            start=start,
            thread=thread,
            end=None,
            source="unknown",
            tokens=None,
            coverage=[str(error)],
            responses=None,
            chain="partial",
            last_checked=c.get("at"),
        )
    i = data["lines"]
    require(i >= start and (end is None or i >= end), "区间超出日志")
    gaps = {reason for n, reason in data["gaps"] if n > start or reason == COUNTER_GAP}
    responses = data["responses"]
    included = [v for n, v in responses.values() if n > start]
    before = [(n, v) for n, v in data["snapshots"] if n <= start]
    after = [(n, v) for n, v in data["snapshots"] if n > start]
    measured = None
    boundary = before[-1][0] if before else 0
    if any(boundary < n <= start for n, v in responses.values()):
        gaps.add("起点跨未配对响应，不能用累计差额")
    elif after:
        # Line 1 is always the verified session header. A cut immediately
        # after it is equivalent to starting at the log origin.
        if start > 1 and not before:
            gaps.add("缺起始累计值")
        elif COUNTER_GAP not in gaps:
            try:
                measured = delta(after[-1][1], before[-1][1]) if before else after[-1][1]
            except ValueError:
                gaps.add(COUNTER_GAP)
    if not included and any(n > start for n in data["replays"]):
        measured = None
        gaps.add("仅有重放，无法将累计量归入此段")
    if not included and any(n > start for n in data["compactions"]):
        gaps.add("压缩用量覆盖待核")
    if included:
        total = combine(included)
        if not measured or any(total.get(k) != v for k, v in measured.items()):
            gaps.add("逐响应与累计覆盖不同，已单列累计口径")
        source = "responses"
    else:
        total = combine([measured]) if measured else None
        source = "cumulative" if total else "unknown"
    if not total:
        gaps.add("无可归属的完整用量")
    cache_tokens = total and total["cached_input_tokens"]
    if total and cache_tokens is None:
        gaps.add("缓存输入未知")
    if total and "reasoning_output_tokens" not in total:
        gaps.add("推理明细未知")
    diff = total["total_tokens"] - measured["total_tokens"] if included and measured else None
    out = dict(
        thread=thread,
        start=start,
        end=i,
        source=source,
        tokens=total,
        coverage=sorted(gaps),
        responses=len(included) or None,
        replays=sum(n > start for n in data["replays"]),
        snapshots=len(after),
        cumulative_crosscheck=measured and measured["total_tokens"],
        difference=diff,
        file_prefix=c["file_prefix"],
        excluded_tail_bytes=c["excluded_tail_bytes"],
        segments=c["segments"],
        segment_replays=c["segment_replays"],
        uncached_plus_output=total["total_tokens"] - cache_tokens if cache_tokens is not None else None,
        cache_rate=cache_tokens / total["input_tokens"]
        if cache_tokens is not None and total["input_tokens"]
        else None,
    )
    history = data["prefixes"]
    proof = out["lineage"] = dict(origin=sig, left=next(h for n, h in reversed(history) if n <= start),
                                  right=history[-1][1])
    proof["digest"] = interval_digest(out)
    if detail:
        out["detail"] = [dict(line=n, tokens=v) for n, v in responses.values() if n > start]
        out["snapshot_delta"] = measured
    return out


def interval_digest(row):
    """Detect stale/mixed report fields. This is not a signature or proof of client identity."""
    p = row["lineage"]
    return fingerprint([p["origin"], p["left"], p["right"], row["thread"], row["start"], row["end"],
                        row["source"], row["tokens"], row["responses"], row["coverage"], row.get("file_prefix")])


def compatible(row, data):
    p = row.get("lineage")
    if not isinstance(p, dict) or not all(isinstance(p.get(k), str) and len(p[k]) == 64
                                          for k in ("origin", "left", "right", "digest")):
        return False
    if "root" in data or "instance" in data:
        if p["origin"] != fingerprint([METER_VERSION, data.get("root"), data.get("instance"), row["thread"]]):
            return False
    return (row.get("source") in ("cumulative", "responses", "unknown")
            and all(k in row for k in ("tokens", "responses", "coverage"))
            and interval_digest(row) == p["digest"])


def rollup(data):
    """Select one accounting basis per verified thread before adding stage or role totals."""
    from workspace import ROLES

    require(isinstance(data["entries"], list) and data["run"], "缺用量区间")
    actors, stages, groups, gaps, sources = {}, {}, {}, {}, {}
    valid, unassigned, excluded, incomplete = [], [], [], set()
    partial = set()

    def exclude(i, reason):
        incomplete.add(i)
        excluded.append(dict(row=i, reason=reason))

    for i, row in enumerate(data["entries"], 1):
        require(row["run"] == data["run"], "混入其他需求")
        attributed = row.get("attributed") is True
        if not attributed:
            unassigned.append(i)
            if "thread" not in row:
                exclude(i, "归属待核")
                continue
            # A verified log interval of unknown ownership still determines
            # the measurement basis. Never assign its snapshot to a neighbour.
        thread = row["thread"]
        require(isinstance(thread, str) and thread.strip(), "会话身份缺失")
        if row.get("chain") == "partial":
            partial.add(thread)
            exclude(i, "日志链待核")
            continue
        start, end = row.get("start"), row.get("end")
        if row.get("tokens") is None and (end is None or start == end):
            exclude(i, "区间未计量")
            continue
        require(type(start) is int and type(end) is int and 0 <= start < end, "区间信息错误")
        if attributed:
            require(row["role"] in ROLES and isinstance(row["stage"], str) and row["stage"].strip(),
                    "归属信息不完整")
        groups.setdefault(thread, []).append((i, row))

    for thread, group in groups.items():
        group.sort(key=lambda item: item[1]["start"])
        compatible_chain = thread not in partial and all(compatible(row, data) for _, row in group)
        for (_, before), (_, after) in zip(group, group[1:]):
            a, b = before["end"], after["start"]
            require(a <= b, "同会话归属区间重叠")
            if a < b:
                gaps.setdefault(thread, []).append([a, b])
            if compatible_chain and before["lineage"]["right"] != after["lineage"]["left"]:
                compatible_chain = False
        if not compatible_chain or thread in gaps:
            for i, _ in group:
                exclude(i, "来源、口径或区间不连续，按相同有效链重新计量")
            continue

        # A cumulative snapshot may *precede* its response record. An adjacent
        # cut makes nonoverlapping line numbers insufficient proof of disjoint use.
        kinds = {row["source"] for _, row in group}
        basis = "responses" if "responses" in kinds else "cumulative" if "cumulative" in kinds else "unknown"
        if basis == "cumulative" and any(COUNTER_GAP in row["coverage"] for _, row in group):
            for i, _ in group:
                exclude(i, COUNTER_GAP)
            continue
        sources[thread] = basis
        for i, row in group:
            if row.get("attributed") is not True:
                exclude(i, "归属待核")
            elif row["source"] == "unknown" or row["tokens"] is None:
                exclude(i, "无有效计量")
            elif row["source"] != basis:
                exclude(i, "同会话已有逐响应口径，累计仅作交叉核对")
            else:
                v = counts(row["tokens"])
                if row["coverage"] or v["cached_input_tokens"] is None:
                    incomplete.add(i)
                valid.append(v)
                actors.setdefault(row["role"], []).append(v)
                stages.setdefault(row["stage"], []).append(v)
    return dict(
        unassigned=unassigned,
        excluded=sorted(excluded, key=lambda x: x["row"]),
        gaps=gaps,
        sources=sources,
        run=data["run"],
        measured_intervals=len(valid),
        incomplete_rows=sorted(incomplete),
        measured=combine(valid),
        roles={k: combine(v) for k, v in actors.items()},
        stages={k: combine(v) for k, v in stages.items()},
    )
