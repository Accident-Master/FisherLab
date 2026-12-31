"""Frozen Evidence Ledger & deterministic placeholder hydration for FisherLab V3.4.3.

Design:
- Indexes ALL computed receipts (R1..R16), world_plan metadata, ODD+LLM fields,
  verified theory hypotheses, citations, and authorized qualitative interview quotes.
- Exposes deterministic slot hydration (`{{stat:...}}`, `{{sig:...}}`, `{{cite:...}}`,
  `{{verdict:...}}`) so BOTH offline and LLM-authored prose achieve 0% numeric
  hallucination and 0% fabricated references while preserving fluent academic style.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from . import theory_registry as tr

_SLOT_RE = re.compile(r"\{\{\s*([a-zA-Z_]+)\s*:\s*([a-zA-Z0-9_.\-]+)\s*\}\}")

OUTCOME_LABELS = {
    "y": "主指标",
    "attitude_bp": "私下态度（基点）",
    "trust_bp": "机构/一般信任（基点）",
    "y_happiness": "内禀幸福感（基点）",
    "happiness_bp": "内禀幸福感（基点）",
    "y_satisfaction": "事件满意度（基点）",
    "satisfaction_bp": "事件满意度（基点）",
    "y_impact": "动态网络影响分",
    "y_voice": "公开表达（二元）",
    "y_participation": "行动参与（二元）",
    "y_public": "公开支持（表达者）",
    "y_reach": "信息触达（二元）",
    "y_custom": "自定义指标",
    "blend": "态度/信任加权指标",
    "received": "当轮收件数",
    "expressed": "当轮公开表达",
    "completed": "已行动",
    "queued": "行动中",
    "blocked": "行动受阻",
    "acted": "进入行动/已行动",
    "seen": "实际获知",
    "out": "选定主结果",
    "digital_access": "数字便利",
    "cost_sensitivity": "成本敏感度",
    "peer_sensitivity": "同伴敏感度",
    "verify_tendency": "核验倾向",
    "att_delta": "态度净变化（基点）",
    "att_dist_delta": "偏离中点变化（基点）",
    "extreme_delta": "极端立场占比变化",
}

ESTIMATOR_LABELS = {
    "pooled_ols": "(1) 混池 OLS",
    "unit_fe": "(2) 个体固定效应",
    "twfe_id": "(3) 双向 FE (个体聚类)",
    "twfe_comm": "(4) 双向 FE (社区聚类)",
    "ols_controls": "(5) 控制特质+轮次 FE",
    "twfe_ref": "TWFE 参照",
    "csdid_dr": "CS (2021) DR",
    "bjs_imputation": "BJS (2024) 插补",
    "sa_iw": "SA (2021) 交互加权",
    "pooled": "混池 OLS",
    "unit": "个体固定效应",
    "TWFE": "双向 FE (社区聚类)",
    "ITT": "分派 ITT (主模型)",
    "CS": "CS 交错暴露 (主模型)",
    "early": "伪提前期检验",
    "baseline_trend": "基线信任×趋势",
}


def sig_stars(p: float | None) -> str:
    if p is None or not math.isfinite(p):
        return ""
    if p < 0.01:
        return "***"
    if p < 0.05:
        return "**"
    if p < 0.10:
        return "*"
    return ""


def fmt_num(v: Any, digits: int = 3) -> str:
    if v is None:
        return "—"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if not math.isfinite(x):
        return "—"
    if x == 0:
        return "0"
    if abs(x) < 0.001:
        return f"{x:.4f}" if abs(x) >= 0.0001 else f"{x:.2e}"
    if abs(x) >= 1000:
        return f"{x:,.2f}"
    return f"{x:.{digits}f}".rstrip("0").rstrip(".") if digits > 2 else f"{x:.{digits}f}"


def fmt_p(p: Any) -> str:
    if p is None:
        return "—"
    try:
        x = float(p)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(x):
        return "—"
    if x < 0.0001:
        return "<0.0001"
    return f"{x:.4f}"


def fmt_coef_cell(coef: Any, se: Any, p: Any) -> tuple[str, str]:
    if coef is None:
        return "—", ""
    def _fix3(v: Any) -> str:
        try:
            x = float(v)
        except (TypeError, ValueError):
            return str(v)
        if not math.isfinite(x):
            return "—"
        return f"{x:,.3f}" if abs(x) >= 1000 else f"{x:.3f}"
    c = f"{_fix3(coef)}{sig_stars(p if isinstance(p, (int, float)) else None)}"
    s = f"({_fix3(se)})" if se is not None else "(—)"
    return c, s


def _by_tool(receipts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(r.get("tool")): r for r in receipts if r.get("tool")}


def _evaluate_hypothesis(
    h: dict[str, Any],
    ev: dict[str, Any],
    th_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically evaluate each formal hypothesis against computed evidence & Stata tests."""
    tid = h["id"]
    soc_series = (ev.get("series") or [])
    last = soc_series[-1] if soc_series else {}
    paths = ev.get("paths") or []
    direct_n = ev.get("direct") or 0

    def _from_test(test_key: str, want_dir: str, fallback_text: str = "") -> tuple[str, str, str, str]:
        row = th_by_id.get(test_key)
        if not row or (row.get("rc") or 0) != 0 or row.get("coef") is None:
            reason = (row or {}).get("reason") or "观测或变异不足"
            return "无法判别", fallback_text or f"专项检验 {test_key} 不可估计（{reason}）。", "R15", "unavailable"
        coef = float(row["coef"])
        p = float(row["p"]) if row.get("p") is not None else 1.0
        n = int(row.get("n") or 0)
        se = row.get("se")
        p_txt = fmt_p(p)
        p_disp = f"p {p_txt}" if p_txt.startswith("<") else f"p = {p_txt}"
        detail = f"系数 = {fmt_num(coef, 4)}（SE = {fmt_num(se, 4)}，{p_disp}，N = {n}）。"
        if p >= 0.05:
            return "未达显著", detail + "在 5% 水平未拒绝零假设。", "R15", "null"
        is_match = (
            (want_dir == "negative" and coef < 0)
            or (want_dir == "positive" and coef > 0)
            or want_dir == "uncertain"
        )
        if is_match:
            lbl = "方向符合（实现内）" if h.get("is_driver") else "方向符合（模拟内）"
            return lbl, detail + "与假说预期方向一致。", "R15", "supported"
        return "方向相反", detail + "统计显著但与假说预期方向相反。", "R15", "contradicted"

    if tid == "spiral":
        n_min, n_maj = int(last.get("minor", 0)), int(last.get("major", 0))
        a, b = int(last.get("minor_speech", 0)), int(last.get("major_speech", 0))
        v, det, ref, code = _from_test(
            "spiral_gap",
            "negative",
            f"期末圈内少数表达 {a}/{n_min}，多数表达 {b}/{n_maj}；样本或变异不足未跑出回归。",
        )
        if code != "unavailable":
            det = f"少数表达 {a}/{n_min}，多数表达 {b}/{n_maj}；" + det
        inter = th_by_id.get("spiral_iso_inter")
        if inter and (inter.get("rc") or 0) == 0 and inter.get("coef") is not None:
            det += f" 孤立敏感度交互项 = {fmt_num(inter['coef'], 4)}（p = {fmt_p(inter.get('p'))}）。"
    elif tid == "polarization":
        v, det, ref, code = _from_test("pol_dist_change", "positive")
        ext = th_by_id.get("pol_extreme_change")
        if ext and (ext.get("rc") or 0) == 0 and ext.get("coef") is not None:
            det += f" 极端占比变化 = {fmt_num(ext['coef'], 4)}（p = {fmt_p(ext.get('p'))}）。"
    elif tid == "two_step":
        p_cnt = ev.get("path_count", len(paths))
        v2, det2, _, c2 = _from_test("two_step_att", "uncertain")
        if direct_n == 0:
            v, det, ref, code = "无法判别", "无机构直接投放记录，两级传播路径不可检验。", "R4", "unavailable"
        elif p_cnt > 0:
            v = "存在路径（实现内）" if h.get("is_driver") else "存在路径（待排除结构混杂）"
            det = f"追踪到可验证父收据的“机构→结构核心→跨圈居民”两跳路径 {p_cnt} 条。"
            if c2 != "unavailable":
                det += " 间接触达相对直达态度变化：" + det2
            ref, code = ("R15" if c2 != "unavailable" else "R4"), "supported"
        else:
            v, det, ref, code = "未观测到路径", f"存在 {direct_n} 次机构直投但两跳跨圈转发路径为 0。", "R4", "contradicted"
    elif tid == "zealot":
        fxd_n = int(last.get("fixed_aware", 0))
        if fxd_n == 0:
            v, det, ref, code = "无法判别", "本实验未启用坚定少数派（fixed_stance=1 知晓人数为 0），不构成该理论的反例或支持。", "R4", "unavailable"
        else:
            against = bool((h.get("params") or {}).get("against"))
            want = "negative" if against else "positive"
            v, det, ref, code = _from_test("zealot_outer_shift", want)
            det = f"已剔除 {fxd_n} 名坚定者本人；" + det
    elif tid == "threshold":
        v, det, ref, code = _from_test("threshold_peer", "positive")
        if code != "unavailable":
            det += "（注：同伴暴露可能受反射问题与同期公告混杂。）"
    elif tid == "admin_burden":
        v, det, ref, code = _from_test("burden_docs_blk", "negative")
        bc = th_by_id.get("burden_cost_blk")
        if bc and (bc.get("rc") or 0) == 0 and bc.get("coef") is not None:
            det += f" 成本敏感度→受阻 = {fmt_num(bc['coef'], 4)}（p = {fmt_p(bc.get('p'))}）。"
        if code == "unavailable" and bc and (bc.get("rc") or 0) == 0:
            coef, p = float(bc["coef"]), float(bc.get("p") or 1.0)
            v = "方向符合（模拟内）" if (p < 0.05 and coef > 0) else ("未达显著" if p >= 0.05 else "方向相反")
            ref, code = "R15", ("supported" if (p < 0.05 and coef > 0) else "null" if p >= 0.05 else "contradicted")
    elif tid == "loss_aversion":
        v, det, ref, code = _from_test("loss_cost", "negative")
        lv = th_by_id.get("loss_verify")
        if lv and (lv.get("rc") or 0) == 0 and lv.get("coef") is not None:
            det += f" 核验倾向→完成 = {fmt_num(lv['coef'], 4)}（p = {fmt_p(lv.get('p'))}）。"
    elif tid == "net_benefit":
        v, det, ref, code = _from_test("netb_digital", "positive")
        nc = th_by_id.get("netb_cost")
        if nc and (nc.get("rc") or 0) == 0 and nc.get("coef") is not None:
            det += f" 成本敏感度→完成 = {fmt_num(nc['coef'], 4)}（p = {fmt_p(nc.get('p'))}）。"
    else:
        # Custom director mechanism or imported external hypothesis
        v = "待定向检验"
        det = "已作为正式研究假说登记并纳入讨论；需结合对应通道与实验结果（见表 3、表 5）审慎判读。"
        ref = "R12"
        code = "exploratory"

    return {
        **h,
        "verdict": v,
        "verdict_code": code,
        "verdict_detail": det,
        "evidence_ref": ref,
    }


