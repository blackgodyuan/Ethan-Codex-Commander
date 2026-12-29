"""Synthetic segments and client receipts. No live log discovery."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from test_checks import tokens, compact
from runtime import scan
from meter import report

CFG = dict(handoff_percent=80, controller_compactions=3)


def missing():
    e = tokens(1)
    del e["context_window"]
    return e


def response(key, i, c, o, reasoning):
    return dict(
        type="token_usage_record",
        payload=dict(
            thread_id="one",
            response_id=key,
            usage=dict(
                input_tokens=i,
                cached_input_tokens=c,
                output_tokens=o,
                reasoning_output_tokens=reasoning,
                total_tokens=i + o,
            ),
        ),
    )


def encode(events):
    return b"".join(json.dumps(e).encode() + b"\n" for e in events)


class Logs(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a = self.root / "rollout-one.jsonl"
        self.b = self.root / "rollout-one-extra.jsonl"
        self.meta = dict(id="one", cwd=str(self.root), instance="i", segment_id="A", format_version=1)
        self.h = dict(type="session_meta", payload=self.meta)
        self.cursor = self.root / "cursor"

    def read(self, *paths, role="controller", policy=None, save=False):
        return scan(list(paths) or [self.a], self.root, "one", role, CFG, policy, self.cursor, save)

    def pair(self):
        r1 = response("r1", 100, 80, 20, 5)
        r2 = response("r2", 60, 40, 10, 4)
        r3 = response("r3", 90, 70, 15, 3)
        parent = encode([self.h, r1])
        self.a.write_bytes(parent + encode([response("old", 40, 10, 10, 0)]))
        self.child = dict(
            type="session_meta",
            payload=dict(self.meta, segment_id="B", parent=dict(segment_id="A", lines=2, offset=len(parent))),
        )
        snap = dict(
            type="event_msg",
            payload=dict(
                type="token_count",
                info=dict(total_token_usage=response("s", 190, 150, 35, 8)["payload"]["usage"]),
            ),
        )
        self.b.write_bytes(encode([self.child, r2, r2, r3, snap]))

    def test_H03_H04_H05(self):
        for role, count in dict(controller=7, QA=2, REV=2, PM=2, FE=2, BE=2, OPS=1).items():
            with self.subTest(role=role):
                events = [self.h, missing()]
                for n in range(1, count + 1):
                    events += [
                        dict(type="compacted", payload=dict(compact(n)["payload"], first_window_id="0")),
                        missing(),
                    ]
                self.a.write_bytes(encode(events))
                result = self.read(role=role)
                self.assertEqual(result["compactions"], count, result)
                self.assertIsNone(result["percent"])
                if role in ("controller", "QA", "REV"):
                    self.assertEqual(result["action"], "handoff_pending")
                    self.assertEqual(result["lock"]["at"], [1, 9 if role == "controller" else 5])
                else:
                    self.assertEqual(result["action"], "verify")

    def test_H01_T01(self):
        self.pair()
        r = report([self.b, self.a], self.root, "one", 0)
        self.assertEqual(r["tokens"]["total_tokens"], 295)
        self.assertEqual(r["responses"], 3)
        self.assertEqual(r["tokens"]["cached_input_tokens"], 190)

    def test_H06(self):
        self.a.write_bytes(encode([self.h, tokens(100)]))
        self.read(policy={"prior_lock": True}, save=True)
        self.a.unlink()
        self.assertEqual(self.read()["action"], "handoff_pending")

    def test_H02(self):
        self.pair()
        self.assertEqual(self.read(self.b)["action"], "verify")
        self.assertIn("父", self.read(self.b)["reason"])

    def test_H01_H08_discovery_cursor(self):
        from chain import discover

        self.pair()
        first = self.root / "2026/01/01"
        second = self.root / "2026/01/02"
        first.mkdir(parents=True)
        second.mkdir()
        self.a.rename(first / self.a.name)
        self.b.rename(second / self.b.name)
        (first / "unrelated.jsonl").write_bytes(b"bad")
        paths = discover(self.root, ["2026-01-01", "2026-01-02"], "one")
        self.assertEqual(len(paths), 2)
        paths[1].write_bytes(encode([self.child, tokens(5)]))
        r = self.read(*paths, save=True)
        self.assertTrue(r["excluded_tail_bytes"])
        with paths[1].open("ab") as f:
            f.write(encode([tokens(6)]))
        res = self.read(*paths)
        self.assertTrue(res["incremental"])
        self.assertEqual(res["action"], "continue")
        self.assertEqual(self.read(*paths, policy={"expected_tip": r["tip"]})["action"], "verify")
        self.assertFalse(self.read(*paths, policy={"instance": "wrong"}).get("incremental"))
        paths[1].write_bytes(encode([self.child, tokens(2)]))
        self.assertFalse(self.read(*paths)["incremental"])

    def test_H02_fork_offset_identity(self):
        self.pair()
        c = self.root / "second"
        c.write_bytes(
            encode([dict(type="session_meta", payload=dict(self.child["payload"], segment_id="C"))])
        )
        self.assertIn("多末端", self.read(self.a, self.b, c)["reason"])
        for field, value in (
            ("cwd", "/"),
            ("id", "foreign"),
            ("parent", dict(segment_id="A", offset=1, lines=2)),
            ("parent", dict(segment_id="B", offset=1, lines=2)),
        ):
            c.write_bytes(
                encode(
                    [
                        dict(type="session_meta", payload=dict(self.child["payload"], **{field: value})),
                        tokens(1),
                    ]
                )
            )
            self.assertEqual(self.read(self.a, c)["action"], "verify")

    def test_H07_chain_replay(self):
        bad = dict(type="compacted", payload=dict(status="failed"))
        self.a.write_bytes(encode([self.h, tokens(10), bad, compact(1), compact(2), compact(1)]))
        self.assertEqual(self.read()["compactions"], 2)
        with self.a.open("ab") as out:
            out.write(
                encode([dict(type="compacted", payload=dict(compact(1)["payload"], window_id="conflict"))])
            )
        self.assertEqual(self.read()["action"], "verify")
        self.assertEqual(self.read()["lower_bound"], 2)

    def test_T01_T03_T07(self):
        self.pair()
        cache = {}
        opts = dict(cache=cache, detail=True)
        r = report([self.a, self.b], self.root, "one", 0, **opts)
        self.assertEqual(
            (
                r["tokens"]["input_tokens"],
                r["tokens"]["output_tokens"],
                r["tokens"]["reasoning_output_tokens"],
            ),
            (250, 45, 12),
        )
        self.assertEqual(
            (r["uncached_plus_output"], r["difference"], r["cumulative_crosscheck"]), (105, 70, 225)
        )
        self.assertEqual(r["replays"], 1)
        self.assertEqual(report([self.a, self.b], self.root, "one", 0, **opts), r)
        with self.b.open("ab") as f:
            f.write(encode([response("r4", 50, 0, 1, 1)]))
        self.assertEqual(
            report([self.a, self.b], self.root, "one", 0, **opts),
            report([self.a, self.b], self.root, "one", 0, detail=True),
        )
        self.assertIsNone(report([self.b], self.root, "one", 0)["tokens"])

    def test_T02_T05(self):
        for rows in (
            [response("x", 10, 0, 1, 1), response("x", 20, 0, 1, 1)],
            [response("x", 1, 2, 1, 0)],
            [response("x", 10, 0, 2, 3)],
            [],
        ):
            self.a.write_bytes(encode([self.h] + rows))
            r = report([self.a], self.root, "one", 0)
            self.assertIsNone(r["tokens"])
            self.assertTrue(r["coverage"])
        self.a.write_bytes(encode([self.h, response("x", 0, 0, 0, 0)]))
        r = report([self.a], self.root, "one", 0)
        self.assertEqual(r["tokens"]["total_tokens"], 0)
        self.assertIsNone(r["cache_rate"])
        self.a.write_bytes(encode([self.h, response("x", 10, None, 1, 1)]))
        self.assertIsNone(report([self.a], self.root, "one", 0)["uncached_plus_output"])
        with self.a.open("ab") as out:
            out.write(b"{")
        self.assertEqual(report([self.a], self.root, "one", 0)["chain"], "partial")

    def test_T04(self):
        from meter import rollup

        self.pair()
        a = report([self.a, self.b], self.root, "one", 0, 4)
        b = report([self.a, self.b], self.root, "one", 4)
        rows = [
            dict(x, stage=str(i), run="r", thread="one", role="QA", attributed=True)
            for i, x in enumerate((a, b))
        ]
        r = rollup(dict(run="r", entries=rows + [dict(run="r", attributed=False)]))
        self.assertEqual(r["unassigned"], [3])
        for key in ("roles", "stages"):
            self.assertEqual(sum(x["total_tokens"] for x in r[key].values()), 295)

    def test_H01_segment_copy_T02_foreign(self):
        self.pair()
        copy = self.root / "replay"
        copy.write_bytes(self.a.read_bytes())
        r = report([self.b, self.a, copy], self.root, "one", 0)
        self.assertEqual((r["segment_replays"], r["tokens"]["total_tokens"]), (1, 295))
        other = response("r1", 1, 0, 1, 1)
        other["payload"]["thread_id"] = "two"
        self.a.write_bytes(encode([self.h, other]))
        self.assertIsNone(report([self.a], self.root, "one", 0)["tokens"])
        h = dict(self.h, payload=dict(self.meta, id="two"))
        self.a.write_bytes(encode([h, other]))
        self.assertEqual(report([self.a], self.root, "two", 0)["tokens"]["total_tokens"], 2)
