"""sandbox.v1 extension tests: custom worlds, hybrid intent loop, agency,
user injection, conversation tree, agent memory and custom-world tools."""
from __future__ import annotations

import copy
import json
import unittest

from conftest import call, ok

from wfl_engine import custom as C
from wfl_engine import custom_tools
from wfl_engine.api import dispatch


def req(op, payload, rid="t"):
    return {"protocol": "WFL/1.0", "request_id": rid, "op": op, "payload": payload}


def raw(op, payload):
    return dispatch(req(op, payload))


def cfg(**kw):
    base = dict(
        topic="本市拟对部分公共停车场收费，夜间向居民优惠。",
        proposition="本市应实行所述停车收费方案",
        region="虚构市", event_type="公共服务", as_of="2025-08-01",
        seed=42, n=6, rounds=4, mode="hybrid", llm_per_round=6,
        network={"kind": "random", "degree": 5},
        personas={"kind": "synthetic"},
        director={"kind": "natural", "params": {}},
        sources=[],
    )
    base.update(kw)
    return base


def custom_abm(n=8, rounds=4, **kw):
    return ok("create_custom_world", cfg(n=n, rounds=rounds, mode="abm", llm_per_round=0, **kw))


def silent_intent():
    return {"action": "silent", "parent_event_id": None, "text": "", "stance": None,
            "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}


class CustomWorldTests(unittest.TestCase):
    def test_health_declares_sandbox_v1(self):
        h = ok("health", {})
        ext = h["extensions"]["sandbox.v1"]
        self.assertEqual(set(ext["modes"]), {"abm", "hybrid", "agency"})
        self.assertEqual(set(ext["directors"]), {"natural", "spiral"})
        self.assertEqual(set(ext["actions"]), {"silent", "comment", "reply", "like", "repost", "quote"})
        self.assertEqual(ext["max_agents"], 300)
        self.assertEqual(ext["max_rounds"], 30)
        self.assertEqual(ext["max_llm_per_round"], 12)
        self.assertEqual(ext["max_sources"], 5)
        for op in ("create_custom_world", "prepare_round", "get_agent_context", "submit_action_intents",
                   "commit_round", "inject_user_event", "get_conversation_tree", "get_agent_memory"):
            self.assertIn(op, h["capabilities"])
        for op in ("health", "create", "step", "survey", "reveal", "interview", "fork",
                   "trace", "scan", "retrieve", "memory", "personas"):
            self.assertIn(op, h["capabilities"])

    def test_root_post_is_the_topic_with_no_campus_residue(self):
        topics = [
            "本市拟对部分公共停车场收费，夜间向居民优惠。",
            "社区图书馆拟延长周末开放时间，并增设自习区。",
        ]
        for t in topics:
            w = ok("create_custom_world", cfg(topic=t, proposition="我支持这项安排"))
            v = w["view"]
            self.assertEqual(w["scenario"], "custom")
            self.assertEqual(v["round"], 0)
            roots = [e for e in v["events"] if e["kind"] == "root"]
            self.assertEqual(len(roots), 1)
            self.assertEqual(roots[0]["text"], t)
            self.assertEqual(roots[0]["actor_id"], C.ROOT_ACTOR)
            blob = json.dumps(w["view"], ensure_ascii=False)
            for bad in ("门禁", "校园", "学生"):
                self.assertNotIn(bad, blob)
            # no campus-style fixed majority fields in a custom world
            self.assertNotIn("support_n_fixed", w["snapshot"])
            self.assertEqual(w["view"]["metrics"]["speaker_n"], 0)
            self.assertEqual(w["effective_config"]["topic"], t)
            self.assertEqual(len(v["nodes"]), 6)
            self.assertEqual(v["metrics"]["comment_n"], 0)
            self.assertIsNone(v["metrics"]["public_support_rate"])

    def test_abm_steps_and_determinism(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=10, rounds=4))
        s = w["snapshot"]
        a = ok("step", {"snapshot": s})
        b = ok("step", {"snapshot": s})
        self.assertEqual(a, b)
        self.assertEqual(a["view"]["round"], 1)
        self.assertIn("world_revision", a)
        self.assertNotEqual(a["world_revision"], w["world_revision"])
        for e in a["view"]["events"]:
            self.assertEqual(e["round"], 1)
            self.assertIn(e["kind"], ("comment", "reply", "quote", "like", "repost"))
            self.assertIn(e["origin"], ("rule", "deepseek", "mock", "user"))
            self.assertIsInstance(e["evidence_ids"], list)
        m = a["view"]["metrics"]
        for k in ("population_n", "speaker_n", "support_speaker_n", "public_support_rate",
                  "comment_n", "reply_n", "like_n", "repost_n", "quote_n"):
            self.assertIn(k, m)
        self.assertEqual(m["population_n"], 10)

    def test_no_proposition_nulls_support_fields(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, proposition=None, n=10, rounds=2))
        s = w["snapshot"]
        s = ok("step", {"snapshot": s})["snapshot"]
        m = C.round_metrics(s)
        self.assertIsNone(m["support_speaker_n"])
        self.assertIsNone(m["public_support_rate"])
        self.assertGreater(m["speaker_n"] + m["comment_n"], 0) if m["speaker_n"] else None
        for d in s["decisions"]:
            self.assertIsNone(d.get("stance"))
        # surveys asking for a support rate must be refused, not guessed
        r = raw("survey", {"snapshot": s, "design": {"method": "srs", "n": 5, "seed": 1}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "UNSUPPORTED")
        # public observation remains available, with null support fields
        pub = ok("survey", {"snapshot": s, "design": {"method": "public", "n": None}})["result"]
        self.assertIsNone(pub["support_n"])
        self.assertIsNone(pub["support_rate"])
        self.assertGreaterEqual(pub["valid_n"], 0)
        rev = ok("reveal", {"snapshot": s, "designs": [{"method": "public", "n": None}]})
        self.assertIsNone(rev["truth"]["support_rate"])
        self.assertIsNone(rev["audits"][0]["total_pp"])

    def test_config_validation(self):
        self.assertEqual(raw("create_custom_world", cfg(topic=""))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("create_custom_world", cfg(n=1))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(n=301))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(rounds=0))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(rounds=31))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(mode="abm", llm_per_round=2))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("create_custom_world", cfg(llm_per_round=7))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(mode="magic"))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("create_custom_world", cfg(network={"kind": "scale_free", "degree": 3}))["error"]["code"], "UNSUPPORTED")
        self.assertEqual(raw("create_custom_world", cfg(director={"kind": "natural", "params": {"pressure": 1}}))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("create_custom_world", cfg(director={"kind": "spiral", "params": {"pressure": 9}}))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(director={"kind": "quantum"}))["error"]["code"], "UNSUPPORTED")
        self.assertEqual(raw("create_custom_world", cfg(personas={"kind": "aliens"}))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("create_custom_world", cfg(sources=[{"id": "s1", "text": "x", "date": "2025-09-01"}]))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("create_custom_world", cfg(sources=[{"id": "s1", "text": "x", "date": "bad"}]))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("create_custom_world", cfg(sources=[{"id": f"s{i}", "text": "x", "date": "2025-01-01"} for i in range(6)]))["error"]["code"], "OUT_OF_RANGE")

    def test_sources_frozen_and_visible(self):
        src = [{"id": "src-1", "text": "某市停车收费听证会纪要节选。", "account": "某市发布",
                "date": "2024-05-01", "url": "https://example.org/a", "source": "weibo_memory:keyword"}]
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, sources=src, n=6, rounds=2))
        eff = w["effective_config"]["sources"][0]
        self.assertEqual(eff["id"], "src-1")
        self.assertEqual(eff["date"], "2024-05-01")
        self.assertEqual(eff["url"], "https://example.org/a")
        self.assertEqual(eff["text"], "某市停车收费听证会纪要节选。")
        s = w["snapshot"]
        tree = ok("get_conversation_tree", {"snapshot": s, "root_event_id": None, "through_round": 0})
        self.assertEqual(len(tree["events"]), 1)
        self.assertNotIn("某市停车收费听证会纪要节选", json.dumps(tree, ensure_ascii=False))

    def test_spiral_director_restricts(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=10, rounds=3,
                                          director={"kind": "spiral", "params": {"pressure": 2.0, "feedback": True, "cooldown": 1}}))
        self.assertEqual(w["effective_config"]["director"]["kind"], "spiral")
        s = w["snapshot"]
        r1 = ok("step", {"snapshot": s})
        r2 = ok("step", {"snapshot": r1["snapshot"]})
        speakers1 = {d["agent_id"] for d in r1["snapshot"]["decisions"] if d["action"] in ("comment", "reply", "quote")}
        for d in r2["snapshot"]["decisions"]:
            if d["round"] == 2 and d["agent_id"] in speakers1:
                self.assertNotIn(d["action"], ("comment", "reply", "quote"))

    def test_legacy_personas_init_without_demographic_inference(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=12, rounds=1,
                                          personas={"kind": "legacy"}))
        for a in w["snapshot"]["agents"]:
            self.assertNotIn("occupation", a)
            self.assertNotIn("age", a)
            self.assertNotIn("location", a)
            self.assertIn(a["private_stance"], ("support", "oppose", "neutral"))
            self.assertTrue(0.0 <= a["trust"] <= 1.0)


