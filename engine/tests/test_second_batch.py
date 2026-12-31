"""Second-batch ops: trace, scan and retrieve."""
from __future__ import annotations

import json
import os
import tempfile
import unittest

from conftest import call, ok, steps

from wfl_engine import domain, retrieve, simulation
from wfl_engine.api import dispatch


class TraceTests(unittest.TestCase):
    def test_trace_visibility(self):
        s, _ = steps(ok("create", {"seed": 42, "n": 60, "rounds": 6})["snapshot"], 4)
        agent = next(a for a in s["agents"] if a["id"] == "A005")
        watch = set(agent["watch"])
        t = ok("trace", {"snapshot": s, "agent_id": "A005", "round": 4})
        self.assertEqual(t["round"], 4)
        for e in t["events"]:
            self.assertLessEqual(e["round"], 4)
            if e["kind"] == "speech":
                self.assertIn(e["actor_id"], watch | {"A005"})
        # every visible watched speech up to round 4 is present, and nothing else
        expected = sorted(
            e["id"] for e in s["events"]
            if e["round"] <= 4 and e["kind"] == "speech" and e["actor_id"] in watch | {"A005"}
        )
        self.assertEqual(sorted(e["id"] for e in t["events"]), expected)

    def test_trace_round_bounds(self):
        s, _ = steps(ok("create", {"n": 20, "rounds": 4})["snapshot"], 2)
        r = call("trace", {"snapshot": s, "agent_id": "A001", "round": 3})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        t = ok("trace", {"snapshot": s, "agent_id": "A001", "round": 0})
        self.assertEqual(t["events"], [])

    def test_trace_unknown_agent(self):
        s, _ = steps(ok("create", {"n": 20, "rounds": 4})["snapshot"], 1)
        r = call("trace", {"snapshot": s, "agent_id": "A999", "round": 1})
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")


