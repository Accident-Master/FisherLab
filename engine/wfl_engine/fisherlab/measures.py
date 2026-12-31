"""Questionnaire validation, response simulation, weighted estimation, bias decomposition, and safe CSV export."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ..domain import bad_request, out_of_range
from .contracts import BPS_MAX, clip_bp, require_enum, require_int, rng_draw, sha256_digest

ITEM_TYPES = ("single", "multi", "likert5", "number", "open_text")
CONSTRUCT_BINDINGS = ("fact_aware", "fact_completed", "attitude_support", "blocked_reason", "open_feedback", "none")
RESPONSE_MODES = ("full", "selective", "none")
WORDING_MODES = ("neutral", "positive_lead", "negative_lead")
DISPOSITIONS = ("responded", "partial", "refused", "unreachable", "technical_error", "unsent")

CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def sanitize_csv_cell(value: Any) -> str:
    """Prevent spreadsheet formula injection on exported CSV cells."""
    s = "" if value is None else str(value)
    if s and s[0] in CSV_FORMULA_PREFIXES:
        return "'" + s
    return s


def default_questionnaire(target_action: str = "完成预约", *, include_extended: bool = False) -> Dict[str, Any]:
    """Return default 3-item (M1) or 5-item (full) policy questionnaire dynamically using target_action."""
    act = (target_action or "完成预约").strip()[:40]
    items: List[Dict[str, Any]] = [
        {
            "item_id": "Q1",
            "type": "single",
            "prompt": "截至本轮，你听说过这项安排吗？",
            "options": ["是", "否", "不确定"],
            "required": True,
            "allow_missing": ["dk", "refused"],
            "binding": "fact_aware",
            "skip_rules": [],
        },
        {
            "item_id": "Q2",
            "type": "single",
            "prompt": f"截至本轮，你是否已{act}？",
            "options": ["已完成", "申请中", "受阻", "未申请", "不清楚"],
            "required": True,
            "allow_missing": ["dk", "na", "refused"],
            "binding": "fact_completed",
            "skip_rules": [],
        },
        {
            "item_id": "Q3",
            "type": "likert5",
            "prompt": "你对这项安排的支持程度如何？（1=非常反对，5=非常支持）",
            "options": ["1", "2", "3", "4", "5"],
            "required": True,
            "allow_missing": ["dk", "refused"],
            "binding": "attitude_support",
            "skip_rules": [],
        },
    ]
    if include_extended:
        items.extend([
            {
                "item_id": "Q4",
                "type": "multi",
                "prompt": f"如果还没{act}，主要卡在哪些地方？（可多选）",
                "options": ["还没听说", "时间不方便", "操作步骤不清", "材料不齐", "排队名额不足", "暂不需要"],
                "required": False,
                "allow_missing": ["na", "refused"],
                "binding": "blocked_reason",
                "skip_rules": [],
            },
            {
                "item_id": "Q5",
                "type": "open_text",
                "prompt": "你最希望这项安排先改进什么？",
                "options": [],
                "required": False,
                "allow_missing": ["dk", "na", "refused"],
                "binding": "open_feedback",
                "skip_rules": [],
            },
        ])
    return {
        "questionnaire_id": "q-default-v1",
        "version": 1,
        "title": f"居民对“{act}”的了解与态度调查",
        "measurement_version": "fl-meas-1",
        "wording": "neutral",
        "anonymous": True,
        "bias_bp": 0,
        "items": items,
    }


def validate_questionnaire(q: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Validate 1..20 items, option uniqueness, binding validity, forward-only acyclic skip logic."""
    errors: List[str] = []
    if not isinstance(q, dict):
        return False, ["问卷定义必须是对象。"]
    items = q.get("items")
    if not isinstance(items, list) or not (1 <= len(items) <= 20):
        return False, ["题量必须在 1 到 20 题之间。"]

    ids: List[str] = []
    id_index: Dict[str, int] = {}
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            errors.append(f"第 {idx + 1} 题必须是对象。")
            continue
        iid = str(it.get("item_id", "")).strip()
        if not iid:
            errors.append(f"第 {idx + 1} 题缺少 item_id。")
            continue
        if iid in id_index:
            errors.append(f"题目编号重复：{iid}。")
            continue
        ids.append(iid)
        id_index[iid] = idx

        prompt = str(it.get("prompt", "")).strip()
        if not (1 <= len(prompt) <= 200):
            errors.append(f"题目 {iid} 题干长度须在 1–200 字。")
        itype = str(it.get("type", ""))
        if itype not in ITEM_TYPES:
            errors.append(f"题目 {iid} 类型非法：{itype!r}。")
        opts = it.get("options") or []
        if itype in ("single", "multi", "likert5"):
            if not isinstance(opts, list) or not (2 <= len(opts) <= 10):
                errors.append(f"题目 {iid} 选项数须在 2–10 个。")
            elif len(set(str(o).strip() for o in opts)) != len(opts):
                errors.append(f"题目 {iid} 存在同名选项。")
        binding = str(it.get("binding", "none"))
        if binding not in CONSTRUCT_BINDINGS:
            errors.append(f"题目 {iid} 绑定构念非法：{binding!r}。")

    # Validate skip rules strictly forward-only (eliminates cycles) & reachability
    adj: Dict[int, Set[int]] = {i: set() for i in range(len(items))}
    has_unconditional_skip: Set[int] = set()
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        iid = str(it.get("item_id", ""))
        rules = it.get("skip_rules") or []
        if not isinstance(rules, list):
            errors.append(f"题目 {iid} skip_rules 必须是数组。")
            continue
        for rule in rules:
            if not isinstance(rule, dict):
                errors.append(f"题目 {iid} 跳题规则格式非法。")
                continue
            target = str(rule.get("goto", "")).strip()
            if target == "END":
                if rule.get("when_value") in (None, "*"):
                    has_unconditional_skip.add(idx)
                continue
            if target not in id_index:
                errors.append(f"题目 {iid} 跳题目标不存在：{target!r}。")
                continue
            t_idx = id_index[target]
            if t_idx <= idx:
                errors.append(f"题目 {iid} 跳题只能指向后续题目（禁止回跳或循环至 {target}）。")
                continue
            adj[idx].add(t_idx)
            if rule.get("when_value") in (None, "*"):
                has_unconditional_skip.add(idx)
        if idx not in has_unconditional_skip and idx + 1 < len(items):
            adj[idx].add(idx + 1)

    # Reachability BFS from item 0
    if items:
        seen = {0}
        stack = [0]
        while stack:
            cur = stack.pop()
            for nxt in adj.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        for idx, it in enumerate(items):
            if idx not in seen and isinstance(it, dict):
                errors.append(f"题目 {it.get('item_id', idx)} 不可达（前序跳题阻断）。")

    return len(errors) == 0, errors