class HybridLoopTests(unittest.TestCase):
    def _create(self, n=6, rounds=4, mode="hybrid"):
        return ok("create_custom_world", cfg(n=n, rounds=rounds, mode=mode, llm_per_round=n))

    def test_prepare_context_submit_commit(self):
        w = self._create()
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"],
                                    "action_id": "a1", "limit": 6})
        self.assertEqual(prep["round"], 1)
        self.assertEqual(prep["base_revision"], w["world_revision"])
        self.assertEqual(len(prep["tasks"]), 6)
        self.assertEqual(prep["rule_agent_n"], 0)
        plan = prep["plan"]
        results = []
        for t in prep["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
            self.assertEqual(ctx["agent_id"], t["agent_id"])
            self.assertIn("silent", ctx["allowed_actions"])
            mi = ctx["model_input"]
            self.assertEqual(set(mi), {"topic", "proposition", "role_brief", "own_state_brief",
                                       "visible_events", "memories", "sources", "allowed_actions"})
            self.assertEqual(mi["topic"], w["effective_config"]["topic"])
            self.assertEqual([e["id"] for e in mi["visible_events"]], ["E00-root"])
            results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                            "origin": "mock", "intent": silent_intent(), "reason": None})
        sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
        self.assertEqual(len(sub["accepted_task_ids"]), 6)
        self.assertEqual(sub["fallbacks"], [])
        w2 = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "a1"})
        self.assertEqual(w2["view"]["round"], 1)
        self.assertEqual(w2["counts"], {"deepseek": 0, "mock": 6, "rule": 0, "fallback": 0})
        self.assertEqual(len(w2["outcomes"]), 6)
        self.assertTrue(all(o["action"] == "silent" and o["event_id"] is None for o in w2["outcomes"]))
        # replay is byte-identical
        again = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "a1"})
        self.assertEqual(again, w2)

    def test_hybrid_does_not_allow_plain_step(self):
        w = self._create()
        r = raw("step", {"snapshot": w["snapshot"]})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "UNSUPPORTED")
        r2 = raw("prepare_round", {"snapshot": w["snapshot"], "world_revision": w["world_revision"],
                                   "action_id": "a", "limit": 1})
        self.assertTrue(r2["ok"])

    def test_two_round_reply_chain_with_mock(self):
        """Common behaviour example: round 1 one comment; round 2 another agent replies to it."""
        w = self._create(n=6, rounds=4)
        snap = w["snapshot"]
        # ---- round 1: all silent except the first task -> comment on root
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "r1", "limit": 6})
        plan = prep["plan"]
        tasks = prep["tasks"]
        ctxs = {t["task_id"]: ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]}) for t in tasks}
        first_tid = tasks[0]["task_id"]
        comment_text = "收费后夜间优惠怎么申请？"
        results = []
        for t in tasks:
            c = ctxs[t["task_id"]]
            if t["task_id"] == first_tid:
                intent = {"action": "comment", "parent_event_id": "E00-root", "text": comment_text,
                          "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": ["E00-root"]}
            else:
                intent = silent_intent()
            results.append({"task_id": t["task_id"], "context_id": c["context_id"], "status": "ok",
                            "origin": "mock", "intent": intent, "reason": None})
        sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
        w1 = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "r1"})
        ev1 = [e for e in w1["view"]["events"] if e["kind"] == "comment"]
        self.assertEqual(len(ev1), 1)
        comment_ev = ev1[0]
        commenter = comment_ev["actor_id"]
        self.assertEqual(comment_ev["parent_event_id"], "E00-root")
        self.assertEqual(comment_ev["origin"], "mock")
        self.assertEqual(comment_ev["text"], comment_text)
        # ---- round 2: a different agent who can see the comment replies to it
        snap2 = w1["snapshot"]
        prep2 = ok("prepare_round", {"snapshot": snap2, "world_revision": w1["world_revision"], "action_id": "r2", "limit": 6})
        plan2 = prep2["plan"]
        # find a task whose visible events include the comment
        chosen = None
        for t in prep2["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": snap2, "plan": plan2, "task_id": t["task_id"]})
            if t["agent_id"] != commenter and comment_ev["id"] in ctx["visible_event_ids"]:
                chosen = (t, ctx)
                break
        self.assertIsNotNone(chosen, "some other agent must be able to see the round-1 comment")
        t2, ctx2 = chosen
        # model_input must carry the comment text (semantic content enters context)
        self.assertIn(comment_text, [e["text"] for e in ctx2["model_input"]["visible_events"]])
        reply_text = "如果夜间有优惠，轮班居民怎么申请？"
        results2 = []
        for t in prep2["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": snap2, "plan": plan2, "task_id": t["task_id"]})
            if t["task_id"] == t2["task_id"]:
                intent = {"action": "reply", "parent_event_id": comment_ev["id"], "text": reply_text,
                          "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": [comment_ev["id"]]}
            else:
                intent = silent_intent()
            results2.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                             "origin": "mock", "intent": intent, "reason": None})
        sub2 = ok("submit_action_intents", {"snapshot": snap2, "plan": plan2, "results": results2})
        w2 = ok("commit_round", {"snapshot": snap2, "plan": plan2, "batch": sub2["batch"], "action_id": "r2"})
        reps = [e for e in w2["view"]["events"] if e["kind"] == "reply"]
        self.assertEqual(len(reps), 1)
        rep = reps[0]
        self.assertEqual(rep["parent_event_id"], comment_ev["id"])
        self.assertEqual(rep["target_id"], commenter)
        self.assertEqual(rep["actor_id"], t2["agent_id"])
        self.assertEqual(rep["text"], reply_text)
        self.assertEqual(rep["evidence_ids"], [comment_ev["id"]])
        # ---- tree: parent before child
        tree = ok("get_conversation_tree", {"snapshot": w2["snapshot"], "root_event_id": None, "through_round": 2})
        ids = [e["id"] for e in tree["events"]]
        self.assertLess(ids.index(comment_ev["id"]), ids.index(rep["id"]))
        # subtree from the comment contains the reply but not unrelated events
        sub_tree = ok("get_conversation_tree", {"snapshot": w2["snapshot"], "root_event_id": comment_ev["id"], "through_round": 2})
        sub_ids = [e["id"] for e in sub_tree["events"]]
        self.assertIn(rep["id"], sub_ids)
        self.assertIn(comment_ev["id"], sub_ids)
        # ---- memory: the replier remembers seeing the comment
        mem = ok("get_agent_memory", {"snapshot": w2["snapshot"], "agent_id": t2["agent_id"], "through_round": 2, "k": 20})
        mem_ids = [it["event_id"] for it in mem["items"]]
        self.assertIn(comment_ev["id"], mem_ids)
        for it in mem["items"]:
            self.assertEqual(set(it), {"event_id", "round", "text", "score", "kind"})
        # ---- round 3: the original commenter is re-activated (cross-round repeat allowed)
        snap3 = w2["snapshot"]
        prep3 = ok("prepare_round", {"snapshot": snap3, "world_revision": w2["world_revision"], "action_id": "r3", "limit": 6})
        plan3 = prep3["plan"]
        ctx3 = ok("get_agent_context", {"snapshot": snap3, "plan": plan3, "task_id": next(t["task_id"] for t in prep3["tasks"] if t["agent_id"] == commenter)})
        self.assertIn(rep["text"], [e["text"] for e in ctx3["model_input"]["visible_events"]])
        results3 = []
        for t in prep3["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": snap3, "plan": plan3, "task_id": t["task_id"]})
            if t["agent_id"] == commenter:
                intent = {"action": "reply", "parent_event_id": rep["id"], "text": "明白了，谢谢解释。",
                          "stance": "neutral", "stance_delta": 0, "trust_delta": 0.05, "evidence_ids": [rep["id"]]}
            else:
                intent = silent_intent()
            results3.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                             "origin": "mock", "intent": intent, "reason": None})
        sub3 = ok("submit_action_intents", {"snapshot": snap3, "plan": plan3, "results": results3})
        w3 = ok("commit_round", {"snapshot": snap3, "plan": plan3, "batch": sub3["batch"], "action_id": "r3"})
        rep3 = [e for e in w3["view"]["events"] if e["kind"] == "reply" and e["actor_id"] == commenter]
        self.assertEqual(len(rep3), 1)
        self.assertEqual(rep3[0]["parent_event_id"], rep["id"])

    def test_same_plan_different_intents_different_events(self):
        w = self._create()
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "a", "limit": 6})
        plan = prep["plan"]
        t0 = prep["tasks"][0]
        ctx0 = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t0["task_id"]})

        def run(action, text="", parent=None):
            results = []
            for t in prep["tasks"]:
                ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
                if t["task_id"] == t0["task_id"]:
                    intent = {"action": action, "parent_event_id": parent, "text": text, "stance": "neutral",
                              "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}
                else:
                    intent = silent_intent()
                results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                                "origin": "mock", "intent": intent, "reason": None})
            sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
            return ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "a"})

        silent_world = run("silent")
        comment_world = run("comment", "我支持收费，但需要公开明细。", "E00-root")
        self.assertEqual(len(silent_world["view"]["events"]), 0)
        self.assertEqual(len(comment_world["view"]["events"]), 1)
        self.assertEqual(comment_world["view"]["events"][0]["kind"], "comment")
        self.assertEqual(comment_world["counts"]["mock"], 6)

    def test_tampered_target_is_rejected_and_falls_back(self):
        w = self._create()
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "a", "limit": 6})
        plan = prep["plan"]
        results = []
        for i, t in enumerate(prep["tasks"]):
            ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
            if i == 0:
                # reply to a non-existent event
                intent = {"action": "reply", "parent_event_id": "E99-FAKE", "text": "回复不存在的事件",
                          "stance": "neutral", "stance_delta": 0, "trust_delta": 0, "evidence_ids": []}
            elif i == 1:
                # self-comment is allowed on root, but self-reply is not; use bad delta here
                intent = {"action": "comment", "parent_event_id": "E00-root", "text": "超范围的态度变化",
                          "stance": "support", "stance_delta": 0.5, "trust_delta": 0, "evidence_ids": []}
            elif i == 2:
                # fabricated evidence id
                intent = {"action": "comment", "parent_event_id": "E00-root", "text": "伪造引用",
                          "stance": "support", "stance_delta": 0, "trust_delta": 0, "evidence_ids": ["src-fake"]}
            else:
                intent = silent_intent()
            results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                            "origin": "mock", "intent": intent, "reason": None})
        sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
        self.assertEqual(len(sub["accepted_task_ids"]), 3)
        fb = {f["task_id"]: f["reason"] for f in sub["fallbacks"]}
        self.assertEqual(len(fb), 3)
        self.assertTrue(all(r == "invalid_output" for r in fb.values()))
        w1 = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "a"})
        self.assertEqual(w1["counts"]["fallback"], 3)
        self.assertEqual(w1["counts"]["mock"], 3)
        self.assertEqual(w1["counts"]["rule"], 3)
        self.assertEqual(sum(w1["counts"][k] for k in ("deepseek", "mock", "rule")), 6)

    def test_batch_level_rejections(self):
        w = self._create()
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "a", "limit": 6})
        plan = prep["plan"]
        ctxs = {t["task_id"]: ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]}) for t in prep["tasks"]}
        good = [{"task_id": t["task_id"], "context_id": ctxs[t["task_id"]]["context_id"], "status": "ok",
                 "origin": "mock", "intent": silent_intent(), "reason": None} for t in prep["tasks"]]
        # missing one
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": good[:-1]})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # duplicate
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": good + good[:1]})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # unknown task
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": good + [
            {"task_id": "T-UNKNOWN", "context_id": "C-X", "status": "ok", "origin": "mock", "intent": silent_intent(), "reason": None}]})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # foreign context id
        bad = copy.deepcopy(good)
        bad[0]["context_id"] = "C-other"
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": bad})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # fallback with reason not allowed
        bad = copy.deepcopy(good)
        bad[0] = {"task_id": bad[0]["task_id"], "context_id": None, "status": "fallback", "origin": "rule",
                  "intent": None, "reason": "because"}
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": bad})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # ok status with rule origin
        bad = copy.deepcopy(good)
        bad[0]["origin"] = "rule"
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": bad})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # valid fallback passes
        fb = copy.deepcopy(good)
        fb[0] = {"task_id": fb[0]["task_id"], "context_id": None, "status": "fallback", "origin": "rule",
                 "intent": None, "reason": "timeout"}
        r = raw("submit_action_intents", {"snapshot": snap, "plan": plan, "results": fb})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["fallbacks"], [{"task_id": fb[0]["task_id"], "reason": "timeout"}])

    def test_stale_plan_and_tamper(self):
        w = self._create()
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "a", "limit": 6})
        plan = prep["plan"]
        # wrong world_revision
        r = raw("prepare_round", {"snapshot": snap, "world_revision": "wr-bogus", "action_id": "b", "limit": 1})
        self.assertEqual(r["error"]["code"], "STALE_PLAN")
        # plan from a different snapshot
        w2 = ok("create_custom_world", cfg(seed=43, n=6, rounds=4))
        r = raw("get_agent_context", {"snapshot": w2["snapshot"], "plan": plan, "task_id": prep["tasks"][0]["task_id"]})
        self.assertEqual(r["error"]["code"], "STALE_PLAN")
        # tampered plan
        bad = copy.deepcopy(plan)
        bad["round"] = 99
        r = raw("get_agent_context", {"snapshot": snap, "plan": bad, "task_id": prep["tasks"][0]["task_id"]})
        self.assertEqual(r["error"]["code"], "STALE_PLAN")
        # plan is stale after an injection changes the revision
        inj = ok("inject_user_event", {"snapshot": snap, "world_revision": w["world_revision"],
                                       "action_id": "u1", "text": "请公开明细", "stance": "neutral",
                                       "reach": 6, "parent_event_id": None})
        r = raw("get_agent_context", {"snapshot": inj["snapshot"], "plan": plan, "task_id": prep["tasks"][0]["task_id"]})
        self.assertEqual(r["error"]["code"], "STALE_PLAN")
        # wrong task id -> INVALID_INTENT
        r = raw("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": "T-NOPE"})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")
        # limit outside 0..llm_per_round
        r = raw("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "c", "limit": 7})
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")

    def test_limit_zero_and_partial_degradation(self):
        w = ok("create_custom_world", cfg(n=6, rounds=3, mode="hybrid", llm_per_round=2))
        snap = w["snapshot"]
        p0 = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "z", "limit": 0})
        self.assertEqual(p0["tasks"], [])
        self.assertEqual(p0["rule_agent_n"], 6)
        sub = ok("submit_action_intents", {"snapshot": snap, "plan": p0["plan"], "results": []})
        self.assertEqual(sub["accepted_task_ids"], [])
        w1 = ok("commit_round", {"snapshot": snap, "plan": p0["plan"], "batch": sub["batch"], "action_id": "z"})
        self.assertEqual(w1["counts"], {"deepseek": 0, "mock": 0, "rule": 6, "fallback": 0})
        self.assertEqual(w1["outcomes"], [])
        # partial: 2 tasks, one ok one fallback
        p2 = ok("prepare_round", {"snapshot": w1["snapshot"], "world_revision": w1["world_revision"], "action_id": "y", "limit": 2})
        self.assertEqual(len(p2["tasks"]), 2)
        t_a, t_b = p2["tasks"]
        ca = ok("get_agent_context", {"snapshot": w1["snapshot"], "plan": p2["plan"], "task_id": t_a["task_id"]})
        cb = ok("get_agent_context", {"snapshot": w1["snapshot"], "plan": p2["plan"], "task_id": t_b["task_id"]})
        results = [
            {"task_id": t_a["task_id"], "context_id": ca["context_id"], "status": "ok", "origin": "deepseek",
             "intent": silent_intent(), "reason": None},
            {"task_id": t_b["task_id"], "context_id": cb["context_id"], "status": "fallback", "origin": "rule",
             "intent": None, "reason": "timeout"},
        ]
        sub = ok("submit_action_intents", {"snapshot": w1["snapshot"], "plan": p2["plan"], "results": results})
        w2 = ok("commit_round", {"snapshot": w1["snapshot"], "plan": p2["plan"], "batch": sub["batch"], "action_id": "y"})
        self.assertEqual(w2["counts"]["deepseek"], 1)
        self.assertEqual(w2["counts"]["fallback"], 1)
        self.assertEqual(w2["counts"]["rule"], 5)
        self.assertEqual(w2["counts"]["deepseek"] + w2["counts"]["mock"] + w2["counts"]["rule"], 6)
        self.assertEqual({o["origin"] for o in w2["outcomes"]}, {"deepseek", "rule"})

    def test_state_updates_bounded_and_auditable(self):
        w = self._create()
        snap = w["snapshot"]
        prep = ok("prepare_round", {"snapshot": snap, "world_revision": w["world_revision"], "action_id": "a", "limit": 6})
        plan = prep["plan"]
        t0 = prep["tasks"][0]
        ctx0 = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t0["task_id"]})
        agent0 = next(a for a in snap["agents"] if a["id"] == t0["agent_id"])
        # push stance toward support and trust up by the max allowed delta
        intent = {"action": "comment", "parent_event_id": "E00-root", "text": "我改主意了，支持。",
                  "stance": "support", "stance_delta": 0.1, "trust_delta": 0.1, "evidence_ids": []}
        results = []
        for t in prep["tasks"]:
            ctx = ok("get_agent_context", {"snapshot": snap, "plan": plan, "task_id": t["task_id"]})
            results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok", "origin": "mock",
                            "intent": intent if t["task_id"] == t0["task_id"] else silent_intent(), "reason": None})
        sub = ok("submit_action_intents", {"snapshot": snap, "plan": plan, "results": results})
        w1 = ok("commit_round", {"snapshot": snap, "plan": plan, "batch": sub["batch"], "action_id": "a"})
        after = next(a for a in w1["snapshot"]["agents"] if a["id"] == t0["agent_id"])
        self.assertGreaterEqual(after["trust"], agent0["trust"])
        self.assertLessEqual(after["trust"], 1.0)
        ups = w1["snapshot"].get("state_updates", [])
        self.assertEqual(len(ups), 1)
        self.assertEqual(ups[0]["agent_id"], t0["agent_id"])
        self.assertIn("old_stance", ups[0])
        self.assertIn("new_stance", ups[0])
        # hybrid damping: requested 0.1 applied as 0.05
        self.assertAlmostEqual(ups[0]["new_trust"] - ups[0]["old_trust"], 0.05, places=6)

    def test_agency_mode_and_fair_rotation(self):
        w = ok("create_custom_world", cfg(n=10, rounds=6, mode="agency", llm_per_round=3))
        snap = w["snapshot"]
        seen = set()
        cur = w
        for r in range(1, 5):
            prep = ok("prepare_round", {"snapshot": cur["snapshot"], "world_revision": cur["world_revision"],
                                        "action_id": f"ag-{r}", "limit": 3})
            self.assertEqual(len(prep["tasks"]), 3)
            ids = [t["agent_id"] for t in prep["tasks"]]
            seen.update(ids)
            results = []
            for t in prep["tasks"]:
                ctx = ok("get_agent_context", {"snapshot": cur["snapshot"], "plan": prep["plan"], "task_id": t["task_id"]})
                results.append({"task_id": t["task_id"], "context_id": ctx["context_id"], "status": "ok",
                                "origin": "mock", "intent": silent_intent(), "reason": None})
            sub = ok("submit_action_intents", {"snapshot": cur["snapshot"], "plan": prep["plan"], "results": results})
            cur = ok("commit_round", {"snapshot": cur["snapshot"], "plan": prep["plan"], "batch": sub["batch"], "action_id": f"ag-{r}"})
        # rotation should have reached more than the first `limit` agents
        self.assertGreater(len(seen), 3)


