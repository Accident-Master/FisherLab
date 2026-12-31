"""Clearly-labeled WFL/1.0 UI Fixture backend (NOT a competing ABM engine).

Provides:
1. Canonical contract fixture (`schema_version="fixture-1", fixture="survey60"`)
   matching the exact numbers in the WFL/1.0 specification.
2. Static deterministic UI walkthrough sample (`schema_version="fixture-sample-1"`)
   so classroom UX, charts, SQLite persistence, branching diff UI, and exports can
   be experienced and tested before DeepSeek publishes `engine/releases/READY.json`.

Every response carries explicit warnings identifying it as UI sample fixture data.
Real engine failures must NEVER silently fall back to this backend.
"""

from __future__ import annotations

import copy
import hashlib
import math
import random
from typing import Any

from .protocol import (
    ALL_LEGACY_OPS,
    PROTOCOL_VERSION,
    SANDBOX_ACTIONS,
    SANDBOX_EXTENSION_KEY,
    SANDBOX_MODES,
    SANDBOX_V1_OPS,
    assert_json_roundtrip,
    make_error,
    make_ok,
    sanitize_view,
)
from .fixture_sandbox import handle_sandbox_fixture_op, step_custom_abm_fixture

FIXTURE_ENGINE_VERSION = "fixture-0.1.0"
FIXTURE_WARNING = "界面样例（未接真实引擎）：当前数据为静态教学样例，仅用于界面流程与契约验证，不代表动态社会仿真。"

# Curated 60-student layout (3 dorm/class groups, fixed positions in [0.06, 0.94])
_CLASSES = ("A班", "B班", "C班")
_SURNAMES = ("陈", "林", "张", "李", "王", "周", "吴", "徐", "孙", "赵", "黄", "朱", "杨", "马", "何", "郭", "罗", "梁", "宋", "郑")
_GIVEN = ("晨", "宁", "宇", "然", "涵", "嘉", "航", "溪", "禾", "明", "悦", "博", "菲", "泽", "朗", "琪", "辰", "诺", "瑶", "谦")

_CANONICAL_SAMPLE_SPEAKER_IDS = [f"s{i:02d}" for i in range(1, 19)] + [f"s{i:02d}" for i in range(37, 43)]
# Among 24 speakers: 18 support (s01..s18), 6 oppose (s37..s42) -> 18/24 = 0.750

_SAMPLE_SUPPORT_COMMENTS = [
    "我觉得晚间统一门禁能提升宿舍安全感，早点回来作息也规律。",
    "晚归刷脸进门其实还好，关键是特殊晚课提前报备就行。",
    "支持试行一个月看看，至少楼道安静不少，明天早八有保障。",
    "之前半夜总有人摔门，门禁能减少外来人员乱串。",
    "我赞成统一管理，希望宿管那边别太僵硬，留个临时通道。",
    "总体支持，图书馆十点半闭馆前正好能回寝室。",
]

_SAMPLE_OPPOSE_COMMENTS = [
    "实验室经常十一点才收尾，一刀切门禁太不方便了。",
    "成年大学生应该自己安排作息，门禁解决不了噪音问题。",
    "反对统一锁门，万一兼职或者社团排练晚回很尴尬。",
    "安全应该靠门卡和监控，而不是限制正常通行时间。",
]


def _stable_rng(*parts: Any) -> random.Random:
    """Derive a deterministic RNG without relying on process-salted hash()."""
    seed_str = "|".join(str(p) for p in parts)
    digest = hashlib.sha256(seed_str.encode("utf-8")).digest()
    seed_int = int.from_bytes(digest[:8], "big")
    return random.Random(seed_int)


def _build_roster() -> list[dict[str, Any]]:
    """Create a fixed deterministic 60-student roster: s01..s36 support, s37..s60 oppose."""
    roster: list[dict[str, Any]] = []
    # Fixed geometric ring-cluster layout in [0.08, 0.92] so nodes never overlap badly
    centers = [(0.26, 0.34), (0.74, 0.34), (0.50, 0.72)]
    for idx in range(60):
        agent_id = f"s{idx + 1:02d}"
        group_idx = idx // 20
        pos_in_group = idx % 20
        cx, cy = centers[group_idx]
        ring = 0 if pos_in_group < 7 else 1
        angle_count = 7 if ring == 0 else 13
        angle_idx = pos_in_group if ring == 0 else pos_in_group - 7
        radius_x = 0.085 if ring == 0 else 0.165
        radius_y = 0.105 if ring == 0 else 0.175
        theta = (2.0 * math.pi * angle_idx / angle_count) + (group_idx * 0.45)
        x = round(max(0.06, min(0.94, cx + radius_x * math.cos(theta))), 4)
        y = round(max(0.06, min(0.94, cy + radius_y * math.sin(theta))), 4)
        surname = _SURNAMES[idx % len(_SURNAMES)]
        given = _GIVEN[(idx * 3 + group_idx) % len(_GIVEN)]
        private_stance = "support" if idx < 36 else "oppose"
        roster.append({
            "id": agent_id,
            "label": f"{agent_id} {surname}{given}",
            "x": x,
            "y": y,
            "class_group": _CLASSES[group_idx],
            "private_stance": private_stance,
            "network_role": "活跃节点" if pos_in_group < 4 else ("桥接节点" if pos_in_group in (4, 5) else "普通成员"),
        })
    return roster


