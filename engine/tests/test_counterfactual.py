"""Counterfactual pairing, order invariance and mechanism boundaries."""
from __future__ import annotations

import copy
import unittest

from conftest import call, ok, steps

from wfl_engine import branches, domain, rng, simulation, survey
from wfl_engine.api import dispatch


def world(n=60, rounds=6, seed=42, **params):
    p, _ = domain.normalise_params(params)
    return domain.build_world("campus_gate", seed, n, rounds, p, "t")


def strip(s):
    return {k: v for k, v in s.items() if k not in ("branch_id", "checksum", "lineage", "scheduled")}


class OrderInvarianceTests(unittest.TestCase):
    def test_shuffle_agents_single_and_multi_round(self):
        base = world()
        shuffled = copy.deepcopy(base)
        order = rng.permutation(list(range(60)), 99, "shuffle")
        shuffled["agents"] = [shuffled["agents"][i] for i in order]
        shuffled = domain.seal(shuffled)
        self.assertNotEqual(shuffled["checksum"], base["checksum"])
        a, b = base, shuffled
        for r in range(1, 7):
            a = simulation.step(a)
            b = simulation.step(b)
            self.assertEqual(domain.round_metrics(a, r), domain.round_metrics(b, r))
            self.assertEqual(sorted(e["id"] for e in a["events"] if e["round"] == r),
                             sorted(e["id"] for e in b["events"] if e["round"] == r))
            self.assertEqual(
                sorted([(d["agent_id"], d["round"], d["probability"], d["draw"], d["q"],
                         tuple(d["exposure_ids"]), d["spoken"]) for d in a["decisions"] if d["round"] == r]),
                sorted([(d["agent_id"], d["round"], d["probability"], d["draw"], d["q"],
                         tuple(d["exposure_ids"]), d["spoken"]) for d in b["decisions"] if d["round"] == r]),
            )
            self.assertEqual(a["events"], b["events"])
            self.assertEqual(strip(a), strip(b))

    def test_shuffled_snapshot_accepted_by_dispatch(self):
        base = world()
        shuffled = copy.deepcopy(base)
        order = rng.permutation(list(range(60)), 7, "shuffle")
        shuffled["agents"] = [shuffled["agents"][i] for i in order]
        shuffled = domain.seal(shuffled)
        r1 = ok("step", {"snapshot": base})
        r2 = ok("step", {"snapshot": shuffled})
        self.assertEqual(r1["view"]["metrics"], r2["view"]["metrics"])
        self.assertEqual(r1["view"]["events"], r2["view"]["events"])

    def test_event_ids_are_round_and_actor(self):
        s = world()
        s = simulation.step(s)
        for e in s["events"]:
            self.assertEqual(e["id"], f"E01-{e['actor_id']}")
            self.assertTrue(e["id"].startswith("E01-"))
        s = simulation.step(s)
        for e in s["events"]:
            if e["round"] == 2:
                self.assertEqual(e["id"], f"E02-{e['actor_id']}")

    def test_decision_fields_unrounded_consistent(self):
        s = world()
        for _ in range(6):
            s = simulation.step(s)
        for d in s["decisions"]:
            self.assertIsInstance(d["probability"], float)
            self.assertIsInstance(d["draw"], float)
            self.assertEqual(d["spoken"], d["draw"] < d["probability"] and not d["blocked_by_cooldown"])
            self.assertGreaterEqual(d["probability"], 0.0)
            self.assertLessEqual(d["probability"], 1.0)


