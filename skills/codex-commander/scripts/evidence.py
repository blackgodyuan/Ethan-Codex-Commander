"""Read-only judgments on supplied, already attributed facts. No operation is run here."""
from workspace import require
from runtime import fingerprint

MATCH = (
    "task",
    "case",
    "scope",
    "artifact",
    "dependencies",
    "environment",
    "fixture",
    "permission",
    "driver",
    "inputs",
    "risk",
    "purpose",
)
FACTS = MATCH + ("source", "version")
PROOF = ("actor", "reviewer", "time", "evidence", "role", "method", "result")
ROUTE = {
    "question": (),
    "audit": (),
    "docs": (),
    "design": ("PM", "FE"),
    "frontend": ("FE", "QA", "REV"),
    "backend": ("BE", "QA", "REV"),
    "cross": ("PM", "OPS", "QA", "FE", "BE", "REV"),
    "release": ("OPS", "QA"),
}


def complete(d, keys):
    return all(isinstance(d.get(k), str) and d[k].strip() for k in keys)


def route(d, cfg):
    roles = list(ROUTE[d["kind"]])
    if d.get("pm") and "PM" not in roles:
        roles.append("PM")
    if d.get("migration"):
        for role in ("BE", "REV"):
            if role not in roles:
                roles.append(role)
    return dict(
        roles={k: cfg["roles"][k] for k in roles},
        models=cfg.get("models", {}),
        suggested_effort=(
            "high"
            if d.get("migration") or d["kind"] in ("cross", "release", "audit")
            else "low"
            if d["kind"] in ("question", "docs")
            else "medium"
        ),
        advice="建议仅供未指定等级的任务参考，项目指定优先，按需返回差异，不调整配置",
        changed=False,
    )


def same(row, want):
    if not complete(row, FACTS + PROOF) or row["actor"] == row["reviewer"]:
        return False
    if any(row[k] != want[k] for k in MATCH):
        return False
    if row["version"] == want["version"]:
        return row["source"] == want["source"]
    proof = want.get("unaffected", {})
    return (
        proof.get("from") == row["version"]
        and proof.get("to") == want["version"]
        and proof.get("case") == row["case"]
        and complete(proof, ("basis",))
        and proof.get("verified") is True
        and not want.get("final")
    )


def ready(d):
    builds = d.get("builds")
    return bool(
        isinstance(builds, list)
        and builds
        and all(isinstance(x, dict) for x in builds)
        and len({x.get("artifact") for x in builds}) == len(builds)
        and all(
            x.get("ready") is True and x.get("version") == d["version"] and complete(x, ("artifact",))
            for x in builds
        )
        and d.get("artifact") in {x["artifact"] for x in builds}
        and (
            "artifacts" not in d
            or (
                isinstance(d["artifacts"], list)
                and sorted(d["artifacts"]) == sorted(x["artifact"] for x in builds)
            )
        )
        and d.get("driver") == d.get("driver_end")
        and d.get("selfcheck") is True
    )


def plan_tests(d):
    """Batch duplicates reference a single planned execution, never a claimed pass."""
    planned = {}
    result = []
    for i, want in enumerate(d["requests"]):
        if not complete(want, FACTS) or not ready(want):
            result.append(dict(status="blocked", reason="构建、依赖、指纹或驱动待核"))
            continue
        rows = [r for r in d["index"] if same(r, want)]
        mandatory = any(want.get(k) for k in ("independent", "conflict", "mandatory"))
        if (
            not mandatory
            and rows
            and all(
                ready(r)
                and {b["artifact"] for b in r["builds"]} == {b["artifact"] for b in want["builds"]}
                and r["result"] == "pass"
                and r["method"] == "run"
                and r["role"] == "QA"
                and r.get("independent") is True
                and r.get("driver_end") == r["driver"]
                for r in rows
            )
        ):
            result.append(dict(status="reuse", evidence=rows[-1]["evidence"]))
            continue
        key = tuple(want[k] for k in FACTS) + tuple(sorted(b["artifact"] for b in want["builds"]))
        if want.get("independent") or key not in planned:
            result.append(dict(status="run", owner="QA"))
            if not want.get("independent"):
                planned[key] = i
        else:
            result.append(dict(status="await", request=planned[key]))
    return dict(decisions=result, planned_runs=sum(r["status"] == "run" for r in result))


