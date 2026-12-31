"""Privacy boundary: what may never appear in a pre-reveal payload."""
from __future__ import annotations

import json
import unittest

from conftest import call, create, ok, steps

#: Keys that must never leak into any student-safe projection.
FORBIDDEN_KEYS = {
    "private_stance",
    "private_nodes",
    "private_support_n",
    "private_support_rate",
    "truth",
    "snapshot",
    "decisions",
    "audits",
}


def walk_keys(obj, path="root"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield path + "." + str(k), k
            yield from walk_keys(v, path + "." + str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_keys(v, f"{path}[{i}]")


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.initial = create()
        self.snap = self.initial["snapshot"]
        self.views = [self.initial["view"]]

    def test_view_has_no_private_fields(self):
        cur, outs = steps(self.snap, 6)
        for o in outs:
            self.views.append(o["view"])
        for v in self.views:
            keys = {k for _, k in walk_keys(v)}
            self.assertEqual(keys & FORBIDDEN_KEYS, set(), f"leak in view: {keys & FORBIDDEN_KEYS}")
            self.assertEqual(len(v["nodes"]), 60)
            for n in v["nodes"]:
                self.assertEqual(set(n), {"id", "x", "y", "label", "spoken", "public_stance", "class_group"})
                self.assertIn(n["public_stance"], ("support", "oppose", "neutral", None))
                self.assertTrue(0.0 <= n["x"] <= 1.0 and 0.0 <= n["y"] <= 1.0)
            self.assertEqual(set(v["metrics"]), {
                "population_n", "speaker_n", "support_speaker_n", "public_support_rate"})
            self.assertEqual(v["metrics"]["population_n"], 60)

    def test_survey_never_leaks_private_fields(self):
        snap, _ = steps(self.snap, 2)
        for design in (
            {"method": "public", "n": None, "seed": 1, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "srs", "n": 20, "seed": 1, "response": "differential", "wording": "leading", "anonymous": False},
            {"method": "active", "n": 30, "seed": 1, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "census", "n": None, "seed": 1, "response": "none", "wording": "neutral", "anonymous": True},
        ):
            r = call("survey", {"snapshot": snap, "design": design})
            self.assertTrue(r["ok"], r)
            keys = {k for _, k in walk_keys(r)}
            self.assertEqual(keys & FORBIDDEN_KEYS, set(), f"leak: {keys & FORBIDDEN_KEYS}")
            self.assertEqual(set(r["data"]), {"result"})

    def test_interview_and_trace_never_leak(self):
        snap, _ = steps(self.snap, 4)
        for aid in ("A001", "A017", "A060"):
            for q in ("你看到了什么？", "你为什么没有说？", "什么会改变你的决定？", "你支持还是反对？", "随便聊聊"):
                r = call("interview", {"snapshot": snap, "agent_id": aid, "question": q, "history": []})
                self.assertTrue(r["ok"], r)
                keys = {k for _, k in walk_keys(r)}
                self.assertEqual(keys & FORBIDDEN_KEYS, set(), f"leak: {keys & FORBIDDEN_KEYS}")
                for fact in r["data"]["visible_facts"]:
                    for other in ("A001", "A002", "A003", "support", "oppose"):
                        if other == aid:
                            continue
                        self.assertNotIn(f"private_stance", fact)
            t = call("trace", {"snapshot": snap, "agent_id": aid, "round": 4})
            self.assertTrue(t["ok"], t)
            keys = {k for _, k in walk_keys(t)}
            self.assertEqual(keys & FORBIDDEN_KEYS, set(), f"leak: {keys & FORBIDDEN_KEYS}")
            for e in t["data"]["events"]:
                self.assertEqual(set(e), {"id", "round", "actor_id", "kind", "text", "target_id"})

    def test_fork_child_view_is_clean(self):
        snap, _ = steps(self.snap, 2)
        r = ok("fork", {"snapshot": snap, "intervention": {"kind": "post", "stance": "oppose", "text": "我反对", "reach": 30}})
        keys = {k for _, k in walk_keys(r["view"])}
        self.assertEqual(keys & FORBIDDEN_KEYS, set())

    def test_view_keys_are_exactly_protocol(self):
        v = self.initial["view"]
        self.assertEqual(set(v), {"run_id", "branch_id", "round", "rounds", "nodes", "edges", "events", "metrics"})
        for e in v["events"]:
            self.assertEqual(set(e), {"id", "round", "actor_id", "kind", "text", "target_id"})
        for e in v["edges"]:
            self.assertEqual(set(e), {"source", "target", "kind"})

    def test_no_nan_anywhere(self):
        snap, _ = steps(self.snap, 6)
        for op, payload in (
            ("reveal", {"snapshot": snap, "designs": [
                {"method": "srs", "n": 20, "seed": 3, "response": "none", "wording": "neutral", "anonymous": True},
                {"method": "public", "n": None, "seed": 3, "response": "full", "wording": "neutral", "anonymous": True},
            ]}),
            ("interview", {"snapshot": snap, "agent_id": "A010", "question": "你看到了什么", "history": []}),
            ("trace", {"snapshot": snap, "agent_id": "A010", "round": 6}),
        ):
            r = call(op, payload)
            self.assertTrue(r["ok"], r)
            json.dumps(r, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
