"""v0.5.0 tests: SBM & small-world topologies, diffusion telemetry,
aggregate policy-effect metrics, reveal transition matrix & community gaps,
and version alignment."""
from __future__ import annotations

import copy
import json
import unittest

from conftest import ok
from test_security import walk_keys

from wfl_engine import custom as C
from wfl_engine.api import dispatch
from wfl_engine.domain import seal


CUSTOM_FORBIDDEN_KEYS = {
    "private_stance",
    "private_nodes",
    "private_support_n",
    "private_support_rate",
    "truth",
    "snapshot",
    "decisions",
    "audits",
    "initial_stance",
    "initial_trust",
}


def raw(op, payload):
    return dispatch({"protocol": "WFL/1.0", "request_id": "t50", "op": op, "payload": payload})


def cfg(**kw):
    base = dict(
        topic="本市拟发布非正式政策试点：社区共享停车与分时收费。",
        proposition="本市应推广社区共享停车试点",
        region="虚构市",
        event_type="非正式政策",
        as_of="2025-08-01",
        seed=42,
        n=30,
        rounds=6,
        mode="abm",
        llm_per_round=0,
        network={"kind": "random", "degree": 6},
        personas={"kind": "synthetic"},
        director={"kind": "spiral", "params": {"pressure": 1.8, "feedback": True, "cooldown": 0}},
        sources=[],
    )
    base.update(kw)
    return base


class VersionAndDeclarationTests(unittest.TestCase):
    def test_health_version_and_networks(self):
        h = ok("health", {})
        self.assertEqual(h["protocol"], "WFL/1.0")
        self.assertEqual(h["engine_version"], "0.5.0")
        ext = h["extensions"]["sandbox.v1"]
        self.assertEqual(ext["networks"], ["random", "sbm", "small_world"])


