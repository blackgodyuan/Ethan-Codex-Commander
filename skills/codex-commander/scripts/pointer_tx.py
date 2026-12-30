"""Journal a single, separately approved append to existing current pointers."""
import json
import os
import uuid

import handoff
from indexes import CURRENT, FIELDS, FIXED, appended, digest, inspect, load, unique
from runtime import fingerprint
from workspace import require

PENDING = "index-pending.json"


def pending(state):
    path = state / PENDING
    return path.exists() or path.is_symlink()


def recoverable(state, key, command):
    journal = json.loads(read_published(state, PENDING), object_pairs_hook=unique)
    tx = journal["tx"]
    proposal = tx["plan"]
    action = proposal.get("action", "repair_indexes")
    if action == "bootstrap_indexes":
        from bootstrap import recoverable as check_bootstrap
        check_bootstrap(state, journal, key, command)
        return
    require(command in ("status", "doctor", action) and fingerprint(tx) == journal["digest"]
            and proposal["binding"]["instance"] == json.loads(load(state, "identity.json"))["instance"]
            and key in tx["backups"], "缺少可验证的索引恢复事务")
    check_files(state, tx)


def stage(path, body):
    return path.with_name(".pointer-publish-" + digest(body))


def publish(path, data):
    # A crash after link() may leave two names. Only a byte-identical,
    # transaction-specific staging name is eligible for cleanup on resume.
    tmp = stage(path, data)
    if not tmp.exists():
        with tmp.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    require(load(path.parent, tmp.name) == data, "发布暂存文件有变化")
    os.link(tmp, path)
    tmp.unlink()


def read_published(state, rel, expected=None, retire=False):
    path = state / rel
    require(path.resolve() == path and path.is_file(), "待核事务文件异常")
    if path.stat().st_nlink == 2:
        body = path.read_bytes()
        tmp = stage(path, body)
        require(tmp.resolve() == tmp and tmp.is_file() and tmp.samefile(path)
                and (digest(body) == expected or rel == PENDING), "未知硬链接，保留现场")
        if retire:
            tmp.unlink()
        else:
            return body
    return load(state, rel)


def plan(state, doc, cfg, binding):
    current = inspect(state, doc["instance"], cfg)
    require(not current["errors"] and not current["missing"] and current["preview"],
            "没有可安全维护的差异，先只读核实 current_indexes")
    target = current["authoritative"]
    require(all(target[k] == binding[k] for k in ("task", "version")), "任务或版本有争议")
    for row in current["preview"]:
        require(row["pointer"] in FIXED, "自定义索引不授予写权")
        old = load(state, row["file"])
        require(digest(old) == row["previous"], "预览时指针变化")
        row["expected"] = digest(appended(old, doc["instance"], target))
    return dict(binding=binding, before=fingerprint(doc), revision=doc["revision"], settings=fingerprint(cfg),
                target=target, sources=current["sources"], changes=current["preview"])


MEMORY = "maintain_memory_index"


