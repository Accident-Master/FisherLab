"""Comprehensive FisherLab V3 engine tests (G3, G4, G5, G8, 4-person script, contracts)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent.parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from wfl_engine.api import dispatch
from wfl_engine.fisherlab import events, experiments, measures, memory, network, policy, population, sampling
from wfl_engine.fisherlab.contracts import (
    BPS_MAX,
    attitude_tier,
    clip_bp,
    fire_gate,
    mul_bp,
    share_bp,
    validate_model_decision,
)


def _req(op: str, payload: dict, rid: str = "t-1") -> dict:
    return {"protocol": "WFL/1.0", "request_id": rid, "op": op, "payload": payload}


class TestFisherLabContractsAndHealth(unittest.TestCase):
    def test_health_declares_fisherlab_v1(self) -> None:
        rep = dispatch(_req("health", {}))
        self.assertTrue(rep["ok"])
        ext = rep["data"]["extensions"]
        self.assertIn("fisherlab.v1", ext)
        fl = ext["fisherlab.v1"]
        self.assertEqual(fl["schema_version"], "fl-1")
        self.assertEqual(fl["max_agents"], 1000)
        self.assertEqual(fl["max_rounds"], 30)
        for op in ("fl_create", "fl_prepare", "fl_commit", "fl_graph", "fl_memory", "fl_sample", "fl_answer", "fl_estimate", "fl_compare"):
            self.assertIn(op, fl["operations"])
            self.assertIn(op, rep["data"]["capabilities"])

    def test_basis_point_math_and_boundaries(self) -> None:
        self.assertEqual(clip_bp(-50), 0)
        self.assertEqual(clip_bp(12000), 10000)
        self.assertEqual(clip_bp(4200), 4200)
        self.assertEqual(mul_bp(5000, 6000), 3000)
        self.assertEqual(mul_bp(10000, 10000), 10000)
        self.assertEqual(mul_bp(0, 9999), 0)
        self.assertIsNone(share_bp(3, 0))
        self.assertEqual(share_bp(1, 2), 5000)
        self.assertFalse(fire_gate(0, 0))
        self.assertFalse(fire_gate(9999, 0))
        self.assertTrue(fire_gate(0, 10000))
        self.assertTrue(fire_gate(9999, 10000))
        self.assertTrue(fire_gate(4999, 5000))
        self.assertFalse(fire_gate(5000, 5000))

    def test_attitude_tier_no_jump_on_plus_minus_1bp(self) -> None:
        self.assertEqual(attitude_tier(3999), "oppose")
        self.assertEqual(attitude_tier(4000), "neutral")
        self.assertEqual(attitude_tier(6000), "neutral")
        self.assertEqual(attitude_tier(6001), "support")
        self.assertEqual(attitude_tier(5000), attitude_tier(5001))
        self.assertEqual(attitude_tier(5000), attitude_tier(4999))

    def test_reject_bool_as_int_and_invalid_inputs(self) -> None:
        rep = dispatch(_req("fl_create", {"population": {"n": True}, "policy": policy.DEFAULT_DEMO_POLICY}))
        self.assertFalse(rep["ok"])
        rep_nan = dispatch(_req("fl_create", {"population": {"n": 60}, "seed": 42, "policy": {**policy.DEFAULT_DEMO_POLICY, "initial_reach_bp": float("nan")}}))
        self.assertFalse(rep_nan["ok"])

    def test_decision_validator_blocks_invisible_evidence_and_extra_fields(self) -> None:
        good, err = validate_model_decision(
            {"communication": "ask", "text": "可以现场办吗？", "target_id": "institution", "service_action": "defer", "evidence_ids": ["rc-1"], "reason_code": "channel_unclear"},
            visible_receipt_ids=["rc-1"],
            allowed_comm=["silent", "ask"],
            allowed_service=["none", "defer"],
            allowed_targets=["institution"],
        )
        self.assertIsNotNone(good, err)
        bad_ev, _ = validate_model_decision(
            {"communication": "ask", "text": "hi", "target_id": "institution", "service_action": "defer", "evidence_ids": ["rc-secret"], "reason_code": "x"},
            visible_receipt_ids=["rc-1"],
            allowed_comm=["silent", "ask"],
            allowed_service=["none", "defer"],
            allowed_targets=["institution"],
        )
        self.assertIsNone(bad_ev)
        bad_silent, _ = validate_model_decision(
            {"communication": "silent", "text": "oops", "target_id": "", "service_action": "none", "evidence_ids": [], "reason_code": "x"},
            visible_receipt_ids=[],
            allowed_comm=["silent"],
            allowed_service=["none"],
        )
        self.assertIsNone(bad_silent)


class TestFisherLabPopulationAndPolicyG3(unittest.TestCase):
    def test_allowed_population_sizes_and_1001_rejected(self) -> None:
        for n in (2, 60, 150, 151, 300, 301, 961, 1000):
            rep = dispatch(_req("fl_create", {"population": {"n": n, "communities": min(3, n)}, "seed": 42, "rounds": 6, "policy": policy.DEFAULT_DEMO_POLICY}))
            self.assertTrue(rep["ok"], f"n={n} failed: {rep}")
            self.assertEqual(len(rep["data"]["initial_frame"]["profiles"]), n)
            if n == 1000:
                audit = rep["data"]["population_audit"]
                self.assertEqual(audit["unique_fingerprints"], 1000)
                self.assertEqual(audit["duplicate_rate"], 0.0)
        bad = dispatch(_req("fl_create", {"population": {"n": 1001}, "policy": policy.DEFAULT_DEMO_POLICY}))
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"]["code"], "OUT_OF_RANGE")

    def test_initial_reach_60_gives_exact_12_and_zero_reach_gives_zero_propagation(self) -> None:
        c = dispatch(_req("fl_create", {"population": {"n": 60, "communities": 3}, "seed": 42, "rounds": 6, "policy": policy.DEFAULT_DEMO_POLICY}))
        f0 = c["data"]["initial_frame"]
        self.assertEqual(f0["metrics"]["aware_n"], 0)
        p1 = dispatch(_req("fl_prepare", {"frame": f0, "next_round": 1}))
        self.assertTrue(p1["ok"])
        self.assertEqual(len(p1["data"]["deliveries"]), 12)
        c1 = dispatch(_req("fl_commit", {"frame": f0, "plan": p1["data"]}))
        self.assertTrue(c1["ok"])
        self.assertEqual(c1["data"]["metrics"]["aware_n"], 12)
        self.assertEqual(c1["data"]["metrics"]["unreached_n"], 48)
        # Unreached 48 must have zero non-silent decisions & zero receipts
        for dec in c1["data"]["decisions"]:
            if dec["before"]["aware_at"] is None:
                self.assertEqual(dec["chosen"]["communication"], "silent")
                self.assertEqual(dec["chosen"]["service_action"], "none")
                self.assertEqual(dec["chosen"]["evidence_ids"], [])

        # Zero reach & zero interventions -> zero propagation across rounds
        zero_pol = {**policy.DEFAULT_DEMO_POLICY, "initial_reach_bp": 0}
        cz = dispatch(_req("fl_create", {"population": {"n": 60}, "seed": 42, "rounds": 4, "policy": zero_pol}))
        fz = cz["data"]["initial_frame"]
        for r in range(1, 5):
            pz = dispatch(_req("fl_prepare", {"frame": fz, "next_round": r}))
            cm = dispatch(_req("fl_commit", {"frame": fz, "plan": pz["data"]}))
            fz = cm["data"]["next_frame"]
            self.assertEqual(fz["metrics"]["aware_n"], 0)
            self.assertEqual(fz["metrics"]["completed_n"], 0)

    def test_zero_capacity_gives_zero_completions_and_regression_policies_clean(self) -> None:
        zcap_pol = {**policy.DEFAULT_DEMO_POLICY, "capacity_per_round": 0}
        c = dispatch(_req("fl_create", {"population": {"n": 60}, "seed": 42, "rounds": 6, "policy": zcap_pol}))
        f = c["data"]["initial_frame"]
        for r in range(1, 7):
            p = dispatch(_req("fl_prepare", {"frame": f, "next_round": r}))
            cm = dispatch(_req("fl_commit", {"frame": f, "plan": p["data"]}))
            f = cm["data"]["next_frame"]
            self.assertEqual(f["metrics"]["completed_n"], 0)

        for reg_pol in policy.REGRESSION_POLICIES:
            cr = dispatch(_req("fl_create", {"population": {"n": 30}, "seed": 42, "rounds": 3, "policy": reg_pol}))
            self.assertTrue(cr["ok"])
            fr = cr["data"]["initial_frame"]
            pr = dispatch(_req("fl_prepare", {"frame": fr, "next_round": 1}))
            cmr = dispatch(_req("fl_commit", {"frame": fr, "plan": pr["data"]}))
            texts = " ".join(e["text"] for e in cmr["data"]["events"])
            self.assertNotIn("停车", texts)
            self.assertNotIn("门诊", texts)
            self.assertNotIn("微博", texts)

    def test_custom_mechanism_service_desk_help_and_forbidden_support_override(self) -> None:
        ok, errs = policy.validate_custom_mechanism(policy.SERVICE_DESK_HELP_AST)
        self.assertTrue(ok, errs)
        self.assertEqual(policy.eval_custom_expr(policy.SERVICE_DESK_HELP_AST["expr"], policy.SERVICE_DESK_HELP_AST["params"], {"has_assistance": True, "digital_access": 3999}), 1200)
        self.assertEqual(policy.eval_custom_expr(policy.SERVICE_DESK_HELP_AST["expr"], policy.SERVICE_DESK_HELP_AST["params"], {"has_assistance": True, "digital_access": 4000}), 0)
        self.assertEqual(policy.eval_custom_expr(policy.SERVICE_DESK_HELP_AST["expr"], policy.SERVICE_DESK_HELP_AST["params"], {"has_assistance": False, "digital_access": 1000}), 0)

        bad_ok, bad_errs = policy.validate_custom_mechanism(policy.INVALID_FORCE_SUPPORT_AST)
        self.assertFalse(bad_ok)
        self.assertTrue(any("支持率" in e or "通道" in e for e in bad_errs))

    def test_graph_aggregation_for_1000_agents(self) -> None:
        c = dispatch(_req("fl_create", {"population": {"n": 1000, "communities": 6}, "seed": 42, "rounds": 6, "policy": policy.DEFAULT_DEMO_POLICY}))
        f = c["data"]["initial_frame"]
        p1 = dispatch(_req("fl_prepare", {"frame": f, "next_round": 1}))
        c1 = dispatch(_req("fl_commit", {"frame": f, "plan": p1["data"]}))
        g = dispatch(_req("fl_graph", {"frame": c1["data"]["next_frame"], "delivery_slice": c1["data"]["receipts"], "scope": "round"}))
        self.assertTrue(g["ok"])
        self.assertEqual(g["data"]["mode"], "community")
        self.assertEqual(len(g["data"]["nodes"]), 6)
        self.assertLessEqual(len(json.dumps(g["data"])), 1024 * 1024)


class TestFourPersonCanonicalScript(unittest.TestCase):
    """Exact verification of spec §10: A -> B -> C, D unreached, capacity=1, silent completion."""

    def _make_profiles(self) -> list[dict]:
        return [
            {
                "id": pid, "alias": f"居民 {pid}", "community_id": "c0",
                "channel_pref": "mixed", "action_pref": "direct",
                "need": 8000, "time_access": 8000, "cost_sensitivity": 2000,
                "trust_bp": 8000, "digital_access": 8000, "verify_tendency": 5000,
                "expression_threshold": 5000, "peer_sensitivity": 5000,
                "has_docs": True, "has_assistance": False, "role_summary": "合成测试居民",
            }
            for pid in ("A", "B", "C", "D")
        ]

    def test_four_person_script_and_zero_capacity_fork(self) -> None:
        profs = self._make_profiles()
        net = network.make_fixture_network(["A", "B", "C", "D"], [("A", "B"), ("B", "C")])
        pol = {**policy.DEFAULT_DEMO_POLICY, "capacity_per_round": 1, "initial_reach_bp": 2500}
        world = events.build_fixture_world(profiles=profs, network=net, policy=pol, seed=1, rounds=6)
        f0 = world["initial_frame"]
        receipts_all: list[dict] = []

        # R0: 0 aware, 0 completed
        self.assertEqual(f0["metrics"]["aware_n"], 0)
        self.assertEqual(f0["metrics"]["completed_n"], 0)

        # R1: Inst -> A; A relays to B & applies
        p1 = events.fl_prepare({"frame": f0, "next_round": 1, "fixture_initial_targets": ["A"]})
        self.assertEqual([d["recipient_id"] for d in p1["deliveries"]], ["A"])
        rc_a = p1["deliveries"][0]["receipt_id"]
        c1 = events.fl_commit({
            "frame": f0, "plan": p1,
            "validated_decisions": {
                "A": {
                    "source": "mock", "force_deliver": True,
                    "decision": {"communication": "relay", "text": "周六门诊延时了，转告你。", "target_id": "B", "service_action": "apply", "evidence_ids": [rc_a], "reason_code": "relay_and_apply"},
                }
            },
        })
        receipts_all.extend(c1["receipts"])
        f1 = c1["next_frame"]
        self.assertEqual(f1["metrics"]["aware_n"], 1)
        self.assertEqual(f1["metrics"]["completed_n"], 0)
        self.assertIsNone(f1["states"]["B"]["aware_at"])

        # R2: B receives from A, B relays to C; A completes
        p2 = events.fl_prepare({"frame": f1, "next_round": 2})
        self.assertEqual([d["recipient_id"] for d in p2["deliveries"]], ["B"])
        self.assertEqual(p2["deliveries"][0]["source_id"], "A")
        rc_b = p2["deliveries"][0]["receipt_id"]
        c2 = events.fl_commit({
            "frame": f1, "plan": p2,
            "validated_decisions": {
                "A": {"source": "mock", "decision": {"communication": "silent", "text": "", "target_id": "", "service_action": "none", "evidence_ids": [], "reason_code": "wait"}},
                "B": {"source": "mock", "force_deliver": True, "decision": {"communication": "relay", "text": "听说周六有延时门诊。", "target_id": "C", "service_action": "defer", "evidence_ids": [rc_b], "reason_code": "relay_only"}},
            },
        })
        receipts_all.extend(c2["receipts"])
        f2 = c2["next_frame"]
        self.assertEqual(f2["metrics"]["aware_n"], 2)
        self.assertEqual(f2["metrics"]["completed_n"], 1)
        self.assertEqual(f2["states"]["A"]["service_state"], "completed")
        # Cutoff R2 check for C -> empty memory!
        mem_c2 = memory.retrieve_person_memory({"id": "C"}, [r for r in receipts_all if r["recipient_id"] == "C"], "预约", cutoff_round=2)
        self.assertEqual(mem_c2["items"], [])

        # R3: C receives from B, stays SILENT and APPLIES (B explicitly defers)
        p3 = events.fl_prepare({"frame": f2, "next_round": 3})
        self.assertEqual([d["recipient_id"] for d in p3["deliveries"]], ["C"])
        rc_c = p3["deliveries"][0]["receipt_id"]
        c3 = events.fl_commit({
            "frame": f2, "plan": p3,
            "validated_decisions": {
                "B": {"source": "mock", "decision": {"communication": "silent", "text": "", "target_id": "", "service_action": "defer", "evidence_ids": [], "reason_code": "wait"}},
                "C": {"source": "mock", "decision": {"communication": "silent", "text": "", "target_id": "", "service_action": "apply", "evidence_ids": [rc_c], "reason_code": "silent_apply"}},
            },
        })
        receipts_all.extend(c3["receipts"])
        f3 = c3["next_frame"]
        self.assertEqual(f3["metrics"]["aware_n"], 3)
        self.assertEqual(f3["metrics"]["completed_n"], 1)
        self.assertEqual(f3["states"]["C"]["service_state"], "applied")
        self.assertIsNone(f3["states"]["C"]["expressed_at"])

        # R4: C completes while staying silent; D still unreached
        p4 = events.fl_prepare({"frame": f3, "next_round": 4})
        c4 = events.fl_commit({
            "frame": f3, "plan": p4,
            "validated_decisions": {
                "C": {"source": "mock", "decision": {"communication": "silent", "text": "", "target_id": "", "service_action": "none", "evidence_ids": [], "reason_code": "stay_silent"}},
            },
        })
        receipts_all.extend(c4["receipts"])
        f4 = c4["next_frame"]
        self.assertEqual(f4["metrics"]["aware_n"], 3)
        self.assertEqual(f4["metrics"]["completed_n"], 2)
        self.assertEqual(f4["states"]["C"]["service_state"], "completed")
        self.assertIsNone(f4["states"]["C"]["expressed_at"])
        self.assertIsNone(f4["states"]["D"]["aware_at"])

        # Survey R4: all=2/4, aware=2/3 (different denominators!)
        q = measures.default_questionnaire("完成预约")
        s_all = sampling.fl_sample({"frozen_frame": f4, "survey_design": {"method": "census", "target_scope": "all"}, "seed": 42})
        resps_all = [measures.fl_answer({"frozen_respondent": {"profile": p, "state": f4["states"][p["id"]]}, "questionnaire": q, "response_mode": "full"}) for p in profs]
        est_all = measures.fl_estimate({"sample_manifest": s_all, "responses": resps_all, "estimand": {"item_id": "Q2", "positive_values": ["已完成"]}, "privacy_mode": "research"})
        self.assertEqual(est_all["estimates"]["Q2"]["binary_weighted"], 0.5)

        s_aw = sampling.fl_sample({"frozen_frame": f4, "survey_design": {"method": "census", "target_scope": "aware"}, "seed": 42})
        self.assertEqual(s_aw["frame_n"], 3)
        self.assertTrue(any("严禁" in w for w in s_aw["warnings"]))
        est_aw = measures.fl_estimate({"sample_manifest": s_aw, "responses": resps_all, "estimand": {"item_id": "Q2", "positive_values": ["已完成"]}, "privacy_mode": "research"})
        self.assertAlmostEqual(est_aw["estimates"]["Q2"]["binary_weighted"], 2 / 3, places=5)

        # Fork from R2 with capacity=0: C remains queued at R4!
        p3_b = events.fl_prepare({"frame": f2, "next_round": 3, "effective_interventions": [{"round": 3, "kind": "capacity", "value": 0}]})
        c3_b = events.fl_commit({
            "frame": f2, "plan": p3_b,
            "validated_decisions": {
                "B": {"source": "mock", "decision": {"communication": "silent", "text": "", "target_id": "", "service_action": "defer", "evidence_ids": [], "reason_code": "wait"}},
                "C": {"source": "mock", "decision": {"communication": "silent", "text": "", "target_id": "", "service_action": "apply", "evidence_ids": [p3_b["deliveries"][0]["receipt_id"]], "reason_code": "silent_apply"}},
            },
        })
        p4_b = events.fl_prepare({"frame": c3_b["next_frame"], "next_round": 4, "effective_interventions": [{"round": 4, "kind": "capacity", "value": 0}]})
        c4_b = events.fl_commit({"frame": c3_b["next_frame"], "plan": p4_b, "validated_decisions": {}})
        self.assertEqual(c4_b["next_frame"]["states"]["C"]["service_state"], "applied")
        self.assertEqual(c4_b["next_frame"]["states"]["C"]["blocked_reason"], "capacity_wait")
        self.assertEqual(c4_b["next_frame"]["metrics"]["completed_n"], 1)


class TestSurveyMemoryAndCompareG4G5G8(unittest.TestCase):
    def test_stratified_weighted_mean_60_vs_unweighted_75(self) -> None:
        # Spec G5 textbook case: two strata 80 / 20, draw 10 each, support 5/10 and 10/10 -> weighted 60%, unweighted 75%
        profs = [{"id": f"A{i:02d}", "community_id": "c0"} for i in range(80)] + [{"id": f"B{i:02d}", "community_id": "c1"} for i in range(20)]
        states = {p["id"]: {"aware_at": 1, "service_state": "none", "attitude_bp": 7000} for p in profs}
        frame = {"profiles": profs, "states": states, "round": 6, "digest": "d0"}
        s = sampling.fl_sample({"frozen_frame": frame, "survey_design": {"method": "stratified", "custom_strata_n": {"c0": 10, "c1": 10}}, "seed": 42})
        c0_ids = [pid for pid in s["invited"] if pid.startswith("A")]
        c1_ids = [pid for pid in s["invited"] if pid.startswith("B")]
        resps = []
        for idx, pid in enumerate(c0_ids):
            resps.append({"person_id": pid, "disposition": "responded", "answers": {"Q3": 4 if idx < 5 else 2}, "missing_reasons": {}, "skip_reasons": {}})
        for pid in c1_ids:
            resps.append({"person_id": pid, "disposition": "responded", "answers": {"Q3": 5}, "missing_reasons": {}, "skip_reasons": {}})
        est = measures.fl_estimate({
            "sample_manifest": s,
            "responses": resps,
            "estimand": {"item_id": "Q3", "positive_values": [4, 5]},
            "strata_of": {p["id"]: p["community_id"] for p in profs},
            "privacy_mode": "research",
        })
        self.assertAlmostEqual(est["estimates"]["Q3"]["binary_unweighted"], 0.75, places=6)
        self.assertAlmostEqual(est["estimates"]["Q3"]["binary_weighted"], 0.60, places=6)

    def test_bias_decomposition_exact_identity(self) -> None:
        # T=.40, S=.50, R=.60, Y=.55 -> +.10, +.10, -.05, total +.15
        d = measures.compute_bias_decomposition(0.40, 0.50, 0.60, 0.55)
        self.assertIsNotNone(d)
        self.assertAlmostEqual(d["sampling_coverage_diff"], 0.10, places=6)
        self.assertAlmostEqual(d["nonresponse_diff"], 0.10, places=6)
        self.assertAlmostEqual(d["measurement_diff"], -0.05, places=6)
        self.assertAlmostEqual(d["total_diff"], 0.15, places=6)
        self.assertEqual(d["identity_check"], 0.0)

    def test_questionnaire_skip_cycle_and_csv_formula_neutralization(self) -> None:
        bad_q = {
            "items": [
                {"item_id": "Q1", "type": "single", "prompt": "a", "options": ["是", "否"], "skip_rules": [{"when_value": "是", "goto": "Q1"}]},
            ]
        }
        ok, _ = measures.validate_questionnaire(bad_q)
        self.assertFalse(ok)
        self.assertEqual(measures.sanitize_csv_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(measures.sanitize_csv_cell("+1+1"), "'+1+1")
        self.assertEqual(measures.sanitize_csv_cell("@SUM(A1)"), "'@SUM(A1)")

    def test_rag_policy_doc_isolation_from_residents(self) -> None:
        docs = [{"doc_id": "doc-1", "title": "周末门诊通知", "text": "周六延时至20点", "as_of": "2026-12-28", "digest": "h1"}]
        r_res = memory.retrieve_policy_documents(docs, "门诊", as_of="2026-12-29", delivered_doc_ids=[], for_resident=True)
        self.assertEqual(r_res["items"], [])
        r_ok = memory.retrieve_policy_documents(docs, "门诊", as_of="2026-12-29", delivered_doc_ids=["doc-1"], for_resident=True)
        self.assertEqual(len(r_ok["items"]), 1)
        r_future = memory.retrieve_policy_documents(docs, "门诊", as_of="2026-12-20", for_resident=False)
        self.assertEqual(r_future["items"], [])

    def test_compare_interaction_3pp_and_order_invariance(self) -> None:
        inter = experiments.compute_interaction_pp(2000, 2500, 3000, 3800)
        self.assertEqual(inter["interaction_pp"], 3.0)
        base_m = {"population_hash": "p1", "graph_hash": "g1", "seed": 42, "round": 6, "capacity_per_round": 6, "mode": "abm", "engine_build_id": "b1"}
        rep = dispatch(_req("fl_compare", {
            "aligned_run_manifests": {"00": base_m, "10": base_m, "01": base_m, "11": base_m},
            "metric_series": {
                "00": {"completed_rate_bp": 2000},
                "10": {"completed_rate_bp": 2500},
                "01": {"completed_rate_bp": 3000},
                "11": {"completed_rate_bp": 3800},
            },
            "design": {"metric": "completed_rate_bp"},
        }))
        self.assertTrue(rep["ok"])
        self.assertTrue(rep["data"]["aligned"])
        self.assertEqual(rep["data"]["interactions"]["interaction_pp"], 3.0)

        # Mismatched seed must forbid comparison
        bad_m = {**base_m, "seed": 99}
        rep_bad = dispatch(_req("fl_compare", {
            "aligned_run_manifests": {"00": base_m, "10": bad_m, "01": base_m, "11": base_m},
            "metric_series": {"00": {"completed_rate_bp": 2000}, "10": {"completed_rate_bp": 2500}, "01": {"completed_rate_bp": 3000}, "11": {"completed_rate_bp": 3800}},
        }))
        self.assertFalse(rep_bad["data"]["aligned"])

        # Order invariance & w=0 identity
        obs = {"need": 5000, "time_access": 6000, "cost_sensitivity": 5000, "trust_bp": 5000, "digital_access": 3000, "verify_tendency": 5000, "expression_threshold": 5000, "peer_sensitivity": 5000, "channel_fit": 7000, "has_assistance": True, "has_docs": True, "is_direct_inst": False, "sender_is_broker": True, "has_upstream_receipt": True, "source_credibility": 6000, "isolation_sensitivity": 5000, "threshold_tau": 4000, "own_stance_dir": 1, "obs_completed_share": 6000, "obs_oppose_share": 5000}
        plan_ab = [{"id": "admin_burden", "enabled": True, "params": {"w": 2000, "learning": 3000, "compliance": 3000, "psychological": 3000}}, {"id": "threshold", "enabled": True, "params": {"w": 2000, "tau": 4000}}]
        plan_ba = list(reversed(plan_ab))
        f_ab, _, _ = events._aggregate_mechanisms(plan_ab, obs, stage="decide")
        f_ba, _, _ = events._aggregate_mechanisms(plan_ba, obs, stage="decide")
        self.assertEqual(f_ab, f_ba)
        plan_zero = [{"id": "admin_burden", "enabled": True, "params": {"w": 0}}]
        f_z, _, _ = events._aggregate_mechanisms(plan_zero, obs, stage="decide")
        self.assertEqual(f_z["apply"], policy.base_channel_probs(obs)["apply"])


if __name__ == "__main__":
    unittest.main()
