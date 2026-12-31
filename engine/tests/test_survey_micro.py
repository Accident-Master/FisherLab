"""Hand-checkable 6-person survey tests (census / srs / active / public / none)
and the four-term error decomposition.

World: campus_gate, seed=1, n=6.  Private stances are A001..A004 support and
A005..A006 oppose (4/6 = 66.67 %).  Everything asserted here was first computed
by hand from the formula in docs/MODEL.md and then confirmed against the engine.
"""
from __future__ import annotations

import unittest

from conftest import call, ok, steps

from wfl_engine import domain, simulation, survey
from wfl_engine.domain import logit, sigmoid

BASE = 0.35


def micro_world(rounds=3, params=None):
    p, _ = domain.normalise_params(params or {})
    return domain.build_world("campus_gate", 1, 6, rounds, p, "micro")


def design(**kw):
    d = {"method": "census", "n": None, "seed": 1, "response": "full",
         "wording": "neutral", "anonymous": True}
    d.update(kw)
    return d


def audit(snapshot, d):
    out = survey.run_survey(snapshot, d)
    return out["result"], survey.audit_decomposition(snapshot, out["context"]), out["context"]


class MicroTests(unittest.TestCase):
    def test_private_stances_are_fixed(self):
        s = micro_world()
        st = {a["id"]: a["private_stance"] for a in s["agents"]}
        self.assertEqual(st, {"A001": "support", "A002": "support", "A003": "support",
                              "A004": "support", "A005": "oppose", "A006": "oppose"} | {"A003": "support"})
        # stances never change through the run
        for _ in range(3):
            s = simulation.step(s)
        self.assertEqual({a["id"]: a["private_stance"] for a in s["agents"]}, st)

    def test_round1_probability_is_base(self):
        s = micro_world()
        d = micro_world()
        d = simulation.step(d)
        for dec in d["decisions"]:
            self.assertAlmostEqual(dec["probability"], BASE, places=12)
            self.assertEqual(dec["q"], 0.5)
            self.assertEqual(dec["exposure_ids"], [])
            self.assertEqual(dec["spoken"], dec["draw"] < BASE)
        self.assertEqual(sorted(e["id"] for e in d["events"]), ["E01-A001", "E01-A004", "E01-A005", "E01-A006"])

    def test_round2_probability_by_hand(self):
        # A001 (support) watches A002..A006.  In round 1 A004 (support), A005 and
        # A006 (oppose) spoke.  Visible judgeable = 3, same-stance = 1
        # q = (1+1)/(3+2) = 0.4 ; p = sigmoid(logit(0.35) + 2*(2*0.4-1)) = sigmoid(-1.0202)
        s = micro_world()
        s = simulation.step(s)
        s = simulation.step(s)
        d2 = {d["agent_id"]: d for d in s["decisions"] if d["round"] == 2}
        q = (1 + 1) / (3 + 2)
        p = sigmoid(logit(BASE) + 2.0 * (2 * q - 1))
        self.assertAlmostEqual(d2["A001"]["q"], q, places=12)
        self.assertAlmostEqual(d2["A001"]["probability"], p, places=12)
        self.assertAlmostEqual(d2["A001"]["probability"], 0.2652145, places=6)
        # A003 saw A001, A004, A005, A006 -> 2 same of 4 -> q = 3/6 = 0.5 -> p = base
        self.assertAlmostEqual(d2["A003"]["probability"], BASE, places=12)
        self.assertEqual(sorted(d2["A003"]["exposure_ids"]), ["E01-A001", "E01-A004", "E01-A005", "E01-A006"])
        self.assertEqual(sorted(e["id"] for e in s["events"] if e["round"] == 2), ["E02-A003"])

    def test_round3_probability_by_hand(self):
        s = micro_world()
        for _ in range(3):
            s = simulation.step(s)
        d3 = {d["agent_id"]: d for d in s["decisions"] if d["round"] == 3}
        # only E02-A003 (support) is visible to everyone at round 3
        # supporters: same=1, judgeable=1 -> q=2/3 -> p = sigmoid(logit(.35)+2*(1/3)) = 0.511905
        # opponents: same=0, judgeable=1 -> q=1/3 -> p = sigmoid(logit(.35)-2/3) = 0.216581
        self.assertAlmostEqual(d3["A001"]["probability"], sigmoid(logit(BASE) + 2 * (2 * 2 / 3 - 1)), places=12)
        self.assertAlmostEqual(d3["A005"]["probability"], sigmoid(logit(BASE) + 2 * (2 * 1 / 3 - 1)), places=12)
        self.assertEqual(d3["A003"]["exposure_ids"], [])  # own event is not an exposure
        self.assertEqual(sorted(e["id"] for e in s["events"] if e["round"] == 3), ["E03-A001", "E03-A002"])

    def test_census_full_truth(self):
        s = micro_world()
        result, aud, _ = audit(s, design(method="census", n=None))
        self.assertEqual(result["frame_n"], 6)
        self.assertEqual(result["invited_n"], 6)
        self.assertEqual(result["responded_n"], 6)
        self.assertEqual(result["valid_n"], 6)
        self.assertEqual(result["support_n"], 4)
        self.assertEqual(result["support_rate"], 4 / 6)
        self.assertEqual(result["response_rate"], 1.0)
        self.assertEqual(aud["method"], "census")
        for k in ("coverage_pp", "sampling_pp", "nonresponse_pp", "reporting_pp", "total_pp"):
            self.assertEqual(aud[k], 0.0)

    def test_srs_hand_checked(self):
        # seed=1, n=2 on the full frame draws A001 and A003 (both supporters) ->
        # report 2/2 = 100 %.  population 66.667 %, so sampling gap = +33.333 pp
        s = micro_world()
        result, aud, ctx = audit(s, design(method="srs", n=2, seed=1))
        self.assertEqual(ctx["invited_ids"], ["A001", "A003"])
        self.assertEqual(result["frame_n"], 6)
        self.assertEqual(result["invited_n"], 2)
        self.assertEqual(result["responded_n"], 2)
        self.assertEqual(result["support_n"], 2)
        self.assertEqual(result["support_rate"], 1.0)
        self.assertEqual(aud["coverage_pp"], 0.0)
        self.assertAlmostEqual(aud["sampling_pp"], 100 * (1.0 - 2 / 3), places=5)
        self.assertEqual(aud["nonresponse_pp"], 0.0)
        self.assertEqual(aud["reporting_pp"], 0.0)
        self.assertAlmostEqual(aud["total_pp"], aud["sampling_pp"], places=6)
        self.assertAlmostEqual(
            aud["coverage_pp"] + aud["sampling_pp"] + aud["nonresponse_pp"] + aud["reporting_pp"],
            aud["total_pp"], places=6)

    def test_srs_is_stable_across_response_and_wording(self):
        s = micro_world()
        for _ in range(3):
            s = simulation.step(s)
        base = audit(s, design(method="srs", n=3, seed=7))[2]["invited_ids"]
        for resp in ("full", "differential", "none"):
            for wording in ("neutral", "leading"):
                for anon in (True, False):
                    ctx = audit(s, design(method="srs", n=3, seed=7, response=resp,
                                          wording=wording, anonymous=anon))[2]
                    self.assertEqual(ctx["invited_ids"], base, (resp, wording, anon))

    def test_srs_different_seed_different_sample(self):
        s = micro_world()
        a = audit(s, design(method="srs", n=2, seed=1))[2]["invited_ids"]
        seen = {tuple(a)}
        for seed in range(2, 12):
            seen.add(tuple(audit(s, design(method="srs", n=2, seed=seed))[2]["invited_ids"]))
        self.assertGreater(len(seen), 1)

    def test_active_convenience_frame_and_gap(self):
        s = micro_world()
        for _ in range(3):
            s = simulation.step(s)
        result, aud, ctx = audit(s, design(method="active", n=3))
        # speakers in round 3 were A001, A002 -> frame has only 2
        self.assertEqual(ctx["frame_ids"], ["A001", "A002"])
        self.assertEqual(result["frame_n"], 2)
        self.assertEqual(result["invited_n"], 2)
        self.assertEqual(result["support_n"], 2)
        self.assertEqual(result["support_rate"], 1.0)
        self.assertTrue(any("coverage" in w or "could not be filled" in w for w in result["warnings"]))
        self.assertAlmostEqual(aud["coverage_pp"], 100 * (1.0 - 2 / 3), places=5)
        self.assertEqual(aud["sampling_pp"], 0.0)

    def test_active_larger_n_cannot_reach_silent(self):
        """The counterexample: enlarging an active-only sample never covers silence."""
        s = micro_world(rounds=6)
        for _ in range(6):
            s = simulation.step(s)
        speakers = sorted({e["actor_id"] for e in s["events"]
                           if e["round"] == 6 and e["kind"] == "speech"})
        silent = sorted(set(a["id"] for a in s["agents"]) - set(speakers))
        self.assertTrue(silent, "this world must contain silent members")
        r1, a1, c1 = audit(s, design(method="active", n=1))
        r2, a2, c2 = audit(s, design(method="active", n=100))
        self.assertEqual(r2["frame_n"], len(speakers))
        self.assertEqual(c2["invited_ids"], speakers)
        self.assertEqual(r2["invited_n"], len(speakers))
        self.assertTrue(set(c2["invited_ids"]).isdisjoint(silent))
        self.assertEqual(r2["support_rate"], r1["support_rate"])  # same people once framed
        self.assertAlmostEqual(a2["coverage_pp"], 100 * (r1["support_rate"] - 4 / 6), places=5)
        joined = " ".join(r2["warnings"])
        self.assertIn("cannot fix frame bias", joined)
        self.assertIn("coverage gap", joined)

    def test_public_null_fields(self):
        s = micro_world()
        for _ in range(3):
            s = simulation.step(s)
        result, aud, ctx = audit(s, design(method="public", n=None))
        self.assertEqual(result["frame_n"], 2)
        self.assertIsNone(result["invited_n"])
        self.assertIsNone(result["responded_n"])
        self.assertIsNone(result["response_rate"])
        self.assertEqual(result["valid_n"], 2)
        self.assertEqual(result["support_n"], 2)
        self.assertEqual(result["support_rate"], 1.0)
        self.assertEqual(aud["sampling_pp"], 0.0)
        self.assertEqual(aud["nonresponse_pp"], 0.0)
        self.assertEqual(aud["reporting_pp"], 0.0)
        self.assertAlmostEqual(aud["coverage_pp"], 100 * (1 - 2 / 3), places=5)
        self.assertAlmostEqual(aud["total_pp"], aud["coverage_pp"], places=6)

    def test_public_observation_equals_view_metrics(self):
        s = micro_world()
        for _ in range(3):
            s = simulation.step(s)
        m = domain.round_metrics(s)
        result, _, _ = audit(s, design(method="public", n=None))
        self.assertEqual(result["frame_n"], m["speaker_n"])
        self.assertEqual(result["support_n"], m["support_speaker_n"])
        self.assertAlmostEqual(result["support_rate"], m["public_support_rate"], places=12)

    def test_none_response_is_null_not_zero(self):
        s = micro_world()
        result, aud, ctx = audit(s, design(method="srs", n=3, seed=2, response="none"))
        self.assertEqual(result["invited_n"], 3)
        self.assertEqual(result["responded_n"], 0)
        self.assertEqual(result["valid_n"], 0)
        self.assertEqual(result["support_n"], 0)
        self.assertEqual(result["response_rate"], 0.0)
        self.assertIsNone(result["support_rate"])
        self.assertEqual(aud["coverage_pp"], 0.0)
        self.assertAlmostEqual(aud["sampling_pp"], 0.0, places=6)
        self.assertIsNone(aud["nonresponse_pp"])
        self.assertIsNone(aud["reporting_pp"])
        self.assertIsNone(aud["total_pp"])
        self.assertIn("nobody responded", aud["reason"])
        # JSON null, not 0
        r = call("survey", {"snapshot": s, "design": design(method="srs", n=3, seed=2, response="none")})
        self.assertIsNone(r["data"]["result"]["support_rate"])

    def test_n_zero_invited(self):
        s = micro_world()
        result, aud, _ = audit(s, design(method="srs", n=0, seed=1))
        self.assertEqual(result["invited_n"], 0)
        self.assertEqual(result["responded_n"], 0)
        self.assertEqual(result["valid_n"], 0)
        self.assertIsNone(result["response_rate"])
        self.assertIsNone(result["support_rate"])
        self.assertIsNone(aud["sampling_pp"])
        self.assertIsNone(aud["nonresponse_pp"])
        self.assertIsNone(aud["total_pp"])
        self.assertEqual(aud["coverage_pp"], 0.0)  # frame == population for srs

    def test_srs_n_exceeds_frame_is_capped_with_warning(self):
        s = micro_world()
        result, _, _ = audit(s, design(method="srs", n=99, seed=1))
        self.assertEqual(result["invited_n"], 6)
        self.assertEqual(result["support_rate"], 4 / 6)
        self.assertTrue(any("exceeds the frame" in w for w in result["warnings"]))

    def test_differential_response_uses_fixed_rule(self):
        s = micro_world()
        for _ in range(3):
            s = simulation.step(s)
        speakers = {e["actor_id"] for e in s["events"] if e["round"] == 3 and e["kind"] == "speech"}
        # full first
        out = survey.run_survey(s, design(method="census", n=None, response="full"))
        self.assertEqual(len(out["context"]["responded_ids"]), 6)
        out = survey.run_survey(s, design(method="census", n=None, response="differential"))
        resp = set(out["context"]["responded_ids"])
        self.assertTrue(resp)  # not empty
        self.assertTrue(any("speakers answer with p=0.9" in w for w in out["result"]["warnings"]))
        # the per-person response draw is addressed by (seed, respond, differential, round, aid):
        from wfl_engine import rng
        for aid in [a["id"] for a in s["agents"]]:
            p = 0.9 if aid in speakers else 0.5
            expected = rng.uniform01(1, "respond", "differential", 3, aid) < p
            self.assertEqual(aid in resp, expected)

    def test_leading_wording_only_moves_opponents(self):
        s = micro_world()
        full = survey.run_survey(s, design(method="census", n=None, wording="neutral", anonymous=True))
        lead = survey.run_survey(s, design(method="census", n=None, wording="leading", anonymous=True))
        self.assertEqual(full["context"]["invited_ids"], lead["context"]["invited_ids"])
        for aid, st in full["context"]["reports"].items():
            if st == "support":
                self.assertEqual(lead["context"]["reports"][aid], "support")
        self.assertGreaterEqual(lead["result"]["support_n"], full["result"]["support_n"])

    def test_non_anonymous_reporting_rule(self):
        s = micro_world()
        s = simulation.step(s)
        s = simulation.step(s)
        full = survey.run_survey(s, design(method="census", n=None, anonymous=True))
        anon = survey.run_survey(s, design(method="census", n=None, anonymous=False))
        # supporters can hide as oppose with p=.05 ; opponents shift to support p=.10
        from wfl_engine import rng
        for aid in full["context"]["invited_ids"]:
            st = full["context"]["reports"][aid]
            if st == "support":
                expected = "oppose" if rng.uniform01(1, "report", "silence", 2, aid) < 0.05 else "support"
            else:
                expected = "support" if rng.uniform01(1, "report", "desirability", 2, aid) < 0.10 else "oppose"
            self.assertEqual(anon["context"]["reports"][aid], expected)

    def test_decomposition_closure_over_many_seeds(self):
        s = micro_world(rounds=6)
        for _ in range(6):
            s = simulation.step(s)
        for method, n in (("srs", 5), ("srs", 2), ("census", None), ("active", 100), ("public", None)):
            for seed in range(1, 25):
                for resp in ("full", "differential"):
                    out = survey.run_survey(s, design(method=method, n=n, seed=seed, response=resp))
                    aud = survey.audit_decomposition(s, out["context"])
                    parts = [aud["coverage_pp"], aud["sampling_pp"], aud["nonresponse_pp"], aud["reporting_pp"]]
                    if all(p is not None for p in parts):
                        self.assertAlmostEqual(sum(parts), aud["total_pp"], places=4,
                                               msg=(method, n, seed, resp, aud))
                    if aud["total_pp"] is not None and out["result"]["support_rate"] is not None:
                        self.assertAlmostEqual(
                            aud["total_pp"],
                            100 * (out["result"]["support_rate"] - 4 / 6), places=4)


if __name__ == "__main__":
    unittest.main()
