"""Offline paired measurement protocol. Generates a plan or validates actual measured JSON."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

CONDITIONS = ("project", "defect", "models", "effort", "tools", "tasks", "permissions", "quality_gate")
FIELDS = (
    "input",
    "cached",
    "output",
    "reasoning",
    "waits",
    "repeated_runs",
    "false_blocks",
    "rework",
    "seconds",
    "handoff_tokens",
    "recovery_tokens",
    "review_tokens",
)
ERRORS = (
    "wrong_dispatch",
    "external_duplicates",
    "false_pass",
    "independence_loss",
    "double_count",
    "downgrade",
    "external_writes",
)


def plan():
    return [
        dict(pair=i, temperature=t, order=["old", "candidate"] if i % 2 else ["candidate", "old"])
        for t in ("cold", "warm")
        for i in (1, 2, 3)
    ]


def require(flag, why):
    if not flag:
        raise ValueError(why)


def sample(row):
    require(
        row["complete"] is True and row["overheads_included"] is True
        and all(type(row[k]) is int and row[k] == 0 for k in ERRORS),
        "缺数据或质量门槛失败",
    )
    values = {k: row[k] for k in FIELDS}
    for key, x in values.items():
        numeric = type(x) is int or (key == "seconds" and type(x) is float and math.isfinite(x))
        require(numeric and x >= 0, "非法计量 " + key)
    require(row["input"] >= row["cached"] and row["output"] >= row["reasoning"], "子集不符")
    values["total"] = row["input"] + row["output"]
    values["uncached_plus_output"] = values["total"] - row["cached"]
    require(all(values[k] <= values["total"] for k in FIELDS if k.endswith("_tokens")), "单项开销超过总量")
    for k in ("cases", "detected"):
        labels = row[k]
        require(isinstance(labels, list) and labels and all(isinstance(x, str) and x.strip() for x in labels)
                and len(set(labels)) == len(labels), "缺少有效用例或缺陷标识")
    roles = row["roles"]
    require(
        values["total"] > 0
        and isinstance(roles, dict) and all(isinstance(k, str) and k.strip() for k in roles)
        and all(type(x) is int and x >= 0 for x in roles.values())
        and sum(roles.values()) == values["total"],
        "角色无法对账",
    )
    for role, n in roles.items():
        values["share_" + role] = n / values["total"]
    return values


def compare(rows):
    require(isinstance(rows, list) and rows and all(type(x["pair"]) is int and x["pair"] > 0 for x in rows),
            "缺少实验对号")
    baseline = rows[0]["old"]
    report = {}
    for temperature in ("cold", "warm"):
        pairs = [x for x in rows if x["temperature"] == temperature]
        require(len(set(x["pair"] for x in pairs)) == len(pairs) >= 3, "每组至少三对不同样本")
        pairs.sort(key=lambda p: p["pair"])
        results = []
        for i, pair in enumerate(pairs):
            require(
                pair["order"] == (["old", "candidate"] if i % 2 == 0 else ["candidate", "old"]), "需要交换执行顺序"
            )
            a, b = pair["old"], pair["candidate"]
            old, new = sample(a), sample(b)
            require(
                all(a[k] and a[k] == b[k] == baseline[k] for k in CONDITIONS)
                and a["roles"].keys() == baseline["roles"].keys()
                and set(a["cases"]) == set(baseline["cases"])
                and set(a["detected"]) == set(baseline["detected"])
                and set(a["cases"]) == set(b["cases"])
                and set(a["detected"]) <= set(b["detected"]),
                "条件不等或用例、检出减少",
            )
            require(old.keys() == new.keys(), "角色分类需对齐，未使用岗位显式记零")
            results.append(
                dict(
                    pair=pair["pair"],
                    order=pair["order"],
                    quality={version: {k: pair[version][k] for k in ("cases", "detected") + ERRORS}
                             for version in ("old", "candidate")},
                    old=old,
                    candidate=new,
                    difference={k: old[k] - new[k] for k in old},
                    reduction={k: (old[k] - new[k]) / old[k] if old[k] else None for k in old},
                )
            )
        stats = {}
        for group in ("old", "candidate", "difference", "reduction"):
            stats[group] = {}
            for key in results[0]["old"]:
                vals = [x[group][key] for x in results if x[group][key] is not None]
                stats[group][key] = [min(vals), median(vals), max(vals)] if vals else None
        report[temperature] = dict(pairs=results, min_median_max=stats)
    require(sum(len(report[k]["pairs"]) for k in report) == len(rows), "未知实验组")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=Path, nargs="?")
    args = parser.parse_args()
    if args.measurements:
        result = compare(json.loads(args.measurements.read_bytes()))
    else:
        result = dict(
            measured=False,
            pairs=plan(),
            conditions=CONDITIONS,
            metrics=FIELDS,
            zero_errors=ERRORS,
            required=["cases", "detected", "complete", "overheads_included", "roles"],
        )
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
