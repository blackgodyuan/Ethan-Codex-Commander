"""Durable evidence inside control.json. All mutations run under the project lock."""
from pathlib import PurePosixPath
from evidence import FACTS, PROOF, complete, acceptance, ready, table, pointers
from runtime import fingerprint
from workspace import require

BASE = ("task", "version", "source", "artifact", "driver", "controller", "environment")
CODE = ("deploy", "migrate", "push", "merge", "commit")
DEFAULT_ROOTS = {
    "CTRL": [
        ".commander/runs",
        ".commander/handoffs",
        ".commander/overview.md",
        ".commander/controller-state.md",
        ".commander/decisions.md",
        ".commander/roster.md",
    ],
    "QA": ["tests"],
    "PM": [".commander/product"],
    "REV": [],
    "FE": ["frontend"],
    "BE": ["backend"],
    "OPS": ["ops"],
}


def texts(values):
    return (
        isinstance(values, list)
        and values
        and all(isinstance(v, str) and v.strip() for v in values)
        and len(set(values)) == len(values)
    )


def key(d):
    return fingerprint([d["task"], d["version"]])


def candidate(doc, d):
    entry = doc.get("candidates", {}).get(key(d))
    require(entry and doc["latest"][d["task"]] == d["version"], "候选未冻结或已有更新版本")
    return entry


def same_version(a, b):
    return all(a.get(k) == b.get(k) for k in ("task", "version"))


def verify_indexes(root, d, cfg, actual=None):
    import indexes
    if actual is None:
        actual = indexes.inspect(root / ".commander", d["instance"], cfg)
    require(not actual["blocked"], "持久化索引缺失、过时或权威依据冲突")

    index = d.get("index", {})
    require(
        d.get("indexes_verified") is True
        and same_version(index.get("authoritative", {}), d)
        and not pointers(index, actual["required"])["blocked"]
        and all(index["authoritative"].get(k) == actual["authoritative"][k] for k in indexes.FIELDS),
        "缺少权威记录或当前索引过时",
    )


def freeze(doc, d):
    b = d["candidate"]
    require(
        complete(b, BASE)
        and same_version(b, d)
        and b["controller"] == d["thread"]
        and texts(b.get("implementers"))
        and texts(b.get("cases"))
        and type(b.get("pm")) is bool
        and not b.get("receipts")
        and complete(d, ("evidence",)),
        "缺少确认的候选基线",
    )
    specs = b.get("tests")
    require(isinstance(specs, dict) and set(specs) == set(b["cases"]), "逐项冻结测试范围")
    for case, spec in specs.items():
        require(
            complete(spec, FACTS)
            and spec["case"] == case
            and all(spec[k] == b[k] for k in BASE if k != "controller")
            and texts(spec.get("artifacts"))
            and b["artifact"] in spec["artifacts"],
            "构建或用例基线不符",
        )
    require(
        b["pm"]
        or not any(
            job["task"] == d["task"] and job["identity"][2] == "PM" and job["state"] != "cancelled"
            for job in doc.get("jobs", {}).values()
        ),
        "产品参与的实现须冻结产品验收",
    )
    implemented = {
        x["thread"]
        for x in doc.get("writes", {}).values()
        if same_version(x, d) and x.get("role") in ("BE", "FE")
    }
    require(implemented.issubset(b["implementers"]), "冻结清单遗漏实际实现人")
    entries = doc.setdefault("candidates", {})
    require(key(d) not in entries, "候选不可覆盖")
    require(not any(x["state"] == "active" for x in doc.get("writes", {}).values()), "先结束本轮写入")
    require(
        not any(
            x["scope"]["task"] == d["task"] and x["state"] == "unknown" for x in doc["operations"].values()
        ),
        "仍有未知结果",
    )
    for grant in doc["grants"].values():
        if grant["scope"]["task"] == d["task"] and grant["scope"]["version"] != d["version"]:
            grant["active"] = False
    entries[key(d)] = dict(base=b, signed=[], approval=d["approval"], evidence=d["evidence"])
    doc.setdefault("latest", {})[d["task"]] = d["version"]
    return {"candidate_id": fingerprint(b)}


def matches_test(spec, row):
    return (
        all(row.get(k) == spec[k] for k in FACTS)
        and ready(row)
        and sorted(b["artifact"] for b in row["builds"]) == sorted(spec["artifacts"])
    )


