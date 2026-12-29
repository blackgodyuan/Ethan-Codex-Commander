"""History must survive rescans, split logs and failed writes. All events are synthetic."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from runtime import scan, fingerprint, QUESTIONS
from test_chain import CFG, encode, missing
from test_checks import tokens, compact


class History(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.log = self.root / "rollout-one-extra.jsonl"
        self.cursor = self.root / "cursors" / "test"
        self.head = dict(type="session_meta", payload=dict(
            id="one", cwd=str(self.root), segment_id="A", instance="local",
            source="cli", cli_version="simulated", format_version=1))
        self.initial = encode([self.head, tokens(30), compact(1), tokens(100, 1)])
        self.log.write_bytes(self.initial)
        self.proof = dict(dict.fromkeys(QUESTIONS, True), thread="one", window_id="1", risk="normal")

    def read(self, *paths, save=False, config=CFG, **policy):
        return scan(list(paths) or [self.log], self.root, "one", "QA", config,
                    dict(instance="local", **policy), self.cursor, save)

    def test_H08_replaced_prefix_cannot_forget_verified_compaction(self):
        self.assertEqual(self.read(save=True)["action"], "verify_recovery")
        old = self.cursor.read_bytes()
        self.log.write_bytes(encode([self.head, tokens(10)]))
        for cfg in (CFG, dict(CFG, unrelated=True)):
            r = self.read(save=True, config=cfg)
            self.assertEqual(r["action"], "verify")
            self.assertEqual(r["lower_bound"], 1)
            self.assertTrue(r["recovery_required"])
            self.assertIsNone(r["percent"])
            self.assertFalse(r["incremental"])
            self.assertEqual(self.cursor.read_bytes(), old)
        self.log.write_bytes(self.initial)
        self.assertEqual(self.read()["action"], "verify_recovery")
        self.assertEqual(self.read(recovery=self.proof)["action"], "prefer")

    def test_H08_independent_floor_survives_lost_cursor(self):
        first = self.read(save=True)
        self.cursor.unlink()
        self.log.write_bytes(encode([self.head, tokens(5)]))
        blocked = self.read(history_floor=first["history"], save=True)
        self.assertEqual((blocked["action"], blocked["lower_bound"]), ("verify", 1))
        self.assertFalse(self.cursor.exists())

    def test_H08_rewrite_is_not_a_replay_even_with_same_window_ids(self):
        self.read(save=True)
        old = self.cursor.read_bytes()
        self.log.write_bytes(encode([self.head, tokens(40), compact(1), tokens(300, 1)]))
        r = self.read(save=True, recovery=self.proof)
        self.assertEqual(r["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), old)

    def test_H01_linked_rotation_and_independent_floor(self):
        old = self.read(save=True)
        tmp = self.log.with_suffix(".tmp")
        tmp.write_bytes(self.initial)
        os.replace(tmp, self.log)
        rotated = self.read(save=True)
        self.assertFalse(rotated["incremental"])
        self.assertEqual(rotated["action"], "verify_recovery")
        child = self.root / "next.jsonl"
        more = dict(type="session_meta", payload=dict(self.head["payload"], segment_id="B",
                    parent=dict(segment_id="A", offset=len(self.initial), lines=4)))
        child.write_bytes(encode([more, tokens(2, 1)]))
        r = self.read(child, self.log, save=True, history_floor=old["history"])
        self.assertEqual((r["action"], r["compactions"]), ("verify_recovery", 1))
        with child.open("ab") as output:
            output.write(encode([tokens(3, 1)]))
        self.assertEqual(self.read(self.log, child, recovery=self.proof, history_floor=old["history"])["action"],
                         "prefer")
        self.assertTrue(self.read(self.log, child, history_floor=r["history"])["incremental"])
        self.assertEqual(self.read(self.log)["action"], "verify")

    def test_H02_H06_conflicting_prefix_must_not_replace_real_lock(self):
        with self.log.open("ab") as output:
            output.write(encode([tokens(810000, 1), compact(2)]))
        first = self.read(save=True)
        self.assertEqual(first["lock"]["reason"], "threshold")
        old = self.cursor.read_bytes()
        self.log.write_bytes(encode([self.head, tokens(3)]))
        r = self.read(save=True, config=dict(CFG, handoff_percent=75))
        self.assertEqual(r["action"], "handoff_pending")
        self.assertEqual(r["lock"], first["lock"])
        self.assertEqual(self.cursor.read_bytes(), old)
        self.log.unlink()
        self.assertEqual(self.read()["lock"], first["lock"])

    def test_H08_rc1_position_must_not_be_blindly_replaced(self):
        self.read(save=True)
        data = json.loads(self.cursor.read_bytes())["data"]
        legacy = {k:data[k] for k in ("thread", "signature", "next", "lock")}
        self.cursor.write_text(json.dumps(dict(data=legacy, digest=fingerprint(legacy))))
        before = self.cursor.read_bytes()
        self.log.write_bytes(encode([self.head, tokens(1)]))
        self.assertEqual(self.read(save=True)["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), before)
        self.log.write_bytes(self.initial)
        self.assertEqual(self.read(save=True)["action"], "verify_recovery")
        self.assertEqual(json.loads(self.cursor.read_bytes())["data"]["schema"], 2)

    def test_H08_rc1_compressed_cursor_has_no_usable_prefix(self):
        self.cursor.parent.mkdir()
        legacy = dict(thread="one", lock=None, signature="legacy", next=None)
        self.cursor.write_text(json.dumps(dict(data=legacy, digest=fingerprint(legacy))))
        before = self.cursor.read_bytes()
        self.assertEqual(self.read(save=True)["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), before)

    @skipUnless(shutil.which("zstd"), "no local zstd")
    def test_H08_compressed_cursor_and_no_implicit_decoder(self):
        self.log.write_bytes(subprocess.check_output(["zstd", "-cq", str(self.log)]))
        self.assertEqual(self.read(save=True)["action"], "verify_recovery")
        old = self.cursor.read_bytes()
        with patch("runtime.shutil.which", return_value=None):
            r = self.read(save=True)
            self.assertEqual((r["action"], r["lower_bound"]), ("verify", 1))
        self.log.write_bytes(encode([self.head, tokens(2)]))
        self.assertEqual(self.read(save=True)["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), old)

    def test_H07_split_anonymous_segments_cannot_fabricate_completion(self):
        anonymous = dict(self.head, payload=dict(self.head["payload"], segment_id=None))
        self.log.write_bytes(encode([anonymous, tokens(10), compact(1)]))
        second = self.root / "unknown"
        second.write_bytes(encode([anonymous, compact(2)]))
        self.assertEqual(self.read(self.log, second, save=True)["action"], "verify")
        self.assertFalse(self.cursor.exists())

    def test_H03_H07_gaps_keep_coverage_separate_from_verified_recovery(self):
        self.log.write_bytes(encode([self.head, tokens(10), missing(), compact(1), tokens(10, 1)]))
        r = self.read(save=True)
        self.assertEqual(r["action"], "verify_recovery")
        self.assertFalse(r["peak_complete"])
        self.assertEqual(self.read(recovery=self.proof)["action"], "prefer")
        with self.log.open("ab") as f:
            f.write(encode([missing(), tokens(10, 1)]))
        self.assertEqual(self.read(recovery=self.proof)["action"], "verify")

    def test_H07_unsupported_metadata_and_unfinished_tail(self):
        for version in (True, 2):
            bad = dict(self.head, payload=dict(self.head["payload"], format_version=version))
            self.log.write_bytes(encode([bad, tokens(30)]))
            self.assertEqual(self.read(save=True)["action"], "verify")
            self.assertFalse(self.cursor.exists())
        self.log.write_bytes(self.initial)
        self.read(save=True)
        old = self.cursor.read_bytes()
        with self.log.open("ab") as f:
            f.write(encode([compact(2)])[:-1])
        r = self.read(save=True)
        self.assertEqual((r["action"], r["lower_bound"]), ("verify", 1))
        self.assertEqual(self.cursor.read_bytes(), old)

    def test_H08_cursor_failure_preserves_verified_position(self):
        self.read(save=True)
        before = self.cursor.read_bytes()
        with self.log.open("ab") as f:
            f.write(encode([tokens(9, 1)]))
        with patch("runtime.os.replace", side_effect=OSError("disk")):
            self.assertEqual(self.read(save=True)["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), before)
        self.assertEqual(list(self.cursor.parent.iterdir()), [self.cursor])

    def test_H07_damaged_completion_flag_and_window_conflict_do_not_advance(self):
        self.read(save=True)
        before = self.cursor.read_bytes()
        bad = dict(type="compacted", payload=dict(compact(2)["payload"], success="false"))
        self.log.write_bytes(self.initial + encode([bad]))
        self.assertEqual(self.read(save=True)["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), before)
        self.log.write_bytes(self.initial + encode([tokens(10, 2)]))
        self.assertEqual(self.read(save=True)["action"], "verify")
        self.assertEqual(self.cursor.read_bytes(), before)
        self.log.write_bytes(self.initial + encode([tokens(10, 2), compact(2)]))
        r = self.read(save=True)
        self.assertEqual(r["action"], "handoff_pending")
        self.assertEqual((r["compactions"], r["lower_bound"], r["count_status"]), (None, 2, "lower_bound"))
        self.assertEqual(self.cursor.read_bytes(), before)

    def test_H04_disputed_chain_cannot_create_a_synthetic_lock(self):
        self.read(save=True)
        before = self.cursor.read_bytes()
        self.log.write_bytes(encode([self.head, tokens(10), compact(1), compact(2), tokens(50, 2)]))
        r = self.read(save=True)
        self.assertEqual((r["action"], r["lower_bound"], r["lock"]), ("verify", 1, None))
        self.assertEqual(self.cursor.read_bytes(), before)

    def test_H06_stale_tip_does_not_erase_a_verified_overshoot(self):
        old = self.read(save=True)
        before = self.cursor.read_bytes()
        self.log.write_bytes(self.initial + encode([tokens(810000, 1)]))
        r = self.read(save=True, expected_tip=old["tip"])
        self.assertEqual(r["action"], "handoff_pending")
        self.assertEqual(r["lock"]["reason"], "threshold")
        self.assertEqual(self.cursor.read_bytes(), before)
