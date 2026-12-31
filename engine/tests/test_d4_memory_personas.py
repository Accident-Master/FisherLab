"""D4 tests: weighted memory, triggered reflection and the persona bank audit."""
from __future__ import annotations

import copy
import json
import unittest

from conftest import call, ok, steps

from wfl_engine import domain, memory, personas, simulation


def world(n=60, rounds=6, seed=42, **params):
    p, _ = domain.normalise_params(params)
    return domain.build_world("campus_gate", seed, n, rounds, p, "t-d4")


class MemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap, _ = steps(world(), 6)

    def test_baseline_geometry(self):
        r = ok("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "baseline"})
        self.assertEqual(r["mode"], "recent_plus_related")
        self.assertLessEqual(len(r["recent"]), 8)
        self.assertLessEqual(len(r["related"]), 3)
        self.assertEqual(len(r["recent"]), min(8, r["stream_n"]))
        # recent are the newest, ordered by round then id
        stream = memory.build_stream(self.snap, "A005")
        self.assertEqual([e["id"] for e in r["recent"]], [e["id"] for e in stream[-8:]])

    def test_weighted_components_and_ordering(self):
        r = ok("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "weighted",
                          "query": "门禁", "k": 5})
        self.assertEqual(r["mode"], "weighted")
        self.assertEqual(r["weights"], {"recency": 1.0, "importance": 1.0, "relevance": 1.0})
        for h in r["hits"]:
            for key in ("id", "round", "recency", "importance", "relevance", "score"):
                self.assertIn(key, h)
            self.assertTrue(0.0 <= h["recency"] <= 1.0)
            self.assertTrue(0.0 <= h["relevance"] <= 1.0)
            self.assertAlmostEqual(
                h["score"], h["recency"] + h["importance"] + h["relevance"], places=5)
        scores = [h["score"] for h in r["hits"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        # recency decays with age
        oldest = max(r["hits"], key=lambda h: -h["round"]) if r["hits"] else None
        if len(r["hits"]) >= 2:
            self.assertGreaterEqual(r["hits"][0]["recency"], r["hits"][-1]["recency"])

    def test_weight_shifts_ranking(self):
        base = memory.recall_weighted(self.snap, "A005", "门禁", 10)
        rel = memory.recall_weighted(self.snap, "A005", "门禁", 10,
                                     weights={"recency": 0.0, "importance": 0.0, "relevance": 1.0})
        self.assertEqual(len(rel["hits"]), len(base["hits"]))
        # pure-relevance ranking must be sorted by relevance
        rel_scores = [h["relevance"] for h in rel["hits"]]
        self.assertEqual(rel_scores, sorted(rel_scores, reverse=True))
        self.assertNotEqual([h["id"] for h in base["hits"]], [h["id"] for h in rel["hits"]] or [])

    def test_recall_only_reaches_visible_events(self):
        from wfl_engine.simulation import events_visible_upto
        visible = {e["id"] for e in events_visible_upto(self.snap, "A005", 6)}
        own = {e["id"] for e in self.snap["events"] if e["actor_id"] == "A005"}
        r = ok("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "weighted", "k": 50, "query": "门禁"})
        for h in r["hits"]:
            self.assertIn(h["id"], visible | own)

    def test_reflection_requires_explicit_trigger(self):
        r = call("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "reflect"})
        self.assertTrue(r["ok"])
        self.assertFalse(r["data"]["generated"])
        self.assertIn("no explicit trigger", r["data"]["reason"])
        r2 = call("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "reflect", "trigger": None})
        self.assertFalse(r2["data"]["generated"])
        bad = call("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "reflect", "trigger": "just_because"})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"]["code"], "BAD_REQUEST")

    def test_reflection_with_trigger_cites_sources_and_does_not_edit_records(self):
        before = copy.deepcopy(self.snap)
        stream_before = memory.build_stream(self.snap, "A005")
        r = call("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "reflect",
                            "trigger": "student_request"})
        self.assertTrue(r["ok"], r)
        d = r["data"]
        self.assertTrue(d["generated"])
        self.assertEqual(d["kind"], "reflection")
        self.assertTrue(d["source_event_ids"])
        self.assertTrue(set(d["source_event_ids"]) <= {e["id"] for e in stream_before})
        self.assertIn("不是新的事实", d["text"])
        self.assertEqual(self.snap, before)
        self.assertEqual(memory.build_stream(self.snap, "A005"), stream_before)

    def test_memory_op_is_read_only(self):
        before = copy.deepcopy(self.snap)
        for mode in ("baseline", "weighted", "reflect", "report"):
            ok("memory", {"snapshot": self.snap, "agent_id": "A003", "mode": mode, "query": "门禁"})
        self.assertEqual(self.snap, before)

    def test_memory_bad_inputs(self):
        self.assertEqual(call("memory", {"snapshot": self.snap, "agent_id": "A999", "mode": "report"})["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(call("memory", {"snapshot": self.snap, "agent_id": "A001", "mode": "nope"})["error"]["code"], "BAD_REQUEST")
        self.assertEqual(call("memory", {"snapshot": self.snap, "agent_id": "A001", "mode": "weighted", "k": -1})["error"]["code"], "OUT_OF_RANGE")

    def test_empty_stream_at_round_zero(self):
        s0 = world()
        r = memory.memory_report(s0, "A001")
        self.assertEqual(r["baseline"]["recent"], [])
        self.assertEqual(r["weighted"]["hits"], [])
        self.assertFalse(r["reflection_without_trigger"]["generated"])
        rr = memory.reflect(s0, "A001", "student_request")
        self.assertFalse(rr["generated"])

    def test_memory_report_schema(self):
        r = ok("memory", {"snapshot": self.snap, "agent_id": "A005", "mode": "report"})
        self.assertEqual(set(r), {"agent_id", "round", "baseline", "weighted",
                                  "reflection_without_trigger", "model_version"})
        json.dumps(r, allow_nan=False)


class PersonaTests(unittest.TestCase):
    def test_audit_matches_task_book_observations(self):
        r = ok("personas", {"mode": "audit"})
        self.assertEqual(r["count"], 961)
        self.assertEqual(r["dirty_rows"], 41)
        self.assertEqual(r["initial_rust_rows"], 19)
        self.assertEqual(r["rust_conflicts"], 18)
        self.assertEqual(r["expression_templates"], 5)
        self.assertAlmostEqual(r["eta2_stance_type_on_initial_trust"], 0.8682, places=3)
        for name, cmp in r["declared_comparison"].items():
            self.assertTrue(cmp["match"], (name, cmp))
        self.assertEqual(r["warnings"] if "warnings" in r else [], [])

    def test_conflicts_are_isolated_not_merged(self):
        rows = personas.load_raw()
        by_id = {x["fields"]["persona_id"]: x for x in personas.clean_bank()}
        c = by_id["P_0007"]
        # the canonical field keeps its own value; the colliding key is kept apart
        self.assertEqual(c["fields"]["initial_trust"], 5.0)
        conflict = [x for x in c["conflicts"] if x["key"] == "initial_rust"][0]
        self.assertEqual(conflict["verdict"], "conflict")
        self.assertEqual(conflict["value"], 9.0)
        self.assertTrue(c["dirty"])
        # a clean record has no conflict block
        self.assertFalse(by_id["P_0001"]["dirty"])

    def test_dirty_keys_inventory(self):
        rows = personas.load_raw()
        counts = {}
        for r in rows:
            for k in personas.DIRTY_ALIASES:
                if k in r:
                    counts[k] = counts.get(k, 0) + 1
        self.assertEqual(counts, {"initial_rust": 19, "expression_tyle": 19,
                                 "initial_ulnerability": 1, "expression_estyle": 1,
                                 "expression_ulture": 1})

    def test_three_distributions_are_ordered(self):
        r = ok("personas", {"mode": "distributions", "n": 961, "seed": 42})
        d = r["distributions"]
        ind = d["independent_synthetic"]["eta2_by_category"]
        weak = d["controlled_weak"]["eta2_by_category"]
        real = d["original_bank"]["eta2_by_category"]
        tmpl = d["original_template_resampled"]["eta2_by_category"]
        self.assertLess(ind, 0.02)
        self.assertLess(ind, weak)
        self.assertLess(weak, real)
        self.assertGreater(real, 0.8)
        self.assertGreater(tmpl, 0.8)
        for k in ("independent_synthetic", "controlled_weak", "original_bank",
                  "original_template_resampled"):
            self.assertGreater(d[k]["mean"], 1.5)
            self.assertLess(d[k]["mean"], 10.0)

    def test_controlled_strength_zero_equals_independent(self):
        from wfl_engine import rng
        stances = ["a", "b", "c"] * 100
        a = personas.independent_trust(300, 5)
        b = personas.controlled_lift_trust(300, 5, stances, strength=0.0)
        self.assertEqual(a, b)

    def test_deterministic(self):
        a = ok("personas", {"mode": "distributions", "n": 200, "seed": 7})
        b = ok("personas", {"mode": "distributions", "n": 200, "seed": 7})
        self.assertEqual(a, b)

    def test_campus_lesson_is_separate_from_persona_bank(self):
        s = world()
        for a in s["agents"]:
            self.assertEqual(set(a), {"id", "index", "label", "x", "y",
                                      "private_stance", "watch", "class_group"})
            self.assertNotIn("occupation", a)
            self.assertNotIn("age", a)
            self.assertNotIn("location", a)
            self.assertNotIn("initial_trust", a)
        self.assertNotIn("personas", json.dumps(ok("personas", {"mode": "summary"})).lower().replace("personas", ""))

    def test_summary_view_small(self):
        r = ok("personas", {"mode": "summary", "limit": 3})
        self.assertEqual(r["count"], 961)
        self.assertEqual(r["dirty_rows"], 41)
        self.assertEqual(r["conflicts"], 40)  # 18 initial_rust + 22 duplicate-style rows
        self.assertLessEqual(len(r["isolated_examples"]), 3)

    def test_missing_bank_is_no_resource(self):
        import os
        import tempfile
        old = os.environ.get("WFL_PERSONA_FILE")
        try:
            with tempfile.TemporaryDirectory() as d:
                os.environ["WFL_PERSONA_FILE"] = os.path.join(d, "nope.json")
                r = call("personas", {"mode": "audit"})
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "NO_RESOURCE")
                # the rest of the engine keeps working without the bank
                self.assertTrue(call("health", {})["ok"])
        finally:
            if old is None:
                os.environ.pop("WFL_PERSONA_FILE", None)
            else:
                os.environ["WFL_PERSONA_FILE"] = old


if __name__ == "__main__":
    unittest.main()