class NetworkTopologyTests(unittest.TestCase):
    def test_random_default_keeps_structural_fields_clean(self):
        w = ok("create_custom_world", cfg(n=12, network={"kind": "random", "degree": 4}))
        v = w["view"]
        self.assertEqual(v["network_summary"]["kind"], "random")
        self.assertEqual(v["network_summary"]["communities"], ["C1"])
        self.assertEqual(v["network_summary"]["bridge_n"], 0)
        self.assertEqual(v["network_summary"]["cross_community_edge_n"], 0)
        self.assertEqual(v["network_summary"]["edge_n"], 12 * 4)
        for node in v["nodes"]:
            self.assertEqual(node["community_id"], "C1")
            self.assertFalse(node["is_bridge"])
            self.assertGreaterEqual(node["degree"], 4)

    def test_sbm_structure_density_bridges_and_determinism(self):
        p = cfg(n=36, network={"kind": "sbm", "communities": 3, "p_in": 0.55, "p_out": 0.05})
        w1 = ok("create_custom_world", p)
        w2 = ok("create_custom_world", p)
        self.assertEqual(w1["view"], w2["view"])
        self.assertEqual(w1["world_revision"], w2["world_revision"])

        v = w1["view"]
        ns = v["network_summary"]
        self.assertEqual(ns["kind"], "sbm")
        self.assertEqual(ns["communities"], ["C1", "C2", "C3"])
        self.assertEqual(ns["community_n"], 3)
        self.assertEqual(ns["edge_n"], len(v["edges"]))

        # Verify actual intra-community density > cross-community density
        comm_of = {n["id"]: n["community_id"] for n in v["nodes"]}
        intra = sum(1 for e in v["edges"] if comm_of[e["source"]] == comm_of[e["target"]])
        cross = sum(1 for e in v["edges"] if comm_of[e["source"]] != comm_of[e["target"]])
        self.assertEqual(cross, ns["cross_community_edge_n"])
        intra_possible = 3 * 12 * 11
        cross_possible = 3 * 12 * 24
        self.assertGreater(intra / intra_possible, 0.35)
        self.assertLess(cross / cross_possible, 0.15)
        self.assertGreater(intra / intra_possible, (cross / cross_possible) * 3.0)

        # Verify is_bridge matches realized cross-community ties
        cross_nodes = set()
        for e in v["edges"]:
            if comm_of[e["source"]] != comm_of[e["target"]]:
                cross_nodes.add(e["source"])
                cross_nodes.add(e["target"])
        bridge_nodes = {n["id"] for n in v["nodes"] if n["is_bridge"]}
        self.assertEqual(bridge_nodes, cross_nodes)
        self.assertEqual(len(bridge_nodes), ns["bridge_n"])
        for n in v["nodes"]:
            self.assertTrue(0.04 <= n["x"] <= 0.96 and 0.04 <= n["y"] <= 0.96)

    def test_sbm_zero_probs_still_connects_every_node(self):
        w = ok("create_custom_world", cfg(n=12, network={"kind": "sbm", "communities": 3, "p_in": 0.0, "p_out": 0.0}))
        for a in w["snapshot"]["agents"]:
            self.assertGreaterEqual(len(a["watch"]), 1)

    def test_sbm_validation_errors(self):
        self.assertEqual(
            raw("create_custom_world", cfg(n=12, network={"kind": "sbm", "communities": 1}))["error"]["code"],
            "OUT_OF_RANGE",
        )
        self.assertEqual(
            raw("create_custom_world", cfg(n=12, network={"kind": "sbm", "communities": 3, "p_in": 1.2}))["error"]["code"],
            "OUT_OF_RANGE",
        )
        self.assertEqual(
            raw("create_custom_world", cfg(n=12, network={"kind": "scale_free", "degree": 3}))["error"]["code"],
            "UNSUPPORTED",
        )

    def test_small_world_ring_and_rewiring(self):
        w0 = ok("create_custom_world", cfg(n=20, network={"kind": "small_world", "k": 4, "rewire_p": 0.0}))
        self.assertEqual(w0["view"]["network_summary"]["kind"], "small_world")
        self.assertEqual(len(w0["view"]["edges"]), 20 * 4)
        # Pure ring: node A001 watches A002, A003, A020, A019
        a1 = next(a for a in w0["snapshot"]["agents"] if a["id"] == "A001")
        self.assertEqual(set(a1["watch"]), {"A002", "A003", "A019", "A020"})

        w_rw = ok("create_custom_world", cfg(n=20, network={"kind": "small_world", "k": 4, "rewire_p": 0.4}))
        w_rw2 = ok("create_custom_world", cfg(n=20, network={"kind": "small_world", "k": 4, "rewire_p": 0.4}))
        self.assertEqual(w_rw["view"]["edges"], w_rw2["view"]["edges"])
        self.assertNotEqual(w0["view"]["edges"], w_rw["view"]["edges"])
        self.assertEqual(len(w_rw["view"]["edges"]), 20 * 4)
        for a in w_rw["snapshot"]["agents"]:
            self.assertNotIn(a["id"], a["watch"])
            self.assertEqual(len(a["watch"]), len(set(a["watch"])))

        # degree alias accepted when k omitted
        w_alias = ok("create_custom_world", cfg(n=12, network={"kind": "small_world", "degree": 4, "rewire_p": 0.1}))
        self.assertEqual(w_alias["effective_config"]["network"]["k"], 4)

        # validation errors
        self.assertEqual(
            raw("create_custom_world", cfg(n=12, network={"kind": "small_world", "k": 0}))["error"]["code"],
            "OUT_OF_RANGE",
        )
        self.assertEqual(
            raw("create_custom_world", cfg(n=12, network={"kind": "small_world", "k": 4, "rewire_p": -0.1}))["error"]["code"],
            "OUT_OF_RANGE",
        )