def current_receipts(entry):
    # A new failure never closes an earlier finding, including another reviewer's.
    latest, failures = {}, {}
    for event in entry["signed"]:
        r = event["row"]
        key = (r["role"], r["case"])
        for item in event["resolves"]:
            failures.pop(item, None)
        if r["result"] == "pass":
            latest[key] = r
        else:
            latest.pop(key, None)
            failures[event["id"]] = r
    return list(latest.values()) + list(failures.values())


def sign(doc, d, actor):
    entry = candidate(doc, d)
    b, r = entry["base"], d["receipt"]
    role = actor["role"]
    methods = {"QA": "run", "REV": "review", "PM": "accept"}
    require(
        role in methods
        and complete(r, PROOF + ("case",))
        and role == r["role"]
        and r["actor"] == actor["thread"]
        and r["case"] == d["target"]
        and (r["case"] in b["cases"] if role == "QA" else r["case"] == role)
        and all(r.get(k) == b[k] for k in BASE if k != "controller")
        and r["environment"] == d["environment"]
        and r["method"] == methods[role]
        and r["result"] in ("pass", "failed", "fail", "blocked", "conflict")
        and r["actor"] not in b["implementers"] + [b["controller"], r["reviewer"]]
        and r.get("independent") is True,
        "签收资格或冻结基线不符",
    )
    rid = fingerprint(r)
    require(all(x["id"] != rid for x in entry["signed"]), "重复签收")
    if role == "QA":
        spec = b["tests"][r["case"]]
        require(all(r.get(k) == spec[k] for k in FACTS), "用例指纹不符")
        if r["result"] == "pass":
            require(matches_test(spec, r), "构建或驱动已变化")
    previous = [x for x in entry["signed"] if x["row"]["role"] == role and x["row"]["case"] == r["case"]]
    last = previous[-1] if previous else None
    resolves = []
    if last:
        require(all(x["row"]["evidence"] != r["evidence"] for x in previous), "复核必须使用新证据")
        if r["result"] == "pass":
            expected = {fingerprint(row) for row in current_receipts({"signed": previous})}
            refs = d.get("resolves")
            resolves = refs if isinstance(refs, list) else [refs]
            require(
                texts(resolves) and set(resolves) == expected and complete(d, ("recheck_basis",)),
                "须明确复核全部未决结论",
            )
    if role == "QA":
        job = doc.get("jobs", {}).get(d.get("job"))
        if job is not None or r["result"] == "pass":
            require(
                job
                and job["state"] == "active"
                and job["seat"] == d["seat"]
                and job["generation"] == actor["generation"]
                and job["thread"] == actor["thread"]
                and same_version(job, r)
                and job["unit"] == r["case"]
                and job["prior"] == (last and last["id"]),
                "缺少本次 QA 主责实跑任务",
            )
            job.update(state="done", evidence=r["evidence"])
    entry["signed"].append(
        dict(
            id=rid,
            row=r,
            grant=d["grant"],
            generation=actor["generation"],
            resolves=resolves,
            basis=d.get("recheck_basis"),
            job=d.get("job"),
        )
    )
    return dict(recorded=True, receipt_id=rid)


def verify_candidate(doc, d, supplied=None):
    entry = candidate(doc, d)
    b = entry["base"]
    require(not entry.get("invalid"), "冻结后发生写入，须重新冻结新版本")
    rows = current_receipts(entry)
    if supplied is not None:
        require(
            {k: v for k, v in supplied.items() if k != "receipts"} == b
            and sorted(map(fingerprint, supplied["receipts"])) == sorted(map(fingerprint, rows)),
            "缺少受控岗位签收或与冻结范围不符",
        )
    require(
        all(r["result"] == "pass" for r in rows) and acceptance(dict(b, receipts=rows))["status"] == "passed",
        "独立验收尚未完成",
    )
    require(
        not any(
            j["state"] == "active" and (name == "writes" or j["task"] == d["task"])
            for name in ("jobs", "writes")
            for j in doc.get(name, {}).values()
        ),
        "仍有在途工作",
    )
    for case in b["cases"]:
        runs = [
            j
            for j in doc.get("jobs", {}).values()
            if same_version(j, d) and j["identity"][2] == "QA" and j["unit"] == case
        ]
        latest = next(
            x for x in reversed(entry["signed"]) if x["row"]["role"] == "QA" and x["row"]["case"] == case
        )
        require(runs and latest["job"] == max(runs, key=lambda j: j["sequence"])["job"], "最后一次测试尚无有效结果")
    return fingerprint([b, rows])


