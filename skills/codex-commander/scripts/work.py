"""Small, local helpers for evidence selection and role-owned notes."""
from hashlib import sha256
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from workspace import require, ROLES

BUDGETS = dict(status=300, identity=500, progress=500, tests=1000, diff=1500,
               file=2000, review=4000)
IMPORTANT = re.compile(r'fail|error|exception|panic|skip|blocked|denied|conflict|'
                       r'失败|异常|未覆盖|未通过|冲突|阻塞|越界|禁止|待核|未执行|不一致|跳过', re.I)


def summary(text, kind, start=1, budgets=None):
    """UTF-8 bytes are a conservative proxy. Label omitted lines, never infer pass."""
    lines = text.splitlines()
    size = len(text.encode())
    budget = (budgets or BUDGETS)[kind]
    require(1 <= start <= max(1, len(lines)), "范围超出原文")
    hits = [i for i, line in enumerate(lines, 1) if IMPORTANT.search(line)]
    pending = [i for i in hits if i >= start]
    page = {}
    remaining = budget
    order = range(start, len(lines)+1)
    if start == 1 and size > budget:
        order = dict.fromkeys([*hits, *order])
    for i in order:
        cost = len(lines[i-1].encode()) + len(str(i)) + 4
        if cost > remaining:
            if i == start or (not page and i in hits):
                page[i] = lines[i-1].encode()[:max(0, remaining-8)].decode("utf-8", "ignore") + "…"
                break
            continue
        remaining -= cost
        page[i] = lines[i-1]
    return dict(lines=len(lines), bytes=size, budget=budget, selected=page,
                partial=len(page) != len(lines) or any(v != lines[i-1] for i, v in page.items()),
                signals=len(hits), signal_lines=pending[:30],
                next_signal=pending[30] if len(pending)>30 else None,
                source_sha256=sha256(text.encode()).hexdigest())


def next_step(d):
    """Main controller supplies verified facts, including eligibility and dependencies."""
    if d.get("pending") or d.get("uncertain") or d.get("stopped") is not True:
        return "hold"
    if d.get("kind") not in ("resident", "temporary") or type(d.get("substantive")) is not bool:
        return "verify"
    if d["substantive"]:
        return "handoff" if d.get("locked") is True else "verify_continuation"
    if d.get("evidence_complete") is not True:
        return "hold"
    if d["kind"] == "resident":
        return "defer_successor" if d.get("locked") is True else "verify_reuse"
    if d.get("dependency") is False:
        return "check_archive"
    if (d.get("dependency") is True and d.get("locked") is False
            and all(d.get(k) is True for k in ("related", "capacity", "independent", "environment"))
            and all(isinstance(d.get(k), str) and d[k].strip()
                    for k in ("followup", "owner", "until", "review_at"))):
        return "retain_for_recheck"
    return "hold"


def pages(data):
    """Each page carries the cursor used and the next cursor, including explicit nulls."""
    pair = {}
    for group in ("active", "archived"):
        items = []
        seen = set()
        expected = None
        require(isinstance(data[group], list) and data[group], "缺少分页")
        for i, page in enumerate(data[group]):
            require(page["cursor"] == expected and expected not in seen
                    and isinstance(page["ids"], list), "缺页或分页循环")
            seen.add(expected)
            expected = page["next"]
            require(expected is None or (isinstance(expected, str) and expected.strip()), "游标无效")
            items.extend(page["ids"])
        require(expected is None, "分页未完成")
        pair[group] = items
    return pair


def memory(state, instance, data, apply=False, journal_backup=None):
    role = data["role"]
    require(role in ROLES[1:] and type(data["temporary"]) is bool, "角色无效")
    generation = data["generation"]
    require(isinstance(generation, str) and re.fullmatch(role + r"-[0-9]{3,}", generation),
            "代次不匹配")
    folder = state / "memory"
    name = (generation if data["temporary"] else role) + ".md"
    require(not folder.is_symlink(), "记忆目录异常")
    path = folder / name
    require(not path.is_symlink() and (not path.exists() or path.is_file()), "记忆文件异常")
    old = path.read_bytes() if path.exists() else None
    previous = sha256(old).hexdigest() if old is not None else None
    info = dict(file="memory/" + name, previous=previous)
    fields = (("会话", "thread"), ("需求", "task"), ("基线与验收", "goal"),
              ("边界与决策", "scope"), ("已完成", "progress"), ("证据与未覆盖", "evidence"),
              ("待办与责任人", "next"), ("核实时间", "checked_at"))
    parts = ["# " + generation, "", "项目实例 " + instance, ""]
    if "version" in data:
        require(isinstance(data["version"], str) and len(data["version"].splitlines()) == 1, "版本异常")
        parts.append("- **候选版本**　" + data["version"])
    for label, key in fields:
        value = data[key]
        require(isinstance(value, str) and value.strip() and len(value.splitlines()) == 1,
                "记忆字段须为非空单行")
        parts.append("- **" + label + "**　" + value.strip())
    body = ("\n".join(parts) + "\n").encode()
    if data.get("handoff_only") is True:
        require(len(body) <= 4096, "仅保全必要交接要点，过长材料请改用证据索引")
    info.update(changed=old != body, applied=False, expected=sha256(body).hexdigest())
    if apply:
        require(data.get("owner_verified") is True and data.get("authorized") is True
                and data["previous"] == previous, "写入范围、身份或版本未核实")
        if old != body:
            folder.mkdir(mode=0o700, exist_ok=True)
            with NamedTemporaryFile(dir=folder, delete=False) as out:
                out.write(body)
                out.flush()
                os.fsync(out.fileno())
            try:
                require(not path.is_symlink() and (path.read_bytes() if path.exists() else None) == old,
                        "记忆已变化")
                # A non-participating editor may create the file after our read.
                # Link only to an absent path. Keep a moved original on any conflict.
                backup = journal_backup or Path(out.name + ".previous")
                require(not backup.is_symlink() and not backup.exists(), "记忆备份位置有冲突")
                if old is not None:
                    path.rename(backup)
                try:
                    if old is not None:
                        require(not backup.is_symlink() and backup.read_bytes() == old,
                                "记忆已变，保留原件")
                    os.link(out.name, path)
                    require(path.read_bytes() == body, "发布记忆时有并发编辑")
                    if old is not None:
                        require(backup.read_bytes() == old, "原件已变化，保留现场")
                        if journal_backup is None:
                            backup.unlink()
                except BaseException:
                    if backup.exists() and not path.exists():
                        os.link(backup, path)
                    raise
            finally:
                if os.path.exists(out.name):
                    os.unlink(out.name)
            require(path.read_bytes() == body, "记忆回读异常")
            info["applied"] = True
    return info