class TelemetryAndRevealTests(unittest.TestCase):
    def test_diffusion_telemetry_and_aggregate_metrics(self):
        w = ok("create_custom_world", cfg(
            n=24, rounds=5,
            network={"kind": "sbm", "communities": 3, "p_in": 0.55, "p_out": 0.06},
        ))
        v0 = w["view"]
        m0 = v0["metrics"]
        self.assertEqual(v0["diffusion_edges"], [])
        self.assertEqual(m0["exposure_n"], 0)
        self.assertEqual(m0["new_exposure_n"], 0)
        self.assertEqual(m0["silent_lurker_n"], 0)
        self.assertEqual(m0["trust_delta_mean"], 0.0)
        self.assertEqual(len(m0["trust_bins"]), 5)
        self.assertEqual(sum(b["count"] for b in m0["trust_bins"]), 24)
        for b in m0["trust_bins"]:
            self.assertEqual(set(b), {"bin", "lo", "hi", "count"})

        # Inject a user_post with partial reach=10 effective in round 1
        inj = ok("inject_user_event", {
            "snapshot": w["snapshot"], "world_revision": w["world_revision"],
            "action_id": "policy-u1", "text": "建议增设夜间弹性车位。", "stance": "support",
            "reach": 10, "parent_event_id": None,
        })
        s = inj["snapshot"]
        prev_exp = 0
        for r in range(1, 5):
            out = ok("step", {"snapshot": s})
            s = out["snapshot"]
            v = out["view"]
            m = v["metrics"]
            # Privacy: zero forbidden keys anywhere in view
            keys = {k for _, k in walk_keys(v)}
            self.assertEqual(keys & CUSTOM_FORBIDDEN_KEYS, set(), f"leak in round {r}: {keys & CUSTOM_FORBIDDEN_KEYS}")
            # Strict JSON safe
            json.dumps(v, allow_nan=False)

            # Static edges remain observe-only; diffusion_edges are distinct
            self.assertTrue(all(e["kind"] == "observe" for e in v["edges"]))
            for de in v["diffusion_edges"]:
                self.assertEqual(set(de), {"source", "target", "kind", "round"})
                self.assertEqual(de["round"], r)
                self.assertNotEqual(de["kind"], "observe")

            if r == 1:
                exp_targets = {e["target"] for e in v["diffusion_edges"] if e["kind"] == "exposure"}
                self.assertEqual(len(exp_targets), 10)
                self.assertEqual(m["exposure_n"], 10)
                self.assertEqual(m["new_exposure_n"], 10)
            else:
                self.assertGreaterEqual(m["exposure_n"], prev_exp)
                self.assertEqual(m["new_exposure_n"], m["exposure_n"] - prev_exp)
                self.assertTrue(any(e["kind"] == "exposure" for e in v["diffusion_edges"]))
            prev_exp = m["exposure_n"]

            self.assertEqual(m["active_speech_n"], m["speaker_n"])
            self.assertEqual(m["passive_action_n"], m["like_n"] + m["repost_n"])
            sc = m["stance_counts"]
            self.assertEqual(set(sc), {"support", "neutral", "oppose"})
            self.assertEqual(sum(sc.values()), m["speaker_n"])
            self.assertEqual(sc["support"], m["support_speaker_n"])

            cvr = m["conditional_vs_raw"]
            for k in (
                "speaker_rate", "exposed_speaker_rate", "lurker_rate_given_exposed",
                "passive_rate_given_exposed", "engagement_rate_of_exposed",
                "public_support_rate_raw", "public_support_rate_non_neutral",
                "public_support_rate_of_population",
            ):
                self.assertIn(k, cvr)
                if cvr[k] is not None:
                    self.assertTrue(0.0 <= cvr[k] <= 1.0)
            if m["conditional_vs_raw"]["lurker_rate_given_exposed"] is not None:
                tot = (
                    cvr["exposed_speaker_rate"]
                    + cvr["lurker_rate_given_exposed"]
                    + cvr["passive_rate_given_exposed"]
                )
                self.assertAlmostEqual(tot, 1.0, places=5)

        # Reveal: transition matrix & per-community gap
        rv = ok("reveal", {"snapshot": s, "designs": [{"method": "public"}]})
        mat = rv["stance_transition_matrix"]
        self.assertEqual(mat["labels"], ["support", "neutral", "oppose"])
        self.assertEqual(len(mat["matrix"]), 3)
        self.assertTrue(all(len(row) == 3 for row in mat["matrix"]))
        self.assertEqual(sum(sum(row) for row in mat["matrix"]), 24)
        self.assertEqual(mat["total_n"], 24)
        self.assertEqual(mat["changed_n"], 0)  # ABM never changes private_stance

        gaps = rv["public_vs_private_gap_by_community"]
        self.assertEqual([g["community_id"] for g in gaps], ["C1", "C2", "C3"])
        self.assertEqual(sum(g["n"] for g in gaps), 24)
        for g in gaps:
            if g["public_support_rate"] is not None and g["private_support_rate"] is not None:
                self.assertAlmostEqual(
                    g["gap_pp"],
                    round((g["public_support_rate"] - g["private_support_rate"]) * 100.0, 3),
                    places=3,
                )
        self.assertEqual(sum(rv["private_stance_counts"].values()), 24)
        self.assertEqual(rv["private_stance_counts"]["support"], rv["truth"]["support_n"])

    def test_hybrid_state_updates_move_trust_and_transition_matrix(self):
        w = ok("create_custom_world", cfg(
            n=12, rounds=3, mode="hybrid", llm_per_round=6,
            network={"kind": "sbm", "communities": 2, "p_in": 0.6, "p_out": 0.1},
        ))
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"],
                                    "action_id": "h-r1", "limit": 6})
        plan = prep["plan"]
        results = []
        # Find one oppose or neutral agent in tasks to push positive stance_delta & trust_delta
        pushed = None
        for t in prep["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
            ag = next(a for a in snap["agents"] if a["id"] == t["agent_id"])
            if pushed is None and ag["private_stance"] in ("oppose", "neutral"):
                pushed = ag["id"]
                intent = {"action": "comment", "parent_event_id": "E00-root",
                          "text": "听了细则后我倾向支持。", "stance": "support",
                          "stance_delta": 0.1, "trust_delta": 0.1, "evidence_ids": ["E00-root"]}
            else:
                intent = {"action": "silent", "parent_event_id": None, "text": "",
                          "stance": None, "stance_delta": 0.0, "trust_delta": 0.0, "evidence_ids": []}
            results.append({"task_id": t["task_id"], "context_id": ctx["context_id"],
                            "status": "ok", "origin": "mock", "intent": intent, "reason": None})
        sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
        com = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "h-r1"})
        if pushed is not None:
            # Verify exposure_ids saved on decisions and trust_delta_mean moved
            decs = com["snapshot"]["decisions"]
            self.assertTrue(all(isinstance(d.get("exposure_ids"), list) for d in decs))
            self.assertGreater(com["view"]["metrics"]["trust_delta_mean"], 0.0)
            rv = ok("reveal", {"snapshot": com["snapshot"], "designs": [{"method": "public"}]})
            self.assertGreaterEqual(rv["stance_transition_matrix"]["changed_n"], 1)

    def test_no_proposition_nulls_stance_counts_and_community_gaps(self):
        w = ok("create_custom_world", cfg(n=12, rounds=3, proposition=None,
                                          network={"kind": "sbm", "communities": 2}))
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        v = C.make_view(s)
        self.assertEqual(v["metrics"]["stance_counts"], {"support": None, "neutral": None, "oppose": None})
        self.assertIsNone(v["metrics"]["conditional_vs_raw"]["public_support_rate_raw"])
        rv = ok("reveal", {"snapshot": s, "designs": [{"method": "public"}]})
        self.assertEqual(rv["private_stance_counts"], {"support": None, "neutral": None, "oppose": None})
        for g in rv["public_vs_private_gap_by_community"]:
            self.assertIsNone(g["private_support_rate"])
            self.assertIsNone(g["public_support_rate"])
            self.assertIsNone(g["gap_pp"])

    def test_backward_compat_snapshot_missing_v050_fields(self):
        w = ok("create_custom_world", cfg(n=10, rounds=3))
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        legacy = copy.deepcopy(s)
        legacy.pop("checksum", None)
        for a in legacy["agents"]:
            a.pop("community_id", None)
            a.pop("initial_stance", None)
            a.pop("initial_trust", None)
        for d in legacy["decisions"]:
            d.pop("exposure_ids", None)
        legacy["revision"] = C.world_revision(legacy)
        legacy = seal(legacy)
        v = C.make_view(legacy)
        self.assertEqual(v["network_summary"]["communities"], ["C1"])
        self.assertIn("exposure_n", v["metrics"])
        rv = ok("reveal", {"snapshot": legacy, "designs": [{"method": "public"}]})
        self.assertEqual(rv["stance_transition_matrix"]["total_n"], 10)
        self.assertEqual(rv["stance_transition_matrix"]["changed_n"], 0)


if __name__ == "__main__":
    unittest.main()