def dispatch(doc, d, receiver):
    require(complete(d, ("unit",)) and receiver["role"] != "CTRL", "缺少派单工作项")
    role = receiver["role"]
    jobs = doc.setdefault("jobs", {})
    identity = [d["task"], d["version"], role, d["unit"]]
    related = [j for j in jobs.values() if j["identity"] == identity]
    related.sort(key=lambda j: j["sequence"])
    require(not any(j["state"] == "active" for j in related), "同一工作项已在途")
    if related:
        require(
            d.get("repeat_of") == related[-1]["job"]
            and complete(d, ("basis", "new_objective"))
            and d["basis"] != related[-1].get("basis"),
            "重复派单，先核实已完成结果与新增目标",
        )
    prior = None
    if role == "PM" and key(d) in doc.get("candidates", {}):
        require(candidate(doc, d)["base"]["pm"], "应更新冻结范围并安排产品验收")
    if role == "QA":
        entry = candidate(doc, d)
        spec = entry["base"]["tests"].get(d["unit"])
        require(
            not entry.get("invalid")
            and spec
            and matches_test(spec, d.get("test", {}))
            and complete(d, ("build_evidence",)),
            "构建、自检或驱动待核",
        )
        require(receiver["thread"] not in entry["base"]["implementers"], "实现人不能独立实跑")
        prior = next(
            (
                x["id"]
                for x in reversed(entry["signed"])
                if x["row"]["role"] == "QA" and x["row"]["case"] == d["unit"]
            ),
            None,
        )
    jid = fingerprint([identity, len(related), d["grant"]])
    jobs[jid] = dict(
        identity=identity,
        sequence=len(related),
        job=jid,
        state="active",
        task=d["task"],
        version=d["version"],
        thread=receiver["thread"],
        generation=receiver["generation"],
        unit=d["unit"],
        seat=d["target"],
        grant=d["grant"],
        prior=prior,
        basis=d.get("basis"),
        objective=d.get("new_objective"),
        build_evidence=d.get("build_evidence"),
    )
    return dict(eligible=True, job=jid)


def finish(doc, d):
    group = "jobs" if "job" in d else "writes"
    row = doc[group][d.get("job", d.get("write"))]
    require(
        same_version(row, d)
        and row["state"] == "active"
        and complete(d, ("evidence",))
        and d.get("stopped") is True
        and (d["thread"] == row["thread"] or (d["seat"] == "CTRL" and d.get("verified_stop") is True)),
        "停写或范围未核实",
    )
    require(group != "jobs" or row["identity"][2] != "QA" or d.get("cancelled") is True, "QA 用签收完成，取消不等于通过")
    row.update(state="cancelled" if d.get("cancelled") else "done", evidence=d["evidence"])
    return {"state": row["state"]}


def path(value):
    p = PurePosixPath(value)
    require(
        value == str(p)
        and not p.is_absolute()
        and p.parts
        and ".." not in p.parts
        and "\\" not in value
        and ":" not in value,
        "须为规范项目相对路径",
    )
    return p


def check_write(root, doc, d, cfg, target):
    name = path(d["target"])
    require((root / name).resolve() == root / name, "写域含链接或别名")
    roots = cfg.get("write_roots", {}).get(target["role"], DEFAULT_ROOTS[target["role"]])
    require(any(path(r) == name or path(r) in name.parents for r in roots), "不在岗位写域")
    require(
        target["role"] != "CTRL"
        or (
            d.get("administrative") is True
            and any(path(r) == name or path(r) in name.parents for r in DEFAULT_ROOTS["CTRL"])
        ),
        "主控只维护协调记录",
    )
    if target["role"] != "CTRL":
        require(not any(op["state"] == "unknown" for op in doc["operations"].values()), "在途操作未核实")
    scopes = [
        g["scope"]
        for gid, g in doc["grants"].items()
        if gid != d["grant"] and g["active"] and g["scope"]["operation"] == "write"
    ]
    scopes.extend(x for x in doc.get("writes", {}).values() if x["state"] == "active")
    for other in scopes:
        q = path(other["target"].casefold())
        p = path(d["target"].casefold())
        require(same_version(other, d) and q != p and q not in p.parents and p not in q.parents, "已有写入或在途需求")


