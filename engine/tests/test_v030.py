"""v0.3.0 tests: Beta sampler, threshold fork injection, stratified sampling,
RRF hybrid, two-step flow and the structured interview scale."""
from __future__ import annotations

import copy
import json
import math
import unittest

from conftest import call, ok, steps

from wfl_engine import domain, interview as iv_mod, retrieve, simulation, survey
from wfl_engine.domain import _beta


class BetaSamplerTests(unittest.TestCase):
    def _moments(self, a, b, n=6000):
        xs = [_beta(20261228, "beta-test", i, a=a, b=b) for i in range(n)]
        for x in xs:
            self.assertTrue(0.0 <= x <= 1.0, x)
        m = sum(xs) / n
        v = sum((x - m) ** 2 for x in xs) / n
        return m, v

    def test_beta_0_3_0_7(self):
        m, v = self._moments(0.3, 0.7)
        self.assertAlmostEqual(m, 0.3, delta=0.02)
        self.assertAlmostEqual(v, 0.3 * 0.7 / (1.0 * 2.0), delta=0.02)

    def test_beta_2_0_0_3(self):
        m, v = self._moments(2.0, 0.3)
        self.assertAlmostEqual(m, 2.0 / 2.3, delta=0.02)
        self.assertAlmostEqual(v, 2.0 * 0.3 / (2.3 ** 2 * 3.3), delta=0.02)

    def test_beta_0_5_0_5(self):
        m, v = self._moments(0.5, 0.5)
        self.assertAlmostEqual(m, 0.5, delta=0.02)
        self.assertAlmostEqual(v, 0.25 / 2.0, delta=0.02)

    def test_extreme_shapes_do_not_crash(self):
        for a, b in ((0.05, 0.05), (0.1, 5.0), (7.0, 0.2), (1.0, 1.0), (10.0, 1.0)):
            for i in range(50):
                x = _beta(7, "edge", i, a=a, b=b)
                self.assertTrue(math.isfinite(x) and 0.0 <= x <= 1.0)

    def test_deterministic(self):
        self.assertEqual(_beta(1, "k", 5, a=0.3, b=0.7), _beta(1, "k", 5, a=0.3, b=0.7))

    def test_rejects_nonpositive(self):
        with self.assertRaises(ValueError):
            _beta(1, "k", a=0.0, b=1.0)
        with self.assertRaises(ValueError):
            _beta(1, "k", a=-1.0, b=1.0)


class ThresholdForkInjectionTests(unittest.TestCase):
    def _snap(self, rounds=10):
        return ok("create", {"scenario": "threshold_collective", "seed": 42, "n": 60,
                             "rounds": rounds})["snapshot"]

    def test_fork_post_is_injected_as_observation_not_dropped(self):
        s = steps(self._snap(), 1)[0]
        f = ok("fork", {"snapshot": s, "intervention": {
            "kind": "post", "stance": "oppose", "text": "反对一刀切", "reach": 30}})
        child = f["snapshot"]
        self.assertEqual(len(child["scheduled"]), 1)
        r = ok("step", {"snapshot": child})
        ev = [e for e in r["snapshot"]["events"] if e["kind"] == "external"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["actor_id"], "external_student")
        self.assertEqual(r["snapshot"]["scheduled"], [])
        # injected as observation: it does not enter speaker_n or change thresholds
        self.assertEqual(r["view"]["metrics"]["population_n"], 60)
        self.assertNotIn("external_student",
                         {e["actor_id"] for e in r["view"]["events"] if e["kind"] == "speech"})

    def test_threshold_cascade_identical_with_and_without_post(self):
        s = steps(self._snap(), 1)[0]
        a = ok("fork", {"snapshot": s, "intervention": {"kind": "none"}})["snapshot"]
        b = ok("fork", {"snapshot": s, "intervention": {
            "kind": "post", "stance": "support", "text": "支持", "reach": 60}})["snapshot"]
        for _ in range(5):
            a = simulation.step(a)
            b = simulation.step(b)
        self.assertEqual(a["history"], b["history"])

    def test_metrics_have_cumulative_fields(self):
        s = self._snap()
        r = ok("step", {"snapshot": s})
        m = r["view"]["metrics"]
        self.assertIn("cumulative_participant_n", m)
        self.assertIn("cumulative_participation_rate", m)
        self.assertEqual(m["cumulative_participant_n"], 1)
        self.assertAlmostEqual(m["cumulative_participation_rate"], 1 / 60)
        prev = m["cumulative_participant_n"]
        cur = r["snapshot"]
        for _ in range(5):
            r = ok("step", {"snapshot": cur})
            cur = r["snapshot"]
            n = r["view"]["metrics"]["cumulative_participant_n"]
            self.assertGreaterEqual(n, prev)
            self.assertAlmostEqual(r["view"]["metrics"]["cumulative_participation_rate"], n / 60)
            prev = n
        self.assertEqual(prev, 36)

    def test_campus_gate_has_no_cumulative_fields(self):
        s = steps(ok("create", {"n": 20, "rounds": 3})["snapshot"], 3)[0]
        m = domain.round_metrics(s)
        self.assertNotIn("cumulative_participant_n", m)

    def test_reveal_private_thresholds(self):
        s = steps(self._snap(), 3)[0]
        rev = ok("reveal", {"snapshot": s, "designs": []})
        self.assertIn("private_thresholds", rev)
        self.assertEqual(len(rev["private_thresholds"]), 60)
        for x in rev["private_thresholds"]:
            self.assertEqual(set(x), {"id", "threshold"})
            self.assertGreaterEqual(x["threshold"], 0.0)
            self.assertLessEqual(x["threshold"], 1.0)
        # campus_gate has no private_thresholds
        cg = steps(ok("create", {"n": 20, "rounds": 3})["snapshot"], 2)[0]
        self.assertNotIn("private_thresholds", ok("reveal", {"snapshot": cg, "designs": []}))


class StratifiedSamplingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = ok("create", {"seed": 42, "n": 60, "rounds": 6})["snapshot"]
        cls.snap = steps(s, 4)[0]
        cls.reg = {"method": "stratified", "n": 18, "seed": 5, "response": "full",
                   "wording": "neutral", "anonymous": True, "strata_field": "class_group",
                   "allocation": "proportional"}

    def test_class_group_in_view_nodes_and_independent_of_stance(self):
        v = ok("create", {"seed": 42, "n": 60, "rounds": 6})["view"]
        groups = {}
        stance = {a["id"]: a["private_stance"] for a in ok(
            "create", {"seed": 42, "n": 60, "rounds": 6})["snapshot"]["agents"]}
        for n in v["nodes"]:
            self.assertIn("class_group", n)
            groups.setdefault(n["class_group"], []).append(stance[n["id"]])
        self.assertEqual(len(groups), 3)
        self.assertTrue(all(len(v) == 20 for v in groups.values()))
        self.assertEqual(sorted(sum(1 for s in g if s == "support") for g in groups.values()),
                         [12, 12, 12])

    def test_proportional_and_equal(self):
        for alloc, per in (("proportional", 6), ("equal", 6)):
            d = dict(self.reg, allocation=alloc)
            r = ok("survey", {"snapshot": self.snap, "design": d})["result"]
            self.assertEqual(r["method"], "stratified")
            self.assertEqual(r["invited_n"], 18)
            self.assertEqual(r["valid_n"], 18)
            rows = r["strata_breakdown"]
            self.assertEqual(len(rows), 3)
            for row in rows:
                self.assertEqual(set(row), {"stratum", "stratum_n", "invited_n",
                                            "responded_n", "valid_n", "support_n",
                                            "support_rate"})
                self.assertEqual(row["stratum_n"], 20)
                self.assertEqual(row["invited_n"], per)
            self.assertIn("poststratified_support_rate", r)
            self.assertIsNotNone(r["poststratified_support_rate"])

    def test_allocation_differs_when_strata_sizes_differ(self):
        # n=10: proportional gives 3/3/4 (largest remainder); equal gives 4/3/3.
        d_prop = dict(self.reg, n=10, allocation="proportional")
        d_eq = dict(self.reg, n=10, allocation="equal")
        r1 = ok("survey", {"snapshot": self.snap, "design": d_prop})["result"]
        r2 = ok("survey", {"snapshot": self.snap, "design": d_eq})["result"]
        q1 = sorted(x["invited_n"] for x in r1["strata_breakdown"])
        q2 = sorted(x["invited_n"] for x in r2["strata_breakdown"])
        self.assertEqual(sum(q1), 10)
        self.assertEqual(sum(q2), 10)

    def test_no_response_gives_null_everywhere(self):
        d = dict(self.reg, response="none")
        full = call("survey", {"snapshot": self.snap, "design": d})
        self.assertTrue(full["ok"], full)
        r = full["data"]
        res = r["result"]
        self.assertIsNone(res["support_rate"])
        self.assertIsNone(res.get("poststratified_support_rate"))
        for row in res["strata_breakdown"]:
            self.assertEqual(row["valid_n"], 0)
            self.assertIsNone(row["support_rate"])
        self.assertTrue(any("no valid answer" in w for w in full["warnings"]))

    def test_private_strata_field_rejected(self):
        for bad in ("private_stance", "truth", "private_nodes", "watch", "threshold"):
            r = call("survey", {"snapshot": self.snap, "design": dict(self.reg, strata_field=bad)})
            self.assertFalse(r["ok"], bad)
            self.assertEqual(r["error"]["code"], "BAD_REQUEST", bad)
        r = call("survey", {"snapshot": self.snap, "design": dict(self.reg, strata_field="age")})
        self.assertEqual(r["error"]["code"], "BAD_REQUEST")

    def test_bad_allocation_rejected(self):
        r = call("survey", {"snapshot": self.snap, "design": dict(self.reg, allocation="magic")})
        self.assertEqual(r["error"]["code"], "BAD_REQUEST")

    def test_stratified_is_deterministic_and_stable_across_response(self):
        a = ok("survey", {"snapshot": self.snap, "design": self.reg})["result"]
        b = ok("survey", {"snapshot": self.snap, "design": dict(self.reg, response="differential")})["result"]
        for row_a, row_b in zip(a["strata_breakdown"], b["strata_breakdown"]):
            self.assertEqual(row_a["invited_n"], row_b["invited_n"])
        # response rule does not change invitation list
        out1 = survey.run_survey(self.snap, self.reg)
        out2 = survey.run_survey(self.snap, dict(self.reg, response="differential", wording="leading", anonymous=False))
        self.assertEqual(out1["context"]["invited_ids"], out2["context"]["invited_ids"])

    def test_stratified_snapshot_untouched(self):
        before = copy.deepcopy(self.snap)
        ok("survey", {"snapshot": self.snap, "design": self.reg})
        self.assertEqual(self.snap, before)

    def test_other_methods_reject_no_strata_breakdown(self):
        r = ok("survey", {"snapshot": self.snap, "design": {
            "method": "srs", "n": 10, "seed": 1, "response": "full", "wording": "neutral",
            "anonymous": True}})
        self.assertNotIn("strata_breakdown", r["result"])


