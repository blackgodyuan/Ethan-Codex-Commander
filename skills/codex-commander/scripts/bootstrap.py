"""One owner-approved, append-only initialization of four existing historical documents."""
import json
import os
from pathlib import Path
import re

import handoff
import indexes
from manage import idle
from pointer_tx import PENDING, pending, publish, read_published
from runtime import fingerprint
from workspace import require

ACTION = "bootstrap_indexes"
BASE = {"root", "instance", "action", "request", "revision", "actor_kind", "executor", "approval",
        "authorized", "identity_verified", "authority_verified", "owner_verified", "source_verified",
        "history_verified", "inflight_checked", "pending", "origin", "record", "candidates", "result",
        *indexes.FIELDS}
APPROVED = {"transaction", "user_request", "maintenance_approval", "approval_file"}


def documents(record):
    require(isinstance(record, str) and re.fullmatch(r"[\w-][\w.-]*\.md", record), "任务文件名无效")
    return ["runs/" + record, "controller-state.md", "overview.md", "memory/CTRL.md"]


def candidates(state, names, instance):
    """Only caller-named records. Human evidence, never filename or mtime, selects one."""
    require(isinstance(names, list) and names and len(names) == len(set(names)), "须列明不重复的候选记录")
    rows = []
    for name in names:
        rel = documents(name)[0]
        row = dict(record=name)
        try:
            data = indexes.load(state, rel)
            row.update(sha256=indexes.digest(data), status="unmanaged")
            if indexes.MARKER.search(data):
                row.update(status="managed", result=indexes.extract(data, instance, "result"))
        except FileNotFoundError:
            row.update(status="missing")
        except (ValueError, OSError, KeyError, TypeError):
            row.update(status="invalid")
        rows.append(row)
    return rows


def identify(state, rel):
    st = (state / rel).stat()
    return [st.st_dev, st.st_ino]


def render(old, instance, target, kind):
    boundary = b"\n" if old and not old.endswith(b"\n") else b""
    marker = indexes.RESULT if kind == "result" else indexes.CURRENT
    addition = boundary + marker + json.dumps(dict(target, instance=instance), sort_keys=True).encode() + b" -->\n"
    data = old + addition
    indexes.extract(data, instance, kind)
    return addition, indexes.digest(data)


def prepare(state, doc, cfg, d):
    files = documents(d["record"])
    current = indexes.inspect(state, doc["instance"], cfg)
    require(not any(x["action"] in (ACTION, "repair_indexes", "maintain_memory_index")
                    for x in doc["history"]), "已有受管事务历史，禁止重复首次建档")
    require(doc.get("latest", {}).get(d["task"], d["version"]) == d["version"], "登记版本冲突")
    choices = candidates(state, d["candidates"], doc["instance"])
    require(d["record"] in d["candidates"] and all(x["status"] in ("managed", "unmanaged") for x in choices),
            "候选不完整或损坏，先核对原文")
    target = {k: d[k] for k in indexes.FIELDS}
    for row in choices:
        if "result" in row:
            require(row["result"]["task"] != d["task"], "该任务已有受管结果，禁止重复建档")
    extra = sorted(set(current["required"]) - set(indexes.FIXED))
    require(all(current["pointers"].get(k) == target for k in extra),
            "自定义必查项缺失或冲突，建档不授予修改权限")
    require(not any(x["file"] not in files for x in current["errors"]), "必查索引错误")
    sources = {**current["sources"], **{"runs/"+r["record"]: r["sha256"] for r in choices}}
    changes = []
    kinds = ("result", "authority", "pointer", "pointer")
    for rel, kind in zip(files, kinds):
        old = indexes.load(state, rel)
        require(not indexes.MARKER.search(old), "已有或可疑受管标记，需独立核实，禁止补写")
        require(sources.get(rel) == indexes.digest(old), "预览时原文有变化")
        value = target
        if kind == "authority":
            value = dict(target, record=d["record"], sha256=changes[0]["expected"], required_indexes=extra)
        addition, expected = render(old, doc["instance"], value, kind)
        changes.append(dict(file=rel, previous=sources[rel], expected=expected, addition=addition.decode(),
                            identity=identify(state, rel)))
    return dict(action=ACTION, binding=d, before=fingerprint(doc), settings=fingerprint(cfg),
                identity=indexes.digest(indexes.load(state, "identity.json")), sources=sources,
                choices=choices, required=current["required"], changes=changes)