class BranchTests(unittest.TestCase):
    def test_empty_fork_identical_round_by_round(self):
        parent, _ = steps(world(), 2)
        before = copy.deepcopy(parent)
        child = ok("fork", {"snapshot": parent, "intervention": {"kind": "none"}})["snapshot"]
        self.assertEqual(parent, before)
        a, b = parent, child
        for _ in range(4):
            a = simulation.step(a)
            b = simulation.step(b)
            self.assertEqual(domain.round_metrics(a), domain.round_metrics(b))
            self.assertEqual([e for e in a["events"]], [e for e in b["events"]])
            self.assertEqual(strip(a), strip(b))

    def test_branch_label_does_not_change_draws(self):
        parent, _ = steps(world(), 2)
        c1 = ok("fork", {"snapshot": parent, "intervention": {"kind": "none"}, "branch_label": "A"})["snapshot"]
        c2 = ok("fork", {"snapshot": parent, "intervention": {"kind": "none"}, "branch_label": "B"})["snapshot"]
        self.assertEqual(c1["branch_id"], "A")
        self.assertEqual(c2["branch_id"], "B")
        for _ in range(3):
            c1 = simulation.step(c1)
            c2 = simulation.step(c2)
        self.assertEqual(strip(c1), strip(c2))

    def test_request_id_and_order_do_not_change_results(self):
        parent, _ = steps(world(), 2)
        r_a = dispatch({"protocol": "WFL/1.0", "request_id": "zzz-1", "op": "step", "payload": {"snapshot": parent}})
        dispatch({"protocol": "WFL/1.0", "request_id": "other", "op": "survey", "payload": {
            "snapshot": parent, "design": {"method": "srs", "n": 10, "seed": 3}}})
        r_b = dispatch({"protocol": "WFL/1.0", "request_id": "aaa-2", "op": "step", "payload": {"snapshot": parent}})
        self.assertEqual(r_a["data"]["snapshot"]["checksum"], r_b["data"]["snapshot"]["checksum"])
        self.assertEqual(r_a["data"]["view"], r_b["data"]["view"])

    def test_post_only_next_round_once(self):
        parent, _ = steps(world(), 2)
        child = ok("fork", {"snapshot": parent, "intervention": {
            "kind": "post", "stance": "oppose", "text": "反对", "reach": 30}})["snapshot"]
        self.assertEqual(child["round"], 2)
        self.assertEqual([e for e in child["events"] if e["kind"] == "external"], [])
        s3 = simulation.step(child)
        s4 = simulation.step(s3)
        s5 = simulation.step(s4)
        self.assertEqual(len([e for e in s3["events"] if e["kind"] == "external"]), 1)
        self.assertEqual(len([e for e in s4["events"] if e["kind"] == "external"]), 1)
        self.assertEqual(len([e for e in s5["events"] if e["kind"] == "external"]), 1)
        # decisions in round 3: only the audience sees the external event
        targets = set(child["scheduled"][0]["targets"])
        ext_id = child["scheduled"][0]["id"]
        for d in s3["decisions"]:
            if d["round"] == 3:
                if d["agent_id"] in targets:
                    self.assertIn(ext_id, d["exposure_ids"])
                else:
                    self.assertNotIn(ext_id, d["exposure_ids"])
        # later rounds: the external event is no longer an exposure
        for d in s4["decisions"] + s5["decisions"]:
            if d["round"] in (4, 5):
                self.assertNotIn(ext_id, d["exposure_ids"])

    def test_parent_not_polluted(self):
        parent, _ = steps(world(), 2)
        before = copy.deepcopy(parent)
        ok("fork", {"snapshot": parent, "intervention": {
            "kind": "post", "stance": "support", "text": "支持", "reach": 30}})
        self.assertEqual(parent, before)
        p3 = simulation.step(parent)
        self.assertEqual([e for e in p3["events"] if e["kind"] == "external"], [])

    def test_post_changes_probability_through_exposure(self):
        parent, _ = steps(world(), 2)
        a = simulation.step(ok("fork", {"snapshot": parent, "intervention": {"kind": "none"}})["snapshot"])
        b = simulation.step(ok("fork", {"snapshot": parent, "intervention": {
            "kind": "post", "stance": "oppose", "text": "反对", "reach": 60}})["snapshot"])
        da = {d["agent_id"]: d for d in a["decisions"] if d["round"] == 3}
        db = {d["agent_id"]: d for d in b["decisions"] if d["round"] == 3}
        for aid in da:
            self.assertEqual(da[aid]["draw"], db[aid]["draw"])  # shared exogenous draw
        diff_q = [aid for aid in da if da[aid]["q"] != db[aid]["q"]]
        self.assertTrue(diff_q, "an oppose post from 60 reach must move some q")
        # every draw identical; differences only via probability
        for aid in da:
            self.assertEqual(da[aid]["probability"] == db[aid]["probability"], da[aid]["q"] == db[aid]["q"])

    def test_first_divergence_helper(self):
        parent, _ = steps(world(), 2)
        a = simulation.step(ok("fork", {"snapshot": parent, "intervention": {"kind": "none"}})["snapshot"])
        b = simulation.step(ok("fork", {"snapshot": parent, "intervention": {
            "kind": "post", "stance": "oppose", "text": "反对", "reach": 60}})["snapshot"])
        fd = branches.first_divergence(a, b)
        self.assertIsNotNone(fd)
        self.assertEqual(fd["round"], 3)

    def test_fork_in_final_round_warns(self):
        s, _ = steps(world(rounds=2), 2)
        r = call("fork", {"snapshot": s, "intervention": {"kind": "post", "stance": "oppose", "text": "x", "reach": 3}})
        self.assertTrue(r["ok"])
        self.assertTrue(any("final round" in w for w in r["warnings"]))