class ScanTests(unittest.TestCase):
    def test_scan_full_grid_no_filtering(self):
        grid = [
            {"pressure": 0.0, "feedback": True, "cooldown": 0},
            {"pressure": 1.0, "feedback": True, "cooldown": 0},
            {"pressure": 2.0, "feedback": False, "cooldown": 0},
            {"pressure": 2.0, "feedback": True, "cooldown": 1},
        ]
        r = call("scan", {"scenario": "campus_gate", "seeds": [1, 2, 3, 4], "grid": grid,
                          "n": 20, "rounds": 4, "metric": "public_gap_pp", "band_pp": 5})
        self.assertTrue(r["ok"], r)
        rows = r["data"]["rows"]
        self.assertEqual(len(rows), 16)
        for i, row in enumerate(rows):
            self.assertEqual(set(row), {"params", "seed", "value_pp", "category", "reason"})
            canon = dict(grid[i // 4], base=0.35)
            self.assertEqual(row["params"], canon)
            self.assertEqual(row["params"]["pressure"], grid[i // 4]["pressure"])
            self.assertEqual(set(row["params"]), {"pressure", "feedback", "cooldown", "base"})
            self.assertEqual(row["seed"], [1, 2, 3, 4][i % 4])
            self.assertIn(row["category"], ("expected", "near_zero", "reverse", "undefined"))
            if row["category"] == "undefined":
                self.assertIsNone(row["value_pp"])
                self.assertTrue(row["reason"])
            else:
                self.assertIsInstance(row["value_pp"], float)
                if abs(row["value_pp"]) <= 5:
                    self.assertEqual(row["category"], "near_zero")
                elif row["value_pp"] > 0:
                    self.assertEqual(row["category"], "expected")
                else:
                    self.assertEqual(row["category"], "reverse")

    def test_scan_order_and_determinism(self):
        grid = [{"pressure": 0.0}, {"pressure": 2.0}]
        p = {"scenario": "campus_gate", "seeds": [5, 3], "grid": grid, "n": 12, "rounds": 3}
        a = ok("scan", p)
        b = ok("scan", p)
        self.assertEqual(a, b)
        self.assertEqual([(x["params"]["pressure"], x["seed"]) for x in a["rows"]],
                         [(0.0, 5), (0.0, 3), (2.0, 5), (2.0, 3)])

    def test_scan_batches_concatenate(self):
        grid = [{"pressure": 0.0}, {"pressure": 2.0}]
        full = ok("scan", {"seeds": [1, 2, 3], "grid": grid, "n": 10, "rounds": 3})
        part1 = ok("scan", {"seeds": [1, 2, 3], "grid": grid[:1], "n": 10, "rounds": 3})
        part2 = ok("scan", {"seeds": [1, 2, 3], "grid": grid[1:], "n": 10, "rounds": 3})
        self.assertEqual(full["rows"], part1["rows"] + part2["rows"])

    def test_scan_unknown_param_goes_to_warnings_not_params(self):
        r = call("scan", {"seeds": [1], "grid": [{"pressure": 1.0, "bogus": 3}], "n": 8, "rounds": 2})
        self.assertTrue(r["ok"])
        self.assertEqual(set(r["data"]["rows"][0]["params"]), {"pressure", "feedback", "cooldown", "base"})
        self.assertTrue(any("bogus" in w for w in r["warnings"]))

    def test_scan_bad_inputs(self):
        self.assertEqual(call("scan", {"seeds": [], "grid": [{}], "n": 5, "rounds": 2})["error"]["code"], "BAD_REQUEST")
        self.assertEqual(call("scan", {"seeds": [1], "grid": [], "n": 5, "rounds": 2})["error"]["code"], "BAD_REQUEST")
        self.assertEqual(call("scan", {"seeds": [1], "grid": [{"pressure": -1}], "n": 5, "rounds": 2})["error"]["code"], "OUT_OF_RANGE")

    def test_scan_pressure_zero_gap_is_pure_sampling_noise(self):
        r = ok("scan", {"seeds": [1, 2], "grid": [{"pressure": 0.0}], "n": 20, "rounds": 4})
        # With pressure=0 every agent speaks with p=base independently of its
        # neighbours, yet the *public* support rate of the (few) speakers is a
        # finite-sample draw, so the gap is sampling noise around zero -- not
        # exactly zero.  What must hold is that q never moved a probability.
        self.assertTrue(all(row["value_pp"] is not None for row in r["rows"]))
        for row in r["rows"]:
            self.assertLess(abs(row["value_pp"]), 30.0)
        s, _ = steps(ok("create", {"n": 20, "rounds": 4, "params": {"pressure": 0.0}})["snapshot"], 4)
        for d in s["decisions"]:
            self.assertAlmostEqual(d["probability"], 0.35, places=12)


class RetrieveTests(unittest.TestCase):
    def test_bad_arguments(self):
        self.assertEqual(call("retrieve", {"query": "", "k": 3})["error"]["code"], "BAD_REQUEST")
        self.assertEqual(call("retrieve", {"query": "x", "k": 0})["error"]["code"], "OUT_OF_RANGE")
        self.assertEqual(call("retrieve", {"query": "x", "k": 3, "as_of": "2024/01/01"})["error"]["code"], "BAD_REQUEST")
        self.assertEqual(call("retrieve", {"query": "x", "k": 3, "backend": "magic"})["error"]["code"], "BAD_REQUEST")

    def test_missing_resource_is_no_resource(self):
        old = os.environ.get("WFL_CORPUS_DIR")
        try:
            with tempfile.TemporaryDirectory() as d:
                os.environ["WFL_CORPUS_DIR"] = d
                r = call("retrieve", {"query": "校园安全", "k": 2})
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "NO_RESOURCE")
                self.assertTrue(r["error"]["retryable"])
        finally:
            if old is None:
                os.environ.pop("WFL_CORPUS_DIR", None)
            else:
                os.environ["WFL_CORPUS_DIR"] = old

    def test_health_reports_resource_status_without_loading(self):
        r = ok("health", {})
        self.assertIn("resources", r)
        self.assertIn("retrieval", r["resources"])

    def test_validate_function_accepts_and_rejects(self):
        q, k, cutoff, backend = retrieve._validate("校园安全", 3, "2024-01-01", None)
        # default is now "auto": resolved at run time to faiss or keyword
        self.assertEqual((q, k, cutoff, backend), ("校园安全", 3, "2024-01-01", "auto"))
        q, k, cutoff, backend = retrieve._validate(
            "校园安全", 3, "2024-01-01", None, {"backend": "keyword"})
        self.assertEqual(backend, "keyword")
        # payload.backend wins over filters.backend
        q, k, cutoff, backend = retrieve._validate(
            "校园安全", 3, "2024-01-01", "keyword", {"backend": "faiss"})
        self.assertEqual(backend, "keyword")

    def test_backend_inside_filters_is_accepted(self):
        # unknown backend inside filters is a clean BAD_REQUEST, not NO_RESOURCE
        r = call("retrieve", {"query": "校园安全", "k": 2, "filters": {"backend": "magic"}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "BAD_REQUEST")

    def test_filters_backend_control_key_is_not_a_predicate(self):
        # With no corpus dir, explicit keyword still reports NO_RESOURCE on the
        # metadata (not on faiss), and never complains about 'backend' as filter.
        old = os.environ.get("WFL_CORPUS_DIR")
        try:
            with tempfile.TemporaryDirectory() as d:
                os.environ["WFL_CORPUS_DIR"] = d
                r = call("retrieve", {"query": "校园安全", "k": 2, "filters": {"backend": "keyword"}})
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "NO_RESOURCE")
                self.assertNotIn("faiss", r["error"]["message"])
        finally:
            if old is None:
                os.environ.pop("WFL_CORPUS_DIR", None)
            else:
                os.environ["WFL_CORPUS_DIR"] = old


@unittest.skipUnless(
    os.environ.get("WFL_RUN_RAG_TESTS") == "1",
    "set WFL_RUN_RAG_TESTS=1 with an interpreter that has pandas+faiss+"
    "sentence-transformers and the local corpus to run the live retrieval test",
)
class LiveRetrieveTests(unittest.TestCase):
    """Real-corpus test (opt-in; heavy, ~15-40 s cold start, CPU only, offline)."""

    def test_live_retrieve_with_as_of(self):
        r = ok("retrieve", {"query": "校园消防安全教育", "k": 3, "as_of": "2024-12-31", "filters": {}})
        items = r["items"]
        self.assertGreater(len(items), 0)
        for it in items:
            for key in ("id", "text", "account", "date", "url", "score", "source"):
                self.assertIn(key, it)
            self.assertLessEqual(it["date"], "2024-12-31")
        early = ok("retrieve", {"query": "校园消防安全教育", "k": 3, "as_of": "2019-01-01", "filters": {}})
        for it in early["items"]:
            self.assertLessEqual(it["date"], "2019-01-01")


if __name__ == "__main__":
    unittest.main()