def owner_approval(root, d, key):
    """A separately supplied private local record. Never generate approval in this command."""
    path = Path(d["approval_file"])
    require(path.is_absolute() and path.resolve() == path and root not in path.parents
            and path.suffix == ".json" and path.is_file(), "须使用项目外独立批准文件")
    parent = path.parent.stat()
    require(parent.st_uid == os.geteuid() and parent.st_mode & 0o077 == 0,
            "批准文件必须位于项目所有者的私有目录")
    st = path.stat()
    require(st.st_uid == os.geteuid() == root.stat().st_uid and st.st_mode & 0o077 == 0
            and st.st_size <= 16384, "须由项目目录属主使用受保护的批准文件")
    raw = indexes.load(path.parent, path.name)
    after = path.stat()
    require((st.st_dev, st.st_ino, st.st_ctime_ns) == (after.st_dev, after.st_ino, after.st_ctime_ns),
            "读取时批准文件发生变化")
    expected = {k: d[k] for k in ("action", "instance", "executor", "request", "maintenance_approval")}
    require(json.loads(raw, object_pairs_hook=indexes.unique) == dict(expected, transaction=key)
            and d["transaction"] == key and d["user_request"] is True
            and d["approval"] != d["maintenance_approval"], "须单独批准本次准确的首次建档差异")
    return indexes.digest(raw)