def build_odd_llm_rows(info: dict[str, Any], study_data: dict[str, Any], receipts: list[dict[str, Any]]) -> list[list[str]]:
    """Build standardized ODD+LLM protocol summary rows (Müller et al. 2013 + LLM extensions)."""
    soc = info.get("society") or {}
    wp = soc.get("plan") or {}
    reg = wp.get("network_regime") or {}
    ep = wp.get("event_profile") or {}
    cards = wp.get("cards") or []
    rows = [
        ["Overview · 目的", "研究问题", str(soc.get("question") or info.get("primary") or "虚拟社会事件响应机制研究")],
        ["Overview · 实体与尺度", "样本与时间跨度", f"N = {info.get('n', '—')} 名虚拟居民，R0–R{info.get('head', '—')}（第 {info.get('at', '—')} 轮公告；共同支持至 R{info.get('end', '—')}）"],
        ["Overview · 人口来源", "初始化微数据", str(wp.get("population") or "合成人口") + ("（含圈层异质合成先验，未覆写原始 CSS 字段）" if wp.get("community_profile") == "heterogeneous" else "")],
        ["Overview · 过程调度", "单轮阶段序列", "阶段 2 阅知投递 → 阶段 3 个体决策 → 阶段 4 公开表达/转发 → 阶段 7 内禀状态测量（自然期 r < at 严格零泄露）"],
        ["Design · 网络约束", "有向度上限与稀释", str(wp.get("network") or "传统网络") + (f"（ε={reg.get('epsilon_bp','—')}, α={float(reg.get('alpha_bp',0))/10000:.2f}）" if reg else "")],
        ["Design · 事件画像", "显著性与门槛", f"{ep.get('label_zh', ep.get('id', '默认事件'))}（archetype={ep.get('id', 'default')}）" if ep else "默认研究契约"],
        ["Design · 理论条件", "运行条件与机制卡", f"{wp.get('condition', 'natural')}；激活机制：{'、'.join(str(c.get('id')) for c in cards) if cards else '无（纯自然演化）'}"],
        ["LLM · 席位分配", "模型与规则混合比", f"模式={wp.get('mode', study_data.get('mode', '—'))}，每轮模型席位={wp.get('slots', 0)}，配额={wp.get('mix', '—')}，记录来源={soc.get('origins', {})}"],
        ["LLM · 规则语料", "离线对话池溯源", f"version={wp.get('rule_corpus_version', 'legacy')}；source={wp.get('rule_corpus_source', 'engine_default')}（防复读记忆启用）"],
        ["Details · 校验与证明", "形式化核验与缺失", f"Lean 局部核验 {soc.get('proofs', 0)} 批（不评判自然语言真实性或因果）；事件满意度在获知前严格 NA"],
        ["Details · 计量引擎", "统计与置换设置", "Stata 18 MP（csdid / did_imputation / eventstudyinteract / bacondecomp / reghdfe）；固定 500 次整段置换（种子 3321807）"],
        ["Details · 可复现性", "数据哈希", f"person_round SHA-256: {str(info.get('data_sha256') or '')[:20]}…；protocol: {str(soc.get('protocol') or '')[:20]}…"],
    ]
    return rows