def attitude_to_likert5(attitude_bp: int) -> int:
    """Exact 5-equal-interval mapping: 0..1999->1, 2000..3999->2, 4000..5999->3, 6000..7999->4, 8000..10000->5."""
    a = clip_bp(int(attitude_bp))
    if a >= 8000:
        return 5
    return (a // 2000) + 1


def selective_response_prob_bp(profile: Dict[str, Any], state: Dict[str, Any]) -> int:
    """Spec §6.2.6: clamp(0.15 + 0.45*time_access + 0.25*express_prop + 0.10*aware, 0.05, 0.95)."""
    time_norm = int(profile.get("time_access", 5000)) / float(BPS_MAX)
    expr_prop = (BPS_MAX - int(profile.get("expression_threshold", 5000))) / float(BPS_MAX)
    aware = 1.0 if state.get("aware_at") is not None else 0.0
    p = 0.15 + 0.45 * time_norm + 0.25 * expr_prop + 0.10 * aware
    p = max(0.05, min(0.95, p))
    return int(round(p * BPS_MAX))


def _check_skip_match(rule: Dict[str, Any], val: Any) -> bool:
    wv = rule.get("when_value")
    if wv in (None, "*"):
        return True
    if isinstance(val, list):
        return str(wv) in [str(x) for x in val]
    return str(val) == str(wv)


def valid_value(it,entry):
    v=entry.get("value")
    mr=entry.get("missing_reason")
    if mr is not None:return mr in it.get("allow_missing",["dk","na","refused"]) and v is None
    ty=it["type"];opts=it.get("options",[])
    if ty=="single":return type(v)==str and v in opts
    if ty=="multi":return type(v)==list and 0<len(v)<=len(opts) and all(type(x)==str and x in opts for x in v) and len(set(v))==len(v)
    if ty=="likert5":return type(v)==int and 1<=v<=5
    if ty=="number":return type(v) in (int,float) and -1e12<=v<=1e12 and it.get("min",-1e12)<=v<=it.get("max",1e12)
    return ty=="open_text" and type(v)==str and 0<len(v.strip())<=300

def fl_answer(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Execute `fl_answer` for one frozen respondent (read-only snapshot!)."""
    resp = payload.get("frozen_respondent")
    q = payload.get("questionnaire")
    draws = payload.get("answer_draws") or {}
    proposals = payload.get("validated_proposals")
    response_mode = require_enum(str(payload.get("response_mode", "full")), "response_mode", RESPONSE_MODES)

    if not isinstance(resp, dict) or not isinstance(q, dict):
        raise bad_request("frozen_respondent and questionnaire are required")
    ok, errs = validate_questionnaire(q)
    if not ok:
        raise bad_request("invalid questionnaire: " + "; ".join(errs))

    profile = dict(resp.get("profile") or resp)
    state = dict(resp.get("state") or {})
    pid = str(profile.get("id", "unknown"))
    seed = require_int(payload.get("seed", 42), "seed", 0)
    rnd = int(state.get("current_round", payload.get("round", 0)))

    wording = str(q.get("wording", "neutral"))
    if wording not in WORDING_MODES:
        wording = "neutral"
    bias_bp = int(q.get("bias_bp", 0) or 0)
    bias_bp = max(-3000, min(3000, bias_bp))

    if proposals is not None: response_mode="full"
    # Determine response disposition
    if response_mode == "none":
        return {
            "person_id": pid,
            "disposition": "unreachable",
            "answers": {},
            "skip_reasons": {},
            "missing_reasons": {},
            "source": "rule",
            "evidence_ids": [],
            "response_prob_bp": 0,
        }
    if response_mode == "selective":
        p_resp = selective_response_prob_bp(profile, state)
        u_resp = int(draws.get("respond_u", rng_draw(seed, pid, rnd, "survey_resp", 0)))
        if u_resp >= p_resp:
            u_ref = int(draws.get("refuse_u", rng_draw(seed, pid, rnd, "survey_ref", 0)))
            disp = "refused" if u_ref < 4500 else "unreachable"
            return {
                "person_id": pid,
                "disposition": disp,
                "answers": {},
                "skip_reasons": {},
                "missing_reasons": {},
                "source": "rule",
                "evidence_ids": [],
                "response_prob_bp": p_resp,
            }
    else:
        p_resp = BPS_MAX

    model_values={}
    if proposals is not None:
        item_map={it["item_id"]:it for it in q["items"]}
        entries=proposals.get("answers") if isinstance(proposals,dict) else None
        if not isinstance(entries,list) or not 1<=len(entries)<=20:raise bad_request("invalid proposals")
        for entry in entries:
            iid=entry.get("item_id") if isinstance(entry,dict) else None
            if not isinstance(iid,str) or iid not in item_map or iid in model_values or not valid_value(item_map[iid],entry):
                raise bad_request("invalid proposal value")
            if not set(entry.get("evidence_ids",[])).issubset(payload.get("visible_receipt_ids",[])):raise bad_request("invalid evidence")
            model_values[iid]=entry

    # Transparent rule-based answer generation (NEVER modifies world state!)
    aware = state.get("aware_at") is not None
    svc = str(state.get("service_state", "none"))
    blocked_reason = state.get("blocked_reason")
    true_att = int(state.get("attitude_bp", 5000))

    # Optional explicit wording bias (default 0 => no effect)
    reported_att = true_att
    if bias_bp != 0:
        if wording == "positive_lead":
            reported_att = clip_bp(true_att + abs(bias_bp))
        elif wording == "negative_lead":
            reported_att = clip_bp(true_att - abs(bias_bp))

    answers_out = {}
    skip_reasons: Dict[str, str] = {}
    missing_out = {}
    items = q["items"]
    idx = 0
    while idx < len(items):
        it = items[idx]
        iid = str(it["item_id"])
        itype = str(it["type"])
        binding = str(it.get("binding", "none"))
        allow_m = set(it.get("allow_missing") or [])

        if proposals is not None:
            entry=model_values.get(iid,{})
            answers_out[iid]=entry.get("value")
            if answers_out[iid] is None:missing_out[iid]=entry.get("missing_reason","unanswered")
        elif binding == "fact_aware":
            answers_out[iid] = "是" if aware else "否"
        elif binding == "fact_completed":
            if not aware:
                answers_out[iid] = "未申请"
            elif svc == "completed":
                answers_out[iid] = "已完成"
            elif svc == "applied":
                answers_out[iid] = "申请中"
            elif svc == "blocked":
                answers_out[iid] = "受阻"
            else:
                answers_out[iid] = "未申请"
        elif binding == "attitude_support":
            if not aware and "dk" in allow_m and bool(q.get("unaware_dk", False)):
                answers_out[iid] = None
                missing_out[iid] = "dk"
            else:
                answers_out[iid] = attitude_to_likert5(reported_att)
        elif binding == "blocked_reason":
            if svc == "completed":
                answers_out[iid] = None
                missing_out[iid] = "na"
            else:
                reasons: List[str] = []
                if not aware:
                    reasons.append("还没听说")
                if int(profile.get("time_access", 5000)) < 4000:
                    reasons.append("时间不方便")
                if int(profile.get("digital_access", 5000)) < 4000:
                    reasons.append("操作步骤不清")
                if blocked_reason == "missing_docs":
                    reasons.append("材料不齐")
                if blocked_reason == "capacity_wait":
                    reasons.append("排队名额不足")
                if not reasons:
                    reasons.append("暂不需要")
                answers_out[iid] = reasons
        elif binding == "open_feedback":
            # Rule mode explicitly marks open-ended questions NA (never fabricates fake opinions!)
            answers_out[iid] = None
            missing_out[iid] = "na"
        else:
            # Unbound custom item in rule mode -> explicit NA (spec §6.2.3)
            answers_out[iid] = None
            missing_out[iid] = "na"

        if answers_out.get(iid) is not None and not valid_value(it,{"value":answers_out[iid]}):
            answers_out[iid]=None
            missing_out[iid]="na"
        # Apply forward skip logic
        jumped = False
        for rule in it.get("skip_rules") or []:
            if _check_skip_match(rule, answers_out.get(iid)):
                target = str(rule.get("goto", ""))
                if target == "END":
                    for rest in items[idx + 1 :]:
                        skip_reasons[str(rest["item_id"])] = f"由 {iid} 跳至结束"
                    idx = len(items)
                    jumped = True
                    break
                for j in range(idx + 1, len(items)):
                    if str(items[j]["item_id"]) == target:
                        for mid in items[idx + 1 : j]:
                            skip_reasons[str(mid["item_id"])] = f"由 {iid} 跳转至 {target}"
                        idx = j
                        jumped = True
                        break
                if jumped:
                    break
        if not jumped:
            idx += 1

    # Partial vs responded disposition check
    required_items = [it for it in items if it.get("required", False) and str(it["item_id"]) not in skip_reasons]
    req_answered = sum(1 for it in required_items if answers_out.get(str(it["item_id"])) is not None)
    if not required_items:
        disp = "responded" if any(v is not None for v in answers_out.values()) else "partial"
    elif req_answered == len(required_items):
        disp = "responded"
    elif req_answered > 0 or any(v is not None for v in answers_out.values()):
        disp = "partial"
    else:
        disp = "refused" if missing_out and set(missing_out.values())=={"refused"} else "partial"

    return {
        "person_id": pid,
        "disposition": disp,
        "answers": answers_out,
        "skip_reasons": skip_reasons,
        "missing_reasons": missing_out,
        "source": "deepseek" if proposals is not None else "rule",
        "evidence_ids": [eid for iid,entry in model_values.items() if iid in answers_out for eid in entry.get("evidence_ids",[])],
        "response_prob_bp": p_resp,
    }


def _sample_variance(vals: Sequence[float]) -> float:
    n = len(vals)
    if n < 2:
        return 0.0
    m = sum(vals) / n
    return sum((x - m) ** 2 for x in vals) / (n - 1)


def _weighted_mean(values: Sequence[float], weights: Sequence[float]) -> Optional[float]:
    w_sum = sum(weights)
    if not values or w_sum <= 0.0:
        return None
    return sum(w * y for w, y in zip(weights, values)) / w_sum


def compute_bias_decomposition(
    T: Optional[float],
    S: Optional[float],
    R: Optional[float],
    Y: Optional[float],
) -> Optional[Dict[str, float]]:
    """Exact decomposition: Y - T = (S - T) + (R - S) + (Y - R)."""
    if any(x is None for x in (T, S, R, Y)):
        return None
    assert T is not None and S is not None and R is not None and Y is not None
    sampling_cov = round(S - T, 6)
    nonresponse = round(R - S, 6)
    measurement = round(Y - R, 6)
    total = round(Y - T, 6)
    return {
        "T_population_true": round(T, 6),
        "S_sample_true": round(S, 6),
        "R_respondent_true": round(R, 6),
        "Y_reported": round(Y, 6),
        "sampling_coverage_diff": sampling_cov,
        "nonresponse_diff": nonresponse,
        "measurement_diff": measurement,
        "total_diff": total,
        "identity_check": round((sampling_cov + nonresponse + measurement) - total, 8),
    }


def fl_estimate(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Estimate item distributions, weighted means, FPC standard errors, and optional bias reveal."""
    manifest = payload.get("sample_manifest")
    responses = payload.get("responses")
    estimand = payload.get("estimand") or {}
    privacy_mode = str(payload.get("privacy_mode", "public"))
    if not isinstance(manifest, dict) or not isinstance(responses, list):
        raise bad_request("sample_manifest and responses are required")

    invited = list(manifest.get("invited") or [])
    incl_probs: Dict[str, Optional[float]] = dict(manifest.get("inclusion_probabilities") or {})
    strata_meta: Dict[str, Dict[str, Any]] = dict(manifest.get("strata") or {})
    method = str(manifest.get("method", "srs"))
    frame_n = int(manifest.get("frame_n", 0))
    design_ok = bool(manifest.get("design_inference_allowed", False))
    strata_of: Dict[str, str] = dict(payload.get("strata_of") or {})

    resp_by_pid = {str(r.get("person_id")): r for r in responses if isinstance(r, dict)}
    disp_counts: Dict[str, int] = {d: 0 for d in DISPOSITIONS}
    for pid in invited:
        r = resp_by_pid.get(pid)
        d = str(r.get("disposition", "unsent")) if r else "unsent"
        if d not in disp_counts:
            d = "technical_error"
        disp_counts[d] += 1

    sent_n = len(invited) - disp_counts["unsent"]
    complete_n = disp_counts["responded"]
    unit_resp_n = complete_n + disp_counts["partial"]
    completion_rate = round(complete_n / sent_n, 6) if sent_n > 0 else None
    unit_response_rate = round(unit_resp_n / sent_n, 6) if sent_n > 0 else None

    flags: List[str] = []
    if not design_ok:
        flags.append("NO_DESIGN_PROBABILITY")
    if disp_counts["technical_error"] > 0:
        flags.append("HAS_TECHNICAL_ERROR")
    if manifest.get("target_scope", "all") != "all":
        flags.append("SUBPOPULATION_FRAME")

    # Base weights = 1 / inclusion_prob (None for convenience/public)
    base_weights: Dict[str, float] = {}
    for pid in invited:
        p = incl_probs.get(pid)
        if p is not None and p > 0:
            base_weights[pid] = 1.0 / float(p)
        else:
            base_weights[pid] = 1.0

    # Stratum nonresponse adjustment weights (only when strata_of provided & stratum has >=1 respondent)
    adj_weights: Dict[str, Optional[float]] = {}
    zero_resp_strata: List[str] = []
    if strata_of:
        inv_by_h: Dict[str, int] = {}
        rsp_by_h: Dict[str, int] = {}
        for pid in invited:
            h = strata_of.get(pid, "default")
            inv_by_h[h] = inv_by_h.get(h, 0) + 1
            r = resp_by_pid.get(pid)
            if r and r.get("disposition") in ("responded", "partial"):
                rsp_by_h[h] = rsp_by_h.get(h, 0) + 1
        for pid in invited:
            h = strata_of.get(pid, "default")
            if rsp_by_h.get(h, 0) == 0:
                adj_weights[pid] = None
                if h not in zero_resp_strata:
                    zero_resp_strata.append(h)
            else:
                adj_weights[pid] = base_weights[pid] * (inv_by_h[h] / rsp_by_h[h])
    if zero_resp_strata:
        flags.append(f"ZERO_RESPONSE_STRATA:{','.join(sorted(zero_resp_strata))}")

    # Item-level aggregation
    item_id = str(estimand.get("item_id", "Q3"))
    selected_positive_values = estimand.get("positive_values")  # e.g. [4, 5] or ["已完成"]
    item_estimates: Dict[str, Any] = {}
    denominators: Dict[str, int] = {}

    # Gather all item IDs present
    all_item_ids: Set[str] = set()
    for r in responses:
        if isinstance(r, dict) and isinstance(r.get("answers"), dict):
            all_item_ids.update(str(k) for k in r["answers"].keys())
    if item_id:
        all_item_ids.add(item_id)

    for iid in sorted(all_item_ids):
        positive_values=selected_positive_values if iid==item_id else None
        valid_pairs: List[Tuple[str, Any, float]] = []
        missing_counts: Dict[str, int] = {}
        cat_counts: Dict[str, int] = {}
        for pid in invited:
            r = resp_by_pid.get(pid)
            if not r or r.get("disposition") not in ("responded", "partial"):
                continue
            ans_map = r.get("answers") or {}
            if iid not in ans_map or ans_map[iid] is None:
                mr = (r.get("missing_reasons") or {}).get(iid, "skipped" if iid in (r.get("skip_reasons") or {}) else "missing")
                missing_counts[mr] = missing_counts.get(mr, 0) + 1
                continue
            val = ans_map[iid]
            valid_pairs.append((pid, val, base_weights[pid]))
            if isinstance(val, list):
                for v in val:
                    sk = str(v)
                    cat_counts[sk] = cat_counts.get(sk, 0) + 1
            else:
                sk = str(val)
                cat_counts[sk] = cat_counts.get(sk, 0) + 1

        valid_n = len(valid_pairs)
        if iid in payload.get("open_items",[]): cat_counts.clear()
        denominators[iid] = valid_n
        suppressed = privacy_mode == "public" and 0 < valid_n < 5
        if suppressed:
            item_estimates[iid] = {
                "valid_n": valid_n,
                "suppressed": True,
                "note_zh": "样本量小于 5，已按公开隐私规则抑制细分。",
                "missing_counts": missing_counts,
            }
            continue

        # Categorical percentages (multi-select uses respondent valid_n so sum can exceed 100%)
        pct_map = {}
        if valid_n > 0:
            for k, c in sorted(cat_counts.items()):
                if privacy_mode == "public" and 0 < c < 5:
                    pct_map[k] = {"count": "<5", "pct": None, "suppressed": True}
                else:
                    pct_map[k] = {"count": c, "pct": round(100.0 * c / valid_n, 2), "suppressed": False}

        if valid_pairs and design_ok:
            den=sum(w for _,_,w in valid_pairs)
            for cat,x in pct_map.items():
                if not x.get("suppressed") and den:
                    count=sum(w for _,v,w in valid_pairs if cat in [str(z) for z in (v if isinstance(v,list) else [v])])
                    x["weighted_pct"]=round(100*count/den,2)
        num_vals = [float(v) for _, v, _ in valid_pairs if not isinstance(v, (bool, list, str)) and isinstance(v, (int, float))]
        num_weights = [w for _, v, w in valid_pairs if not isinstance(v, (bool, list, str)) and isinstance(v, (int, float))]
        unweighted_mean = round(sum(num_vals) / len(num_vals), 6) if num_vals else None
        weighted_mean = round(_weighted_mean(num_vals, num_weights), 6) if (num_vals and design_ok) else None
        median_val = None
        if num_vals:
            sv = sorted(num_vals)
            mid = len(sv) // 2
            median_val = sv[mid] if len(sv) % 2 == 1 else (sv[mid - 1] + sv[mid]) / 2.0

        # Binary positive indicator estimate if requested
        bin_vals: List[float] = []
        bin_weights: List[float] = []
        if positive_values is not None:
            pv_set = set(str(x) for x in positive_values)
            for _, v, w in valid_pairs:
                hit = 1.0 if (str(v) in pv_set if not isinstance(v, list) else any(str(x) in pv_set for x in v)) else 0.0
                bin_vals.append(hit)
                bin_weights.append(w)

        bin_unweighted = round(sum(bin_vals) / len(bin_vals), 6) if bin_vals else None
        bin_weighted = round(_weighted_mean(bin_vals, bin_weights), 6) if (bin_vals and design_ok) else None

        # FPC standard error strictly when conditions hold (full response + probability sample)
        se_val: Optional[float] = None
        se_note = ""
        target_y_vals = bin_vals if positive_values is not None else num_vals
        is_full_resp = (complete_n == len(invited) and unit_resp_n == len(invited) and valid_n == len(invited))
        if not design_ok:
            se_note = "非概率样本不报设计标准误。"
        elif not is_full_resp:
            se_note = "存在未答或部分回答，默认不报无偏 FPC 标准误。"
        elif method == "census":
            se_val = 0.0
            se_note = "完整普查设计误差为 0。"
        elif method == "srs" and len(target_y_vals) >= 2 and frame_n > 0:
            s2 = _sample_variance(target_y_vals)
            fpc = max(0.0, 1.0 - (len(target_y_vals) / frame_n))
            se_val = round(math.sqrt(fpc * s2 / len(target_y_vals)), 6)
            se_note = "简单随机完整应答 FPC 标准误。"
        elif method == "stratified" and strata_of:
            var_sum = 0.0
            ok_strat = True
            for h, meta in sorted(strata_meta.items()):
                N_h = int(meta.get("N_h", 0))
                n_h = int(meta.get("n_h", 0))
                if n_h == 0 or N_h == 0:
                    continue
                if n_h == N_h:
                    continue  # census stratum contributes 0
                if n_h < 2:
                    ok_strat = False
                    se_note = f"非普查层 {h} 样本量 {n_h}<2，无法计算分层 FPC 标准误。"
                    break
                ys_h: List[float] = []
                for idx_p, (pid, v, _) in enumerate(valid_pairs):
                    if strata_of.get(pid) == h:
                        if positive_values is not None:
                            ys_h.append(bin_vals[idx_p])
                        elif isinstance(v, (int, float)) and not isinstance(v, bool):
                            ys_h.append(float(v))
                if len(ys_h) < 2:
                    ok_strat = False
                    se_note = f"层 {h} 有效回答 <2，无法计算标准误。"
                    break
                s2_h = _sample_variance(ys_h)
                var_sum += ((N_h / frame_n) ** 2) * (1.0 - n_h / N_h) * s2_h / n_h
            if ok_strat and frame_n > 0:
                se_val = round(math.sqrt(max(0.0, var_sum)), 6)
                se_note = "分层完整应答 FPC 标准误。"
        else:
            se_note = "样本量或设计条件不满足标准误公式。"

        adjusted=None
        if num_vals and design_ok and strata_of and not zero_resp_strata:
            adjusted_pairs=[(float(x),adj_weights.get(pid)) for pid,x,_ in valid_pairs if type(x) in (int,float)]
            if adjusted_pairs and all(v for _,v in adjusted_pairs):
                adjusted=round(_weighted_mean(*zip(*adjusted_pairs)),6)
        item_estimates[iid] = {
            "adjusted_mean":adjusted,
            "valid_n": valid_n,
            "suppressed": False,
            "categories": pct_map,
            "unweighted_mean": unweighted_mean,
            "weighted_mean": weighted_mean,
            "median": median_val,
            "binary_unweighted": bin_unweighted,
            "binary_weighted": bin_weighted,
            "standard_error": se_val,
            "se_note_zh": se_note,
            "missing_counts": missing_counts,
        }

    # Optional researcher benchmark reveal (ONLY if explicitly supplied!)
    optional_benchmark = None
    bench_in = payload.get("benchmark_truth")
    if isinstance(bench_in, dict):
        decomp = compute_bias_decomposition(
            bench_in.get("T"),
            bench_in.get("S"),
            bench_in.get("R"),
            bench_in.get("Y"),
        )
        optional_benchmark = {
            "construct": str(bench_in.get("construct", estimand.get("construct", ""))),
            "decomposition": decomp,
            "note_zh": "仅对同一构念、同一快照、同一固定权重口径做分解；问卷支持与实际办成不可相减。",
        }

    return {
        "counts": {
            "frame_n": frame_n,
            "invited_n": len(invited),
            "sent_n": sent_n,
            "complete_n": complete_n,
            "unit_response_n": unit_resp_n,
            "dispositions": disp_counts,
            "completion_rate": completion_rate,
            "unit_response_rate": unit_response_rate,
        },
        "estimates": item_estimates,
        "denominators": denominators,
        "flags": flags,
        "optional_benchmark": optional_benchmark,
        "privacy_mode": privacy_mode,
        "design_inference_allowed": design_ok,
    }