def exclusive_move():
    """Return a no-replace move, or stop before creating a journal."""
    import ctypes
    import sys
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename = libc.renamex_np
        def move(src, dst):
            return rename(src, dst, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        def move(src, dst):
            return rename(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise ValueError("本机无排他移动能力，暂停建档")
    def checked_move(src, dst):
        if move(os.fsencode(src), os.fsencode(dst)) != 0:
            err = ctypes.get_errno()
            raise OSError(err, "排他备份失败，保留现场 " + os.strerror(err))
    return checked_move


def backup_dir(state, key):
    return state / "recovery" / ("bootstrap-" + key)


def validate(state, journal, done=False, retire=False):
    """Check a contiguous publication prefix, including the moved-but-not-published boundary."""
    tx = journal["tx"]
    plan = tx["plan"]
    d = plan["binding"]
    key = fingerprint(plan)
    require(fingerprint(tx) == journal["digest"] and d["action"] == plan["action"] == ACTION
            and d["root"] == str(state.parent) and tx["request"] == d["request"]
            and indexes.digest(indexes.load(state, "identity.json")) == plan["identity"],
            "建档事务或项目身份冲突")
    folder = backup_dir(state, key)
    require(folder.resolve() == folder and not folder.is_symlink() and not folder.parent.is_symlink()
            and (not folder.parent.exists() or folder.parent.is_dir())
            and (not folder.exists() or (folder.is_dir() and folder.stat().st_mode & 0o077 == 0
                                         and folder.stat().st_uid == os.geteuid())),
            "建档备份路径异常")
    files = documents(d["record"])
    extra = set(plan["required"]) - set(indexes.FIXED)
    require(all(re.fullmatch(r"[\w-][\w.-]*", k) for k in extra)
            and set(indexes.FIXED) <= set(plan["required"]), "必查清单变化")
    sources = set(files) | {documents(name)[0] for name in d["candidates"]}
    sources.update("indexes/" + key + ".md" for key in extra)
    require([r["file"] for r in plan["changes"]] == files and set(plan["sources"]) == sources,
            "建档读写范围变化")
    for rel, original in plan["sources"].items():
        if rel not in files:
            require(indexes.digest(indexes.load(state, rel)) == original, "候选或自定义索引变化")
    states = []
    target = {k: d[k] for k in indexes.FIELDS}
    for i, row in enumerate(plan["changes"]):
        rel = files[i]
        path, backup = state / rel, folder / str(i)
        require(path.resolve() == path and not path.is_symlink() and not backup.is_symlink(), "建档目标含链接")
        moved = backup.exists()
        source = backup if moved else path
        old = indexes.load(source.parent, source.name)
        require(indexes.digest(old) == row["previous"] == plan["sources"][rel]
                and identify(source.parent, source.name) == row["identity"], "原文或备份发生变化，保留现场")
        kind = ("result", "authority", "pointer", "pointer")[i]
        value = target
        if i == 1:
            value = dict(target, record=d["record"], sha256=plan["changes"][0]["expected"],
                         required_indexes=sorted(extra))
        addition, expected = render(old, d["instance"], value, kind)
        require(addition.decode() == row["addition"] and expected == row["expected"], "事务预期内容冲突")
        if moved and path.exists():
            require(read_published(state, rel, expected, retire) == old + addition, "有第三方变更，保留双方")
            status = "done"
        elif moved:
            status = "moved"
        else:
            status = "original"
        require(not states or states[-1] == "done" or status == "original", "建档顺序异常")
        states.append(status)
    require(not done or all(x == "done" for x in states), "建档未完成")
    return states


def recoverable(state, journal, rel, command):
    require(command in ("status", "doctor", ACTION), "须恢复原建档事务")
    steps = validate(state, journal)
    files = documents(journal["tx"]["plan"]["binding"]["record"])
    require(rel in files and steps[files.index(rel)] == "moved", "缺失文件无对应备份")


def execute(root, doc, d, cfg, apply):
    from control import nonempty, persist, read
    state = root / ".commander"
    require(set(d) in (BASE, BASE | APPROVED), "建档请求字段异常，不接受岗位或业务授权")
    nonempty(d, "request", "executor", "approval", "result", *indexes.FIELDS)
    require(d["actor_kind"] == "project_owner" and all(d[k] is True for k in
            ("authorized", "identity_verified", "authority_verified", "owner_verified",
             "source_verified", "history_verified", "inflight_checked")), "仅项目所有者本人可单独核实建档")
    signature = fingerprint(d)
    prior = next((r for r in doc["history"] if r["request"] == d["request"]), None)
    existing = pending(state)
    if prior:
        require(prior["action"] == ACTION and prior["digest"] == signature, "请求号冲突")
        if not existing:
            return dict(replay=True, applied=False, eligible=False, revision=doc["revision"],
                        transaction=prior["transaction"], verified=True, receipt_only=True)
    require(os.geteuid() == root.stat().st_uid and d["executor"] == "uid:" + str(os.geteuid()),
            "执行者须与当前账户及项目目录属主的 uid 一致")
    seat = doc["seats"]["CTRL"]
    require(doc["enabled"] and doc["schema"] == 2 and seat["role"] == "CTRL" and not seat["temporary"]
            and seat["status"] == "active" and seat["thread"] in doc["locks"]
            and d["origin"] == {k:seat[k] for k in ("thread","generation")}
            and d["executor"] not in {v[k] for v in doc["seats"].values() for k in ("thread","generation")}
            and type(d["revision"]) is int and doc["revision"] == d["revision"] + int(bool(prior)),
            "须在原主控仍在任、已锁且正式停写前核实本人、修订和原代")
    quiet = dict(d, handoff=None)
    handoff.quiet(root, doc, quiet, resume_indexes=existing)
    basis = {k:d[k] for k in BASE}
    if existing:
        journal = json.loads(read_published(state, PENDING), object_pairs_hook=indexes.unique)
        tx = journal["tx"]
        plan = tx["plan"]
        require(plan.get("action") == ACTION and tx["signature"] == signature and plan["binding"] == basis
                and (prior or plan["before"] == fingerprint(doc)) and plan["settings"] == fingerprint(cfg),
                "仅允许原执行人恢复同一建档事务")
        steps = validate(state, journal, done=bool(prior))
    else:
        idle(root)
        plan = prepare(state, doc, cfg, basis)
        folder = backup_dir(state, fingerprint(plan))
        require(folder.resolve() == folder and not folder.exists() and not folder.is_symlink()
                and not folder.parent.is_symlink() and (not folder.parent.exists() or folder.parent.is_dir()),
                "备份位置冲突")
        steps = ["original"] * len(plan["changes"])
    key = fingerprint(plan)
    if not apply:
        return dict(applied=False, written=False, eligible=False, resume=existing, steps=steps,
                    revision=doc["revision"], transaction=key, plan=plan)
    nonempty(d, "maintenance_approval", "approval_file")
    approval = owner_approval(root, d, key)
    move = exclusive_move()
    folder = backup_dir(state, key)
    if existing:
        require(tx["approval_sha256"] == approval and (not prior or prior["transaction"] == key),
                "原始批准或回执发生变化")
        read_published(state, PENDING, retire=True)
    else:
        tx = dict(plan=plan, signature=signature, request=d["request"], approval_sha256=approval)
        journal = dict(tx=tx, digest=fingerprint(tx))
        validate(state, journal)
        publish(state / PENDING, json.dumps(journal, sort_keys=True).encode())

    def verify(done=False):
        require(read(state, doc["instance"]) == doc and owner_approval(root, d, key) == approval
                and json.loads(indexes.load(state, PENDING), object_pairs_hook=indexes.unique) == journal
                and fingerprint(json.loads(indexes.load(state, "settings.json"))) == plan["settings"],
                "登记、文件或批准已变化")
        handoff.quiet(root, doc, quiet, resume_indexes=True)
        return validate(state, journal, done, retire=True)

    verify()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(folder.stat().st_mode & 0o077 == 0 and folder.stat().st_uid == os.geteuid(), "备份目录权限异常")
    if not prior:
        for i, row in enumerate(plan["changes"]):
            status = verify()[i]
            if status == "done":
                continue
            path, backup = state / row["file"], folder / str(i)
            if status == "original":
                require(not backup.exists() and not backup.is_symlink(), "备份冲突")
                move(path, backup)
            require(verify()[i] == "moved", "目标已变化")
            body = indexes.load(folder, str(i)) + row["addition"].encode()
            require(indexes.digest(body) == row["expected"], "建档备份已变化")
            publish(path, body)
            require(verify()[i] == "done", "建档回读失败")
        verify(True)
        result = indexes.inspect(state, doc["instance"], cfg)
        require(not result["blocked"] and result["required"] == plan["required"], "实盘索引仍有冲突")
        doc["history"].append(dict(action=ACTION, request=d["request"], executor=d["executor"],
                                   transaction=key, plan=plan, digest=signature, approval=d["approval"],
                                   maintenance_approval=d["maintenance_approval"], approval_sha256=approval))
        persist(state, doc)
    verify(True)
    (state / PENDING).unlink()
    return dict(applied=not prior, replay=bool(prior), eligible=False, revision=doc["revision"],
                transaction=key, verified=True, backup=str(folder.relative_to(state)), external_executed=False)