def close(root, doc, d, cfg):
    verify_indexes(root, d, cfg)
    task = d["task"]
    require(doc.get("latest", {}).get(task) == d["version"], "无本轮任务或版本不符")
    require(key(d) not in doc.get("closed", {}), "该版本已收尾")
    require(
        not any(
            g["active"]
            and g["scope"]["task"] == task
            and g["scope"]["operation"] in ("dispatch", "write", "sign", "accept")
            for g in doc["grants"].values()
        ),
        "待执行职责须结清或明确撤回",
    )
    if (
        any(e["base"]["task"] == task for e in doc.get("candidates", {}).values())
        or any(
            j["task"] == task and j["state"] != "cancelled" and j["identity"][2] in ("QA", "FE", "BE")
            for j in doc.get("jobs", {}).values()
        )
        or any(w["task"] == task and w["role"] in ("FE", "BE", "QA") for w in doc.get("writes", {}).values())
    ):
        verify_candidate(doc, d)
    for op in doc["operations"].values():
        if op["scope"]["task"] == task or not doc["persistent"]:
            require(
                op["state"] == "not_applied" or (op["state"] == "done" and op.get("review")), "仍有未知或未经独立复核的结果"
            )
    for name in ("jobs", "writes"):
        require(
            not any(
                r["state"] == "active" and (r["task"] == task or not doc["persistent"])
                for r in doc.get(name, {}).values()
            ),
            "在途工作未核实",
        )
    require(all(t["phase"] == "complete" for t in doc["transfers"].values()), "交接未完成")
    doc.setdefault("closed", {})[key(d)] = d["index"]["authoritative"]


def operation_key(scope):
    return fingerprint([scope[k] for k in ("environment", "version", "operation", "target")])


def external_grant(doc, d, fields):
    k = operation_key(fields)
    for op in doc["operations"].values():
        require(
            op["state"] != "unknown"
            or any(op["scope"][x] != fields[x] for x in ("target", "environment", "operation")),
            "原操作结果未知，禁止重放",
        )
    old = doc["operations"].get(k)
    if old:
        require(
            old["state"] == "not_applied"
            and d.get("retry_of") == old.get("attempt_id")
            and d["approval"]
            not in {x["approval"] for x in doc["grants"].values() if operation_key(x["scope"]) == k},
            "须在确认未发生后重新授权，禁止重放",
        )
    require(
        not any(x["active"] and operation_key(x["scope"]) == k for x in doc["grants"].values()), "该操作已有有效授权"
    )
    if fields["operation"] in CODE:
        require(complete(d, ("candidate_id",)), "授权须指定候选摘要")
        return dict(candidate_id=d["candidate_id"])
    if fields["operation"] == "update_record":
        r = d["record"]
        require(table(r)["action"] == "preview" and r["current"]["id"] == fields["target"], "更新目标不符")
        return dict(record=r)
    return {}


def intent(doc, d, fields, grant):
    k = operation_key(fields)
    prior = doc["operations"].get(k)
    require(
        not any(
            x["state"] == "unknown"
            and all(x["scope"][f] == fields[f] for f in ("target", "environment", "operation"))
            for x in doc["operations"].values()
        ),
        "原操作结果未知，禁止重放",
    )
    require(
        not prior or (prior["state"] == "not_applied" and grant.get("retry_of") == prior.get("attempt_id")),
        "不得重放",
    )
    attempt = fingerprint([doc["instance"], k, d["grant"], doc["revision"]])
    row = dict(scope=fields, grant=d["grant"], state="unknown", actor=d["thread"], attempt_id=attempt)
    if d["operation"] in CODE:
        require(isinstance(d.get("candidate"), dict), "缺少冻结候选")
        row["candidate"] = verify_candidate(doc, d, d["candidate"])
        require(grant["candidate_id"] == fingerprint(candidate(doc, d)["base"]), "候选与批准不一致")
    if d["operation"] == "update_record":
        require(
            fingerprint(grant["record"]) == fingerprint(d["record"])
            and table(d["record"])["action"] == "preview",
            "与审批不符",
        )
        row["record"] = d["record"]
    if prior:
        doc.setdefault("attempt_history", {})[prior["attempt_id"]] = prior
    doc["operations"][k] = row
    grant["active"] = False
    return dict(key=k, attempt_id=attempt, state="unknown", external_executed=False)


def readback(doc, d, row):
    require(
        complete(d, ("attempt_id", "evidence"))
        and row.get("attempt_id") == d["attempt_id"]
        and d["evidence"] not in doc.get("readbacks", {}),
        "核查回执未绑定当前尝试或已使用",
    )
    if row["scope"]["operation"] == "update_record":
        record = row["record"]
        require(
            isinstance(d.get("after"), dict)
            and (
                table(dict(record, after=d["after"]))["action"] == "verified"
                if d["result"] == "done"
                else fingerprint(d["after"]) == fingerprint(record["current"])
            ),
            "实际整行回读不符",
        )
        row["after"] = d["after"]
    doc.setdefault("readbacks", {})[d["evidence"]] = row["attempt_id"]