def acceptance(d):
    """An independent QA run, code review and conditional product acceptance are distinct."""
    require(
        complete(d, ("task", "version", "source", "controller", "environment", "artifact", "driver"))
        and isinstance(d["implementers"], list)
        and d["implementers"]
        and isinstance(d["cases"], list)
        and d["cases"]
        and isinstance(d.get("tests"), dict)
        and set(d["tests"]) == set(d["cases"])
        and type(d["pm"]) is bool,
        "缺少冻结候选或签收范围",
    )
    forbidden = set(d["implementers"]) | {d["controller"]}
    required = {"QA": "run", "REV": "review"}
    if d["pm"]:
        required["PM"] = "accept"
    gaps = []
    signers = {}
    for role, method in required.items():
        for case in d["cases"] if role == "QA" else [role]:
            rows = [
                r
                for r in d["receipts"]
                if r.get("role") == role
                and r.get("case") == case
                and all(r.get(k) == d[k] for k in ("task", "version", "source", "environment"))
            ]
            valid = [
                r
                for r in rows
                if complete(r, PROOF)
                and r["actor"] not in forbidden
                and r["actor"] != r["reviewer"]
                and r.get("independent") is True
                and r["result"] == "pass"
                and r["method"] == method
                and r.get("artifact") == d["artifact"]
                and r.get("driver") == d["driver"]
                and (
                    role != "QA"
                    or (
                        complete(r, FACTS)
                        and ready(r)
                        and all(r[k] == d["tests"][case].get(k) for k in FACTS)
                        and sorted(b["artifact"] for b in r["builds"])
                        == sorted(d["tests"][case].get("artifacts", []))
                        and r["artifact"] == d["artifact"]
                        and r["driver"] == d["driver"]
                    )
                )
            ]
            if not valid or any(r.get("result") in ("failed", "fail", "blocked", "conflict") for r in rows):
                gaps.append([role, case])
            else:
                signer = valid[-1]["actor"]
                if signer in signers and signers[signer] != role:
                    gaps.append([role, case])
                signers[signer] = role
    return dict(status="partial" if gaps else "passed", gaps=gaps, signers=signers)


def table(d):
    before, current = d["before"], d["current"]
    require(
        complete(before, ("id", "title", "status")) and fingerprint(before) == fingerprint(current),
        "表项发生变化，重新定位",
    )
    if not (d.get("fixed") is True and d.get("eligible") is True):
        return {"action": "preserve"}
    require(
        isinstance(d.get("allowed"), list)
        and all(isinstance(x, str) and x.strip() for x in d["allowed"])
        and complete(d, ("desired",))
        and d["desired"] in d["allowed"],
        "不能创建或猜测状态",
    )
    expected = dict(current, status=d["desired"])
    if d.get("after") is not None:
        return {"action": "verified" if fingerprint(d["after"]) == fingerprint(expected) else "verify_only"}
    return {"action": "unchanged" if expected == current else "preview", "status": d["desired"]}


def pointers(d, required=("overview", "memory")):
    source = d["authoritative"]
    require(complete(source, ("version", "evidence", "task")), "缺少权威结论")
    require(isinstance(d.get("pointers"), dict), "缺少当前索引")
    missing = [k for k in required if not d["pointers"].get(k) or d["pointers"][k].get("historical")]
    changes = [
        dict(pointer=name, old=row.get("version"), new=source["version"], evidence=source["evidence"],
             previous_values={k: row.get(k) for k in ("task", "version", "evidence")}, target=source)
        for name, row in d["pointers"].items()
        if not row.get("historical") and any(row.get(k) != source[k] for k in ("version", "evidence", "task"))
    ]
    return dict(preview=changes, missing=missing, blocked=bool(changes or missing), written=False)


def evaluate(d, cfg):
    if d["check"] == "route":
        return route(d, cfg)
    if d["check"] == "pointers":
        return pointers(d, sorted({"overview", "memory"} | set(cfg.get("required_indexes", []))))
    return {"tests": plan_tests, "acceptance": acceptance, "table": table}[d["check"]](d)
