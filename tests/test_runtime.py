"""Offline acceptance cases for role policy, audit evidence and output controls."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
import json
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/codex-commander/scripts'))
from checks import scan, report, pages, receipt, summary, memory, next_step
from runtime import QUESTIONS
from domains import stats
from test_checks import tokens, compact


def value(n):
    return dict(input_tokens=n*10, cached_input_tokens=n*8, output_tokens=n, total_tokens=n*11)


def response(i):
    return dict(type="token_usage_record", payload=dict(thread_id="one", response_id=i, usage=value(1)))


def sample(n):
    v = tokens(100)
    v["payload"]["info"].update(total_token_usage=value(n), last_token_usage=value(1))
    return v


class Runtime(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "example"
        self.cursor = self.root / 'cursor'
        self.cfg = dict(handoff_percent=80, controller_compactions=3)
        self.meta = dict(type="session_meta", payload=dict(id="one", cwd=str(self.root)))

    def write(self, *rows):
        self.path.write_text("".join(json.dumps(r)+"\n" for r in (self.meta, *rows)))

    def read(self, role="BE", save=False, **policy):
        return scan([self.path], self.root, "one", role, self.cfg, policy, self.cursor, save)

    def test_all_post_limits(self):
        for role, n in [('controller', 3), ('PM', 2), ('FE', 2), ('BE', 2),
                        ('QA', 1), ('REV', 1), ('OPS', 1)]:
            events = [tokens(800000)]
            self.write(*events)
            self.assertEqual(self.read(role)['action'], 'snapshot' if n == 3 else 'compact_pending')
            for i in range(1, n+1):
                events.extend([compact(i), tokens(800000, i)])
            self.write(*events)
            r = self.read(role)
            self.assertEqual((r['cap'], r['action'], r['snapshots']), (n, 'handoff_pending', list(range(1, n+1))))

    def test_temporary_exemption_must_predate_crossing(self):
        self.write(tokens(800000))
        self.assertEqual(self.read(temporary=True)['action'], 'handoff_pending')
        args = dict(temporary=True, task="R1", extension=dict(authorized=True, related=True,
                    unfinished=True, memory_ok=True, no_confusion=True, prefer_compaction=True,
                    task="R1", thread='one', reason='remaining tests', approved_line=1))
        self.assertEqual(self.read(**args)['action'], 'compact_pending')
        args["extension"]["approved_line"] = 2
        self.assertEqual(self.read(**args)['action'], 'handoff_pending')
        args["task"] = "R2"
        self.assertEqual(self.read(**args)['action'], 'verify')

    def test_margin_and_precision(self):
        self.write(tokens(720000))
        self.assertEqual(self.read(estimate=20000, reserve=5000, related_short=True)['action'], 'short_only')
        self.assertEqual(self.read(estimate=75000, reserve=5000)['action'], 'plan_continuity')
        self.write(tokens(799999))
        self.assertEqual(self.read()['action'], 'current_only')
        self.assertEqual(self.read(prior_lock=True)['action'], 'handoff_pending')
        self.assertEqual(self.read(memory_failed=True)['action'], 'handoff_pending')

    def test_recovery_evidence(self):
        self.write(tokens(800000), compact(1), tokens(20, 1))
        proof = dict.fromkeys(QUESTIONS, True)
        proof.update(window_id="1", thread="one", risk="high")
        for role in ("BE", "QA", "controller"):
            self.assertEqual(self.read(role, recovery=proof)['action'], "verify_recovery")
            ok = dict(proof, controller_review=True)
            self.assertFalse(self.read(role, recovery=ok)["recovery_required"])
            for k in QUESTIONS:
                self.assertTrue(self.read(role, recovery=dict(ok, **{k: False}))["recovery_required"])
            self.assertTrue(self.read(role, recovery=dict(ok, window_id="old"))["recovery_required"])

    def test_counter_replay_and_lock(self):
        self.write(tokens(800000), tokens(3000))
        self.assertEqual(self.read()['action'], 'compact_pending')
        self.assertEqual(self.read(save=True, can_compact=False)['action'], 'handoff_pending')
        self.write(tokens(5))
        self.assertEqual(self.read()['action'], 'handoff_pending')

    def test_verified_incremental_and_tail(self):
        self.write(tokens(700000))
        first = self.read(save=True)
        self.assertFalse(first['incremental'])
        self.assertTrue(self.read()["incremental"])
        old = self.cursor.read_bytes()
        with self.path.open('a') as out:
            out.write(json.dumps(tokens(810000)))
        self.assertEqual(self.read(save=True)['action'], "verify")
        self.assertEqual(self.cursor.read_bytes(), old)
        with self.path.open('a') as out:
            out.write('\n')
        result = self.read(save=True)
        self.assertTrue(result.pop("incremental"))
        full = scan([self.path], self.root, "one", "BE", self.cfg)
        full.pop("incremental")
        self.assertEqual(full, result)
        self.write(tokens(100000))
        self.assertFalse(self.read()['incremental'])

    def test_missing_window_no_borrow(self):
        v = tokens(5)
        del v['context_window']
        self.write(tokens(700000), v)
        self.assertEqual(self.read()['action'], 'verify')

    @skipUnless(shutil.which("zstd"), 'optional zstd')
    def test_zstd_and_truncation(self):
        self.write(tokens(810000))
        packed = subprocess.check_output(['zstd', '-cq', str(self.path)])
        self.path.write_bytes(packed)
        self.assertEqual(self.read()['action'], 'compact_pending')
        with patch("runtime.shutil.which", return_value=None):
            self.assertEqual(self.read()['action'], 'verify')
        self.path.write_bytes(packed+packed[:3])
        self.assertEqual(self.read()['action'], 'verify')

    def test_meter_dedup_boundary_and_cache(self):
        self.write(response('r1'), sample(1), response('r1'), response('r2'), sample(2), sample(2))
        r = report([self.path], self.root, 'one', 3)
        self.assertEqual(r['responses'], 1)
        self.assertEqual(r['tokens'], dict(value(1), uncached_input_tokens=2))
        self.write(response('r1'), sample(1), sample(2))
        self.assertEqual(report([self.path], self.root, 'one', 3)['tokens']['total_tokens'], 11)
        with self.path.open('a') as out:
            out.write('{')
        self.assertEqual(report([self.path], self.root, 'one', 0, 3)['tokens']['total_tokens'], 11)

    def test_counter_regression_unknown(self):
        self.write(sample(5), sample(1))
        self.assertIsNone(report([self.path], self.root, 'one', 0)['tokens'])
        row = sample(1)
        del row['payload']['info']['total_token_usage']['cached_input_tokens']
        self.write(row)
        self.assertIsNone(report([self.path], self.root, 'one', 0)['tokens']['uncached_input_tokens'])

    def test_memory_ownership_and_revision(self):
        args = dict(role='QA', generation='QA-001', temporary=False, previous=None, thread="one",
                    task="R1", goal="A1", scope="tests", progress="1", evidence="T1",
                    next="retest", checked_at="frozen", authorized=True, owner_verified=True)
        self.assertTrue(memory(self.root, "i", args)["changed"])
        self.assertFalse((self.root/'memory').exists())
        r = memory(self.root, "i", args, True)
        self.assertTrue(r["applied"])
        with self.assertRaises(ValueError):
            memory(self.root, 'i', args, True)
        doc = (self.root/r['file'])
        before = doc.stat().st_mtime_ns
        args['previous'] = memory(self.root, 'i', args)['previous']
        self.assertFalse(memory(self.root, 'i', args, True)['applied'])
        self.assertEqual(before, doc.stat().st_mtime_ns)
        self.assertNotEqual(memory(self.root,'i',dict(args,temporary=True))['file'],r['file'])

    def test_close_or_continue(self):
        d = dict(kind="resident", substantive=False, evidence_complete=True, stopped=True, locked=True)
        self.assertEqual(next_step(d), "defer_successor")
        self.assertEqual(next_step(dict(d, substantive=True)), "handoff")
        d.update(kind="temporary", dependency=False)
        self.assertEqual(next_step(d), "check_archive")
        d.update(dependency=True, related=True, capacity=True, independent=True,
                 environment=True, followup='R2', owner='QA', until='test', review_at='R2')
        self.assertEqual(next_step(d), "hold")
        self.assertEqual(next_step(dict(d, locked=False)), "retain_for_recheck")

    def test_pages_and_receipt(self):
        def page(ids, c=None, n=None):
            return dict(ids=ids, cursor=c, next=n)
        old=dict(active=[page(['cur'],None,'a'),page(['x'],'a')], archived=[page([])])
        new=dict(active=[page(['cur'])],archived=[page(['x'])])
        self.assertTrue(receipt('x',pages(old),pages(new)))
        old["active"].pop()
        with self.assertRaises(ValueError):
            pages(old)

    def test_late_failure_and_signal_pagination(self):
        lines = ['pass '*12]*110 + ['FAIL '+str(i) for i in range(35)]
        brief = summary('\n'.join(lines),'tests')
        self.assertTrue(brief['partial'])
        self.assertIn(111, brief['selected'])
        self.assertEqual(summary('\n'.join(lines),'tests',brief['next_signal'])['signal_lines'][-1],145)

    def test_unclassified_pages(self):
        for i in range(14):
            (self.root/f"old{i}.md").write_text("old")
        report1 = stats(self.root,10)
        self.assertEqual(report1['unclassified_count'],14)
        self.assertEqual(len(report1['unclassified_files']),10)
        self.assertEqual(len(stats(self.root,10,2)['unclassified_files']),4)

    def test_rollup_skips_unknown_and_refuses_overlap(self):
        from meter import rollup
        rows = [sample(1), sample(2)]
        for row in rows:
            row["payload"]["info"]["total_token_usage"]["reasoning_output_tokens"] = 0
        self.write(*rows)
        meta = dict(role="FE", thread="one", attributed=True, run="R1")
        row = dict(report([self.path], self.root, "one", 0, 2), stage="dev", **meta)
        second = dict(report([self.path], self.root, "one", 2, 3), stage="fix", **meta)
        obj = dict(run="R1", entries=[row, second, dict(run="R1", attributed=False)])
        summary1 = rollup(obj)
        self.assertEqual(summary1['incomplete_rows'], [3])
        self.assertEqual(summary1['roles']['FE']['total_tokens'], 22)
        self.assertEqual(summary1['measured']['uncached_input_tokens'], 4)
        self.assertEqual(summary1['stages']['fix']['output_tokens'], 1)
        second.update(start=1)
        with self.assertRaises(ValueError):
            rollup(obj)

    def test_split_response_never_charged_twice(self):
        self.write(response("a"), sample(1), response("b"), sample(2))
        one = report([self.path], self.root, 'one', 0, 4)
        two = report([self.path], self.root, 'one', 4, 5)
        self.assertEqual(one["tokens"]["total_tokens"], 22)
        self.assertIsNone(two["tokens"])
        self.assertTrue(two["coverage"])

    def test_bad_cursor_replays_without_clearing_lock(self):
        self.write(tokens(810000))
        self.cursor.write_text("{")
        r = self.read("QA", save=True, temporary=True)
        self.assertEqual(r["action"], "verify")
        self.assertEqual(r["observed_lock"]["reason"], "threshold")
        self.assertEqual(self.cursor.read_text(), "{")

    def test_installed_auto_skips_short_output(self):
        subprocess.check_output([sys.executable, "-I", "-B", str(ROOT/"commander.py"),
                                 "install", "--init", "--apply"], cwd=self.root)
        checker = self.root/".agents/skills/codex-commander/scripts/checks.py"
        cmd = [sys.executable, "-I", "-B", str(checker), "summary",
               "--project", ".", "--kind", "tests", "--auto"]
        for body in ("", "ok\n", "失败 · A2"):
            self.assertEqual(subprocess.check_output(cmd, input=body, cwd=self.root, text=True), body)
        result = json.loads(subprocess.check_output(cmd, input="pass\n"*300+"FAIL A2", cwd=self.root,
                                                    text=True))
        self.assertEqual(result["selected"]["301"], "FAIL A2")
