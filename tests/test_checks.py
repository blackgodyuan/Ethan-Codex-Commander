import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.dont_write_bytecode = True
SKILL = Path(__file__).resolve().parents[1] / "skills/codex-commander"
sys.path.insert(0, str(SKILL / "scripts"))
from checks import decide, receipt, scan, settings


def compact(i):
    return dict(type="compacted", payload=dict(window_id=str(i), window_number=i,
                                                previous_window_id=str(i - 1)))


def tokens(active, window=0):
    return dict(type="event_msg", context_window=dict(window_id=str(window)),
                payload=dict(type="token_count", info=dict(model_context_window=1012000,
                    total_token_usage=dict(total_tokens=9000000),
                    last_token_usage=dict(total_tokens=12000 + active))))


class WindowTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = settings(SKILL / "assets/settings.json")
        self.path = self.root / "log.jsonl"
        self.meta = dict(type="session_meta", payload=dict(id="one", cwd=str(self.root)))

    def read(self, events, role="controller"):
        self.path.write_text("".join(json.dumps(e) + "\n" for e in [self.meta] + events))
        return scan([self.path], self.root, "one", role, self.cfg)

    def test_role_boundaries(self):
        for usage, action in ((0, "prefer"), (399999, "prefer"), (400000, "medium"),
                              (600000, "small"), (700000, "current_only"),
                              (799999, "current_only"), (800000, "handoff_pending")):
            self.assertEqual(self.read([tokens(usage)], "branch")["action"], action)

    def test_branch_lock_survives_compaction(self):
        r = self.read([tokens(820000), compact(1), tokens(10000, 1)], "branch")
        self.assertEqual((r["percent"], r["action"]), (1, "handoff_pending"))

    def test_controller_snapshots_then_prepares(self):
        events = [tokens(800000), tokens(810000), compact(1), tokens(800000, 1),
                  compact(2), tokens(800000, 2), compact(3), tokens(700000, 3)]
        r = self.read(events)
        self.assertEqual(r["snapshots"], [1, 2, 3])
        self.assertEqual(r["action"], "verify_recovery")
        r = self.read(events + [tokens(800000, 3), compact(4), tokens(0, 4)])
        self.assertEqual(r["lock"]["reason"], "threshold")
        self.assertEqual(r["action"], "handoff_pending")

    def test_controller_fallback(self):
        result = self.read([tokens(0)] + [compact(i) for i in range(1, 5)])
        self.assertEqual(result["lock"]["reason"], "extra_compaction")
        self.assertIsNone(result["percent"])

    def test_skip_replay_and_ignore_nested_event(self):
        result = self.read([tokens(0), compact(1), compact(1), tokens(10000, 1),
                            dict(type="response_item", payload=compact(2))])
        self.assertEqual(result["compactions"], 1)
        self.assertEqual(result["action"], "verify_recovery")

    def test_missing_or_corrupt_info_is_unknown(self):
        for events in ([tokens(0), compact(1)], [tokens(0), compact(2)],
                       [tokens(-14000)], [tokens(1000001)], [tokens(400000, 0), tokens(0, 2)],
                       [dict(type="event_msg", payload=dict(type="token_count"))]):
            self.assertEqual(self.read(events)["action"], "verify")

    def test_wrong_project_or_thread(self):
        self.read([tokens(0)])
        for root, thread in ((self.root, "other"), (self.root.parent, "one")):
            self.assertEqual(scan([self.path], root, thread, "branch", self.cfg)["action"], "verify")

    def test_log_segments(self):
        self.read([tokens(900000), compact(1)])
        extra = self.root / "next.jsonl"
        extra.write_text(json.dumps(self.meta) + "\n" + json.dumps(tokens(0, 1)) + "\n")
        result = scan([self.path, extra], self.root, "one", "branch", self.cfg)
        self.assertEqual(result["action"], "verify")
        self.assertIsNone(result["lock"])
        self.assertEqual(scan([extra, self.path], self.root, "one", "branch", self.cfg)["action"], "verify")
        result = scan([self.path, self.path], self.root, "one", "branch", self.cfg)
        self.assertEqual(result["action"], "verify")

    def test_configurable_controller_and_role(self):
        self.cfg.update(controller_compactions=0, handoff_percent=85)
        self.assertEqual(self.read([tokens(820000)])["action"], "prepare")
        self.assertEqual(self.read([tokens(850000)])["action"], "handoff_pending")
        self.assertEqual(self.read([tokens(820000)], "branch")["action"], "current_only")


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd()
        self.obj = dict(id="old", instance="project", root=str(self.root), protected=["active"],
                        kind="old", successor="next", handoff_verified=True, authorized=True,
                        controller_verified=True, stopped=True, work_closed_or_transferred=True,
                        descendants_clear=True, no_pending_input=True, dependencies_clear=True,
                        knowledge_saved=True, links_preserved=True, identity_verified=True, fresh_readback=True)

    def test_complete_handoff(self):
        self.assertEqual(decide(self.obj, self.root, "project"), "eligible")
        for key in self.obj:
            partial = self.obj.copy()
            partial.pop(key)
            self.assertEqual(decide(partial, self.root, "project"), "hold", key)

    def test_hold_uncertain_or_protected(self):
        for update in ({"kind": "controller"}, {"protected": ["old"]}, {"instance": "another"},
                       {"successor": "old"}, {"stopped": "true"}, {"authorized": False},
                       {"no_pending_input": False}, {"descendants_clear": False}):
            self.assertEqual(decide(dict(self.obj, **update), self.root, "project"), "hold")

    def test_temporary_requires_no_remaining_dependencies(self):
        self.obj.update(kind="temporary", delivered=True, needs_original=False,
                        domain_locked=False, ongoing_domain_need=False)
        self.assertEqual(decide(self.obj, self.root, "project"), "eligible")
        for key, flag in (("domain_locked", True), ("ongoing_domain_need", True),
                          ("domain_locked", None), ("needs_original", True), ("delivered", False), ("dependencies_clear", False)):
            self.assertEqual(decide(dict(self.obj, **{key: flag}), self.root, "project"), "hold")

    def test_only_one_transfer(self):
        before = {"active": ["active", "old"], "archived": ["past"]}
        after = {"active": ["active"], "archived": ["past", "old"]}
        self.assertTrue(receipt("old", before, after))
        for bad in (before, dict(active=[], archived=["past", "old", "active"]),
                    dict(active=["active"], archived=["old"]), dict(active=["active", "new"], archived=["past", "old"]),
                    dict(active=["active"], archived=["past", "old", "old"])):
            self.assertFalse(receipt("old", before, bad))