def build_ledger(
    receipts: list[dict[str, Any]],
    study_data: dict[str, Any] | None = None,
    imported_theories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compile the single authoritative Evidence Ledger from receipts + study metadata."""
    study_data = study_data or {}
    by_tool = _by_tool(receipts)
    r4 = by_tool.get("did_baseline") or {}
    info = (r4.get("data") or {}).get("profile") or {}
    soc = info.get("society") or {}
    wp = soc.get("plan") or {}
    rand = info.get("design") == "random"
    main = info.get("main") or {}

    # Collect structured rows
    multi_rows = ((by_tool.get("multi_summary") or {}).get("data") or {}).get("rows") or []
    multi_by_out = {str(x.get("outcome")): x for x in multi_rows}
    post_rows = ((by_tool.get("post_desc") or {}).get("data") or {}).get("rows") or []
    rob_rows = ((by_tool.get("robust_estimators") or {}).get("data") or {}).get("rows") or []
    th_rows = ((by_tool.get("theory_tests") or {}).get("data") or {}).get("rows") or []
    th_by_id = {str(x.get("test_id")): x for x in th_rows}
    bc_rows = ((by_tool.get("bacon_diag") or {}).get("data") or {}).get("rows") or []
    perm = (by_tool.get("perm") or (by_tool.get("placebo_test") or {})).get("data") or {}
    ev_tests = ((by_tool.get("event") or by_tool.get("event_study") or {}).get("data") or {}).get("tests") or []
    stats_rows = ((by_tool.get("desc_stats") or {}).get("data") or {}).get("rows") or []
    base_rows = (r4.get("data") or {}).get("rows") or []
    robust_rows = ((by_tool.get("robustness") or {}).get("data") or {}).get("rows") or []
    chan_rows = ((by_tool.get("mechanism_tests") or {}).get("data") or {}).get("rows") or []
    sub_rows = ((by_tool.get("heterogeneity") or {}).get("data") or {}).get("rows") or []
    mod_rows = ((by_tool.get("moderation") or {}).get("data") or {}).get("rows") or []

    # Build formal hypotheses covering ALL active cards + custom + imported theories
    cards = wp.get("cards") or study_data.get("plans") or []
    raw_hyps = tr.build_hypotheses(cards, imported_theories, condition=str(wp.get("condition") or "natural"))
    hypotheses = [_evaluate_hypothesis(h, soc, th_by_id) for h in raw_hyps]

    # Build flat slot dictionary for deterministic hydration
    slots: dict[str, str] = {
        "meta.n": str(info.get("n") or study_data.get("n") or "—"),
        "meta.used": str(info.get("used") or "—"),
        "meta.at": str(info.get("at") or "—"),
        "meta.head": str(info.get("head") or study_data.get("r") or "—"),
        "meta.end": str(info.get("end") or "—"),
        "meta.unknown": str(info.get("unknown") or 0),
        "meta.never": str(info.get("never") or 0),
        "meta.social": str(info.get("social") or 0),
        "meta.institution": str(info.get("institution") or 0),
        "meta.design_zh": "随机分派 ITT" if rand else "交错暴露观察设计（Callaway–Sant'Anna）",
        "meta.primary_zh": OUTCOME_LABELS.get(info.get("dep") if info.get("dep") != "y" else "y_" + str(info.get("primary")), str(info.get("primary") or "主指标")),
        "main.coef": fmt_num(main.get("coef"), 3),
        "main.coef_star": f"{fmt_num(main.get('coef'), 3)}{sig_stars(main.get('p'))}" if main.get("coef") is not None else "—",
        "main.se": fmt_num(main.get("se"), 3),
        "main.p": fmt_p(main.get("p")),
        "main.lo": fmt_num(main.get("lo"), 3),
        "main.hi": fmt_num(main.get("hi"), 3),
        "main.n": str(int(main["n"])) if main.get("n") is not None else "—",
        "perm.p": fmt_p(perm.get("p")),
        "perm.extreme": str(perm.get("extreme") if perm.get("extreme") is not None else "—"),
        "perm.attempts": str(perm.get("attempts") or 0),
        "perm.seed": str(perm.get("seed") or 3321807),
    }
    for out_k, row in multi_by_out.items():
        slots[f"multi.{out_k}.coef"] = fmt_num(row.get("coef"), 3)
        slots[f"multi.{out_k}.coef_star"] = f"{fmt_num(row.get('coef'), 3)}{sig_stars(row.get('fdr_q') if row.get('fdr_q') is not None else row.get('p'))}" if row.get("coef") is not None else "—"
        slots[f"multi.{out_k}.se"] = fmt_num(row.get("se"), 3)
        slots[f"multi.{out_k}.p"] = fmt_p(row.get("p"))
        slots[f"multi.{out_k}.fdr_q"] = fmt_p(row.get("fdr_q"))
        slots[f"multi.{out_k}.holm_p"] = fmt_p(row.get("holm_p"))
        slots[f"multi.{out_k}.perm_p"] = fmt_p(row.get("perm_p"))
        slots[f"multi.{out_k}.perm_extreme"] = str(int(row["perm_extreme"])) if row.get("perm_extreme") is not None else "—"
        slots[f"multi.{out_k}.n"] = str(int(row["n"])) if row.get("n") is not None else "—"
    for tk, row in th_by_id.items():
        slots[f"theory.{tk}.coef"] = fmt_num(row.get("coef"), 4)
        slots[f"theory.{tk}.se"] = fmt_num(row.get("se"), 4)
        slots[f"theory.{tk}.p"] = fmt_p(row.get("p"))
        slots[f"theory.{tk}.n"] = str(int(row["n"])) if row.get("n") is not None else "—"
    for h in hypotheses:
        slots[f"verdict.{h['id']}"] = h["verdict"]
    for rr in rob_rows:
        est = str(rr.get("estimator"))
        slots[f"rob.{est}.coef"] = fmt_num(rr.get("coef"), 3)
        slots[f"rob.{est}.se"] = fmt_num(rr.get("se"), 3)
        slots[f"rob.{est}.p"] = fmt_p(rr.get("p"))

    # Collect approved citations whitelist
    available_cites = set(tr.CITATIONS.keys())
    # Authorized quotes
    quotes = list(soc.get("quotes") or [])

    ledger = {
        "schema": "fl-ledger-1",
        "info": info,
        "society": soc,
        "world_plan": wp,
        "rand": rand,
        "main": main,
        "perm": perm,
        "draws": ((by_tool.get("multi_summary") or {}).get("data") or {}).get("distributions", {}),
        "events": ((by_tool.get("event_study") or by_tool.get("event") or {}).get("data") or {}).get("rows", []),
        "ev_tests": ev_tests,
        "stats_rows": stats_rows,
        "base_rows": base_rows,
        "robust_rows": robust_rows,
        "chan_rows": chan_rows,
        "sub_rows": sub_rows,
        "mod_rows": mod_rows,
        "multi_rows": multi_rows,
        "multi_by_out": multi_by_out,
        "post_rows": post_rows,
        "rob_rows": rob_rows,
        "th_rows": th_rows,
        "th_by_id": th_by_id,
        "bc_rows": bc_rows,
        "hypotheses": hypotheses,
        "quotes": quotes,
        "odd_llm": build_odd_llm_rows(info, study_data, receipts),
        "slots": slots,
        "available_cites": sorted(available_cites),
        "receipt_ids": [str(r.get("receipt_id")) for r in receipts if r.get("receipt_id")],
        "by_tool": {k: v.get("receipt_id") for k, v in by_tool.items()},
    }
    ledger["digest"] = hashlib.sha256(
        json.dumps(
            {"slots": slots, "hyps": [(h["code"], h["id"], h["verdict"]) for h in hypotheses]},
            ensure_ascii=False, sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]
    return ledger


def hydrate_slots(text: str, ledger: dict[str, Any], cite_style: str = "gb", cite_order: dict[str, int] | None = None) -> tuple[str, list[str], list[str]]:
    """Replace `{{kind:key}}` deterministically. Returns (hydrated_text, used_cites, unresolved_slots)."""
    used_cites: list[str] = []
    unresolved: list[str] = []
    slots = ledger.get("slots") or {}
    cites_ok = set(ledger.get("available_cites") or [])

    def _sub(m: re.Match) -> str:
        kind, key = m.group(1), m.group(2)
        if kind == "cite":
            if key not in cites_ok:
                unresolved.append(m.group(0))
                return m.group(0)
            used_cites.append(key)
            if cite_order is not None and key not in cite_order:
                cite_order[key] = len(cite_order) + 1
            return tr.format_citation_inline(key, cite_style, cite_order)
        full_key = f"{kind}.{key}"
        if kind in ("stat", "val"):
            if key in slots:
                return slots[key]
        if full_key in slots:
            return slots[full_key]
        if key in slots:
            return slots[key]
        unresolved.append(m.group(0))
        return m.group(0)

    out = _SLOT_RE.sub(_sub, str(text or ""))
    return out, used_cites, unresolved


def build_references(used_cite_keys: list[str], cite_style: str = "gb", cite_order: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Build ordered, deduplicated reference list in GB/T 7714-2015, APA 7th, and BibTeX."""
    seen: list[str] = []
    for k in used_cite_keys:
        if k in tr.CITATIONS and k not in seen:
            seen.append(k)
    if cite_style == "apa":
        seen.sort(key=lambda k: (tr.CITATIONS[k]["authors_apa"].lower(), tr.CITATIONS[k]["year"]))
    elif cite_order:
        seen.sort(key=lambda k: cite_order.get(k, 9999))
    refs = []
    for i, k in enumerate(seen, 1):
        meta = tr.CITATIONS[k]
        refs.append({
            "key": k,
            "index": i,
            "journal": meta.get("journal", ""),
            "type": meta.get("type", "article"),
            "gb": tr.format_reference_entry(k, "gb", i),
            "apa": tr.format_reference_entry(k, "apa", None),
            "bibtex": tr.format_bibtex_entry(k),
        })
    return refs


def finalize_citations(report: dict[str, Any], cite_style: str = "gb") -> dict[str, Any]:
    """Single-pass strict reading-order citation canonicalizer.

    Guarantees GB/T 7714-2015 in-text citations appear STRICTLY as [1], [2], [3], ..., [N]
    on their first appearance from top to bottom (abstract -> sections -> appendix),
    with ZERO gaps, ZERO inversions, and 1:1 correspondence to report['references'].
    Works for BOTH raw `{{cite:key}}` tokens AND already-hydrated `[n]` tokens!
    """
    cite_style = "apa" if cite_style == "apa" else "gb"
    old_idx_to_key = {
        str(r["index"]): str(r["key"])
        for r in (report.get("references") or [])
        if r.get("index") and r.get("key") in tr.CITATIONS
    }
    order: dict[str, int] = {}
    used_keys: list[str] = []

    def _assign(key: str) -> str:
        if key not in tr.CITATIONS:
            return ""
        if key not in order:
            order[key] = len(order) + 1
            used_keys.append(key)
        return tr.format_citation_inline(key, cite_style, order)

    def _rewrite_text(txt: str) -> str:
        if not txt:
            return txt
        # Step 1: lift ANY previously rendered numeric `[old_n]` back to `{{cite:key}}` FIRST
        # so fresh `[1],[2],[3]...` numbers can NEVER be double-remapped!
        if cite_style == "gb" and old_idx_to_key:
            txt = re.sub(
                r"\[(\d{1,3})\](?!\()",
                lambda m: f"{{{{cite:{old_idx_to_key[m.group(1)]}}}}}" if m.group(1) in old_idx_to_key else m.group(0),
                txt,
            )
        # Step 2: resolve ALL `{{cite:key}}` tokens ONCE in strict left-to-right reading order
        if "{{cite:" in txt:
            txt = re.sub(
                r"\{\{\s*cite\s*:\s*([a-zA-Z0-9_.\-]+)\s*\}\}",
                lambda m: _assign(m.group(1)) if m.group(1) in tr.CITATIONS else m.group(0),
                txt,
            )
        return txt

    # Strict top-to-bottom reading order walk
    if isinstance(report.get("abstract"), str):
        # Match 《中国行政管理》 convention: keep [摘 要] citation-free ONLY when caller removed them;
        # if LLM emitted citations in abstract, still canonicalize monotonically!
        report["abstract"] = _rewrite_text(report["abstract"])
        report["executive_summary"] = report["abstract"]
    for sec in report.get("sections") or []:
        for blk in sec.get("blocks") or []:
            if not isinstance(blk, dict):
                continue
            bt = blk.get("type")
            if bt in ("p", "callout", "formula"):
                if isinstance(blk.get("text"), str):
                    blk["text"] = _rewrite_text(blk["text"])
            elif bt == "list":
                blk["items"] = [_rewrite_text(str(x)) for x in (blk.get("items") or [])]

    report["references"] = build_references(used_keys, cite_style, order)
    report["cite_style"] = cite_style
    return report