class MechanismBoundaryTests(unittest.TestCase):
    def test_pressure_zero_neighbour_opinions_do_not_move_probability(self):
        s = world(pressure=0.0, rounds=6)
        for _ in range(6):
            s = simulation.step(s)
        for d in s["decisions"]:
            self.assertAlmostEqual(d["probability"], 0.35, places=12, msg=d)
        # but q itself does vary with the visible neighbours
        self.assertTrue(any(d["q"] != 0.5 for d in s["decisions"] if d["round"] > 1))

    def test_pressure_zero_probability_invariant_to_forced_neighbour_change(self):
        s = world(pressure=0.0)
        s = simulation.step(s)
        s2 = copy.deepcopy(s)
        for e in s2["events"]:
            e["stance"] = "oppose" if e["stance"] == "support" else "support"
        s2 = domain.seal({k: v for k, v in s2.items() if k != "checksum"})
        n1 = simulation.step(s)
        n2 = simulation.step(s2)
        pairs = list(zip([d for d in n1["decisions"] if d["round"] == 2],
                         [d for d in n2["decisions"] if d["round"] == 2]))
        moved = 0
        for d1, d2 in pairs:
            self.assertEqual(d1["agent_id"], d2["agent_id"])
            self.assertAlmostEqual(d1["probability"], d2["probability"], places=12)
            self.assertEqual(d1["spoken"], d2["spoken"])
            if d1["exposure_ids"]:
                moved += 1
                # q moves unless the visible mix is symmetric (half same-stance)
                if abs(d1["q"] - 0.5) > 1e-12:
                    self.assertNotEqual(d1["q"], d2["q"])
                else:
                    self.assertEqual(d1["q"], d2["q"])
            else:
                self.assertEqual(d1["q"], 0.5)
                self.assertEqual(d2["q"], 0.5)
        self.assertGreater(moved, 0)
        self.assertTrue(any(d1["q"] != d2["q"] for d1, d2 in pairs))

    def test_feedback_false_shields_endogenous_but_keeps_external(self):
        s = world(feedback=False, rounds=4)
        for _ in range(2):
            s = simulation.step(s)
        parent = s
        child = ok("fork", {"snapshot": parent, "intervention": {
            "kind": "post", "stance": "oppose", "text": "反对", "reach": 60}})["snapshot"]
        s3 = simulation.step(child)
        for d in s3["decisions"]:
            if d["round"] != 3:
                continue
            for eid in d["exposure_ids"]:
                self.assertTrue(eid.startswith("E03-external_student"), eid)
            self.assertIn("E03-external_student", d["exposure_ids"])
            # the only visible opinion is the external post (stance=oppose):
            # supporters see 0 same of 1 -> q = 1/3 ; opponents see 1 of 1 -> 2/3
            mine = next(a["private_stance"] for a in s3["agents"] if a["id"] == d["agent_id"])
            expected_q = 2 / 3 if mine == "oppose" else 1 / 3
            self.assertAlmostEqual(d["q"], expected_q, places=12)
            expected_p = domain.sigmoid(domain.logit(0.35) + 2.0 * (2 * expected_q - 1))
            self.assertAlmostEqual(d["probability"], expected_p, places=12)

    def test_feedback_false_round2_has_no_exposures(self):
        s = world(feedback=False, rounds=3)
        s = simulation.step(s)
        s = simulation.step(s)
        for d in s["decisions"]:
            if d["round"] == 2:
                self.assertEqual(d["exposure_ids"], [])
                self.assertAlmostEqual(d["probability"], 0.35, places=12)

    def test_cooldown_one_blocks_previous_round_speakers(self):
        s = world(cooldown=1, rounds=5)
        prev_speakers = set()
        for r in range(1, 6):
            s = simulation.step(s)
            for d in s["decisions"]:
                if d["round"] != r:
                    continue
                if d["agent_id"] in prev_speakers:
                    self.assertTrue(d["blocked_by_cooldown"], d)
                    self.assertFalse(d["spoken"], d)
                else:
                    self.assertFalse(d["blocked_by_cooldown"], d)
                    self.assertEqual(d["spoken"], d["draw"] < d["probability"])
            prev_speakers = {d["agent_id"] for d in s["decisions"] if d["round"] == r and d["spoken"]}

    def test_cooldown_zero_never_blocks(self):
        s = world(cooldown=0, rounds=4)
        for _ in range(4):
            s = simulation.step(s)
        self.assertFalse(any(d["blocked_by_cooldown"] for d in s["decisions"]))

    def test_cooldown_two_blocks_last_two_rounds(self):
        s = world(cooldown=2, rounds=6)
        spoken_rounds = {}
        for r in range(1, 7):
            s = simulation.step(s)
            for d in s["decisions"]:
                if d["round"] != r:
                    continue
                recent = any(r - k in spoken_rounds.get(d["agent_id"], set()) for k in (1, 2))
                self.assertEqual(d["blocked_by_cooldown"], recent)
                if d["spoken"]:
                    spoken_rounds.setdefault(d["agent_id"], set()).add(r)