def overlap(entries):
    """Input is sanitized tool text, already stripped of wrappers and changing clocks."""
    from collections import Counter, defaultdict
    histories=defaultdict(set)
    counts=Counter(e.get("response") for e in entries)
    total=matched=images=high=0
    rows=[]
    for i,e in enumerate(entries):
        scope=tuple(e[k] for k in ("role","stage","window"))
        require(all(isinstance(k,str) and k for k in scope),"缺少比较范围")
        lines=e.get("text","").splitlines()
        spans=set()
        additions=set()
        for start in range(len(lines)-4):
            fragment=lines[start:start+5]
            if sum(map(len,fragment))<120:
                continue
            sig=sha256("\n".join(fragment).encode()).digest()
            if sig in histories[scope]:
                spans.update(range(start,start+5))
            additions.add(sig)
        histories[scope].update(additions)
        chars=sum(map(len,lines))
        shared=sum(len(lines[n]) for n in spans)
        pics=e.get("images",0)
        require(type(pics) is int and pics>=0,"图片数量不明")
        images+=pics
        high+=int(chars>1000 and 2*shared>chars)
        total+=chars
        matched+=shared
        key=e.get("response")
        rows.append(dict(index=i,chars=chars,overlap=shared,images=pics,
                         attributable=bool(key and counts[key]==1 and not pics)))
    return dict(characters=total,overlap=matched,rate=matched/total if total else None,
                high=high,images=images,savings=None,detail=rows)


def efficiency(d,cfg):
    policy=cfg.get("feedback",{})
    if d["kind"]=="overlap":
        out=overlap(d["entries"])
        if not d.get("detail"):
            out.pop("detail")
        return out
    rule=d["kind"]
    limits=dict(wait=1,retry=1,screenshot=1,read=1)
    require(rule in limits and type(d["count"]) is int and d["count"]>=0,"反馈类型或数量异常")
    threshold=policy.get(rule,limits[rule])
    require(type(threshold) is int and threshold>0,"反馈配置异常")
    same=bool(d.get("fingerprint") and d["fingerprint"]==d.get("previous"))
    advice={"wait":"等待完成通知，处理独立项","retry":"保留根因，等待环境、驱动或证据变化",
            "read":"按版次和行号补差异","screenshot":"按身份定位，保留必要视觉比对和写后回读"}
    signal=same and d["count"]>=threshold
    return dict(advice=advice[rule] if signal else "核查新证据",signal=signal,
                mandatory_checks_unchanged=True,models=cfg.get("models",{}))


def record_feedback(doc, d, cfg):
    """Keep only the last evidence fingerprint for each task and tool purpose."""
    kind = d["kind"]
    require(kind in ("read", "retry", "wait", "screenshot")
            and all(isinstance(d.get(k), str) and d[k].strip()
                    for k in ("task", "version", "unit", "fingerprint")), "缺少反馈范围或证据指纹")
    from runtime import fingerprint
    key = fingerprint([d["task"], d["version"], d["seat"], kind, d["unit"]])
    events = doc.setdefault("feedback", {})
    previous = events.get(key, {})
    same = previous.get("fingerprint") == d["fingerprint"]
    count = previous["count"] + 1 if same else 0
    info = efficiency(dict(d, count=count, previous=previous.get("fingerprint")), cfg)
    events[key] = dict(fingerprint=d["fingerprint"], count=count, signaled=info["signal"])
    info["notify"] = info["signal"] and not previous.get("signaled")
    info["repeats"] = count
    return info
