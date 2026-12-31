"""WFL/1.0 envelope, error codes and snapshot safety."""
from __future__ import annotations

import hashlib
import json
import sys
import unittest

from conftest import call, create, ok, req, steps

from wfl_engine.api import CAPABILITIES, dispatch
from wfl_engine.domain import WflError, validate_snapshot


class EnvelopeTests(unittest.TestCase):
    def test_health_shape(self):
        r = call("health", {}, rid="h-1")
        self.assertEqual(r["protocol"], "WFL/1.0")
        self.assertEqual(r["request_id"], "h-1")
        self.assertTrue(r["ok"])
        d = r["data"]
        self.assertEqual(d["protocol"], "WFL/1.0")
        self.assertIsInstance(d["engine_version"], str)
        self.assertEqual(set(d["capabilities"]), set(CAPABILITIES))
        for op in ("health", "create", "step", "survey", "reveal", "interview", "fork"):
            self.assertIn(op, d["capabilities"])

    def test_bad_request_variants(self):
        self.assertEqual(dispatch("nope")["error"]["code"], "BAD_REQUEST")
        self.assertEqual(dispatch({})["error"]["code"], "BAD_REQUEST")
        r = dispatch({"protocol": "WFL/9.9", "request_id": "x", "op": "health", "payload": {}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "BAD_REQUEST")
        self.assertEqual(r["request_id"], "x")
        r = dispatch({"protocol": "WFL/1.0", "request_id": "x", "op": "health", "payload": []})
        self.assertEqual(r["error"]["code"], "BAD_REQUEST")

    def test_unknown_op_is_unsupported(self):
        r = dispatch(req("delete_everything", {}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "UNSUPPORTED")
        self.assertIn("retryable", r["error"])

    def test_fixture_snapshot_is_rejected(self):
        fixture = {"schema_version": "fixture-1", "fixture": "survey60"}
        r = dispatch(req("survey", {
            "snapshot": fixture,
            "design": {"method": "srs", "n": 20, "seed": 42, "response": "differential",
                       "wording": "neutral", "anonymous": True},
        }, rid="fixture-01"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "INVALID_SNAPSHOT")
        self.assertEqual(r["request_id"], "fixture-01")
        self.assertNotIn("data", r)

    def test_tampered_snapshot_is_rejected(self):
        import copy
        snap = copy.deepcopy(create()["snapshot"])
        snap["rounds"] = 99  # any edit after sealing must break the checksum
        r = dispatch(req("step", {"snapshot": snap}))
        self.assertEqual(r["error"]["code"], "INVALID_SNAPSHOT")
        snap2 = copy.deepcopy(create()["snapshot"])
        cur = snap2["agents"][0]["private_stance"]
        snap2["agents"][0]["private_stance"] = "support" if cur == "oppose" else "oppose"
        r2 = dispatch(req("step", {"snapshot": snap2}))
        self.assertEqual(r2["error"]["code"], "INVALID_SNAPSHOT")

    def test_unsealed_and_garbage_snapshots(self):
        for bad in (None, 3, "x", {}, {"schema_version": "wfl-1"}, [1, 2]):
            with self.assertRaises(WflError) as ctx:
                validate_snapshot(bad)
            self.assertEqual(ctx.exception.code, "INVALID_SNAPSHOT")

    def test_out_of_range(self):
        snap = create(n=10)["snapshot"]
        self.assertEqual(call("step", {"snapshot": {"x": 1}})["error"]["code"], "INVALID_SNAPSHOT")
        r = dispatch(req("create", {"scenario": "campus_gate", "seed": 1, "n": 1, "rounds": 1}))
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")
        r = dispatch(req("create", {"scenario": "nope"}))
        self.assertEqual(r["error"]["code"], "UNSUPPORTED")

    def test_step_past_end(self):
        snap, _ = steps(create(n=4, rounds=2)["snapshot"], 2)
        r = dispatch(req("step", {"snapshot": snap}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "OUT_OF_RANGE")

    def test_json_strict_and_no_traceback(self):
        snap = create()["snapshot"]
        replies = [
            call("health", {}),
            call("create", {"n": 60}),
            call("step", {"snapshot": snap}),
            call("survey", {"snapshot": snap, "design": {"method": "srs", "n": 20, "seed": 1}}),
            call("survey", {"snapshot": snap, "design": {"method": "bogus"}}),
            call("reveal", {"snapshot": snap, "designs": []}),
            call("interview", {"snapshot": snap, "agent_id": "A001", "question": "你看到了什么", "history": []}),
            call("fork", {"snapshot": snap, "intervention": {"kind": "none"}}),
        ]
        for r in replies:
            json.dumps(r, allow_nan=False)
            self.assertNotIn("Traceback", json.dumps(r, ensure_ascii=False))

    def test_missing_payload_fields(self):
        for op, payload in (
            ("step", {}),
            ("survey", {"snapshot": None}),
            ("reveal", {"snapshot": {}}),
            ("fork", {"snapshot": "x"}),
        ):
            r = dispatch(req(op, payload))
            self.assertFalse(r["ok"])
            self.assertIn(r["error"]["code"], ("BAD_REQUEST", "INVALID_SNAPSHOT"))


if __name__ == "__main__":
    unittest.main()
