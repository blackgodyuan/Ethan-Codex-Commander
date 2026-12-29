"""Synthetic offline accounting regressions. Do not read a real client log."""
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/codex-commander/scripts"))
sys.path.insert(0, str(ROOT))
from meter import report, rollup
from test_chain import encode, response
from benchmark import CONDITIONS, ERRORS, FIELDS, compare, plan


def snapshot(n=1):
    usage = response("sample", 100 * n, 80 * n, 20 * n, 5 * n)["payload"]["usage"]
    return dict(type="event_msg", payload=dict(type="token_count", info=dict(total_token_usage=usage)))


class Boundaries(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.a = self.root / "rollout-one.jsonl"
        self.first = response("r1", 100, 80, 20, 5)

    def write(self, *events, thread="one"):
        meta = dict(type="session_meta", payload=dict(id=thread, cwd=str(self.root)))
        self.a.write_bytes(encode([meta, *events]))

    def entry(self, start, end=None, stage="build", thread="one", **kwargs):
        row = report([self.a], self.root, thread, start, end, **kwargs)
        return dict(row, run="run", role="QA", thread=thread, stage=stage, attributed=True)

    def total(self, *entries):
        return rollup(dict(run="run", entries=list(entries)))

    def test_P1_04_snapshot_before_usage(self):
        self.write(snapshot(), self.first)
        all_at_once = self.entry(0)
        a, b = self.entry(0, 2), self.entry(2, stage="test")
        self.assertEqual((a["source"], b["source"]), ("cumulative", "responses"))
        for inputs in ((a, b), (b, a)):
            result = self.total(*inputs)
            self.assertEqual(result["measured"], all_at_once["tokens"])
            self.assertEqual(result["roles"]["QA"]["total_tokens"], 120)
            self.assertEqual(set(result["stages"]), {"test"})
            self.assertEqual(result["excluded"][0]["row"], inputs.index(a) + 1)

    def test_T04_all_cuts_and_orders(self):
        self.write(
            snapshot(),
            self.first,
            self.first,
            response("r2", 60, 40, 10, 4),
            snapshot(2),
            response("r3", 90, 70, 15, 3),
            snapshot(3),
        )
        for i in range(1, 7):
            for j in range(i + 1, 8):
                parts = [self.entry(0, i), self.entry(i, j, "test"), self.entry(j, stage="review")]
                for rows in permutations(parts):
                    r = self.total(*rows)
                    self.assertEqual(r["measured"]["total_tokens"], 295, (i, j, r))
                    for group in ("roles", "stages"):
                        self.assertEqual(sum(x["total_tokens"] for x in r[group].values()), 295)

    def test_T04_unassigned_response_prevents_snapshot_misallocation(self):
        self.write(snapshot(1), self.first, response("r2", 60, 40, 10, 4))
        a = self.entry(0, 2)
        b = dict(self.entry(2, 3), attributed=False)
        c = self.entry(3, stage="test")
        self.assertIsNone(self.total(a, b)["measured"])
        r = self.total(c, a, b)
        self.assertEqual(r["unassigned"], [3])
        self.assertEqual(r["measured"]["total_tokens"], 70)
        self.assertEqual(set(r["stages"]), {"test"})

    def test_T04_cumulative_only(self):
        self.write(snapshot(1), snapshot(1), snapshot(2))
        rows = [self.entry(0, 2), self.entry(2, 3, "empty"), self.entry(3, stage="review")]
        result = self.total(*reversed(rows))
        self.assertEqual(result["measured"]["total_tokens"], 240)
        self.assertEqual(result["stages"]["empty"]["total_tokens"], 0)
        self.assertEqual(result["incomplete_rows"], [])

    def test_T04_T05_counter_regression_across_cut(self):
        self.write(snapshot(5), snapshot(1))
        self.assertIsNone(self.entry(0)["tokens"])
        self.assertIsNone(self.total(self.entry(0, 2), self.entry(2))["measured"])

    def test_T04_T07_only_metadata_before_initial_snapshot(self):
        self.write(snapshot(1), snapshot(2))
        parts = [self.entry(0, 1), self.entry(1, 2), self.entry(2)]
        self.assertEqual(self.total(*parts)["measured"], self.entry(0)["tokens"])

    def test_T02_T07_cli_preserves_origin(self):
        import subprocess
        from manage import REL

        subprocess.check_output(
            [sys.executable, "-I", "-B", ROOT / "commander.py", "install", "--init", "--apply"], cwd=self.root
        )
        self.write(snapshot(), self.first)
        identity = json.loads((self.root / ".commander/identity.json").read_bytes())
        checks = self.root / REL / "scripts/checks.py"

        def cli(action, *args, payload=None):
            command = [sys.executable, "-I", "-B", str(checks), action, "--project", ".", *args]
            output = subprocess.check_output(command, input=json.dumps(payload), text=True, cwd=self.root)
            return json.loads(output)

        a = cli("meter", "--thread", "one", "--end", "2", self.a.name)
        b = cli("meter", "--thread", "one", "--start", "2", self.a.name)
        data = dict(
            identity,
            run="r",
            entries=[dict(x, run="r", role="QA", stage="test", attributed=True) for x in (a, b)],
        )
        self.assertEqual(cli("rollup", payload=data)["measured"]["total_tokens"], 120)
        data["entries"] = [dict(self.entry(0), run="r")]  # no matching instance
        self.assertIsNone(cli("rollup", payload=data)["measured"])

    def test_T02_T04_changed_history_and_independent_sources(self):
        self.write(self.first)
        a = self.entry(0)
        self.write(response("other", 100, 80, 20, 5), self.first)
        b = self.entry(2, stage="test")
        two = response("r1", 3, 1, 1, 1)
        two["payload"]["thread_id"] = "two"
        snap = snapshot()
        snap["payload"]["info"]["total_token_usage"] = two["payload"]["usage"]
        self.write(two, snap, thread="two")
        c = self.entry(0, thread="two")
        r = self.total(a, b, c)
        self.assertEqual(r["incomplete_rows"], [1, 2])
        self.assertEqual(r["measured"]["total_tokens"], 4)
        self.assertEqual(self.total(a, c)["measured"]["total_tokens"], 124)

    def test_T04_legacy_or_tampered_interval_does_not_inflate_sum(self):
        self.write(self.first, snapshot(1), snapshot(2))
        a = self.entry(0, 2)
        for old in (
            {k: v for k, v in a.items() if k not in ("source", "lineage")},
            dict(a, source="cumulative"),
            dict(a, thread="two"),
            dict(a, tokens=response("r2", 10, 5, 1, 0)["payload"]["usage"]),
        ):
            r = self.total(old)
            self.assertEqual(r["incomplete_rows"], [1])
            self.assertIsNone(r["measured"])
        b = self.entry(3, stage="test")
        r = self.total(a, b)
        self.assertEqual(r["gaps"], {"one": [[2, 3]]})
        self.assertIsNone(r["measured"])

    def test_T07_summary_detail_incremental_and_unknown(self):
        cache = {}
        self.write(self.first, snapshot(1))
        self.entry(0, cache=cache)
        with self.a.open("ab") as f:
            f.write(encode([response("r2", 10, 8, 1, 0)]))
        before = self.a.read_bytes()
        summary = self.entry(2, cache=cache)
        detail = self.entry(2, detail=True)
        self.assertEqual(summary, {k: v for k, v in detail.items() if k not in ("detail", "snapshot_delta")})
        self.assertEqual(self.total(summary), self.total(detail))
        self.assertEqual(list(self.root.iterdir()), [self.a])
        self.assertEqual(before, self.a.read_bytes())
        self.assertNotIn(str(self.root), json.dumps(summary))
        self.assertNotIn("r2", json.dumps(summary))
        with self.a.open("ab") as f:
            f.write(b"{")
        self.assertIsNone(self.total(self.entry(0))["measured"])

    def test_cache_not_authoritative(self):
        cache = {}
        self.write(snapshot())
        good = self.entry(0, cache=cache)
        cache["next"]["state"]["snapshots"][0][1]["input_tokens"] = 999
        self.assertEqual(self.entry(0, cache=cache), good)

    def test_hidden_regression_and_subsets(self):
        first, gap, last = snapshot(), snapshot(2), snapshot(3)
        hidden = gap["payload"]["info"]["total_token_usage"]
        hidden.pop("cached_input_tokens")
        hidden.pop("reasoning_output_tokens")
        last["payload"]["info"]["total_token_usage"].update(cached_input_tokens=2, reasoning_output_tokens=1)
        self.write(first, gap, last)
        self.assertIsNone(self.entry(0)["tokens"])
        second = snapshot(2)
        second["payload"]["info"]["total_token_usage"].update(
            cached_input_tokens=80, reasoning_output_tokens=5
        )
        second["payload"]["info"]["last_token_usage"] = first["payload"]["info"]["total_token_usage"]
        self.write(first, second)
        self.assertIn("存在未分段用量", self.entry(0)["coverage"])


class PairedProtocol(TestCase):
    def prepare_pairs(self):
        self.data = plan()
        for pair in self.data:
            for version in pair["order"]:
                pair[version] = dict(
                    dict.fromkeys(CONDITIONS, "fixed"),
                    **dict.fromkeys(FIELDS, 0),
                    **dict.fromkeys(ERRORS, 0),
                    roles={"CTRL": 1, "QA": 9},
                    cases=["x"],
                    detected=["y"],
                    complete=True,
                    overheads_included=True,
                )
                pair[version].update(input=8, cached=6, output=2, reasoning=1)

    def test_T08_uniform_conditions_and_real_counts(self):
        self.prepare_pairs()
        result = compare(self.data)
        self.assertEqual(result["cold"]["pairs"][0]["old"]["uncached_plus_output"], 4)
        self.assertIsNone(result["warm"]["pairs"][0]["reduction"]["waits"])
        for key, value in (
            ("roles", {"QA": 10}),
            ("tools", "different"),
            ("input", 8.0),
            ("waits", 2.5),
            ("cases", "x"),
            ("review_tokens", 11),
            ("false_pass", False),
        ):
            self.prepare_pairs()
            with self.subTest(key=key):
                for v in ("old", "candidate"):
                    self.data[-1][v][key] = value
                with self.assertRaises(ValueError):
                    compare(self.data)

    def test_same_cases(self):
        self.prepare_pairs()
        self.data[0]["candidate"]["cases"].append("extra")
        with self.assertRaises(ValueError):
            compare(self.data)