def memory_binding(root, doc, cfg, d, resume):
    from control import eligible, nonempty
    from copy import deepcopy
    nonempty(d, "task", "version", "evidence", "generation")
    seat = doc["seats"]["CTRL"]
    require(doc["enabled"] and doc["schema"] == 2 and d["seat"] == seat["role"] == "CTRL"
            and seat["status"] == "active" and not seat["temporary"]
            and seat["thread"] == d["thread"] and seat["generation"] == d["generation"]
            and d["thread"] not in doc["locks"] and doc.get("latest", {}).get(d["task"]) == d["version"]
            and all(d.get(k) is True for k in ("authorized", "authority_verified", "identity_verified",
                    "inflight_checked", "owner_verified", "source_verified", "history_verified")),
            "须由在任、未锁、未停写的主控核实登记任务与证据")
    require(type(d["revision"]) is int and d["revision"] == doc["revision"], "登记修订变化")
    proof = d.get("resume_proof") if resume else None
    current = d
    observed = None
    if proof is not None:
        fields = {"policy", "latest_verified"}
        fields.update({"context"} if "context" in d else {"files", "tip"})
        require(isinstance(proof, dict) and fields <= set(proof)
                and set(proof) <= fields | {"overlimit", "approval", "transaction"},
                "续办只补充当前日志、末端与容量证据或超限续办批准")
        current = dict(d, **{k: proof[k] for k in fields})
        if proof.get("overlimit") is True and "context" in d:
            import continuation
            snapshot = deepcopy(doc)
            observed = continuation.inspect(root, snapshot, current, "controller", cfg)
            continuation.recheck(snapshot)
            require(observed["compactions"] >= observed["cap"] > 0, "未核实原人真实次数到限")
        elif proof.get("overlimit") is True:
            # The original approved transaction must already exist. Independently
            # recompute the crossing, without accepting a caller-supplied lock.
            from pathlib import Path
            from runtime import scan
            require(proof["latest_verified"] is True and proof["tip"] and proof["files"], "须核对超限末端")
            observed = scan([Path(p) for p in proof["files"]], root, d["thread"], "controller", cfg,
                            dict(instance=doc["instance"], expected_tip=proof["tip"],
                                 history_floor=doc.get("floors", {}).get(d["thread"])))
            require(observed.get("chain") == "verified_prefix" and observed.get("tip") == proof["tip"]
                    and observed.get("lock", {}) and observed["lock"]["reason"] in ("threshold", "extra_compaction"),
                    "缺少原人实际超限的最新完整证据")
    if not observed:
        import continuation
        trial = deepcopy(doc)
        eligible(root, trial, current, "CTRL", cfg)
        continuation.recheck(trial)
    return dict(instance=doc["instance"], thread=d["thread"], generation=d["generation"],
                approval=d["approval"], task=d["task"], version=d["version"], evidence=d["evidence"]), observed


def memory_bytes(old, instance, target):
    if b"<!-- commander-" in old:
        return appended(old, instance, target)
    prefix = old if not old or old.endswith(b"\n") else old + b"\n"
    return prefix + CURRENT + json.dumps(dict(target, instance=instance), sort_keys=True).encode() + b" -->\n"


def memory_plan(state, doc, cfg, binding, request):
    current = inspect(state, doc["instance"], cfg)
    rel = FIXED["memory"]
    target = {k: binding[k] for k in FIELDS}
    require(current.get("authoritative") == target and current["pointers"].get("overview") == target
            and set(current["missing"]) <= {"memory"}
            and all(r["pointer"] == "memory" for r in current["preview"])
            and all(r["file"] == rel for r in current["errors"]), "先核实任务、状态页、总览和自定义必查项")
    missing = "memory" in current["missing"]
    old = b"" if missing else load(state, rel)
    previous = None if missing else digest(old)
    require(current["sources"].get(rel) == previous and current["pointers"].get("memory") != target
            and (not current["errors"] or b"<!-- commander-" not in old), "主控记忆已一致、已变化或结构不明确")
    row = dict(pointer="memory", file=rel, previous=previous, new=target,
               old=current["pointers"].get("memory"), scope="create" if missing else "append",
               expected=digest(memory_bytes(old, doc["instance"], target)))
    proof = (["count-v1", request["context"], request["policy"]] if "context" in request
             else [request["tip"], request["files"], request["policy"]])
    return dict(action=MEMORY, binding=binding, revision=doc["revision"], before=fingerprint(doc),
                settings=fingerprint(cfg), sources={**current["sources"], rel:previous}, changes=[row],
                target=target, proof=fingerprint(proof),
                request=request["request"])


