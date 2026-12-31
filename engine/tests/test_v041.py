"""v0.4.1 incremental tests: context ordering/cap metadata, reply-to-root policy,
legacy persona error boundaries and custom-world RAG evaluation."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest

from conftest import call, ok

from wfl_engine import custom as C
from wfl_engine.api import dispatch


def raw(op, payload):
    return dispatch({"protocol": "WFL/1.0", "request_id": "t", "op": op, "payload": payload})


def cfg(**kw):
    base = dict(
        topic="本市拟对部分公共停车场收费，夜间向居民优惠。",
        proposition="本市应实行所述停车收费方案",
        region="虚构市", event_type="公共服务", as_of="2025-08-01",
        seed=42, n=6, rounds=6, mode="hybrid", llm_per_round=6,
        network={"kind": "random", "degree": 5},
        personas={"kind": "synthetic"},
        director={"kind": "natural", "params": {}},
        sources=[],
    )
    base.update(kw)
    return base


def silent_intent():
    return {"action": "silent", "parent_event_id": None, "text": "", "stance": None,
            "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}


def run_hybrid_round(w, action_id, intents_by_agent=None):
    """One full prepare→context→submit→commit round; intents_by_agent: {agent_id: intent}."""
    snap = w["snapshot"]
    prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"],
                                "action_id": action_id, "limit": 6})
    plan = prep["plan"]
    results = []
    ctxs = {}
    for t in prep["tasks"]:
        ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
        ctxs[t["agent_id"]] = ctx
        intent = (intents_by_agent or {}).get(t["agent_id"], silent_intent())
        results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                        "origin": "mock", "intent": intent, "reason": None})
    sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
    w2 = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": action_id})
    return w2, ctxs, prep


class ContextOrderingTests(unittest.TestCase):
    def test_visible_events_ascending_and_latest_last(self):
        w = ok("create_custom_world", cfg(n=6, rounds=6))
        w1, ctxs, _ = run_hybrid_round(w, "r1")
        ctx = ctxs["A001"]
        ids = [e["id"] for e in ctx["model_input"]["visible_events"]]
        self.assertEqual(ids[0], "E00-root")
        self.assertEqual(ctx["visible_events_order"], "chronological_ascending")
        self.assertEqual(ctx["latest_event_id"], ids[-1])
        self.assertEqual(ctx["visible_event_total_n"], len(ids))
        self.assertFalse(ctx["visible_events_truncated"])
        # ids equal the full visible_event_ids in order
        self.assertEqual(ids, ctx["visible_event_ids"])
        # metadata is additive; legacy keys untouched
        for k in ("task_id", "agent_id", "context_id", "allowed_actions",
                  "visible_event_ids", "visible_source_ids", "model_input"):
            self.assertIn(k, ctx)
        self.assertEqual(set(ctx["model_input"]), {
            "topic", "proposition", "role_brief", "own_state_brief",
            "visible_events", "memories", "sources", "allowed_actions"})

    def test_visible_events_never_capped_by_default(self):
        """Without max_visible_events, nothing is truncated -- root and newest reply both present."""
        w = ok("create_custom_world", cfg(n=6, rounds=6))
        # round 1: A002 comments
        c1 = {"action": "comment", "parent_event_id": "E00-root", "text": "收费后怎么申请优惠？",
              "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": ["E00-root"]}
        w1, ctxs1, _ = run_hybrid_round(w, "r1", {"A002": c1})
        comment_id = next(e["id"] for e in w1["view"]["events"] if e["kind"] == "comment")
        # round 2: A003 replies to the comment
        c2 = {"action": "reply", "parent_event_id": comment_id, "text": "可以到社区中心登记。",
              "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": [comment_id]}
        w2, ctxs2, _ = run_hybrid_round(w1, "r2", {"A003": c2})
        reply_id = next(e["id"] for e in w2["view"]["events"] if e["kind"] == "reply")
        # round 3: A001 sees both the root and the newest reply, with no truncation
        w3, ctxs3, _ = run_hybrid_round(w2, "r3", {})
        ctx = ctxs3["A001"]
        vis = ctx["model_input"]["visible_events"]
        vis_ids = [e["id"] for e in vis]
        self.assertIn("E00-root", vis_ids)
        self.assertIn(comment_id, vis_ids)
        self.assertIn(reply_id, vis_ids)
        self.assertEqual(vis_ids[-1], reply_id)  # newest last
        self.assertFalse(ctx["visible_events_truncated"])
        # chronological: rounds non-decreasing
        by_id = {e["id"]: e for e in w3["snapshot"]["events"]}
        rounds = [by_id[i]["round"] for i in vis_ids]
        self.assertEqual(rounds, sorted(rounds))
        # memories are ascending too and include the newest reply
        mem_ids = [m["id"] for m in ctx["model_input"]["memories"]]
        self.assertIn(reply_id, mem_ids)
        self.assertLessEqual(len(mem_ids), 8)
        self.assertEqual(ctx["memories_order"], "chronological_ascending")

    def test_cap_pins_root_and_user_posts(self):
        w = ok("create_custom_world", cfg(n=6, rounds=6))
        inj = ok("inject_user_event", {"snapshot": w["snapshot"], "world_revision": w["world_revision"],
                                       "action_id": "u-1", "text": "请公布收费标准", "stance": "neutral",
                                       "reach": 6, "parent_event_id": None})
        w = inj
        # several rounds with comments so the visible list grows
        for r in range(1, 4):
            agents = [a["id"] for a in w["snapshot"]["agents"]]
            comment = {"action": "comment", "parent_event_id": "E00-root",
                       "text": f"第{r}轮的评论：这个方案值得讨论。", "stance": "neutral",
                       "stance_delta": 0, "trust_delta": 0, "evidence_ids": ["E00-root"]}
            w, _, _ = run_hybrid_round(w, f"r{r}", {agents[r - 1]: comment, agents[r]: comment})
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"],
                                    "action_id": "cap", "limit": 6})
        plan = prep["plan"]
        t = prep["tasks"][0]
        full = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
        capped = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"],
                                          "max_visible_events": 3})
        self.assertGreater(full["visible_event_total_n"], 3)
        self.assertTrue(capped["visible_events_truncated"])
        self.assertEqual(capped["visible_events_included_n"], 3)
        cap_ids = [e["id"] for e in capped["model_input"]["visible_events"]]
        self.assertEqual(len(cap_ids), 3)
        self.assertIn("E00-root", cap_ids)  # root always kept
        # a user_post in the visible set is pinned as well
        user_ev = [e for e in full["model_input"]["visible_events"] if e["id"] == inj["scheduled_event_id"]]
        if user_ev:
            self.assertIn(inj["scheduled_event_id"], cap_ids)
            self.assertIn(inj["scheduled_event_id"], capped["pinned_event_ids"])
        # the newest visible event is kept and remains last
        self.assertEqual(cap_ids[-1], full["latest_event_id"])
        # capped order stays ascending (rounds non-decreasing)
        by_id = {e["id"]: e for e in snap["events"]}
        rounds = [by_id[i]["round"] for i in cap_ids]
        self.assertEqual(rounds, sorted(rounds))
        # full visible_event_ids is still complete (an intent can cite any visible id)
        self.assertEqual(capped["visible_event_ids"], full["visible_event_ids"])
        # bad cap values
        self.assertEqual(raw("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"],
                                                   "max_visible_events": 0})["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"],
                                                   "max_visible_events": "3"})["error"]["code"], "BAD_REQUEST")

    def test_capped_context_still_accepts_intent_citing_capped_out_event(self):
        w = ok("create_custom_world", cfg(n=6, rounds=6))
        for r in range(1, 4):
            w, _, _ = run_hybrid_round(w, f"r{r}")
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"],
                                    "action_id": "x", "limit": 6})
        plan = prep["plan"]
        t = prep["tasks"][0]
        full = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
        capped = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"],
                                          "max_visible_events": 2})
        shown = {e["id"] for e in capped["model_input"]["visible_events"]}
        hidden = [i for i in full["visible_event_ids"] if i not in shown]
        if hidden:
            # citing a visible-but-capped-out event is still accepted
            target = hidden[0]
            pe = next(e for e in snap["events"] if e["id"] == target)
            if pe["actor_id"] != t["agent_id"]:
                intent = {"action": "like", "parent_event_id": target, "text": "", "stance": None,
                          "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}
                results = []
                for tt in prep["tasks"]:
                    ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": tt["task_id"]})
                    it = intent if tt["task_id"] == t["task_id"] else silent_intent()
                    results.append({"task_id": tt["task_id"], "context_id": ctx["context_id"],
                                    "status": "ok", "origin": "mock", "intent": it, "reason": None})
                sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
                self.assertIn(t["task_id"], sub["accepted_task_ids"])

    def test_pinned_exceeding_cap_keeps_all_pinned_events(self):
        """Contract: root/user_post/external are never dropped even if len(pinned) > max_visible_events."""
        w = ok("create_custom_world", cfg(n=6, rounds=6))
        user_ids = []
        for idx in range(3):
            inj = ok("inject_user_event", {
                "snapshot": w["snapshot"], "world_revision": w["world_revision"],
                "action_id": f"pin-{idx}", "text": f"插话事件 {idx}", "stance": "neutral",
                "reach": 6, "parent_event_id": None,
            })
            user_ids.append(inj["scheduled_event_id"])
            w = inj
        # Advance round 1 so all 3 user_posts are committed, plus add one comment (non-pinned).
        comment = {"action": "comment", "parent_event_id": "E00-root",
                   "text": "普通居民评论。", "stance": "neutral",
                   "stance_delta": 0, "trust_delta": 0, "evidence_ids": ["E00-root"]}
        w1, _, _ = run_hybrid_round(w, "r1", {"A001": comment})
        snap = w1["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w1["world_revision"],
                                    "action_id": "pin-check", "limit": 6})
        plan = prep["plan"]
        t = prep["tasks"][0]
        # 4 pinned events (root + 3 user_posts) + 1 comment = 5 visible; cap at 2 < len(pinned)=4
        capped = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"],
                                          "max_visible_events": 2})
        cap_ids = [e["id"] for e in capped["model_input"]["visible_events"]]
        self.assertEqual(capped["visible_event_total_n"], 5)
        self.assertEqual(len(capped["pinned_event_ids"]), 4)
        self.assertTrue(capped["visible_events_cap_exceeded_by_pinned"])
        self.assertEqual(capped["visible_events_included_n"], 4)
        self.assertGreater(capped["visible_events_included_n"], 2)
        self.assertTrue(capped["visible_events_truncated"])
        self.assertIn("E00-root", cap_ids)
        for uid in user_ids:
            self.assertIn(uid, cap_ids)
            self.assertIn(uid, capped["pinned_event_ids"])
        # non-pinned comment dropped; order stays chronological ascending
        comment_id = next(e["id"] for e in snap["events"] if e["kind"] == "comment")
        self.assertNotIn(comment_id, cap_ids)
        by_id = {e["id"]: e for e in snap["events"]}
        rounds = [by_id[i]["round"] for i in cap_ids]
        self.assertEqual(rounds, sorted(rounds))
        # full visible_event_ids and latest_event_id remain complete
        self.assertEqual(len(capped["visible_event_ids"]), 5)
        self.assertIn(comment_id, capped["visible_event_ids"])
        self.assertEqual(capped["latest_event_id"], capped["visible_event_ids"][-1])


class ReplyPolicyTests(unittest.TestCase):
    def test_reply_to_root_is_allowed_and_parent_is_root(self):
        w = ok("create_custom_world", cfg(n=6, rounds=4))
        intent = {"action": "reply", "parent_event_id": "E00-root", "text": "我直接回应主帖：支持，但要公开细则。",
                  "stance": "support", "stance_delta": 0, "trust_delta": 0, "evidence_ids": ["E00-root"]}
        w1, ctxs, prep = run_hybrid_round(w, "r1", {"A001": intent})
        ev = [e for e in w1["view"]["events"] if e["kind"] == "reply"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["parent_event_id"], "E00-root")
        self.assertEqual(ev[0]["target_id"], C.ROOT_ACTOR)
        self.assertEqual(ev[0]["actor_id"], "A001")
        self.assertEqual(w1["counts"]["mock"], 6)
        self.assertEqual(w1["counts"]["fallback"], 0)

    def test_comment_still_requires_root(self):
        w = ok("create_custom_world", cfg(n=6, rounds=4))
        w1, _, _ = run_hybrid_round(w, "r1", {"A002": {
            "action": "comment", "parent_event_id": "E00-root", "text": "评论主帖。",
            "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}})
        cid = next(e["id"] for e in w1["view"]["events"] if e["kind"] == "comment")
        # comment pointing at a non-root event is rejected -> fallback
        prep = ok("prepare_round", {"snapshot": w1["snapshot"], "world_revision": w1["world_revision"],
                                    "action_id": "r2", "limit": 6})
        plan = prep["plan"]
        results = []
        for t in prep["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": w1["snapshot"], "plan": plan, "task_id": t["task_id"]})
            if t["agent_id"] != "A002":
                it = {"action": "comment", "parent_event_id": cid, "text": "错误的评论目标",
                      "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}
            else:
                it = silent_intent()
            results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                            "origin": "mock", "intent": it, "reason": None})
        sub = ok("submit_action_intents", {"snapshot": w1["snapshot"], "plan": plan, "results": results})
        self.assertEqual(len(sub["fallbacks"]), 5)
        self.assertTrue(all(f["reason"] == "invalid_output" for f in sub["fallbacks"]))

    def test_reply_cannot_target_self_or_future(self):
        w = ok("create_custom_world", cfg(n=6, rounds=4))
        w1, _, _ = run_hybrid_round(w, "r1", {"A002": {
            "action": "comment", "parent_event_id": "E00-root", "text": "评论主帖。",
            "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}})
        cid = next(e["id"] for e in w1["view"]["events"] if e["kind"] == "comment")
        prep = ok("prepare_round", {"snapshot": w1["snapshot"], "world_revision": w1["world_revision"],
                                    "action_id": "r2", "limit": 6})
        plan = prep["plan"]
        results = []
        for t in prep["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": w1["snapshot"], "plan": plan, "task_id": t["task_id"]})
            if t["agent_id"] == "A002":
                it = {"action": "reply", "parent_event_id": cid, "text": "自己回复自己。",
                      "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}
            elif t["agent_id"] == "A003":
                it = {"action": "reply", "parent_event_id": "E02-RP-A004-001", "text": "回复本轮还不存在的未来事件。",
                      "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}
            else:
                it = silent_intent()
            results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                            "origin": "mock", "intent": it, "reason": None})
        sub = ok("submit_action_intents", {"snapshot": w1["snapshot"], "plan": plan, "results": results})
        fb = {f["task_id"]: f["reason"] for f in sub["fallbacks"]}
        self.assertEqual(len(fb), 2)
        self.assertTrue(all(v == "invalid_output" for v in fb.values()))


class LegacyPersonaBoundaryTests(unittest.TestCase):
    def test_missing_bank_is_no_resource_with_hint(self):
        old = os.environ.get("WFL_PERSONA_FILE")
        try:
            with tempfile.TemporaryDirectory() as d:
                os.environ["WFL_PERSONA_FILE"] = os.path.join(d, "missing.json")
                r = raw("create_custom_world", cfg(personas={"kind": "legacy"}))
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "NO_RESOURCE")
                self.assertTrue(r["error"]["retryable"])
                self.assertIn("legacy", r["error"]["message"])
                self.assertIn("synthetic", r["error"]["message"])
                # synthetic still works in the same environment
                r2 = raw("create_custom_world", cfg(personas={"kind": "synthetic"}))
                self.assertTrue(r2["ok"])
        finally:
            if old is None:
                os.environ.pop("WFL_PERSONA_FILE", None)
            else:
                os.environ["WFL_PERSONA_FILE"] = old

    def test_bank_without_stance_type_is_no_resource(self):
        old = os.environ.get("WFL_PERSONA_FILE")
        try:
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "bank.json")
                with open(p, "w", encoding="utf-8") as fh:
                    json.dump([{"persona_id": "X1", "demographics": {"age": 30}, "psychology": {}}], fh)
                os.environ["WFL_PERSONA_FILE"] = p
                r = raw("create_custom_world", cfg(personas={"kind": "legacy"}))
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "NO_RESOURCE")
                self.assertIn("stance_type", r["error"]["message"])
        finally:
            if old is None:
                os.environ.pop("WFL_PERSONA_FILE", None)
            else:
                os.environ["WFL_PERSONA_FILE"] = old

    def test_bank_corrupt_json_is_no_resource(self):
        old = os.environ.get("WFL_PERSONA_FILE")
        try:
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "bank.json")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write("{not json")
                os.environ["WFL_PERSONA_FILE"] = p
                r = raw("create_custom_world", cfg(personas={"kind": "legacy"}))
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "NO_RESOURCE")
                self.assertNotIn("Traceback", json.dumps(r, ensure_ascii=False))
        finally:
            if old is None:
                os.environ.pop("WFL_PERSONA_FILE", None)
            else:
                os.environ["WFL_PERSONA_FILE"] = old

    def test_small_bank_cycles_without_demographic_fields(self):
        old = os.environ.get("WFL_PERSONA_FILE")
        try:
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "bank.json")
                rows = [
                    {"persona_id": "X1", "demographics": {"age": 20, "occupation": "a", "location": "b"},
                     "psychology": {"stance_type": "政府支持者"}, "initial_trust": 9.0},
                    {"persona_id": "X2", "demographics": {"age": 50, "occupation": "c", "location": "d"},
                     "psychology": {"stance_type": "挑刺键盘侠"}, "initial_trust": 2.0},
                ]
                with open(p, "w", encoding="utf-8") as fh:
                    json.dump(rows, fh, ensure_ascii=False)
                os.environ["WFL_PERSONA_FILE"] = p
                r = raw("create_custom_world", cfg(personas={"kind": "legacy"}, n=8, rounds=1, mode="abm", llm_per_round=0))
                self.assertTrue(r["ok"], r)
                agents = r["data"]["snapshot"]["agents"]
                self.assertEqual(len(agents), 8)
                stances = [a["private_stance"] for a in agents]
                self.assertEqual(set(stances), {"support", "oppose"})
                for a in agents:
                    for bad in ("age", "occupation", "location"):
                        self.assertNotIn(bad, a)
                    # trust is an independent draw, not copied from the bank
                    self.assertTrue(0.0 <= a["trust"] <= 1.0)
        finally:
            if old is None:
                os.environ.pop("WFL_PERSONA_FILE", None)
            else:
                os.environ["WFL_PERSONA_FILE"] = old

    def test_personas_audit_op_unchanged_and_read_only(self):
        r = ok("personas", {"mode": "audit"})
        self.assertEqual(r["count"], 961)
        self.assertEqual(r["dirty_rows"], 41)


class CustomAbmPairedTests(unittest.TestCase):
    """Offline paired counterfactual / ablation on a custom abm world (same seed)."""

    def _abm(self, **kw):
        base = cfg(n=12, rounds=5, mode="abm", llm_per_round=0)
        base.update(kw)
        return ok("create_custom_world", base)

    def test_empty_fork_matches_parent(self):
        w = self._abm()
        s = w["snapshot"]
        f = ok("fork", {"snapshot": s, "branch_label": "A", "intervention": {"kind": "none"}})
        a, b = f["snapshot"], s
        for _ in range(4):
            a = ok("step", {"snapshot": a})["snapshot"]
            b = ok("step", {"snapshot": b})["snapshot"]
        self.assertEqual(a["history"], b["history"])
        self.assertEqual([e["id"] for e in a["events"]], [e["id"] for e in b["events"]])

    def test_paired_post_branch_differs_only_after_injection(self):
        w = self._abm()
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        a = ok("fork", {"snapshot": s, "branch_label": "A", "intervention": {"kind": "none"}})["snapshot"]
        b = ok("fork", {"snapshot": s, "branch_label": "B", "intervention": {
            "kind": "post", "text": "请公开收费明细", "stance": "neutral", "reach": 12}})["snapshot"]
        # pre-injection round is identical
        a2 = ok("step", {"snapshot": a})["snapshot"]
        b2 = ok("step", {"snapshot": b})["snapshot"]
        self.assertEqual(a2["history"][-1], b2["history"][-1])
        # injection visible only in B
        self.assertTrue(any(e["kind"] == "user_post" for e in b2["events"]))
        self.assertFalse(any(e["kind"] == "user_post" for e in a2["events"]))
        # both branches advance independently and deterministically
        a3 = ok("step", {"snapshot": a2})["snapshot"]
        b3 = ok("step", {"snapshot": b2})["snapshot"]
        self.assertEqual(a3["history"][-1]["round"], 3)
        self.assertEqual(b3["history"][-1]["round"], 3)

    def test_ablation_no_spiral_pressure_vs_pressure(self):
        """Director ablation on a custom abm world: pressure 0 vs 2 (same seed, same topic)."""
        w0 = self._abm(director={"kind": "spiral", "params": {"pressure": 0.0, "feedback": True, "cooldown": 0}})
        w2 = self._abm(director={"kind": "spiral", "params": {"pressure": 2.0, "feedback": True, "cooldown": 0}})
        s0, s2 = w0["snapshot"], w2["snapshot"]
        for _ in range(4):
            s0 = ok("step", {"snapshot": s0})["snapshot"]
            s2 = ok("step", {"snapshot": s2})["snapshot"]
        # pressure 0: every rule probability equals base (0.30)
        for d in s0["decisions"]:
            self.assertAlmostEqual(d["probability"], 0.30, places=9)
        # pressure 2: probabilities vary with perceived climate
        probs = {round(d["probability"], 6) for d in s2["decisions"]}
        self.assertGreater(len(probs), 1)
        # both deterministic and independent of the director choice in random stream
        w0b = self._abm(director={"kind": "spiral", "params": {"pressure": 0.0, "feedback": True, "cooldown": 0}})
        s0b = w0b["snapshot"]
        for _ in range(4):
            s0b = ok("step", {"snapshot": s0b})["snapshot"]
        self.assertEqual(s0["history"], s0b["history"])
        self.assertEqual([e["id"] for e in s0["events"]], [e["id"] for e in s0b["events"]])

    def test_stance_bearing_user_post_moves_q_and_probability_while_neutral_does_not(self):
        """user_post with support/oppose enters _JUDGEABLE_KINDS and shifts q/p; neutral does not."""
        self.assertIn("user_post", C._JUDGEABLE_KINDS)
        director = {"kind": "spiral", "params": {"pressure": 2.0, "feedback": True, "cooldown": 0}}
        base_none = self._abm(director=director)
        base_neutral = self._abm(director=director)
        base_oppose = self._abm(director=director)
        base_support = self._abm(director=director)

        inj_neutral = ok("inject_user_event", {
            "snapshot": base_neutral["snapshot"], "world_revision": base_neutral["world_revision"],
            "action_id": "u-neu", "text": "请公开停车收费方案细则。", "stance": "neutral",
            "reach": 12, "parent_event_id": None,
        })
        inj_oppose = ok("inject_user_event", {
            "snapshot": base_oppose["snapshot"], "world_revision": base_oppose["world_revision"],
            "action_id": "u-opp", "text": "反对在居民区周边实行收费。", "stance": "oppose",
            "reach": 12, "parent_event_id": None,
        })
        inj_support = ok("inject_user_event", {
            "snapshot": base_support["snapshot"], "world_revision": base_support["world_revision"],
            "action_id": "u-sup", "text": "支持规范停车并保障夜间优惠。", "stance": "support",
            "reach": 12, "parent_event_id": None,
        })

        s_none = ok("step", {"snapshot": base_none["snapshot"]})["snapshot"]
        s_neu = ok("step", {"snapshot": inj_neutral["snapshot"]})["snapshot"]
        s_opp = ok("step", {"snapshot": inj_oppose["snapshot"]})["snapshot"]
        s_sup = ok("step", {"snapshot": inj_support["snapshot"]})["snapshot"]

        p_none = {d["agent_id"]: d["probability"] for d in s_none["decisions"]}
        p_neu = {d["agent_id"]: d["probability"] for d in s_neu["decisions"]}
        p_opp = {d["agent_id"]: d["probability"] for d in s_opp["decisions"]}
        p_sup = {d["agent_id"]: d["probability"] for d in s_sup["decisions"]}

        # Neutral user_post is not judgeable: every agent keeps q=0.5 and identical speaking probability.
        for aid in p_none:
            self.assertAlmostEqual(p_none[aid], 0.30, places=9)
            self.assertAlmostEqual(p_neu[aid], p_none[aid], places=9)

        # Oppose/support user_post shifts perceived climate q and speaking probability by private stance.
        opp_ev = [e for e in s_opp["events"] if e["kind"] == "user_post"]
        sup_ev = [e for e in s_sup["events"] if e["kind"] == "user_post"]
        neu_ev = [e for e in s_neu["events"] if e["kind"] == "user_post"]
        self.assertEqual(len(opp_ev), 1)
        self.assertEqual(len(sup_ev), 1)
        self.assertEqual(len(neu_ev), 1)
        for a in s_opp["agents"]:
            aid = a["id"]
            st = a["private_stance"]
            self.assertAlmostEqual(C._q_value(a, neu_ev), 0.5, places=9)
            if st == "oppose":
                self.assertAlmostEqual(C._q_value(a, opp_ev), 2.0 / 3.0, places=9)
                self.assertAlmostEqual(C._q_value(a, sup_ev), 1.0 / 3.0, places=9)
                self.assertGreater(p_opp[aid], p_none[aid])
                self.assertLess(p_sup[aid], p_none[aid])
            elif st == "support":
                self.assertAlmostEqual(C._q_value(a, opp_ev), 1.0 / 3.0, places=9)
                self.assertAlmostEqual(C._q_value(a, sup_ev), 2.0 / 3.0, places=9)
                self.assertLess(p_opp[aid], p_none[aid])
                self.assertGreater(p_sup[aid], p_none[aid])
            else:
                self.assertAlmostEqual(C._q_value(a, opp_ev), 0.5, places=9)
                self.assertAlmostEqual(C._q_value(a, sup_ev), 0.5, places=9)
                self.assertAlmostEqual(p_opp[aid], p_none[aid], places=9)
                self.assertAlmostEqual(p_sup[aid], p_none[aid], places=9)


if __name__ == "__main__":
    unittest.main()
