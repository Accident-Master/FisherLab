"""Lesson 2: Granovetter threshold collective action (scenario ``threshold_collective``)."""
from __future__ import annotations

import copy
import unittest

from conftest import call, ok, steps

from wfl_engine import domain, simulation


def create_t(**kw):
    payload = {"scenario": "threshold_collective", "seed": 42, "n": 60, "rounds": 10}
    payload.update(kw)
    return ok("create", payload)


class ThresholdLessonTests(unittest.TestCase):
    def test_defaults_and_model_version(self):
        c = create_t()
        self.assertEqual(c["model_version"], "threshold-1")
        s = c["snapshot"]
        self.assertEqual(s["model_version"], "threshold-1")
        self.assertEqual(s["params"], {"threshold": 0.10, "spread": 0.30,
                                       "feedback": True, "cooldown": 0})
        self.assertEqual(sum(1 for a in s["agents"] if a["private_stance"] == "support"), 36)
        self.assertEqual(sum(1 for a in s["agents"] if a["private_stance"] == "oppose"), 24)
        for a in s["agents"]:
            self.assertIn("threshold", a)
            if a["private_stance"] == "oppose":
                self.assertEqual(a["threshold"], 1.0)
        # exactly one eager first mover with threshold 0
        zeros = [a for a in s["agents"] if a["private_stance"] == "support" and a["threshold"] == 0.0]
        self.assertEqual(len(zeros), 1)

    def test_campus_gate_unchanged(self):
        c = ok("create", {"scenario": "campus_gate", "seed": 42, "n": 60, "rounds": 6})
        self.assertEqual(c["model_version"], "abm-1")
        self.assertEqual(c["snapshot"]["params"],
                         {"pressure": 2.0, "feedback": True, "cooldown": 0, "base": 0.35})
        for a in c["snapshot"]["agents"]:
            self.assertNotIn("threshold", a)
        # default scenario is still campus_gate
        self.assertEqual(ok("create", {})["model_version"], "abm-1")

    def test_cascade_starts_with_one_and_grows(self):
        s = create_t()["snapshot"]
        joined = []
        for _ in range(10):
            s = simulation.step(s)
            joined.append(domain.round_metrics(s)["speaker_n"])
        self.assertEqual(joined[0], 1)
        self.assertGreater(joined[0] + joined[1], joined[0])
        self.assertGreater(max(joined), 10)
        # monotone: signatures are permanent, so cumulative joined never decreases
        cumulative = 0
        for j in joined:
            cumulative += j
        self.assertGreater(cumulative, 10)

    def test_participant_never_joins_before_threshold(self):
        s = create_t()["snapshot"]
        signed_so_far = 0
        for rnd in range(1, 11):
            prev_signed = signed_so_far
            share = prev_signed / 60
            s = simulation.step(s)
            joined = [d for d in s["decisions"] if d["round"] == rnd and d["spoken"]]
            for d in joined:
                agent = next(a for a in s["agents"] if a["id"] == d["agent_id"])
                self.assertEqual(agent["private_stance"], "support")
                self.assertGreaterEqual(share, agent["threshold"], (rnd, d))
            signed_so_far += len(joined)
        self.assertGreater(signed_so_far, 10)

    def test_no_one_joins_twice(self):
        s = create_t()["snapshot"]
        seen = set()
        for _ in range(10):
            s = simulation.step(s)
            for d in s["decisions"]:
                if d["round"] == s["round"] and d["spoken"]:
                    self.assertNotIn(d["agent_id"], seen)
                    seen.add(d["agent_id"])
        self.assertEqual(len(seen), len({d["agent_id"] for d in s["decisions"] if d["spoken"]}))

    def test_threshold_too_high_aborts_cascade(self):
        # mean threshold 0.9 -> only the first mover joins, then nobody reaches 0.9
        s = create_t(params={"threshold": 0.9, "spread": 0.0})["snapshot"]
        for _ in range(6):
            s = simulation.step(s)
        self.assertEqual(domain.round_metrics(s)["speaker_n"], 0)
        self.assertEqual(sum(1 for d in s["decisions"] if d["spoken"]), 1)

    def test_low_threshold_full_cascade(self):
        s = create_t(params={"threshold": 0.0, "spread": 0.0}, rounds=4)["snapshot"]
        for _ in range(4):
            s = simulation.step(s)
        total = sum(1 for d in s["decisions"] if d["spoken"])
        self.assertEqual(total, 36)  # all participants sign within a round or two

    def test_deterministic_and_order_invariant(self):
        a = create_t()
        sa = a["snapshot"]
        sb = copy.deepcopy(sa)
        order = list(range(60))[::-1]
        sb["agents"] = [sb["agents"][i] for i in order]
        sb = domain.seal(sb)
        for _ in range(6):
            sa = simulation.step(sa)
            sb = simulation.step(sb)
        self.assertEqual(sa["events"], sb["events"])
        self.assertEqual(sa["history"], sb["history"])
        self.assertEqual(domain.round_metrics(sa), domain.round_metrics(sb))

    def test_public_metrics_at_zero_speakers_is_null(self):
        s = create_t(params={"threshold": 0.9, "spread": 0.0})["snapshot"]
        for _ in range(6):
            s = simulation.step(s)
            m = domain.round_metrics(s)
            if m["speaker_n"] == 0:
                self.assertIsNone(m["public_support_rate"])

    def test_scan_supports_threshold_scenario(self):
        r = call("scan", {"scenario": "threshold_collective", "seeds": [1, 2, 3],
                          "grid": [{"threshold": 0.05}, {"threshold": 0.30}], "n": 40, "rounds": 5,
                          "metric": "speaker_n", "band_pp": 5})
        self.assertTrue(r["ok"], r)
        rows = r["data"]["rows"]
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertEqual(set(row["params"]), {"threshold", "spread", "feedback", "cooldown"})
            self.assertIn(row["category"], ("expected", "near_zero", "reverse", "undefined"))

    def test_bad_params_rejected(self):
        r = call("create", {"scenario": "threshold_collective", "params": {"threshold": 2.0}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        r = call("create", {"scenario": "threshold_collective", "params": {"pressure": 1.0}})
        self.assertTrue(r["ok"])
        self.assertNotIn("pressure", r["data"]["snapshot"]["params"])
        self.assertTrue(any("pressure" in w for w in r["warnings"]))

    def test_v2_sdk_surface(self):
        h = ok("health", {})
        self.assertIn("threshold_collective", h["scenarios"])
        self.assertEqual(h["models"]["threshold_collective"], "threshold-1")
        self.assertEqual(h["models"]["campus_gate"], "abm-1")


if __name__ == "__main__":
    unittest.main()