def check_files(state, tx, require_done=False):
    proposal = tx["plan"]
    files = {row["file"]: row for row in proposal["changes"]}
    if proposal.get("action") == MEMORY:
        require(set(files) == {FIXED["memory"]} and len(proposal["changes"]) == 1,
                "日常维护仅限主控记忆指针")
    require(set(tx["backups"]) == set(files) and set(files) <= set(FIXED.values())
            and set(files) <= set(proposal["sources"]), "备份与授权文件集合不符")
    for rel, original in proposal["sources"].items():
        if rel not in files:
            require(digest(load(state, rel)) == original, "权威依据或其他索引变化，保留事务")
            continue
        row = files[rel]
        require(FIXED.get(row["pointer"]) == rel and original == row["previous"], "事务写域不符")
        backup = state / tx["backups"][rel]
        require(backup.parent == state and backup.name.startswith(".pointer-")
                and len(backup.name) == len(".pointer-") + 32
                and not backup.is_symlink(), "备份路径异常")
        if original is None:
            require(proposal.get("action") == MEMORY and not backup.exists(), "仅可首次建立主控记忆")
        if backup.exists():
            require(digest(load(state, backup.name)) == original, "备份被并发修改")
        if not (state / rel).exists() and not (state / rel).is_symlink():
            require(not require_done and (original is None or backup.is_file()), "索引缺失，保留事务")
            continue
        actual = digest(read_published(state, rel, row["expected"]))
        require(actual == row["expected"] or (not require_done and actual == original and not backup.exists()),
                "指针出现第三方更新，保留双方现场")


def write_one(state, tx, row):
    proposal, rel = tx["plan"], row["file"]
    path, backup = state / rel, state / tx["backups"][rel]
    if path.exists() and digest(read_published(state, rel, row["expected"], True)) == row["expected"]:
        return
    if row["previous"] is None:
        require(proposal.get("action") == MEMORY and rel == FIXED["memory"], "建档写域异常")
        path.parent.mkdir(mode=0o700, exist_ok=True)
        old = b""
    else:
        if not backup.exists():
            require(digest(load(state, rel)) == row["previous"], "旧指针变化")
            path.rename(backup)
        old = load(state, backup.name)
        require(digest(old) == row["previous"], "并发改动，保留原件")
    render = memory_bytes if proposal.get("action") == MEMORY else appended
    data = render(old, proposal["binding"]["instance"], proposal["target"])
    require(digest(data) == row["expected"] and path.resolve() == path, "预期指针或归属不符")
    publish(path, data)
    require(load(state, rel) == data, "指针回读不符")