def _build_edges(roster: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Deterministic intra-class and cross-class bridge ties."""
    edges: list[dict[str, str]] = []
    for i in range(60):
        grp_start = (i // 20) * 20
        nxt = grp_start + ((i - grp_start + 1) % 20)
        nxt2 = grp_start + ((i - grp_start + 4) % 20)
        edges.append({"source": roster[i]["id"], "target": roster[nxt]["id"], "kind": "classmate"})
        if i % 2 == 0:
            edges.append({"source": roster[i]["id"], "target": roster[nxt2]["id"], "kind": "dorm"})
    # Cross-class weak ties
    bridges = [
        ("s05", "s25"), ("s06", "s45"), ("s26", "s46"),
        ("s02", "s30"), ("s18", "s50"), ("s40", "s58"),
    ]
    for src, tgt in bridges:
        edges.append({"source": src, "target": tgt, "kind": "bridge"})
    return edges


def _sample_schedule(round_num: int, intervention: dict[str, Any] | None, params: dict[str, Any]) -> list[str]:
    """Static curated speaker schedule per round (NOT an emergent behavioral model).

    Chosen to illustrate the UI cleanly while clearly labeled as sample fixture data.
    """
    pressure = float(params.get("pressure", 2.0))
    feedback = bool(params.get("feedback", True))
    cooldown = int(params.get("cooldown", 0))

    if round_num == 0:
        return []
    if round_num == 1:
        # 20 unique speakers: 14 support, 6 oppose -> 70.0% public vs 60.0% private
        return [f"s{i:02d}" for i in range(1, 15)] + [f"s{i:02d}" for i in range(37, 43)]
    if round_num == 2:
        # Canonical-like 24 speakers: 18 support, 6 oppose -> 75.0% public vs 60.0% private
        return list(_CANONICAL_SAMPLE_SPEAKER_IDS)

    # Rounds 3..6 curated fixture patterns
    if pressure == 0.0:
        sup = [f"s{i:02d}" for i in range(1, 13)] if round_num % 2 == 1 else [f"s{i:02d}" for i in range(13, 25)]
        opp = [f"s{i:02d}" for i in range(37, 45)] if round_num % 2 == 1 else [f"s{i:02d}" for i in range(45, 53)]
        return sup + opp

    if intervention and intervention.get("kind") == "post" and round_num >= 3:
        stance = intervention.get("stance", "oppose")
        reach = int(intervention.get("reach", 30))
        if stance == "oppose" and reach >= 10:
            # Sample counter-voice loosens silence slightly in later rounds
            if round_num == 3:
                return [f"s{i:02d}" for i in range(1, 16)] + [f"s{i:02d}" for i in range(37, 46)]
            if round_num == 4:
                return [f"s{i:02d}" for i in range(3, 17)] + [f"s{i:02d}" for i in range(38, 49)]
            if round_num == 5:
                return [f"s{i:02d}" for i in range(2, 16)] + [f"s{i:02d}" for i in range(39, 50)]
            return [f"s{i:02d}" for i in range(4, 17)] + [f"s{i:02d}" for i in range(37, 48)]
        if stance == "support" and reach >= 10:
            return [f"s{i:02d}" for i in range(1, 20)] + [f"s{i:02d}" for i in range(37, 41)]

    # Baseline branch (or feedback off)
    if not feedback:
        return [f"s{i:02d}" for i in range(1, 16)] + [f"s{i:02d}" for i in range(37, 47)]
    if cooldown >= 1 and round_num % 2 == 1:
        return [f"s{i:02d}" for i in range(19, 32)] + [f"s{i:02d}" for i in range(43, 49)]
    if round_num == 3:
        return [f"s{i:02d}" for i in range(1, 19)] + [f"s{i:02d}" for i in range(37, 42)]
    if round_num == 4:
        return [f"s{i:02d}" for i in range(1, 20)] + [f"s{i:02d}" for i in range(37, 41)]
    if round_num == 5:
        return [f"s{i:02d}" for i in range(2, 22)] + [f"s{i:02d}" for i in range(37, 41)]
    return [f"s{i:02d}" for i in range(1, 21)] + [f"s{i:02d}" for i in range(37, 41)]


def _build_round_events(
    roster: list[dict[str, Any]],
    round_num: int,
    speaker_ids: list[str],
    intervention: dict[str, Any] | None,
    pending_injection: bool,
) -> list[dict[str, Any]]:
    by_id = {n["id"]: n for n in roster}
    events: list[dict[str, Any]] = []
    if pending_injection and intervention and intervention.get("kind") == "post":
        stance = intervention.get("stance", "oppose")
        text = str(intervention.get("text", "")).strip() or "（学生未填写正文，仅确认立场）"
        events.append({
            "id": f"e{round_num}-ext-1",
            "round": round_num,
            "actor_id": "external_student",
            "kind": "external_post",
            "stance": stance,
            "reach": int(intervention.get("reach", 30)),
            "text": f"[外部发言·{ '支持' if stance == 'support' else '反对' }] {text}",
            "target_id": None,
        })
    for idx, aid in enumerate(speaker_ids):
        node = by_id[aid]
        stance = node["private_stance"]
        pool = _SAMPLE_SUPPORT_COMMENTS if stance == "support" else _SAMPLE_OPPOSE_COMMENTS
        txt = pool[(idx + round_num) % len(pool)]
        events.append({
            "id": f"e{round_num}-{aid}",
            "round": round_num,
            "actor_id": aid,
            "kind": "post",
            "stance": stance,
            "text": txt,
            "target_id": None,
        })
    return events


def _make_view_from_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    r = int(snap["round"])
    roster = snap["roster"]
    round_speakers = set(snap["speakers_by_round"].get(str(r), []))
    events = snap["events"]
    sup_speakers = sum(
        1 for n in roster
        if n["id"] in round_speakers and n["private_stance"] == "support"
    )
    speaker_n = len(round_speakers)
    public_rate = round(sup_speakers / speaker_n, 6) if speaker_n > 0 else None

    nodes_public = []
    for n in roster:
        spoken = n["id"] in round_speakers
        nodes_public.append({
            "id": n["id"],
            "x": n["x"],
            "y": n["y"],
            "label": n["label"],
            "class_group": n["class_group"],
            "network_role": n["network_role"],
            "spoken": spoken,
            "public_stance": n["private_stance"] if spoken else None,
        })

    raw_view = {
        "run_id": snap["run_id"],
        "branch_id": snap["branch_id"],
        "round": r,
        "rounds": snap["rounds"],
        "nodes": nodes_public,
        "edges": snap["edges"],
        "events": events,
        "metrics": {
            "population_n": len(roster),
            "speaker_n": speaker_n,
            "support_speaker_n": sup_speakers,
            "public_support_rate": public_rate,
        },
    }
    return sanitize_view(raw_view)


def _compute_decomposition_pp(
    truth_rate: float,
    frame_private_rate: float | None,
    invited_private_rate: float | None,
    responded_private_rate: float | None,
    reported_rate: float | None,
    has_item_missing: bool = False,
) -> dict[str, Any]:
    if (
        frame_private_rate is None
        or invited_private_rate is None
        or responded_private_rate is None
        or reported_rate is None
    ):
        return {
            "coverage_pp": None,
            "sampling_pp": None,
            "nonresponse_pp": None,
            "reporting_pp": None,
            "total_pp": None,
            "reason": "存在零分母或缺失项，相关误差分量无法定义。",
        }
    if has_item_missing:
        return {
            "coverage_pp": None,
            "sampling_pp": None,
            "nonresponse_pp": None,
            "reporting_pp": None,
            "total_pp": round((reported_rate - truth_rate) * 100.0, 4),
            "reason": "存在题项缺失，不可按四项无缺失公式直接分解。",
        }
    cov = (frame_private_rate - truth_rate) * 100.0
    smp = (invited_private_rate - frame_private_rate) * 100.0
    nr = (responded_private_rate - invited_private_rate) * 100.0
    rep = (reported_rate - responded_private_rate) * 100.0
    tot = (reported_rate - truth_rate) * 100.0
    return {
        "coverage_pp": round(cov, 4),
        "sampling_pp": round(smp, 4),
        "nonresponse_pp": round(nr, 4),
        "reporting_pp": round(rep, 4),
        "total_pp": round(tot, 4),
        "reason": None,
    }


def _build_canonical_survey60_state() -> dict[str, Any]:
    """Internal representation strictly matching the WFL/1.0 fixture-1 survey60 example."""
    roster = _build_roster()
    return {
        "schema_version": "fixture-1",
        "fixture": "survey60",
        "run_id": "fixture-survey60",
        "branch_id": "main",
        "seed": 42,
        "round": 2,
        "rounds": 6,
        "roster": roster,
        "edges": _build_edges(roster),
        "speakers_by_round": {"2": list(_CANONICAL_SAMPLE_SPEAKER_IDS)},
        "events": _build_round_events(roster, 2, list(_CANONICAL_SAMPLE_SPEAKER_IDS), None, False),
        "params": {"pressure": 2.0, "feedback": True, "cooldown": 0},
        "decisions": [],
        "interventions": [],
    }


class FixtureBackend:
    """Deterministic WFL/1.0 UI Fixture backend."""

    is_fixture: bool = True
    engine_version: str = FIXTURE_ENGINE_VERSION
    build_id: str = "fixture-sample"

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request, dict):
            return make_error("unknown", "BAD_REQUEST", "Request must be a dict.")
        req_id = str(request.get("request_id") or "unknown")
        if request.get("protocol") != PROTOCOL_VERSION:
            return make_error(req_id, "BAD_REQUEST", f"Unsupported protocol: {request.get('protocol')!r}.")
        op = request.get("op")
        payload = request.get("payload")
        if not isinstance(payload, dict):
            return make_error(req_id, "BAD_REQUEST", "payload must be a dict.")

        try:
            if op == "health":
                return self._op_health(req_id)
            if op == "create":
                return self._op_create(req_id, payload)
            if op == "step":
                return self._op_step(req_id, payload)
            if op == "survey":
                return self._op_survey(req_id, payload)
            if op == "reveal":
                return self._op_reveal(req_id, payload)
            if op == "interview":
                return self._op_interview(req_id, payload)
            if op == "fork":
                return self._op_fork(req_id, payload)
            if op == "trace":
                return self._op_trace(req_id, payload)
            if op == "scan":
                return self._op_scan(req_id, payload)
            if op == "retrieve":
                return self._op_retrieve(req_id, payload)
            sb_rep = handle_sandbox_fixture_op(op, req_id, payload)
            if sb_rep is not None:
                return sb_rep
            return make_error(req_id, "UNSUPPORTED", f"Unknown op: {op!r}.")
        except ValueError as exc:
            return make_error(req_id, "BAD_REQUEST", str(exc))

    def _unpack_snapshot(self, req_id: str, snap: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        if not isinstance(snap, dict):
            return None, make_error(req_id, "INVALID_SNAPSHOT", "snapshot must be a dict.")
        sv = snap.get("schema_version")
        if sv == "fixture-1" and snap.get("fixture") == "survey60":
            return _build_canonical_survey60_state(), None
        if sv == "fixture-sample-1":
            return copy.deepcopy(snap), None
        return None, make_error(req_id, "INVALID_SNAPSHOT", f"Unsupported fixture schema_version: {sv!r}.")

    def _op_health(self, req_id: str) -> dict[str, Any]:
        return make_ok(
            req_id,
            {
                "engine_version": FIXTURE_ENGINE_VERSION,
                "protocol": PROTOCOL_VERSION,
                "capabilities": list(ALL_LEGACY_OPS[:10]) + list(SANDBOX_V1_OPS),
                "fixture_mode": True,
                "scenarios": ["campus_gate", "custom"],
                "extensions": {
                    SANDBOX_EXTENSION_KEY: {
                        "modes": list(SANDBOX_MODES),
                        "directors": ["natural", "spiral"],
                        "actions": list(SANDBOX_ACTIONS),
                        "max_agents": 300,
                        "max_rounds": 30,
                        "max_llm_per_round": 12,
                        "max_sources": 5,
                        "networks": ["random", "sbm", "small_world"],
                        "custom_ops": ["survey", "reveal", "interview", "fork", "trace"],
                    }
                },
            },
            warnings=[FIXTURE_WARNING],
        )

    def _op_create(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        scenario = str(payload.get("scenario", "campus_gate"))
        if scenario != "campus_gate":
            return make_error(req_id, "UNSUPPORTED", f"Fixture only supports 'campus_gate', got {scenario!r}.")
        seed = int(payload.get("seed", 42))
        n = int(payload.get("n", 60))
        rounds = int(payload.get("rounds", 6))
        if n != 60:
            return make_error(req_id, "OUT_OF_RANGE", "Fixture sample is fixed at n=60.")
        if rounds < 1 or rounds > 20:
            return make_error(req_id, "OUT_OF_RANGE", "rounds must be between 1 and 20.")
        params = dict(payload.get("params") or {"pressure": 2.0, "feedback": True, "cooldown": 0})
        roster = _build_roster()
        edges = _build_edges(roster)
        snap = {
            "schema_version": "fixture-sample-1",
            "scenario": scenario,
            "run_id": f"fx-{seed}-{abs(hashlib.sha256(str(seed).encode()).digest()[0])}",
            "branch_id": "main",
            "seed": seed,
            "round": 0,
            "rounds": rounds,
            "params": {
                "pressure": float(params.get("pressure", 2.0)),
                "feedback": bool(params.get("feedback", True)),
                "cooldown": int(params.get("cooldown", 0)),
            },
            "roster": roster,
            "edges": edges,
            "speakers_by_round": {"0": []},
            "events": [],
            "decisions": [],
            "interventions": [],
            "pending_intervention": None,
            "applied_intervention": None,
        }
        return make_ok(
            req_id,
            {"snapshot": assert_json_roundtrip(snap), "view": _make_view_from_snapshot(snap)},
            warnings=[FIXTURE_WARNING],
        )

    def _op_step(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        raw_snap = payload.get("snapshot")
        if isinstance(raw_snap, dict) and raw_snap.get("schema_version") == "fixture-sandbox-1":
            return step_custom_abm_fixture(req_id, raw_snap)
        snap, err = self._unpack_snapshot(req_id, raw_snap)
        if err:
            return err
        assert snap is not None
        if snap["round"] >= snap["rounds"]:
            return make_error(req_id, "OUT_OF_RANGE", f"Already at final round {snap['rounds']}.")
        next_round = snap["round"] + 1
        pending = snap.get("pending_intervention")
        active_iv = snap.get("applied_intervention")
        inject_now = False
        if pending is not None:
            active_iv = copy.deepcopy(pending)
            snap["applied_intervention"] = active_iv
            snap["interventions"].append({"round": next_round, **active_iv})
            snap["pending_intervention"] = None
            inject_now = True

        speakers = _sample_schedule(next_round, active_iv, snap["params"])
        round_events = _build_round_events(snap["roster"], next_round, speakers, active_iv, inject_now)
        snap["round"] = next_round
        snap["speakers_by_round"][str(next_round)] = speakers
        snap["events"].extend(round_events)

        speaker_set = set(speakers)
        for node in snap["roster"]:
            aid = node["id"]
            rng = _stable_rng(snap["seed"], next_round, aid, "speak_draw")
            draw = round(rng.random(), 4)
            spoken = aid in speaker_set
            prob = round(min(0.92, max(0.08, draw + (0.22 if spoken else -0.22))), 4)
            exposure_ids = [
                e["id"]
                for e in snap["events"]
                if e["round"] == next_round - 1 or (e["round"] == next_round and e["kind"] == "external_post")
            ][:4]
            snap["decisions"].append({
                "agent_id": aid,
                "round": next_round,
                "probability": prob,
                "draw": draw,
                "exposure_ids": exposure_ids,
                "spoken": spoken,
            })

        return make_ok(
            req_id,
            {"snapshot": assert_json_roundtrip(snap), "view": _make_view_from_snapshot(snap)},
            warnings=[FIXTURE_WARNING],
        )

    def _run_survey_internal(
        self,
        snap: dict[str, Any],
        design: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run one independent survey on a snapshot. Returns (student_result, audit_item)."""
        method = str(design.get("method", "srs"))
        req_n = design.get("n")
        seed = int(design.get("seed", 42))
        response_mode = str(design.get("response", "full"))
        wording = str(design.get("wording", "neutral"))
        anonymous = bool(design.get("anonymous", True))

        if method not in ("public", "srs", "active", "census"):
            raise ValueError(f"Unsupported survey method: {method!r}.")
        if response_mode not in ("full", "differential", "none"):
            raise ValueError(f"Unsupported response mode: {response_mode!r}.")
        if wording not in ("neutral", "leading"):
            raise ValueError(f"Unsupported wording mode: {wording!r}.")

        # Canonical WFL/1.0 fixture-1 exact numbers
        if snap.get("schema_version") == "fixture-1" and snap.get("fixture") == "survey60":
            truth_rate = 36 / 60
            if method == "srs" and req_n == 20 and seed == 42 and response_mode == "differential" and wording == "neutral" and anonymous:
                res = {
                    "method": "srs",
                    "frame_n": 60,
                    "invited_n": 20,
                    "responded_n": 16,
                    "valid_n": 16,
                    "support_n": 10,
                    "response_rate": 0.8,
                    "support_rate": 0.625,
                    "warnings": [],
                }
                audit = {
                    "method": "srs",
                    **_compute_decomposition_pp(truth_rate, 0.6, 0.6, 0.625, 0.625),
                }
                return res, audit

        roster = snap["roster"]
        by_id = {n["id"]: n for n in roster}
        truth_sup = sum(1 for n in roster if n["private_stance"] == "support")
        truth_rate = truth_sup / len(roster)
        r = str(snap["round"])
        speaker_ids = list(snap["speakers_by_round"].get(r, []))
        warnings: list[str] = []

        if method == "public":
            frame_n = len(roster)
            valid_n = len(speaker_ids)
            sup_n = sum(1 for aid in speaker_ids if by_id[aid]["private_stance"] == "support")
            sup_rate = round(sup_n / valid_n, 6) if valid_n > 0 else None
            if valid_n == 0:
                warnings.append("本轮无人发言，公开支持率无法估计。")
            res = {
                "method": "public",
                "frame_n": frame_n,
                "invited_n": None,
                "responded_n": None,
                "valid_n": valid_n,
                "support_n": sup_n,
                "response_rate": None,
                "support_rate": sup_rate,
                "warnings": warnings,
            }
            audit = {
                "method": "public",
                "coverage_pp": round((sup_rate - truth_rate) * 100.0, 4) if sup_rate is not None else None,
                "sampling_pp": 0.0 if sup_rate is not None else None,
                "nonresponse_pp": 0.0 if sup_rate is not None else None,
                "reporting_pp": 0.0 if sup_rate is not None else None,
                "total_pp": round((sup_rate - truth_rate) * 100.0, 4) if sup_rate is not None else None,
                "reason": "公开观察仅覆盖当轮发言者，无法拆分为受邀与应答阶段。" if sup_rate is not None else "本轮无人发言，无法估计。",
            }
            return res, audit

        if method == "census":
            frame = [n["id"] for n in roster]
            invited = list(frame)
        elif method == "srs":
            if req_n is None or int(req_n) < 1:
                raise ValueError("srs requires positive integer n.")
            frame = [n["id"] for n in roster]
            k = min(int(req_n), len(frame))
            if int(req_n) > len(frame):
                warnings.append(f"样本量超过全体人数，已截取为 {len(frame)} 人。")
            rng_inv = _stable_rng(seed, snap["round"], "invite", method)
            invited = rng_inv.sample(frame, k)
        else:  # active convenience sample
            if req_n is None or int(req_n) < 1:
                raise ValueError("active requires positive integer n.")
            frame = list(speaker_ids)
            k = min(int(req_n), len(frame))
            if len(frame) < int(req_n):
                warnings.append(f"当前仅 {len(frame)} 名活跃发言者，不足 {req_n} 人，已按可用人数抽样。")
            rng_inv = _stable_rng(seed, snap["round"], "invite", method)
            invited = rng_inv.sample(frame, k) if k > 0 else []

        frame_n = len(frame)
        invited_n = len(invited)
        if invited_n == 0:
            res = {
                "method": method,
                "frame_n": frame_n,
                "invited_n": 0,
                "responded_n": 0,
                "valid_n": 0,
                "support_n": 0,
                "response_rate": None,
                "support_rate": None,
                "warnings": warnings + ["抽样框为空，无人可邀请，支持率无法估计。"],
            }
            audit = {"method": method, **_compute_decomposition_pp(truth_rate, None, None, None, None)}
            return res, audit

        # Separate RNG stream for response so changing response mode does NOT alter invited list
        responded: list[str] = []
        for aid in invited:
            if response_mode == "full":
                responded.append(aid)
            elif response_mode == "none":
                continue
            else:
                rng_r = _stable_rng(seed, snap["round"], "response", aid)
                private = by_id[aid]["private_stance"]
                p_resp = 0.88 if private == "support" else 0.62
                if not anonymous and private == "oppose":
                    p_resp -= 0.14
                if rng_r.random() < p_resp:
                    responded.append(aid)

        responded_n = len(responded)
        valid_n = responded_n
        response_rate = round(responded_n / invited_n, 6) if invited_n > 0 else None

        reported_support = 0
        for aid in responded:
            stance = by_id[aid]["private_stance"]
            rep_stance = stance
            if wording == "leading" and stance == "oppose":
                rng_w = _stable_rng(seed, snap["round"], "wording", aid)
                if rng_w.random() < 0.25:
                    rep_stance = "support"
            elif not anonymous and stance == "oppose":
                rng_a = _stable_rng(seed, snap["round"], "anon", aid)
                if rng_a.random() < 0.15:
                    rep_stance = "support"
            if rep_stance == "support":
                reported_support += 1

        if valid_n == 0:
            warnings.append("无人应答（有效样本为 0），支持率无法估计。")
            support_rate = None
        else:
            support_rate = round(reported_support / valid_n, 6)

        frame_priv_rate = (
            sum(1 for aid in frame if by_id[aid]["private_stance"] == "support") / frame_n
            if frame_n > 0 else None
        )
        inv_priv_rate = (
            sum(1 for aid in invited if by_id[aid]["private_stance"] == "support") / invited_n
            if invited_n > 0 else None
        )
        resp_priv_rate = (
            sum(1 for aid in responded if by_id[aid]["private_stance"] == "support") / responded_n
            if responded_n > 0 else None
        )

        res = {
            "method": method,
            "frame_n": frame_n,
            "invited_n": invited_n,
            "responded_n": responded_n,
            "valid_n": valid_n,
            "support_n": reported_support,
            "response_rate": response_rate,
            "support_rate": support_rate,
            "warnings": warnings,
        }
        audit = {
            "method": method,
            **_compute_decomposition_pp(truth_rate, frame_priv_rate, inv_priv_rate, resp_priv_rate, support_rate),
        }
        return res, audit

    def _op_survey(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        raw_snap = payload.get("snapshot")
        if isinstance(raw_snap, dict) and raw_snap.get("schema_version") == "fixture-sandbox-1":
            if not raw_snap.get("proposition"):
                return make_error(req_id, "UNSUPPORTED", "无明确立场命题，禁止计算支持率；可继续观察和访谈。")
            design = payload.get("design")
            if not isinstance(design, dict):
                return make_error(req_id, "BAD_REQUEST", "design must be a dict.")
            # Reuse survey runner over sandbox roster (round speakers derived from comment/reply/quote)
            r = int(raw_snap["round"])
            spk = sorted({e["actor_id"] for e in raw_snap["events"] if int(e["round"]) == r and e["kind"] in ("comment", "reply", "quote") and e["actor_id"] not in ("root", "external_user")})
            adapted = {**raw_snap, "speakers_by_round": {str(r): spk}}
            res, _ = self._run_survey_internal(adapted, design)
            return make_ok(req_id, {"result": res}, warnings=[FIXTURE_WARNING])
        snap, err = self._unpack_snapshot(req_id, raw_snap)
        if err:
            return err
        assert snap is not None
        design = payload.get("design")
        if not isinstance(design, dict):
            return make_error(req_id, "BAD_REQUEST", "design must be a dict.")
        res, _ = self._run_survey_internal(snap, design)
        return make_ok(req_id, {"result": res}, warnings=[FIXTURE_WARNING])

    def _op_reveal(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        snap, err = self._unpack_snapshot(req_id, payload.get("snapshot"))
        if err:
            return err
        assert snap is not None
        designs = payload.get("designs") or []
        if not isinstance(designs, list):
            return make_error(req_id, "BAD_REQUEST", "designs must be a list.")
        roster = snap["roster"]
        support_n = sum(1 for n in roster if n["private_stance"] == "support")
        truth = {
            "n": len(roster),
            "support_n": support_n,
            "support_rate": round(support_n / len(roster), 6),
        }
        audits = []
        for d in designs:
            _, audit = self._run_survey_internal(snap, d)
            audits.append(audit)
        private_nodes = [{"id": n["id"], "private_stance": n["private_stance"]} for n in roster]
        return make_ok(
            req_id,
            {
                "truth": truth,
                "audits": audits,
                "private_nodes": private_nodes,
                "decisions": list(snap.get("decisions", [])),
            },
            warnings=[FIXTURE_WARNING],
        )

    def _op_interview(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        snap, err = self._unpack_snapshot(req_id, payload.get("snapshot"))
        if err:
            return err
        assert snap is not None
        agent_id = str(payload.get("agent_id", "")).strip()
        question = str(payload.get("question", "")).strip()
        by_id = {n["id"]: n for n in snap["roster"]}
        if agent_id not in by_id:
            return make_error(req_id, "NO_RESOURCE", f"Agent {agent_id!r} not found.")
        node = by_id[agent_id]
        r = snap["round"]
        spoken = agent_id in set(snap["speakers_by_round"].get(str(r), []))
        visible_events = [e for e in snap["events"] if e["round"] <= r]
        own_events = [e for e in visible_events if e["actor_id"] == agent_id]
        recent = visible_events[-3:]
        evidence_ids = [e["id"] for e in (own_events[-1:] + recent)]
        seen_sup = sum(1 for e in visible_events if e.get("stance") == "support")
        seen_opp = sum(1 for e in visible_events if e.get("stance") == "oppose")

        visible_facts = [
            f"截至第 {r} 轮，可见公开评论中支持发言 {seen_sup} 条、反对发言 {seen_opp} 条。",
            f"{node['label']} 在第 {r} 轮{'公开发言了' if spoken else '没有公开发言'}。",
            f"所属班级：{node['class_group']}。",
        ]
        for ev in recent:
            visible_facts.append(f"事件 {ev['id']}（第 {ev['round']} 轮）：{ev['text'][:40]}")

        q_low = question.lower()
        if "看到" in question or "看见" in question or "noticed" in q_low:
            if not visible_events:
                answer = "目前评论区还没有人公开发言，我还不确定大家怎么看。"
            else:
                answer = (
                    f"到第 {r} 轮为止，我在讨论里看到 {seen_sup} 条支持、"
                    f"{seen_opp} 条反对。印象最深的是最近几条讨论，但我也知道没说话的人可能更多。"
                )
        elif "为什么没" in question or "沉默" in question or "不说" in question:
            if spoken:
                answer = "其实我这一轮已经发言了；不过有时候看到大家看法一边倒，也会犹豫要不要继续补充。"
            else:
                answer = (
                    f"我这轮没有发声。评论区里目前支持声量偏高（{seen_sup}:{seen_opp}），"
                    "如果表达不同意见怕引起争论，再加上我不确定其他沉默同学怎么想，就先观望了。"
                )
        elif "改变" in question or "什么会" in question:
            answer = (
                "如果能看到更完整的匿名调查结果，或者有具体例外条款（比如晚课和实验室报备方案），"
                "以及更多同班同学愿意一起讨论，我可能会更愿意表态或调整看法。"
            )
        else:
            answer = (
                f"我只能结合目前看到的评论区情况来回答：截至第 {r} 轮共有 {seen_sup} 条支持、"
                f"{seen_opp} 条反对。我本轮{'发了言' if spoken else '保持沉默'}，具体想法还挺取决于方案细节，有些问题我也不知道全体同学怎么想。"
            )

        return make_ok(
            req_id,
            {
                "answer": answer,
                "evidence_ids": list(dict.fromkeys(evidence_ids)),
                "source": "rule",
                "visible_facts": visible_facts,
            },
            warnings=[FIXTURE_WARNING],
        )

    def _op_fork(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        raw_snap = payload.get("snapshot")
        if isinstance(raw_snap, dict) and raw_snap.get("schema_version") == "fixture-sandbox-1":
            child = copy.deepcopy(raw_snap)
            iv = payload.get("intervention") or {"kind": "none"}
            child["branch_id"] = str(payload.get("branch_label") or ("branch_B" if iv.get("kind") == "post" else "branch_A"))
            if iv.get("kind") == "post":
                next_r = int(child["round"]) + 1
                child["pending_events"].append({
                    "id": f"E{next_r:02d}-user-fork-{child['seq']}",
                    "round": next_r,
                    "actor_id": "external_user",
                    "kind": "user_post",
                    "text": str(iv.get("text", "")),
                    "target_id": None,
                    "parent_event_id": None,
                    "stance": (iv.get("stance") if child.get("proposition") else None),
                    "origin": "user",
                    "evidence_ids": [],
                    "reach": int(iv.get("reach", 10)),
                })
                child["seq"] += 1
            from .fixture_sandbox import _wrap_w
            return make_ok(req_id, _wrap_w(child), warnings=[FIXTURE_WARNING])
        snap, err = self._unpack_snapshot(req_id, raw_snap)
        if err:
            return err
        assert snap is not None
        intervention = payload.get("intervention")
        if not isinstance(intervention, dict) or intervention.get("kind") not in ("none", "post"):
            return make_error(req_id, "BAD_REQUEST", "intervention.kind must be 'none' or 'post'.")
        child = copy.deepcopy(snap)
        kind = intervention["kind"]
        child["branch_id"] = "branch_B" if kind == "post" else "branch_A"
        if kind == "post":
            stance = intervention.get("stance")
            if stance not in ("support", "oppose"):
                return make_error(req_id, "BAD_REQUEST", "post intervention requires stance 'support' or 'oppose'.")
            reach = int(intervention.get("reach", 30))
            if reach < 0 or reach > 60:
                return make_error(req_id, "OUT_OF_RANGE", "reach must be between 0 and 60.")
            child["pending_intervention"] = {
                "kind": "post",
                "stance": stance,
                "text": str(intervention.get("text", "")).strip(),
                "reach": reach,
            }
        else:
            child["pending_intervention"] = None
        return make_ok(
            req_id,
            {"snapshot": assert_json_roundtrip(child), "view": _make_view_from_snapshot(child)},
            warnings=[FIXTURE_WARNING],
        )

    def _op_trace(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        snap, err = self._unpack_snapshot(req_id, payload.get("snapshot"))
        if err:
            return err
        assert snap is not None
        agent_id = str(payload.get("agent_id", "")).strip()
        target_round = int(payload.get("round", snap["round"]))
        if not any(n["id"] == agent_id for n in snap["roster"]):
            return make_error(req_id, "NO_RESOURCE", f"Agent {agent_id!r} not found.")
        events = [e for e in snap["events"] if e["round"] <= target_round]
        return make_ok(req_id, {"events": events}, warnings=[FIXTURE_WARNING])

    def _op_scan(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        seeds = payload.get("seeds") or [42]
        grid = payload.get("grid") or [{"pressure": 2.0, "feedback": True, "cooldown": 0}]
        band_pp = float(payload.get("band_pp", 5.0))
        rows = []
        for params in grid:
            pressure = float(params.get("pressure", 2.0))
            feedback = bool(params.get("feedback", True))
            cooldown = int(params.get("cooldown", 0))
            for seed in seeds:
                rng = _stable_rng("fixture-scan", pressure, feedback, cooldown, seed)
                if pressure == 0.0:
                    val = round(rng.uniform(-4.5, 4.5), 2)
                elif not feedback:
                    val = round(rng.uniform(-3.0, 5.5), 2)
                elif cooldown >= 1:
                    val = round(rng.uniform(2.0, 12.0), 2)
                else:
                    val = round(rng.uniform(6.0, 22.0) * (pressure / 2.0), 2)
                # Occasional reverse example at pressure=1.0 for realistic boundary teaching
                if pressure == 1.0 and int(seed) % 9 == 0:
                    val = round(-rng.uniform(5.5, 9.0), 2)
                if abs(val) <= band_pp:
                    cat = "near_zero"
                elif val > band_pp:
                    cat = "expected"
                else:
                    cat = "reverse"
                rows.append({
                    "params": {"pressure": pressure, "feedback": feedback, "cooldown": cooldown},
                    "seed": int(seed),
                    "value_pp": val,
                    "category": cat,
                    "reason": "界面静态样例生成值（非真实 ABM 扫描）",
                })
        return make_ok(req_id, {"rows": rows}, warnings=[FIXTURE_WARNING, "反例扫描当前使用界面样例数据，待接入真实引擎复核。"])

    def _op_retrieve(self, req_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        k = max(1, min(10, int(payload.get("k", 3))))
        as_of = payload.get("as_of")
        catalog = [
            {
                "id": "lit-noelle-1974",
                "text": "当个体感知自身意见属于少数派且可能遭遇孤立时，其公开发言意愿下降，形成沉默的螺旋（理论文献摘要，非史料）。",
                "account": "理论文献库 · Noelle-Neumann",
                "date": "1974-06-01",
                "url": "",
                "score": 0.94,
                "source": "fixture_theory",
            },
            {
                "id": "lit-groves-2009",
                "text": "总调查误差框架将估计误差拆解为覆盖误差、抽样误差、非应答误差与测量/报告误差，增大样本量不能消除覆盖误差。",
                "account": "理论文献库 · Groves et al.",
                "date": "2009-01-01",
                "url": "",
                "score": 0.91,
                "source": "fixture_theory",
            },
            {
                "id": "case-placeholder",
                "text": "真实 32.8 万条政务微博检索索引位于 engine 侧，当前为未接引擎的界面样例模式，不伪造历史博文内容。",
                "account": "系统提示（无真实语料挂载）",
                "date": "2026-12-28",
                "url": "",
                "score": 0.50,
                "source": "fixture_notice",
            },
        ]
        filtered = []
        for item in catalog:
            if as_of and item["date"] > str(as_of):
                continue
            filtered.append(item)
        if query:
            # Simple lexical bump for sample ordering
            filtered.sort(key=lambda it: (1 if any(w in it["text"] for w in query.split()) else 0, it["score"]), reverse=True)
        return make_ok(
            req_id,
            {"items": filtered[:k]},
            warnings=[FIXTURE_WARNING, "当前未挂载真实微博 FAISS 语料库；仅返回理论说明条目与状态提示。"],
        )
