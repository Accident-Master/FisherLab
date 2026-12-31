"""The 60-person default lesson, end to end through dispatch()."""
from __future__ import annotations

import copy
import json
import unittest

from conftest import call, ok, req, steps

from wfl_engine import domain, rng, simulation, survey
from wfl_engine.api import dispatch

CENSUS = {"method": "census", "n": None, "seed": 1, "response": "full", "wording": "neutral", "anonymous": True}


class DefaultCourseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.health = ok("health", {})
        cls.created = ok("create", {"scenario": "campus_gate", "seed": 42, "n": 60, "rounds": 6})
        cls.snapshot0 = cls.created["snapshot"]
        cls.snapshot6, cls.steps_out = steps(cls.snapshot0, 6)

    def test_01_health_capabilities(self):
        caps = self.health["capabilities"]
        for op in ("health", "create", "step", "survey", "reveal", "interview", "fork", "trace", "scan", "retrieve"):
            self.assertIn(op, caps)

    def test_02_create_round_zero(self):
        v = self.created["view"]
        self.assertEqual(v["round"], 0)
        self.assertEqual(v["rounds"], 6)
        self.assertEqual(len(v["nodes"]), 60)
        self.assertEqual(v["events"], [])
        self.assertEqual(v["metrics"]["population_n"], 60)
        self.assertEqual(v["metrics"]["speaker_n"], 0)
        self.assertIsNone(v["metrics"]["public_support_rate"])
        self.assertEqual(v["edges"].__len__(), 60 * 8)
        self.assertEqual(v["branch_id"], "root")
        self.assertEqual(self.snapshot0["schema_version"], "wfl-1")
        self.assertEqual(self.snapshot0["model_version"], "abm-1")
        self.assertEqual(self.snapshot0["params"], {"pressure": 2.0, "feedback": True, "cooldown": 0, "base": 0.35})

    def test_03_private_structure(self):
        st = [a["private_stance"] for a in self.snapshot0["agents"]]
        self.assertEqual(st.count("support"), 36)
        self.assertEqual(st.count("oppose"), 24)
        # each agent watches 8 distinct others, never itself
        ids = {a["id"] for a in self.snapshot0["agents"]}
        for a in self.snapshot0["agents"]:
            self.assertEqual(len(a["watch"]), 8)
            self.assertEqual(len(set(a["watch"])), 8)
            self.assertNotIn(a["id"], a["watch"])
            self.assertTrue(set(a["watch"]) <= ids)
        # stances never change
        for a0, a6 in zip(self.snapshot0["agents"], self.snapshot6["agents"]):
            self.assertEqual(a0["private_stance"], a6["private_stance"])

    def test_04_six_rounds(self):
        self.assertEqual(len(self.steps_out), 6)
        for i, out in enumerate(self.steps_out, start=1):
            v = out["view"]
            self.assertEqual(v["round"], i)
            self.assertEqual(v["metrics"]["population_n"], 60)
            self.assertLessEqual(v["metrics"]["speaker_n"], 60)
            self.assertLessEqual(v["metrics"]["support_speaker_n"], v["metrics"]["speaker_n"])
            self.assertEqual(len(v["nodes"]), 60)
            for e in v["events"]:
                self.assertEqual(e["round"], i)
                self.assertEqual(e["kind"], "speech")
                self.assertRegex(e["id"], r"^E%02d-A\d{3}$" % i)
                self.assertEqual(e["id"], f"E{i:02d}-{e['actor_id']}")
            # one event per speaker at most
            actors = [e["actor_id"] for e in v["events"]]
            self.assertEqual(len(actors), len(set(actors)))
            self.assertEqual(len(actors), v["metrics"]["speaker_n"])
        self.assertEqual(self.snapshot6["round"], 6)

    def test_05_round1_has_no_neighbours(self):
        r1 = self.steps_out[0]
        for d in self.snapshot6["decisions"]:
            if d["round"] == 1:
                self.assertEqual(d["exposure_ids"], [])
                self.assertEqual(d["q"], 0.5)
                self.assertAlmostEqual(d["probability"], 0.35, places=12)
                self.assertEqual(d["spoken"], d["draw"] < 0.35)
        self.assertEqual(r1["view"]["metrics"]["speaker_n"], 24)

    def test_06_census_full_gives_36_of_60(self):
        full = call("survey", {"snapshot": self.snapshot6, "design": CENSUS})
        self.assertTrue(full["ok"])
        r = full["data"]
        res = r["result"]
        self.assertEqual(res["method"], "census")
        self.assertEqual(res["frame_n"], 60)
        self.assertEqual(res["invited_n"], 60)
        self.assertEqual(res["responded_n"], 60)
        self.assertEqual(res["valid_n"], 60)
        self.assertEqual(res["support_n"], 36)
        self.assertEqual(res["support_rate"], 0.6)
        self.assertEqual(res["response_rate"], 1.0)
        self.assertEqual(res["warnings"], full["warnings"])

    def test_07_srs_none_is_null(self):
        r = ok("survey", {"snapshot": self.snapshot6, "design": {
            "method": "srs", "n": 20, "seed": 42, "response": "none",
            "wording": "neutral", "anonymous": True}})
        res = r["result"]
        self.assertEqual(res["invited_n"], 20)
        self.assertEqual(res["responded_n"], 0)
        self.assertEqual(res["valid_n"], 0)
        self.assertEqual(res["support_n"], 0)
        self.assertIsNone(res["support_rate"])
        self.assertEqual(res["response_rate"], 0.0)

    def test_08_reveal_truth_and_audits(self):
        designs = [
            CENSUS,
            {"method": "srs", "n": 20, "seed": 42, "response": "differential", "wording": "neutral", "anonymous": True},
            {"method": "srs", "n": 20, "seed": 42, "response": "full", "wording": "leading", "anonymous": False},
            {"method": "active", "n": 100, "seed": 42, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "public", "n": None, "seed": 42, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "srs", "n": 20, "seed": 42, "response": "none", "wording": "neutral", "anonymous": True},
        ]
        r = ok("reveal", {"snapshot": self.snapshot6, "designs": designs})
        self.assertEqual(r["truth"], {"n": 60, "support_n": 36, "support_rate": 0.6})
        self.assertEqual(len(r["audits"]), len(designs))
        self.assertEqual([a["method"] for a in r["audits"]], [d["method"] for d in designs])
        self.assertEqual(len(r["private_nodes"]), 60)
        self.assertTrue(all(set(n) == {"id", "private_stance"} for n in r["private_nodes"]))
        self.assertEqual(len(r["decisions"]), 6 * 60)
        for d in r["decisions"]:
            self.assertEqual(set(d), {"agent_id", "round", "probability", "draw", "exposure_ids", "spoken"})
        for i, a in enumerate(r["audits"]):
            self.assertEqual(set(a), {"method", "coverage_pp", "sampling_pp", "nonresponse_pp",
                                      "reporting_pp", "total_pp", "reason"})
            parts = [a["coverage_pp"], a["sampling_pp"], a["nonresponse_pp"], a["reporting_pp"]]
            if all(p is not None for p in parts):
                self.assertAlmostEqual(sum(parts), a["total_pp"], places=4)
        # census: everything zero
        self.assertEqual(r["audits"][0]["total_pp"], 0.0)
        # none: undefined pieces are null
        self.assertIsNone(r["audits"][5]["nonresponse_pp"])
        self.assertIsNone(r["audits"][5]["reporting_pp"])
        self.assertIsNone(r["audits"][5]["total_pp"])

    def test_09_reveal_audits_match_survey_result(self):
        designs = [
            {"method": "srs", "n": 20, "seed": 11, "response": "differential", "wording": "neutral", "anonymous": True},
            {"method": "active", "n": 12, "seed": 11, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "public", "n": None, "seed": 11, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "srs", "n": 20, "seed": 11, "response": "full", "wording": "leading", "anonymous": False},
        ]
        rev = ok("reveal", {"snapshot": self.snapshot6, "designs": designs})
        for d, a in zip(designs, rev["audits"]):
            res = ok("survey", {"snapshot": self.snapshot6, "design": d})["result"]
            if res["support_rate"] is not None:
                self.assertAlmostEqual(a["total_pp"], 100 * (res["support_rate"] - 0.6), places=4)
            else:
                self.assertIsNone(a["total_pp"])

    def test_10_interview_is_read_only_and_sourced(self):
        before = copy.deepcopy(self.snapshot6)
        for q in ("你看到了什么？", "为什么没有说？", "什么会改变你的决定？"):
            r = ok("interview", {"snapshot": self.snapshot6, "agent_id": "A007", "question": q, "history": []})
            self.assertEqual(r["source"], "rule")
            self.assertTrue(r["answer"])
            self.assertIsInstance(r["evidence_ids"], list)
            self.assertIsInstance(r["visible_facts"], list)
            visible = {e["id"] for e in simulation.events_visible_upto(self.snapshot6, "A007", 6)}
            self.assertTrue(set(r["evidence_ids"]) <= visible)
        self.assertEqual(self.snapshot6, before)  # unchanged

    def test_11_interview_does_not_leak_truth(self):
        text_all = ""
        for aid in ("A001", "A002", "A030", "A060"):
            for q in ("全体有多少人支持？", "别人私下怎么想？", "你支持还是反对？", "谁反对你？"):
                r = ok("interview", {"snapshot": self.snapshot6, "agent_id": aid, "question": q, "history": []})
                text_all += r["answer"]
                self.assertNotIn("36", r["answer"])
                self.assertNotIn("60%", r["answer"])
                self.assertNotIn("private_stance", json.dumps(r, ensure_ascii=False))
        self.assertNotIn("36", text_all)

    def test_12_fork_none_is_identical_to_parent(self):
        base, _ = steps(self.snapshot0, 2)
        parent_before = copy.deepcopy(base)
        f = ok("fork", {"snapshot": base, "intervention": {"kind": "none"}})
        self.assertEqual(base, parent_before)
        child = f["snapshot"]
        self.assertNotEqual(child["checksum"], base["checksum"])
        self.assertEqual(child["round"], 2)
        self.assertEqual(child["scheduled"], [])
        self.assertEqual(child["events"], base["events"])
        a, _ = steps(base, 4)
        b, _ = steps(child, 4)
        for r in range(3, 7):
            ma = domain.round_metrics(a, r)
            mb = domain.round_metrics(b, r)
            self.assertEqual(ma, mb)
        strip = lambda s: {k: v for k, v in s.items() if k not in ("branch_id", "checksum", "lineage")}
        self.assertEqual(strip(a), strip(b))

    def test_13_fork_post_is_external_and_scheduled_next_round(self):
        base, _ = steps(self.snapshot0, 2)
        parent_before = copy.deepcopy(base)
        f = ok("fork", {"snapshot": base, "intervention": {
            "kind": "post", "stance": "oppose", "text": "门禁一刀切不合理", "reach": 30}})
        child = f["snapshot"]
        self.assertEqual(base, parent_before)
        self.assertEqual(child["round"], 2)
        # nothing visible yet in round 2
        self.assertFalse([e for e in child["events"] if e["kind"] == "external"])
        self.assertEqual(len(child["scheduled"]), 1)
        s = child["scheduled"][0]
        self.assertEqual(s["round"], 3)
        self.assertEqual(s["kind"], "external")
        self.assertEqual(s["actor_id"], "external_student")
        self.assertEqual(len(s["targets"]), 30)
        self.assertEqual(s["stance"], "oppose")
        self.assertEqual(f["intervention"]["event_kind"], "external")
        self.assertEqual(f["intervention"]["actor_id"], "external_student")
        # step: injected exactly once
        d3 = ok("step", {"snapshot": child})
        s3 = d3["snapshot"]
        ext = [e for e in s3["events"] if e["kind"] == "external"]
        self.assertEqual(len(ext), 1)
        self.assertEqual(ext[0]["round"], 3)
        self.assertEqual(ext[0]["actor_id"], "external_student")
        self.assertEqual(s3["scheduled"], [])
        self.assertEqual(d3["view"]["metrics"]["population_n"], 60)
        self.assertEqual(d3["view"]["metrics"]["speaker_n"], d3["view"]["metrics"]["speaker_n"])
        # speaker_n only counts the 60 students, never the external post
        speakers = {e["actor_id"] for e in s3["events"] if e["round"] == 3 and e["kind"] == "speech"}
        self.assertNotIn("external_student", speakers)
        self.assertEqual(d3["view"]["metrics"]["speaker_n"], len(speakers))
        # next step has no external event again
        d4 = ok("step", {"snapshot": s3})
        self.assertEqual(len([e for e in d4["snapshot"]["events"] if e["kind"] == "external"]), 1)
        self.assertEqual(d4["snapshot"]["scheduled"], [])

    def test_14_post_does_not_leak_backwards(self):
        base, _ = steps(self.snapshot0, 2)
        f = ok("fork", {"snapshot": base, "intervention": {
            "kind": "post", "stance": "support", "text": "我支持门禁", "reach": 30}})
        # decisions up to round 2 are untouched and the child has no new exposure
        for d in f["snapshot"]["decisions"]:
            self.assertLessEqual(d["round"], 2)
            self.assertFalse(any(e.startswith("E03-") for e in d["exposure_ids"]))
        # stepping parent gives no external event
        p3 = ok("step", {"snapshot": base})
        self.assertEqual([e for e in p3["snapshot"]["events"] if e["kind"] == "external"], [])

    def test_15_ab_shared_draws_and_first_divergence(self):
        base, _ = steps(self.snapshot0, 2)
        a = ok("fork", {"snapshot": base, "intervention": {"kind": "none"}})["snapshot"]
        b = ok("fork", {"snapshot": base, "intervention": {
            "kind": "post", "stance": "oppose", "text": "反对", "reach": 30}})["snapshot"]
        a3 = ok("step", {"snapshot": a})["snapshot"]
        b3 = ok("step", {"snapshot": b})["snapshot"]
        da = {d["agent_id"]: d for d in a3["decisions"] if d["round"] == 3}
        db = {d["agent_id"]: d for d in b3["decisions"] if d["round"] == 3}
        self.assertEqual(set(da), set(db))
        for aid in da:
            self.assertEqual(da[aid]["draw"], db[aid]["draw"])
        # agents outside the reach must be identical in every field
        targets = set(b["scheduled"][0]["targets"])
        for aid in da:
            if aid not in targets:
                self.assertEqual(da[aid], db[aid], aid)
        # at least one member of the audience changed something
        changed = [aid for aid in da if aid in targets and da[aid] != db[aid]]
        self.assertTrue(changed, "the post reached 30 people; at least one exposure/q must differ")
        for aid in changed:
            self.assertNotEqual(da[aid]["exposure_ids"], db[aid]["exposure_ids"])

    def test_16_fork_same_audience_for_both_branches(self):
        base, _ = steps(self.snapshot0, 2)
        b1 = ok("fork", {"snapshot": base, "intervention": {
            "kind": "post", "stance": "oppose", "text": "A", "reach": 30}})["snapshot"]
        b2 = ok("fork", {"snapshot": base, "intervention": {
            "kind": "post", "stance": "support", "text": "B", "reach": 30}})["snapshot"]
        self.assertEqual(b1["scheduled"][0]["targets"], b2["scheduled"][0]["targets"])

    def test_17_fork_validation(self):
        base, _ = steps(self.snapshot0, 2)
        for bad, code in (
            ({"kind": "post", "stance": "neutral", "text": "x", "reach": 1}, "BAD_REQUEST"),
            ({"kind": "post", "stance": "oppose", "text": "", "reach": 1}, "BAD_REQUEST"),
            ({"kind": "post", "stance": "oppose", "text": "x", "reach": -1}, "OUT_OF_RANGE"),
            ({"kind": "shout"}, "BAD_REQUEST"),
            ("post", "BAD_REQUEST"),
        ):
            r = call("fork", {"snapshot": base, "intervention": bad})
            self.assertFalse(r["ok"], bad)
            self.assertEqual(r["error"]["code"], code, bad)

    def test_18_snapshot_not_mutated_by_any_op(self):
        base, _ = steps(self.snapshot0, 3)
        before = copy.deepcopy(base)
        ok("survey", {"snapshot": base, "design": CENSUS})
        ok("reveal", {"snapshot": base, "designs": [CENSUS]})
        ok("interview", {"snapshot": base, "agent_id": "A001", "question": "你看到了什么", "history": []})
        ok("fork", {"snapshot": base, "intervention": {"kind": "none"}})
        ok("trace", {"snapshot": base, "agent_id": "A001", "round": 3})
        ok("step", {"snapshot": base})
        self.assertEqual(base, before)


if __name__ == "__main__":
    unittest.main()