class UserInjectionTests(unittest.TestCase):
    def test_inject_then_step_applies_once(self):
        w = custom_abm(n=6, rounds=3)
        snap = w["snapshot"]
        inj = ok("inject_user_event", {"snapshot": snap, "world_revision": w["world_revision"],
                                       "action_id": "u-1", "text": "请公布收费标准", "stance": "neutral",
                                       "reach": 6, "parent_event_id": None})
        self.assertEqual(inj["view"]["round"], 0)
        self.assertEqual(inj["effective_round"], 1)
        self.assertNotEqual(inj["world_revision"], w["world_revision"])
        s1 = ok("step", {"snapshot": inj["snapshot"]})
        ups = [e for e in s1["view"]["events"] if e["kind"] == "user_post"]
        self.assertEqual(len(ups), 1)
        self.assertEqual(ups[0]["id"], inj["scheduled_event_id"])
        self.assertEqual(ups[0]["actor_id"], C.USER_ACTOR)
        self.assertEqual(ups[0]["text"], "请公布收费标准")
        tree = ok("get_conversation_tree", {"snapshot": s1["snapshot"], "root_event_id": None, "through_round": 1})
        self.assertEqual(sum(1 for e in tree["events"] if e["id"] == inj["scheduled_event_id"]), 1)
        s2 = ok("step", {"snapshot": s1["snapshot"]})
        tree2 = ok("get_conversation_tree", {"snapshot": s2["snapshot"], "root_event_id": None, "through_round": 2})
        self.assertEqual(sum(1 for e in tree2["events"] if e["id"] == inj["scheduled_event_id"]), 1)

    def test_user_post_does_not_count_in_population_speech(self):
        w = custom_abm(n=6, rounds=2)
        inj = ok("inject_user_event", {"snapshot": w["snapshot"], "world_revision": w["world_revision"],
                                       "action_id": "u-1", "text": "请公布收费标准", "stance": "neutral",
                                       "reach": 6, "parent_event_id": None})
        s1 = ok("step", {"snapshot": inj["snapshot"]})
        m = s1["view"]["metrics"]
        self.assertEqual(m["population_n"], 6)
        self.assertNotIn(C.USER_ACTOR, {e["actor_id"] for e in s1["view"]["events"] if e["kind"] in ("comment", "reply", "quote")})

    def test_injection_idempotent_and_conflict(self):
        w = custom_abm(n=6, rounds=3)
        payload = {"snapshot": w["snapshot"], "world_revision": w["world_revision"], "action_id": "u-1",
                   "text": "请公布收费标准", "stance": "neutral", "reach": 6, "parent_event_id": None}
        a = ok("inject_user_event", payload)
        b = ok("inject_user_event", payload)
        self.assertEqual(a["scheduled_event_id"], b["scheduled_event_id"])
        self.assertEqual(len(b["snapshot"]["scheduled"]), 1)
        # re-submitting the same action_id on the *updated* snapshot is idempotent
        same = ok("inject_user_event", {"snapshot": a["snapshot"], "world_revision": a["world_revision"],
                                        "action_id": "u-1", "text": "请公布收费标准", "stance": "neutral",
                                        "reach": 6, "parent_event_id": None})
        self.assertEqual(len(same["snapshot"]["scheduled"]), 1)
        self.assertTrue(same.get("duplicate"))
        # same action_id, different content -> CONFLICT
        r = raw("inject_user_event", {"snapshot": a["snapshot"], "world_revision": a["world_revision"],
                                      "action_id": "u-1", "text": "完全不同的话", "stance": "neutral",
                                      "reach": 6, "parent_event_id": None})
        self.assertEqual(r["error"]["code"], "CONFLICT")
        r = raw("inject_user_event", dict(payload, world_revision="wr-old"))
        self.assertEqual(r["error"]["code"], "STALE_PLAN")

    def test_inject_validation(self):
        w = custom_abm(n=6, rounds=3)
        base = {"snapshot": w["snapshot"], "world_revision": w["world_revision"], "action_id": "u-1",
                "text": "x", "stance": "neutral", "reach": 6, "parent_event_id": None}
        self.assertEqual(raw("inject_user_event", dict(base, reach=0))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("inject_user_event", dict(base, reach=7))["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(raw("inject_user_event", dict(base, stance="maybe"))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("inject_user_event", dict(base, text=""))["error"]["code"], "BAD_REQUEST")
        self.assertEqual(raw("inject_user_event", dict(base, parent_event_id="E-nope"))["error"]["code"], "INVALID_INTENT")


class TreeAndMemoryTests(unittest.TestCase):
    def test_tree_root_filter_and_bounds(self):
        w = custom_abm(n=8, rounds=4)
        s = w["snapshot"]
        for _ in range(3):
            s = ok("step", {"snapshot": s})["snapshot"]
        tree = ok("get_conversation_tree", {"snapshot": s, "root_event_id": None, "through_round": 3})
        self.assertEqual(tree["through_round"], 3)
        ids = [e["id"] for e in tree["events"]]
        self.assertEqual(ids[0], "E00-root")
        self.assertEqual(len(ids), len(set(ids)))
        # every parent comes before its child
        pos = {e["id"]: i for i, e in enumerate(tree["events"])}
        for e in tree["events"]:
            if e["parent_event_id"]:
                self.assertLess(pos[e["parent_event_id"]], pos[e["id"]])
        t1 = ok("get_conversation_tree", {"snapshot": s, "root_event_id": None, "through_round": 1})
        self.assertTrue(all(e["round"] <= 1 for e in t1["events"]))
        r = raw("get_conversation_tree", {"snapshot": s, "root_event_id": None, "through_round": 9})
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        r = raw("get_conversation_tree", {"snapshot": s, "root_event_id": "E-nope", "through_round": 1})
        self.assertEqual(r["error"]["code"], "INVALID_INTENT")

    def test_agent_memory_is_time_bounded(self):
        w = custom_abm(n=8, rounds=4)
        s = w["snapshot"]
        s2 = ok("step", {"snapshot": s})["snapshot"]
        m1 = ok("get_agent_memory", {"snapshot": s2, "agent_id": "A001", "through_round": 1, "k": 20})
        for it in m1["items"]:
            self.assertLessEqual(it["round"], 1)
        self.assertLessEqual(len(m1["items"]), 20)
        r = raw("get_agent_memory", {"snapshot": s2, "agent_id": "A001", "through_round": 2, "k": 3})
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        r = raw("get_agent_memory", {"snapshot": s2, "agent_id": "A001", "through_round": 1, "k": 0})
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        r = raw("get_agent_memory", {"snapshot": s2, "agent_id": "A999", "through_round": 1, "k": 3})
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        # hidden private stance must not leak through memory items
        self.assertNotIn("private_stance", json.dumps(m1, ensure_ascii=False))


class CustomToolsTests(unittest.TestCase):
    def test_survey_census_full_and_none(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=20, rounds=3))
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        census = ok("survey", {"snapshot": s, "design": {"method": "census", "n": None, "seed": 1,
                                                        "response": "full", "wording": "neutral", "anonymous": True}})["result"]
        self.assertEqual(census["invited_n"], 20)
        self.assertEqual(census["responded_n"], 20)
        self.assertEqual(census["valid_n"], 20)
        self.assertIsNotNone(census["support_rate"])
        none = ok("survey", {"snapshot": s, "design": {"method": "srs", "n": 10, "seed": 1,
                                                      "response": "none", "wording": "neutral", "anonymous": True}})["result"]
        self.assertIsNone(none["support_rate"])
        self.assertEqual(none["valid_n"], 0)

    def test_survey_public_matches_view_metrics(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=20, rounds=3))
        s = w["snapshot"]
        for _ in range(2):
            s = ok("step", {"snapshot": s})["snapshot"]
        pub = ok("survey", {"snapshot": s, "design": {"method": "public", "n": None}})["result"]
        v = C.make_view(s)
        self.assertEqual(pub["frame_n"], v["metrics"]["speaker_n"])
        self.assertEqual(pub["support_n"], v["metrics"]["support_speaker_n"])
        self.assertIsNone(pub["invited_n"])
        self.assertIsNone(pub["responded_n"])
        self.assertIsNone(pub["response_rate"])

    def test_survey_stratified_uses_class_group(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=30, rounds=2))
        s = w["snapshot"]
        for a in s["agents"]:
            self.assertIn(a["class_group"], ("一班", "二班", "三班"))
        r = ok("survey", {"snapshot": s, "design": {"method": "stratified", "n": 9, "seed": 5,
                                                    "response": "full", "wording": "neutral", "anonymous": True,
                                                    "strata_field": "class_group", "allocation": "proportional"}})["result"]
        self.assertEqual(len(r["strata_breakdown"]), 3)
        self.assertEqual(sum(x["invited_n"] for x in r["strata_breakdown"]), 9)
        bad = raw("survey", {"snapshot": s, "design": {"method": "stratified", "n": 9, "seed": 5,
                                                       "strata_field": "private_stance"}})
        self.assertEqual(bad["error"]["code"], "BAD_REQUEST")

    def test_reveal_audits_close(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=20, rounds=3))
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        designs = [
            {"method": "census", "n": None, "seed": 1, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "srs", "n": 10, "seed": 3, "response": "differential", "wording": "neutral", "anonymous": True},
            {"method": "active", "n": 100, "seed": 3, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "public", "n": None, "seed": 3, "response": "full", "wording": "neutral", "anonymous": True},
            {"method": "srs", "n": 10, "seed": 3, "response": "none", "wording": "neutral", "anonymous": True},
        ]
        r = ok("reveal", {"snapshot": s, "designs": designs})
        self.assertEqual(r["truth"]["n"], 20)
        self.assertEqual(len(r["audits"]), 5)
        for a in r["audits"]:
            parts = [a["coverage_pp"], a["sampling_pp"], a["nonresponse_pp"], a["reporting_pp"]]
            if all(p is not None for p in parts):
                self.assertAlmostEqual(sum(parts), a["total_pp"], places=4)
        self.assertEqual(r["audits"][0]["total_pp"], 0.0)
        self.assertIsNone(r["audits"][4]["total_pp"])

    def test_interview_and_memory_custom(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=10, rounds=3))
        s = w["snapshot"]
        s = ok("step", {"snapshot": s})["snapshot"]
        iv = ok("interview", {"snapshot": s, "agent_id": "A001", "question": "你看到了什么？", "history": []})
        self.assertEqual(iv["source"], "rule")
        blob = json.dumps(iv, ensure_ascii=False)
        self.assertNotIn("private_stance", blob)
        self.assertNotIn("门禁", blob)
        mem = ok("memory", {"snapshot": s, "agent_id": "A001", "mode": "report"})
        self.assertIn("baseline", mem)
        self.assertFalse(mem["reflection_without_trigger"]["generated"])
        # scale is not defined for custom worlds -> UNSUPPORTED, never guessed
        r = raw("interview", {"snapshot": s, "agent_id": "A001", "mode": "scale"})
        self.assertEqual(r["error"]["code"], "UNSUPPORTED")

    def test_fork_custom_none_and_post(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=10, rounds=4))
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        a = ok("fork", {"snapshot": s, "branch_label": "A", "intervention": {"kind": "none"}})
        b = ok("fork", {"snapshot": s, "branch_label": "B", "intervention": {"kind": "post", "text": "请公开夜间收费标准", "stance": "neutral", "reach": 5}})
        self.assertEqual(a["scenario"], "custom")
        self.assertEqual(a["view"]["round"], 1)
        self.assertEqual(a["intervention"], None)
        self.assertEqual(b["intervention"]["reach"], 5)
        self.assertEqual(len(b["snapshot"]["scheduled"]), 1)
        # empty-intervention fork matches parent in every subsequent structured result
        pa = a["snapshot"]
        pb = b["snapshot"]
        pc = s
        for _ in range(3):
            pa = ok("step", {"snapshot": pa})["snapshot"]
            pb = ok("step", {"snapshot": pb})["snapshot"]
            pc = ok("step", {"snapshot": pc})["snapshot"]
        self.assertEqual(pa["history"], pc["history"])
        self.assertEqual([e for e in pa["events"]], [e for e in pc["events"]])
        # B's post is injected once at round 2 and visible only to its 5 targets
        ext = [e for e in pb["events"] if e["kind"] == "user_post" and e["actor_id"] == "external_student"]
        self.assertEqual(len(ext), 1)
        self.assertEqual(ext[0]["round"], 2)
        self.assertEqual(len(ext[0]["targets"]), 5)

    def test_trace_custom_never_leaks_private(self):
        w = ok("create_custom_world", cfg(mode="abm", llm_per_round=0, n=10, rounds=3))
        s = ok("step", {"snapshot": w["snapshot"]})["snapshot"]
        t = ok("trace", {"snapshot": s, "agent_id": "A001", "round": 1})
        self.assertNotIn("private_stance", json.dumps(t, ensure_ascii=False))
        self.assertTrue(all(set(e) == {"id", "round", "actor_id", "kind", "text", "target_id",
                                       "parent_event_id", "stance", "origin", "evidence_ids"} for e in t["events"]))


if __name__ == "__main__":
    unittest.main()