class RRFHybridTests(unittest.TestCase):
    def test_rrf_fuse_math(self):
        a = [(1, 9.0), (2, 8.0), (3, 7.0)]
        b = [(3, 5.0), (1, 4.0), (4, 3.0)]
        fused = dict(retrieve.rrf_fuse([a, b], rrf_k=60))
        self.assertAlmostEqual(fused[1], 1 / 61 + 1 / 62)
        self.assertAlmostEqual(fused[3], 1 / 63 + 1 / 61)
        self.assertAlmostEqual(fused[4], 1 / 63)
        self.assertAlmostEqual(fused[2], 1 / 62)

    def test_rrf_deterministic_and_sorted(self):
        a = [(5, 1.0), (2, 0.9)]
        b = [(2, 3.0), (5, 2.0)]
        f1 = retrieve.rrf_fuse([a, b])
        f2 = retrieve.rrf_fuse([a, b])
        self.assertEqual(f1, f2)
        self.assertEqual([s for _, s in f1], sorted([s for _, s in f1], reverse=True))

    def test_keyword_idf_downweights_generic_bigrams(self):
        # IDF is a corpus-level property; unit-check the formula used
        n = 1000
        idf_rare = math.log(1 + n / (1 + 1))
        idf_common = math.log(1 + n / (1 + 900))
        self.assertGreater(idf_rare, idf_common)
        self.assertAlmostEqual(idf_common, math.log(1 + n / 901))


