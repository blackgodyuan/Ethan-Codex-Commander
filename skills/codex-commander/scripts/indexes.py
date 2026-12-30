"""Local current pointers. Only the two fixed index files have an update format."""
from hashlib import sha256
import json
import re

from runtime import fingerprint
from workspace import require

FIXED = {"overview": "overview.md", "memory": "memory/CTRL.md"}
FIELDS = ("task", "version", "evidence")
CURRENT = b"<!-- commander-current "
RESULT = b"<!-- commander-result "
UPDATE = b"<!-- commander-update "
MARKER = re.compile(rb"<!--\s*commander", re.I)


def digest(data):
    return sha256(data).hexdigest()


def load(state, rel):
    p = state / rel
    require(p.resolve() == p and not p.is_symlink(), "文件含链接或别名")
    if not p.exists():
        raise FileNotFoundError(rel)
    require(p.is_file() and p.stat().st_nlink == 1, "文件归属不唯一")
    def stamp():
        st = p.stat()
        return st.st_dev, st.st_ino, st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    before = stamp()
    data = p.read_bytes()
    require(stamp() == before and p.resolve() == p, "读取期间文件变化")
    data.decode("utf-8")
    return data


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "指针字段重复")
    return dict(pairs)


def parse_line(line, prefix, instance):
    require(line.startswith(prefix) and line.endswith(b" -->"), "受管行格式不明")
    row = json.loads(line[len(prefix):-4], object_pairs_hook=unique)
    require(isinstance(row, dict) and row.get("instance") == instance, "索引实例不符")
    require(all(isinstance(row.get(k), str) and row[k].strip() and row[k].isprintable()
                and "-->" not in row[k] for k in FIELDS), "缺任务、版本或证据")
    return row


def extract(data, instance, kind="pointer"):
    """Require one unambiguous machine block at EOF. Never interpret arbitrary prose."""
    rows = data.splitlines(keepends=True)
    matches = [n for n, line in enumerate(rows) if MARKER.search(line)]
    require(matches and matches == list(range(matches[0], len(rows))), "缺唯一受管尾段，需人工核实正文")
    prefix = RESULT if kind == "result" else CURRENT
    row = parse_line(rows[matches[0]].rstrip(b"\r\n"), prefix, instance)
    keys = {"instance", *FIELDS}
    if kind == "authority":
        keys.update(("record", "sha256"))
        if "required_indexes" in row:
            keys.add("required_indexes")
    require(set(row) == keys, "指针含争议或无效字段")
    for i in matches[1:]:
        old = row
        row = parse_line(rows[i].rstrip(b"\r\n"), UPDATE, instance)
        if kind == "authority":
            if "required_indexes" in row:
                keys.add("required_indexes")
            require(set(required({}, old)) <= set(required({}, row)), "不能删除已有必查项")
        if kind == "result":
            require(row["task"] == old["task"], "同一任务记录不能更换任务身份")
        require(set(row) == keys | {"previous"} and row["previous"] == digest(b"".join(rows[:i])),
                "历史指针截点或摘要不符")
    return row


def appended(data, instance, target):
    require(data.endswith(b"\n"), "受管指针末行不完整")
    row = dict(target, instance=instance, previous=digest(data))
    return (data + UPDATE
            + json.dumps(row, sort_keys=True).encode() + b" -->\n")


def required(cfg, source):
    extra = source.get("required_indexes", [])
    require(isinstance(extra, list) and all(isinstance(k, str) for k in extra), "权威必查清单异常")
    return sorted(set(FIXED) | set(extra) | set(cfg.get("required_indexes", [])))


def guidance(out):
    """An inspection cannot choose a record, authorize maintenance or create a grant."""
    kind = out["classification"]
    if kind == "pending":
        route, message = "resume_transaction", "保留事务和备份，原执行人核对原请求、批准与事务摘要，按原事务恢复"
    elif kind == "unmanaged":
        route, message = "owner_review", ("所有者列明候选并核实唯一权威结果、原件和全部必查项。"
            "仅在原主控已锁、仍在任且正式停写前预览 bootstrap_indexes，四份差异须单独批准")
    elif kind == "stale" and all(row["scope"] == "append_current" for row in out["preview"]):
        route, message = "pointer_review", "核实受管权威链，停写前仅预览 repair_indexes，按差异另行审批"
    elif kind == "current":
        route, message = "preflight", "核对本次任务、版本、执行人和交接预检，不能据此授权"
    else:
        route, message = "manual_review", "保全原件，逐项核对缺失文件、受管尾段、摘要和必查项，禁止自动补写"
    result = dict(route=route, authorized=False, remedy=message)
    if kind == "unmanaged":
        result["files"] = ["runs/<record>", "controller-state.md", *FIXED.values()]
    return result


def inspect(state, instance, cfg):
    out = dict(written=False, missing=[], errors=[], preview=[], sources={}, blocked=True,
               missing_markers=[], missing_files=[], markers=[])
    sources = out["sources"]
    anchor = "controller-state.md"
    source = {}
    def read(rel):
        body = load(state, rel)
        sources[rel] = digest(body)
        out["markers" if MARKER.search(body) else "missing_markers"].append(rel)
        return body
    try:
        source = extract(read(anchor), instance, "authority")
        name = source["record"]
        require(isinstance(name, str) and re.fullmatch(r"[\w-][\w.-]*\.md", name), "权威记录路径异常")
        anchor = "runs/" + name
        record = read(anchor)
        actual = extract(record, instance, "result")
        require(digest(record) == source["sha256"] and all(source[k] == actual[k] for k in FIELDS),
                "任务原文摘要、版本或证据与状态页冲突")
        out["authoritative"] = {k: actual[k] for k in FIELDS}
        out["record"] = anchor
    except FileNotFoundError:
        out["missing_files"].append(anchor)
        out["errors"].append(dict(file=anchor, issue="缺少权威文件"))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        out["errors"].append(dict(file=anchor, issue=str(exc)))
    out["required"] = required(cfg, source)
    declared = set(source.get("required_indexes", []))
    if set(out["required"]) - set(FIXED) - declared:
        out["errors"].append(dict(file="controller-state.md", issue="自定义必查项须同时列入权威状态页"))
    out["pointers"] = {}
    for key in out["required"]:
        if not re.fullmatch(r"[\w-][\w.-]*", key):
            out["errors"].append(dict(file=key, issue="必查名称无法安全定位"))
            continue
        rel = FIXED.get(key, "indexes/" + key + ".md")
        try:
            data = read(rel)
            old = extract(data, instance)
            value = out["pointers"][key] = {k: old[k] for k in FIELDS}
            if "authoritative" in out and value != out["authoritative"]:
                out["preview"].append(dict(pointer=key, file=rel, old=value, new=out["authoritative"],
                                           basis=anchor, previous=sources[rel],
                                           scope="append_current" if key in FIXED else "manual"))
        except FileNotFoundError:
            out["missing"].append(key)
            out["missing_files"].append(rel)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            out["errors"].append(dict(file=rel, issue=str(exc)))
    out["blocked"] = bool(out["preview"] or out["errors"] or out["missing"])
    invalid = any(e["file"] not in out["missing_markers"] for e in out["errors"])
    out["classification"] = ("missing_files" if out["missing_files"] else "invalid" if invalid else
                             "unmanaged" if not out["markers"] else "partial" if out["missing_markers"] else
                             "stale" if out["preview"] else "current")
    if (state / "index-pending.json").exists() or (state / "index-pending.json").is_symlink():
        out["classification"] = "pending"
    out["guidance"] = guidance(out)
    out["digest"] = fingerprint([instance, out["required"], sources])
    return out