class SurveyIsolationTests(unittest.TestCase):
    def test_survey_does_not_change_snapshot(self):
        s, _ = steps(world(), 3)
        before = copy.deepcopy(s)
        checksum = s["checksum"]
        designs = [
            {"method": "srs", "n": 20, "seed": i, "response": "differential",
             "wording": "leading", "anonymous": False} for i in range(100)
        ]
        for d in designs:
            ok("survey", {"snapshot": s, "design": d})
            ok("reveal", {"snapshot": s, "designs": [d]})
        self.assertEqual(s, before)
        self.assertEqual(s["checksum"], checksum)

    def test_changing_survey_seed_does_not_change_society(self):
        s, _ = steps(world(), 3)
        for seed in range(50):
            ok("survey", {"snapshot": s, "design": {"method": "srs", "n": 20, "seed": seed}})
        after = simulation.step(s)
        fresh = simulation.step(world_after_three())
        self.assertEqual(after["checksum"], fresh["checksum"])

    def test_100_repeated_surveys_identical_and_snapshot_stable(self):
        s, _ = steps(world(), 6)
        chk = s["checksum"]
        results = set()
        for i in range(100):
            r = ok("survey", {"snapshot": s, "design": {
                "method": "srs", "n": 20, "seed": 42, "response": "differential",
                "wording": "neutral", "anonymous": True}})
            results.add((r["result"]["support_n"], r["result"]["responded_n"]))
        self.assertEqual(len(results), 1)
        self.assertEqual(s["checksum"], chk)


def world_after_three():
    s = world()
    for _ in range(3):
        s = simulation.step(s)
    return s


class SurveyReplicationTests(unittest.TestCase):
    def test_offline_replication_distribution(self):
        s, _ = steps(world(), 6)
        est = []
        for seed in range(1, 31):
            r = ok("survey", {"snapshot": s, "design": {
                "method": "srs", "n": 20, "seed": seed, "response": "full",
                "wording": "neutral", "anonymous": True}})
            est.append(r["result"]["support_rate"])
        self.assertEqual(len(est), 30)
        mean = sum(est) / len(est)
        self.assertTrue(0.0 <= mean <= 1.0)
        self.assertTrue(len(set(round(x, 6) for x in est)) > 1)

    def test_public_and_census_agree_on_frame(self):
        s, _ = steps(world(), 6)
        pub = ok("survey", {"snapshot": s, "design": {"method": "public", "n": None}})["result"]
        view = domain.round_metrics(s)
        self.assertEqual(pub["frame_n"], view["speaker_n"])
        self.assertEqual(pub["support_n"], view["support_speaker_n"])


if __name__ == "__main__":
    unittest.main()