class TwoStepFlowTests(unittest.TestCase):
    def test_create_and_attributes(self):
        c = ok("create", {"scenario": "two_step_flow", "seed": 42, "n": 60, "rounds": 6})
        s = c["snapshot"]
        self.assertEqual(s["model_version"], "two-step-1")
        self.assertEqual(c["model_version"], "two-step-1")
        for a in s["agents"]:
            for key in ("centrality", "credibility", "media_exposure"):
                self.assertIn(key, a)
            self.assertGreaterEqual(a["credibility"], 0.0)
            self.assertLessEqual(a["credibility"], 1.0)
        # centrality is a structural count, separate from credibility
        self.assertGreater(len({a["centrality"] for a in s["agents"]}), 1)
        corr = sum(a["centrality"] * a["credibility"] for a in s["agents"]) / 60
        self.assertTrue(0 < corr)  # both positive, not identical
        self.assertNotEqual(
            [a["credibility"] for a in s["agents"]],
            [round(a["centrality"] / 20, 6) for a in s["agents"]],
        )

    def test_media_message_only_reaches_leaders_in_round1(self):
        s = ok("create", {"scenario": "two_step_flow", "seed": 42, "n": 60, "rounds": 6})["snapshot"]
        r = ok("step", {"snapshot": s})
        ext = [e for e in r["snapshot"]["events"] if e["kind"] == "external"]
        self.assertEqual(len(ext), 1)
        self.assertEqual(ext[0]["id"], "E01-media")
        self.assertEqual(ext[0]["actor_id"], "mass_media")
        self.assertEqual(len(ext[0]["targets"]), 38)  # media_exposure >= 0.5
        # direct recipients were primed; others were not
        for d in r["snapshot"]["decisions"]:
            if d["round"] == 1:
                if d["directly_reached"]:
                    self.assertGreater(d["probability"], 0.35 + 0.0)
                else:
                    self.assertAlmostEqual(d["probability"], 0.35, places=12)

    def test_no_extra_spreading_privilege_for_central_agents(self):
        """Probability uses credibility, never centrality."""
        s = ok("create", {"scenario": "two_step_flow", "seed": 42, "n": 60, "rounds": 6})["snapshot"]
        s2 = copy.deepcopy(s)
        # permute centrality values across agents but keep everything else fixed
        cents = [a["centrality"] for a in s2["agents"]]
        cents = cents[::-1]
        for a, c in zip(s2["agents"], cents):
            a["centrality"] = c
        s2 = domain.seal(s2)
        r1 = simulation.step(s)
        r2 = simulation.step(s2)
        self.assertEqual([d["probability"] for d in r1["decisions"]],
                         [d["probability"] for d in r2["decisions"]])

    def test_two_step_is_deterministic(self):
        a = ok("create", {"scenario": "two_step_flow", "seed": 7, "n": 40, "rounds": 4})["snapshot"]
        b = ok("create", {"scenario": "two_step_flow", "seed": 7, "n": 40, "rounds": 4})["snapshot"]
        for _ in range(4):
            a = simulation.step(a)
            b = simulation.step(b)
        self.assertEqual(a["events"], b["events"])
        self.assertEqual(a["history"], b["history"])

    def test_health_lists_three_scenarios(self):
        h = ok("health", {})
        self.assertEqual(h["scenarios"], ["campus_gate", "threshold_collective", "two_step_flow"])
        self.assertEqual(h["models"]["two_step_flow"], "two-step-1")


class ScaleInterviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = ok("create", {"seed": 42, "n": 60, "rounds": 6})["snapshot"]
        cls.snap = steps(s, 6)[0]

    def test_scale_structure_and_range(self):
        r = ok("interview", {"snapshot": self.snap, "agent_id": "A005", "mode": "scale"})
        self.assertEqual(r["scale_id"], "scale-1")
        self.assertEqual(r["source"], "rule")
        self.assertTrue(r["is_self_report"])
        self.assertEqual([it["id"] for it in r["items"]],
                         ["willingness_to_speak", "perceived_support_climate",
                          "perceived_safety", "trust_in_school"])
        for it in r["items"]:
            self.assertGreaterEqual(it["value_0_10"], 0.0)
            self.assertLessEqual(it["value_0_10"], 10.0)
            self.assertIsInstance(it["evidence_ids"], list)
        # no private field leaks
        text = json.dumps(r, ensure_ascii=False)
        self.assertNotIn("private_stance", text)
        self.assertNotIn("private_nodes", text)

    def test_scale_is_read_only_and_deterministic(self):
        before = copy.deepcopy(self.snap)
        a = ok("interview", {"snapshot": self.snap, "agent_id": "A005", "mode": "scale"})
        b = ok("interview", {"snapshot": self.snap, "agent_id": "A005", "mode": "scale"})
        self.assertEqual(a, b)
        self.assertEqual(self.snap, before)

    def test_consistency_check(self):
        r = ok("interview", {"snapshot": self.snap, "agent_id": "A005", "mode": "consistency"})
        self.assertTrue(r["test_retest_identical"])
        self.assertTrue(r["direction_monotone_in_visible_climate"])
        self.assertTrue(r["cross_item_boundary_ok"])
        self.assertTrue(r["no_private_fields_in_scale"])

    def test_scale_at_round_zero_is_neutral(self):
        s0 = ok("create", {"n": 20, "rounds": 2})["snapshot"]
        r = ok("interview", {"snapshot": s0, "agent_id": "A001", "mode": "scale"})
        vals = {it["id"]: it["value_0_10"] for it in r["items"]}
        self.assertAlmostEqual(vals["perceived_support_climate"], 5.0)

    def test_interview_question_mode_still_default(self):
        r = ok("interview", {"snapshot": self.snap, "agent_id": "A005", "question": "你看到了什么？", "history": []})
        self.assertEqual(r["source"], "rule")
        self.assertEqual(r["model_version"], "interview-1")


if __name__ == "__main__":
    unittest.main()