def repair(root, doc, d, cfg, apply):
    from control import nonempty, persist, read
    state = root / ".commander"
    path = state / PENDING
    nonempty(d, "request", "approval", "thread")
    is_memory = d["action"] == MEMORY
    existing = pending(state)
    if not is_memory:
        require(d["thread"] in doc["locks"] and d["thread"] == doc["seats"]["CTRL"]["thread"]
                and d["generation"] == doc["seats"]["CTRL"]["generation"]
                and d["handoff"] not in doc["transfers"], "只允许仍在任、已锁定且未正式停写的原主控")
        require(d["origin"]["thread"] == d["thread"] and d.get("owner_verified") is True, "原代或文件归属未核")
    quiet_args = dict(d, handoff=None) if is_memory else d
    handoff.quiet(root, doc, quiet_args, resume_indexes=existing)
    prior = next((r for r in doc["history"] if r["request"] == d["request"]), None)
    ignored = {"revision", "resume_proof"} if is_memory else {"revision"}
    signature = fingerprint({k: v for k, v in d.items() if k not in ignored})
    if prior:
        require(prior["action"] == d["action"] and prior["digest"] == signature, "请求号冲突")
        if not existing:
            return dict(replay=True, applied=False, eligible=False, revision=doc["revision"])
    terms = dict(d, revision=doc["revision"]) if prior else d
    observed = None
    if is_memory:
        require(existing or "resume_proof" not in d, "仅原事务可以提供补充证据")
        if prior:
            binding = prior["plan"]["binding"]
        else:
            binding, observed = memory_binding(root, doc, cfg, terms, existing)
    else:
        binding = handoff.appointment(doc, terms, None)
    if existing:
        journal = json.loads(read_published(state, PENDING), object_pairs_hook=unique)
        tx = journal["tx"]
        require(fingerprint(tx) == journal["digest"] and tx["request"] == d["request"], "待恢复事务或请求号不符")
        proposal = tx["plan"]
        require(proposal.get("action", "repair_indexes") == d["action"]
                and proposal["binding"] == binding and proposal["settings"] == fingerprint(cfg)
                and (prior or proposal["before"] == fingerprint(doc)), "授权、实例、配置或登记变化")
        check_files(state, tx, require_done=bool(prior))
    elif is_memory:
        proposal = memory_plan(state, doc, cfg, binding, d)
    else:
        # Identity evidence is separate from the right to start new work.
        # Recovery of an already journaled request never needs a fresh log tip.
        proofs = {}
        for field in ("origin", "receiver"):
            person = d[field]
            result = handoff.evidence(root, doc, person, cfg)
            prefix = result.get("file_prefix")
            require(prefix and person.get("latest_verified") is True and not result.get("window_conflict")
                    and (result.get("chain") == "verified_prefix" or result.get("capacity_gap"))
                    and (not person.get("tip") or person["tip"] == result.get("tip"))
                    and person.get("file_prefix", prefix) == prefix, "日志发生变化或存在矛盾，须重新核对")
            proofs[field] = prefix
        from continuation import recheck
        recheck(doc)
        proposal = plan(state, doc, cfg, binding)
        proposal["proofs"] = proofs
    key = fingerprint(proposal)
    if existing:
        require(tx["signature"] == signature, "只能恢复原批准的同一请求")
    supplement = {}
    if observed:
        require(existing and not prior and is_memory, "超限权限不能启动事务")
        proof = d["resume_proof"]
        renewal = fingerprint([key, signature, doc["revision"], observed["file_prefix"], observed["lock"]])
        if apply:
            nonempty(proof, "approval")
            require(proof.get("transaction") == renewal and proof["approval"] not in
                    (d["approval"], d["maintenance_approval"]), "须用户另行单独批准本次超限续办")
            supplement = dict(overlimit_approval=proof["approval"], overlimit_transaction=renewal,
                              observed_lock=observed["lock"], verified_prefix=observed["file_prefix"])
        else:
            supplement = dict(overlimit_transaction=renewal, observed_lock=observed["lock"],
                              verified_prefix=observed["file_prefix"])
    if not apply:
        return dict(applied=False, eligible=False, transaction=key, resume=existing, plan=proposal,
                    revision=doc["revision"], **supplement)
    nonempty(d, "maintenance_approval")
    require(d["maintenance_approval"] != d["approval"] and d.get("user_request") is True
            and d.get("transaction") == key, "须单独批准本次差异并核对预览摘要")
    if existing:
        read_published(state, PENDING, retire=True)
    else:
        tx = dict(plan=proposal, request=d["request"], signature=signature,
                  backups={r["file"]: ".pointer-" + uuid.uuid4().hex for r in proposal["changes"]})
        publish(path, json.dumps(dict(tx=tx, digest=fingerprint(tx))).encode())

    def verify_inputs():
        require(read(state, doc["instance"]) == doc and
                fingerprint(json.loads(load(state, "settings.json"))) == proposal["settings"]
                and json.loads(load(state, "identity.json"))["instance"] == doc["instance"]
                and json.loads(load(state, PENDING)) == dict(tx=tx, digest=fingerprint(tx)),
                "登记、配置或事务已变化")
        handoff.quiet(root, doc, quiet_args, resume_indexes=True)

    if not prior:
        for row in proposal["changes"]:
            verify_inputs()
            check_files(state, tx)
            write_one(state, tx, row)
        verify_inputs()
        check_files(state, tx, require_done=True)
        require(not inspect(state, doc["instance"], cfg)["blocked"], "索引仍不一致")
        if observed:
            from control import remember
            remember(doc, d["thread"], observed)
        doc["history"].append(dict(action=d["action"], request=d["request"], digest=signature,
                                   thread=d["thread"], task=d["task"], approval=d["approval"],
                                   maintenance_approval=d["maintenance_approval"], transaction=key, plan=proposal, **supplement))
        persist(state, doc)
    verify_inputs()
    check_files(state, tx, require_done=True)
    for backup in tx["backups"].values():
        (state / backup).unlink(missing_ok=True)
    path.unlink()
    return dict(applied=not prior, replay=bool(prior), eligible=False, revision=doc["revision"],
                transaction=key, external_executed=False, verified=True)
