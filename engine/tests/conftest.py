"""Shared fixtures for the WFL engine test suite (stdlib unittest based)."""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE_ROOT = os.path.dirname(HERE)
if ENGINE_ROOT not in sys.path:
    sys.path.insert(0, ENGINE_ROOT)

# Tests must never write bytecode into the engine tree.
sys.dont_write_bytecode = True

from wfl_engine.api import dispatch  # noqa: E402


def req(op, payload, rid="t"):
    return {"protocol": "WFL/1.0", "request_id": rid, "op": op, "payload": payload}


def call(op, payload, rid=None):
    reply = dispatch(req(op, payload, rid or f"test-{op}"))
    # Every reply must survive a strict JSON round trip with no NaN/Infinity.
    text = json.dumps(reply, allow_nan=False, ensure_ascii=False)
    return json.loads(text)


def ok(op, payload, rid=None):
    r = call(op, payload, rid)
    assert r["ok"] is True, f"{op} failed: {r}"
    return r["data"]


def create(**kw):
    payload = {"scenario": "campus_gate", "seed": 42, "n": 60, "rounds": 6}
    payload.update(kw)
    return ok("create", payload)


def steps(snapshot, k):
    out = []
    cur = snapshot
    for _ in range(k):
        d = ok("step", {"snapshot": cur})
        cur = d["snapshot"]
        out.append(d)
    return cur, out

# The legacy audit asserts exact properties of a separately held corpus.
# Keep its missing-resource test active even on a clean checkout.
def pytest_collection_modifyitems(items):
    from wfl_engine.personas import persona_path
    if os.path.isfile(persona_path()):
        return
    import pytest
    for item in items:
        legacy = item.nodeid.endswith(("::test_legacy_personas_init_without_demographic_inference",
                                       "::test_personas_audit_op_unchanged_and_read_only"))
        if legacy or ("::PersonaTests::" in item.nodeid and item.name != "test_missing_bank_is_no_resource"):
            item.add_marker(pytest.mark.skip(reason="Requires private legacy fixture WFL_PERSONA_FILE"))
