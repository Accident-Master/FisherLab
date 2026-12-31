"""Publication-grade offline scholarly manuscript composer & rubric scorer (V3.4.3).

Generates a complete Chinese computational social science paper aligned with
《经济研究》/《社会学研究》/ AER / ASR / ODD+LLM conventions:
- Structured Title, Abstract (300–450+ chars), Keywords
- 1. 引言与研究问题
- 2. 理论框架、文献对话与研究假说 (H1–Hk covering ALL 8 builtins + custom + imported)
- 3. 研究设计、识别策略与 ODD+LLM 模拟协议 (+ 表 1 描述统计与基线均衡)
- 4. 实证结果分析 (+ 表 2 渐进式并排网格回归表, 表 3 全量内禀指标 FDR, 图 1–3)
- 5. 机制检验与理论证据评估 (+ 表 4 假说—证据对照矩阵, 表 5 专项计量检验, 图 4)
- 6. 稳健性检验、安慰剂与异质性分析 (+ 多估计量交叉对比, Goodman-Bacon 诊断, 置换图)
- 7. 质性—量化三角互证：典型与反例访谈（仅引获准记录）
- 8. 结论、理论启示与研究局限
- 参考文献（GB/T 7714-2015 或 APA 7th，仅列正文实引核实条目）
- 附录 A：ODD+LLM 协议表与可复现回执清单

Every statistic and citation is hydrated directly from `evidence_ledger.py`. Zero fake
numbers, zero fabricated references, zero paid API calls in Track A.
"""

from __future__ import annotations

import math
import re
from typing import Any

from . import evidence_ledger as el
from . import paper_figures as pf
from . import theory_registry as tr


def _format_multi_model_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]], str]:
    """Build AER/《经济研究》-style side-by-side regression table (stacked coef*** / (SE))."""
    rand = ledger["rand"]
    rob_rows = [r for r in (ledger.get("rob_rows") or []) if (r.get("rc") or 0) == 0 and r.get("coef") is not None]
    if not rob_rows:
        # Fall back to baseline rows from R4 (`did_baseline`)
        rob_rows = [
            {
                "estimator": r.get("model"),
                "coef": r.get("coef"),
                "se": r.get("se"),
                "p": r.get("p"),
                "n": r.get("n"),
                "end_r": ledger["info"].get("end"),
                "r2": r.get("r2"),
            }
            for r in (ledger.get("base_rows") or [])
            if not r.get("rc") and r.get("coef") is not None
        ]
    if not rob_rows:
        return ["说明"], [["当前识别条件下无可用基准回归列"]], "注：" + ("；".join(ledger["info"].get("errors") or []) or "请核查样本变异、共同支持窗口及 Stata 日志。")

    headers = ["变量"] + [
        f"({i})\n" + str(ledger["slots"]["meta.primary_zh"]) + "\n"
        + el.ESTIMATOR_LABELS.get(str(r["estimator"]), str(r["estimator"])).removeprefix(f"({i}) ")
        for i, r in enumerate(rob_rows, 1)
    ]
    row_coef = ["分派效应（ITT）" if rand else "暴露相关变化"]

    row_n = ["N"]
    row_fe_id = ["Individual FE"]
    row_fe_t = ["Round FE"]
    row_cl = ["SE 设定"]
    row_r2 = ["R²"]

    for r in rob_rows:
        c_txt, s_txt = el.fmt_coef_cell(r.get("coef"), r.get("se"), r.get("p"))
        row_coef.append(c_txt + ("\n" + s_txt if s_txt and s_txt != "—" else ""))
        row_n.append(str(int(r["n"])) if r.get("n") is not None else "—")
        est = str(r.get("estimator") or "")
        has_id = est in ("unit_fe", "twfe_id", "twfe_comm", "twfe_ref", "unit", "TWFE", "ITT", "csdid_dr", "CS", "bjs_imputation", "sa_iw")
        has_t = est in ("twfe_id", "twfe_comm", "ols_controls", "twfe_ref", "TWFE", "ITT", "csdid_dr", "CS", "bjs_imputation", "sa_iw")
        row_fe_id.append("不适用" if est in ("csdid_dr", "CS") else ("YES" if has_id else "NO"))
        row_fe_t.append("不适用" if est in ("csdid_dr", "CS") else ("YES" if has_t else "NO"))
        if est in ("twfe_comm", "TWFE"):
            row_cl.append("社区聚类")
        elif est in ("csdid_dr", "CS"):
            row_cl.append("影响函数解析")
        elif est == "bjs_imputation":
            row_cl.append("BJS 保守解析")
        else:
            row_cl.append("个体聚类")
        row_r2.append(el.fmt_num(r.get("r2"), 3) if r.get("r2") is not None else "—")

    rows = [row_coef, row_fe_id, row_fe_t, row_cl, row_n, row_r2]
    note = (
        "注：括号内为标准误；*** p<0.01，** p<0.05，* p<0.1。"
        + (
            "随机分派轨道各列报告居民级原分派 ITT 估计，未按事后获知改组。"
            if rand
            else "交错暴露以 CS 的组别—时间比较为主，固定效应栏不适用于该估计量。TWFE 仅供诊断，其他列按可估条件列示。"
        )
    )
    return headers, rows, note


def _format_desc_stats_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    rows_raw = ledger.get("stats_rows") or []
    rand = ledger["rand"]
    if rand:
        headers = ["变量", "N", "均值", "标准差", "最小值", "中位数", "最大值", "处理组₀", "对照组₀", "SMD", "p 值"]
        rows = [
            [
                el.OUTCOME_LABELS.get(str(r.get("variable")), str(r.get("variable"))),
                str(int(r["n"])) if r.get("n") is not None else "—",
                el.fmt_num(r.get("mean"), 2),
                el.fmt_num(r.get("sd"), 2),
                el.fmt_num(r.get("min"), 2),
                el.fmt_num(r.get("median"), 2),
                el.fmt_num(r.get("max"), 2),
                el.fmt_num(r.get("treated"), 2),
                el.fmt_num(r.get("control"), 2),
                el.fmt_num(r.get("smd"), 3),
                el.fmt_p(r.get("p")),
            ]
            for r in rows_raw
        ]
    else:
        headers = ["变量", "N", "均值", "标准差", "最小值", "Q1", "中位数", "Q3", "最大值"]
        rows = [
            [
                el.OUTCOME_LABELS.get(str(r.get("variable")), str(r.get("variable"))),
                str(int(r["n"])) if r.get("n") is not None else "—",
                el.fmt_num(r.get("mean"), 2),
                el.fmt_num(r.get("sd"), 2),
                el.fmt_num(r.get("min"), 2),
                el.fmt_num(r.get("q25"), 2),
                el.fmt_num(r.get("median"), 2),
                el.fmt_num(r.get("q75"), 2),
                el.fmt_num(r.get("max"), 2),
            ]
            for r in rows_raw
        ]
    return headers, rows


def _format_multi_summary_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers = ["内禀指标", "N / 居民 (截止)", "主估计 (SE)", "95% CI", "原始 p", "BH-FDR q", "Holm p", "500 置换 p (尾数)", "状态"]
    rows = []
    reason_map = {
        "ok": "可估", "zero_variance": "无变异", "no_support": "支持不足",
        "no_obs": "无观测", "too_few_units": "完整轨迹不足", "perm_mismatch": "核对不符",
        "perm_or_coef_na": "无法推断",
    }
    for r in ledger.get("multi_rows") or []:
        ok = (r.get("rc") or 0) == 0 and r.get("reason") == "ok"
        c_txt, s_txt = el.fmt_coef_cell(r.get("coef"), r.get("se"), r.get("fdr_q") if r.get("fdr_q") is not None else r.get("p"))
        est_str = f"{c_txt}\n{s_txt}" if c_txt != "—" else "—"
        ci_str = f"[{el.fmt_num(r['lo'], 2)}, {el.fmt_num(r['hi'], 2)}]" if r.get("lo") is not None and r.get("hi") is not None else "—"
        perm_str = f"{el.fmt_p(r.get('perm_p'))} ({int(r.get('perm_extreme') or 0)}/{int(r.get('perm_attempts') or 0)})" if r.get("perm_p") is not None else "—"
        rows.append([
            el.OUTCOME_LABELS.get(str(r.get("outcome")), str(r.get("outcome"))),
            f"{int(r['n']) if r.get('n') is not None else '—'} / {int(r['units']) if r.get('units') is not None else '—'} (R{int(r['end_r']) if r.get('end_r') is not None else '—'})",
            est_str,
            ci_str,
            el.fmt_p(r.get("p")),
            el.fmt_p(r.get("fdr_q")),
            el.fmt_p(r.get("holm_p")),
            perm_str,
            "可估" if ok else reason_map.get(str(r.get("reason")), f"rc={r.get('rc')}"),
        ])
    return headers, rows


def _format_theory_matrix_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers = ["编号", "理论 / 机制", "研究角色", "核心可检预测", "实证判定", "关键证据摘要"]
    rows = []
    for h in ledger.get("hypotheses") or []:
        rows.append([
            h["code"],
            f"{h['name_zh']}（{h['discipline_zh']}）",
            h["status_zh"],
            h["prediction_zh"][:72] + ("…" if len(h["prediction_zh"]) > 72 else ""),
            h["verdict"],
            h["verdict_detail"],
        ])
    return headers, rows


def _format_theory_tests_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    test_names = {
        "spiral_gap": "沉默螺旋：少数派表达差",
        "spiral_iso_inter": "沉默螺旋：少数派×孤立敏感",
        "pol_dist_change": "群体极化：离中距离 Δ|att−5000|",
        "pol_extreme_change": "群体极化：极端占比变化",
        "two_step_att": "两级传播：间接触达态度差",
        "two_step_act": "两级传播：间接触达行动差",
        "zealot_outer_shift": "坚定少数：非坚定者态度净变化",
        "threshold_peer": "集体阈值：同伴暴露→行动(TWFE)",
        "burden_docs_blk": "行政负担：材料齐全→受阻",
        "burden_docs_cmp": "行政负担：材料齐全→已行动",
        "burden_cost_blk": "行政负担：成本敏感→受阻",
        "loss_cost": "损失厌恶：成本敏感→已行动",
        "loss_verify": "损失厌恶：核验倾向→已行动",
        "netb_digital": "净收益门槛：数字便利→已行动",
        "netb_cost": "净收益门槛：成本敏感→已行动",
    }
    headers = ["理论专项检验", "因变量", "核心项", "估计 (SE)", "95% CI", "p 值", "N", "状态"]
    rows = []
    for r in ledger.get("th_rows") or []:
        ok = (r.get("rc") or 0) == 0 and r.get("coef") is not None
        c_txt, s_txt = el.fmt_coef_cell(r.get("coef"), r.get("se"), r.get("p"))
        est_str = f"{c_txt}\n{s_txt}" if c_txt != "—" else "—"
        ci_str = f"[{el.fmt_num(r['lo'], 3)}, {el.fmt_num(r['hi'], 3)}]" if r.get("lo") is not None and r.get("hi") is not None else "—"
        rows.append([
            test_names.get(str(r.get("test_id")), str(r.get("test_id"))),
            el.OUTCOME_LABELS.get(str(r.get("outcome")), str(r.get("outcome"))),
            str(r.get("term") or "—"),
            est_str,
            ci_str,
            el.fmt_p(r.get("p")),
            str(int(r["n"])) if r.get("n") is not None else "—",
            "可估" if ok else f"不可估 ({r.get('reason')})",
        ])
    return headers, rows


def _format_bacon_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers = ["Goodman-Bacon 比较组", "权重", "2×2 DID 估计", "说明"]
    rows = []
    for r in ledger.get("bc_rows") or []:
        if (r.get("rc") or 0) != 0:
            return headers, [["未执行/不可分解", "—", "—", str(r.get("reason") or "需至少 2 个处理队列")]]
        name = str(r.get("comp_type") or "")
        label = name.lower().strip()
        if label.startswith(("late vs early", "later vs earlier")):
            note = "早期组已受处理，充当对照存在偏误风险"
        elif label.startswith(("early vs late", "earlier vs later")):
            note = "以尚未处理的晚期组为对照"
        elif "never" in label:
            note = "与窗口内未处理组比较"
        else:
            note = "仅供权重诊断"
        rows.append([name, el.fmt_num(r.get("weight"), 4), el.fmt_num(r.get("dd_est"), 3), note])
    return headers, rows


def _format_subgroup_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers = ["异质性分组 / 交互检验", "项", "估计 (SE)", "95% CI", "p 值", "N"]
    rows = []
    for r in ledger.get("sub_rows") or []:
        if r.get("rc"):
            continue
        c_txt, s_txt = el.fmt_coef_cell(r.get("coef"), r.get("se"), r.get("p"))
        ci_str = f"[{el.fmt_num(r['lo'], 2)}, {el.fmt_num(r['hi'], 2)}]" if r.get("lo") is not None and r.get("hi") is not None else "—"
        mod = str(r.get("model") or "")
        for sfx, lbl in (("_high", " · 高组"), ("_low", " · 低组"), ("_diff", " · 组间差异检验")):
            if mod.endswith(sfx):
                base_k = mod[: -len(sfx)]
                mod = el.OUTCOME_LABELS.get(base_k, base_k) + lbl
                break
        rows.append([mod, str(r.get("term") or "—"), f"{c_txt}\n{s_txt}", ci_str, el.fmt_p(r.get("p")), str(int(r["n"])) if r.get("n") is not None else "—"])
    return headers, rows


def _format_event_study_table(ledger: dict[str, Any], r_at: int) -> tuple[list[str], list[list[str]], str]:
    """Build ONE unified Pre + Ref(-1) + Post event-study & parallel-trends table."""
    from .journal import event_points
    entries = event_points(ledger.get("events") or [], r_at)
    if not entries:
        return [], [], ""
    headers = ["阶段", "相对期次", "原项", "估计系数 (β)", "标准误 (SE)", "95% 置信区间", "p 值", "样本量 N", "说明"]
    rows: list[list[str]] = []
    for t, row in entries:
        t_lbl = f"t = {t:+d}" if t > 0 else ("t = 0" if t == 0 else f"t = {t}")
        if row["is_ref"]:
            rows.append(["基准期 (Ref)", t_lbl, str(row.get("term") or "—") if row.get("term") != "ref(-1)" else "—", "0.0000", "—", "—", "—", str(int(row["n"])) if row.get("n") is not None else "—", "归一化基准期"])
            continue
        phase = "事前 (Pre)" if t < 0 else "事后 (Post)"
        if row.get("rc") or row.get("coef") is None:
            rows.append([phase, t_lbl, str(row.get("term") or ""), "—", "—", "—", "—", str(int(row["n"])) if row.get("n") is not None else "—", "不可估计"])
            continue
        c_txt, s_txt = el.fmt_coef_cell(row.get("coef"), row.get("se"), row.get("p"))
        ci = f"[{el.fmt_num(row['lo'], 2)}, {el.fmt_num(row['hi'], 2)}]" if row.get("lo") is not None and row.get("hi") is not None else "—"
        p_val = row.get("p")
        note_cell = "—"
        if p_val is not None:
            if t < 0:
                note_cell = "事前偏离 (p<0.05)" if float(p_val) < 0.05 else "未见显著偏离"
            else:
                note_cell = "显著变化 (p<0.05)" if float(p_val) < 0.05 else "不显著"
        rows.append([
            phase,
            t_lbl,
            str(row.get("term") or ""),
            c_txt,
            s_txt.strip("()"),
            ci,
            el.fmt_p(p_val),
            str(int(row["n"])) if row.get("n") is not None else "—",
            note_cell,
        ])

    for tst in (ledger.get("ev_tests") or []):
        t_name = str(tst.get("test") or "联合检验")
        t_zh = {"pre_F": "事前联合 F 检验", "cohort_pre": "队列事前 χ² 检验"}.get(t_name, t_name)
        tp = None if tst.get("rc") else tst.get("p")
        if tp is None:
            rows.append(["联合检验", "Pre 全期", t_zh, "—", "—", "—", "—", "—", "无有效联合检验结果"])
        else:
            stat_txt = f"{el.fmt_num(tst.get('stat'), 3)} (df={el.fmt_num(tst.get('df'), 0)})"
            verdict = "未拒绝事前系数联合为零" if float(tp) >= 0.05 else "存在事前偏离风险"
            rows.append(["联合检验", "Pre 全期", t_zh, stat_txt, "—", "—", el.fmt_p(tp), "—", verdict])

    note = "注：事前（Pre）与事后（Post）各期合并列示，基准期仅在模型明示时标出。星号：*** p<0.01，** p<0.05，* p<0.1。事前联合检验不显著不能证明平行趋势绝对成立。"
    return headers, rows, note


def _format_post_desc_table(ledger: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers = ["条件指标", "轮次", "有效 n", "均值", "SD", "中位数", "Q1", "Q3", "最小–最大"]
    rows = [
        [
            el.OUTCOME_LABELS.get(str(r.get("outcome")), str(r.get("outcome"))),
            f"R{int(r.get('round') or 0)}",
            str(int(r.get("n") or 0)),
            el.fmt_num(r.get("mean"), 2),
            el.fmt_num(r.get("sd"), 2),
            el.fmt_num(r.get("median"), 2),
            el.fmt_num(r.get("q25"), 2),
            el.fmt_num(r.get("q75"), 2),
            f"{el.fmt_num(r.get('min'), 1)}–{el.fmt_num(r.get('max'), 1)}",
        ]
        for r in (ledger.get("post_rows") or [])
    ]
    return headers, rows


def compute_deterministic_rubric(ledger: dict[str, Any]) -> dict[str, Any]:
    """Five-dimension peer-review rubric grounded in 《经济研究》/《社会学研究》/ ASR standards."""
    hyps = ledger.get("hypotheses") or []
    drivers = sum(1 for h in hyps if h.get("is_driver"))
    imported = sum(1 for h in hyps if h.get("status") == "imported_hypothesis")
    multi_ok = sum(1 for r in (ledger.get("multi_rows") or []) if (r.get("rc") or 0) == 0)
    th_ok = sum(1 for r in (ledger.get("th_rows") or []) if (r.get("rc") or 0) == 0)
    rob_ok = sum(1 for r in (ledger.get("rob_rows") or []) if (r.get("rc") or 0) == 0)
    perm_ok = len((ledger.get("perm") or {}).get("values", [])) == 500 and ledger["perm"].get("p") is not None
    bc_ok = any((r.get("rc") or 0) == 0 for r in (ledger.get("bc_rows") or []))
    sub_diff = any(str(r.get("model", "")).endswith("_diff") and not r.get("rc") for r in (ledger.get("sub_rows") or []))
    rand = ledger["rand"]

    s_theory = 3 + (1 if drivers or imported else 0) + (1 if len(hyps) >= 5 else 0)
    s_ident = (4 if rand else 3) + (1 if (perm_ok and (rand or rob_ok >= 2)) else 0)
    s_mech = 2 + (1 if th_ok >= 2 else 0) + (1 if th_ok >= 5 else 0) + (1 if len(ledger.get("quotes") or []) >= 1 else 0)
    s_rob = 2 + (1 if perm_ok else 0) + (1 if rob_ok >= 2 else 0) + (1 if (bc_ok or multi_ok >= 4) else 0)
    s_het = 2 + (1 if ledger.get("sub_rows") else 0) + (1 if sub_diff else 0) + (1 if multi_ok >= 4 else 0)

    dims = [
        {"name": "理论对话与假说", "score": min(5, s_theory), "note": f"正式登记 {len(hyps)} 条假说（含驱动机制 {drivers} 项、外部导入 {imported} 项），并区分实现内证据与自然涌现检验。"},
        {"name": "识别策略与边界", "score": min(5, s_ident), "note": "采用随机分派 ITT 与聚类/野生自助法。" if rand else "采用交错暴露 Callaway–Sant'Anna 估计并明示网络选择偏误与外溢边界。"},
        {"name": "机制检验厚度", "score": min(5, s_mech), "note": f"完成 {th_ok} 项理论专项计量检验与 {len(ledger.get('quotes') or [])} 条获准访谈三角互证。"},
        {"name": "稳健性与多重校正", "score": min(5, s_rob), "note": f"500 次置换={'已完成' if perm_ok else '未完成'}；可用交叉估计量 {rob_ok} 个；可检内禀指标 {multi_ok} 项（含 BH-FDR q 与 Holm p）。"},
        {"name": "异质性与组间检验", "score": min(5, s_het), "note": "已附正式组间差异交互检验（遵循 Gelman & Stern 2006）。" if sub_diff else "观察设计未混用双向固定效应交互项做伪因果调节；建议后续在随机或跨种子实验补充差异检验。"},
    ]
    overall = round(sum(d["score"] for d in dims) / len(dims), 2)
    recs = []
    if not sub_diff:
        recs.append("建议在随机对照实验或跨种子设计中补充正式组间差异检验（p_diff），避免仅比较各组各自显著性。")
    if len(ledger.get("quotes") or []) == 0:
        recs.append("可在本机复算时勾选附带获准访谈逐字稿，补强微观行动动机与宏观测量的三角互证。")
    if not drivers and not imported:
        recs.append("当前为纯自然演化基线；如要检验特定理论因果机制，可在导演系统启用机制卡或导入外部理论假说。")
    recs.append("建议配对运行 5–20 个独立随机种子以量化 Monte Carlo 抽样不确定性，并对激活机制运行零权重负控。")
    return {
        "source": "deterministic_rubric",
        "overall": overall,
        "dimensions": dims,
        "recommendations": recs,
    }


def compose_offline(
    ledger: dict[str, Any],
    cite_style: str = "gb",
) -> dict[str, Any]:
    """Build complete publication-structured offline manuscript (Track A, ¥0)."""
    cite_style = "apa" if cite_style == "apa" else "gb"
    info = ledger["info"]
    soc = ledger["society"]
    wp = ledger["world_plan"]
    ep = wp.get("event_profile") or {}
    reg = wp.get("network_regime") or {}
    rand = ledger["rand"]
    hyps = ledger["hypotheses"]
    cite_order: dict[str, int] = {}
    all_cites: list[str] = []

    # Hydrate numeric/verdict slots immediately, defer `{{cite:key}}` to single final reading-order pass!
    def _strip_cites_for_abs(raw: str) -> str:
        t = re.sub(r"\s*\{\{\s*cite\s*:[^}]+\}\}", "", raw)
        txt, _, _ = el.hydrate_slots(t, ledger, cite_style, None)
        return txt

    def p_slot(raw: str) -> str:
        # Preserve `{{cite:key}}` tokens verbatim so finalize_citations() numbers strictly [1],[2],[3]...
        saved: list[str] = []
        def _hold(m: re.Match) -> str:
            saved.append(m.group(0))
            return f"\x00C{len(saved) - 1}\x00"
        masked = re.sub(r"\{\{\s*cite\s*:\s*[a-zA-Z0-9_.\-]+\s*\}\}", _hold, raw)
        txt, _, _ = el.hydrate_slots(masked, ledger, cite_style, None)
        for idx, tok in enumerate(saved):
            txt = txt.replace(f"\x00C{idx}\x00", tok)
        return txt

    question = str(soc.get("question") or info.get("primary") or "社会事件信息传播与居民响应")
    n_ag = info.get("n") or 0
    r_head = info.get("head") or 0
    r_at = info.get("at") or 1
    r_end = info.get("end") or r_head
    event_lbl = str(ep.get("label_zh") or "公共事件/政策情境")
    regime_lbl = str(reg.get("label_zh") or "有向受限社交网络")
    cards = wp.get("cards") or []
    active_names = "、".join(h["name_zh"] for h in hyps if h.get("is_driver")) or "纯自然演化基线"
    imported_names = "、".join(h["name_zh"] for h in hyps if h.get("status") == "imported_hypothesis")
    primary_zh = ledger["slots"]["meta.primary_zh"]

    # Summarize tested multi-outcomes honestly (never hiding nulls!)
    multi_rows = ledger.get("multi_rows") or []
    sig_multi = [
        r for r in multi_rows
        if (r.get("rc") or 0) == 0 and r.get("fdr_q") is not None and float(r["fdr_q"]) < 0.05
    ]
    null_multi = [
        r for r in multi_rows
        if (r.get("rc") or 0) == 0 and (r.get("fdr_q") is None or float(r["fdr_q"]) >= 0.05)
    ]
    unest_multi = [r for r in multi_rows if (r.get("rc") or 0) != 0]

    # Build abstract (320–480 Chinese chars; citation-free per 《中国行政管理》 convention)
    abs_parts = [
        f"本文依托 FisherLab 虚拟社会实验室，围绕「{question}」（事件原型：{event_lbl}）开展计算社会科学模拟与面板计量检验。",
        f"实验构建包含 {n_ag} 名虚拟居民的{regime_lbl}，",
        f"以 R0 为基线，观察至 R{r_head}。研究方案规定第 {r_at} 轮正式发布通告，此前为自然交互期。",
        (
            "研究沿用原随机分派处理与干预后交互项估计意向处理效应（ITT），"
            if rand
            else "针对交错获知的观察面板，研究以 Callaway–Sant'Anna 双重稳健组别-时间差分估计量为核心识别工具，在满足识别条件时辅以 Borusyak 等插补法与 Sun–Abraham 交互加权法交叉检验，"
        ),
        "对可估计的内禀指标采用 Benjamini–Hochberg FDR 校正，仅在 500 次整段置换（种子 3321807）全部通过核验时报告经验 p 值。",
        (
            f"在共同支持窗口 R0–R{r_end} 内，主指标（{primary_zh}）的估计系数为 {{{{stat:main.coef_star}}}}（SE={{{{stat:main.se}}}}，p={{{{stat:main.p}}}}，500 次置换经验 p={{{{stat:perm.p}}}}）；"
            if ledger["main"]
            else "当前识别窗口内主模型不可估计，详见表 2 与主模型回执；"
        ),
        (
            f"多指标全量检验显示 {len(sig_multi)} 项在 FDR q<0.05 水平显著，{len(null_multi)} 项未达显著，{len(unest_multi)} 项不可估计。"
            if multi_rows
            else ""
        ),
        "本文进一步结合所选与导入理论（" + (active_names + ("；外部导入：" + imported_names if imported_names else "")) + "）开展机制检验" + ("与模拟访谈对照" if ledger.get("quotes") else "") + "，明确界定模拟内部机制证据与现实因果外推之间的边界。",
    ]
    abstract = _strip_cites_for_abs("".join(abs_parts))
    keywords = [
        "计算社会科学",
        event_lbl.split("（")[0][:8],
        "交错双重差分" if not rand else "随机对照 ITT",
        "多重检验校正",
        *[h["name_zh"] for h in hyps[:2]],
    ]
    keywords = list(dict.fromkeys(k for k in keywords if k))[:6]

    # Section 1: Introduction
    s1_blocks = [
        {"type": "p", "text": p_slot(
            f"围绕「{question}」所体现的微观行动与宏观舆论演化张力，传统横截面问卷与宏观汇总指标往往难以同时观测个体信息获知时序、社会网络转播链条以及“私下态度—公开表达—实际行动”的动态分离。"
            f"借助受控的计算社会科学实验平台（遵循 ODD+D 人类决策建模文档规范 {{{{cite:muller2013}}}}），研究者得以在可复现的数字沙箱中追踪事件冲击后的扩散过程、内禀状态演化与竞争性理论机制的微观足迹。"
        )},
        {"type": "p", "text": p_slot(
            f"本次实验设定为「{event_lbl}」情境，在 {n_ag} 名居民构成的「{regime_lbl}」中观察 R0–R{r_head} 共 {r_head} 轮演化，"
            f"于第 {r_at} 轮启动正式事件公告。理论条件方面，本实验采用「{active_names}」作为核心关注框架"
            + (f"，并显式登记用户外部导入假说「{imported_names}」作为待检理论参照。" if imported_names else "。")
        )},
        {"type": "p", "text": p_slot(
            "相较于仅展示单一结果曲线的传统模拟演示，本文在方法与写作上做出三项改进："
            "第一，强制自然交互期零泄露与有向度上限约束，使扩散差异源于明确的事件特征与社会结构而非任意广播；"
            "第二，对全部具备事前事后观测的内禀属性执行统一口径的 Stata 18 MP 面板估计、多估计量交叉稳健性检验与 500 次整段置换，并通过 Benjamini–Hochberg FDR q 值控制多重发现偏误 {{cite:bh1995}}；"
            "第三，将所选与导入理论转化为可证伪的正式研究假说矩阵（H1–H" + str(len(hyps)) + "），严格区分“程序写入的驱动机制（实现内证据）”与“未强加干预下的自然涌现证据”，杜绝以模拟逼真度冒充现实因果证实。"
        )},
    ]

    # Section 2: Theoretical Framework & Hypotheses
    s2_blocks: list[dict[str, Any]] = [
        {"type": "p", "text": p_slot(
            "在计算社会科学范式下，理论的价值不在于为模拟结果事后贴标签，而在于事前界定可观察的传导通道、预期符号与可证伪边界。"
            f"本节围绕本次实验关联的全部 {len(hyps)} 项理论视角（含主动启用的驱动机制、经典对照基准以及外部导入假说），逐条提出研究假说与竞争性解释。"
        )},
    ]
    for h in hyps:
        cite_str = " ".join(f"{{{{cite:{ck}}}}}" for ck in (h.get("cite_keys") or []))
        ref_disp = p_slot(cite_str) if cite_str else str(h.get("custom_ref_zh") or "")
        s2_blocks.append({
            "type": "p",
            "text": (
                f"{h['code']}（{h['name_zh']}｜{h['discipline_zh']}｜{h['status_zh']}）："
                f"{h['proposition_zh']} {ref_disp} 据此提出待检预测：{h['prediction_zh']}"
                f" 证伪/不可判条件：{h['falsification_zh']} 主要竞争解释：{h['competing_zh']}"
            ),
        })

    # Section 3: Research Design, Identification & ODD+LLM
    ident_formula = (
        "Y_{it} = α_i + λ_t + β · (T_i × Post_t) + ε_{it}"
        if rand
        else "ATT(g, t) = E[Y_t(g) − Y_t(0) | G_i = g]"
    )
    desc_h, desc_r = _format_desc_stats_table(ledger)
    s3_blocks: list[dict[str, Any]] = [
        {"type": "p", "text": p_slot(
            f"研究数据导出自 FisherLab 已提交快照（人口来源：{wp.get('population') or '合成人口'}；"
            f"初始有向边 {wp.get('edges', '—')} 条，跨圈边 {wp.get('cross', '—')} 条；"
            f"网络体制：{wp.get('network', '有向受限网络')}）。"
            "借鉴社会影响理论的权重稀释思想 {{cite:latane1981}} 与有界信任模型 {{cite:hegselmann2002}}，"
            "居民仅从有限入度邻居中接收公开表达，并依观点距离执行同化、忽略或排斥更新。"
        )},
        {"type": "formula", "number": "1", "latex": ident_formula, "text": p_slot(
            "识别策略：" + (
                "采用原随机分派处理组与干预后交互项估计意向处理效应（ITT），不按事后获知状态重新分组以避免后处理选择偏误。"
                if rand
                else "因事件获知时间取决于网络位置与接触过程，存在内生性风险；采用交错暴露双重差分估计量 {{cite:cs2021}}，仅比较首次获知队列与尚未/从未获知对照，并将结果严格界定为“模拟中的暴露相关变化”而非外生现实因果。"
            )
        )},
        {"type": "callout", "tone": "warn", "title": "内禀属性与缺失值处理原则", "text":
            "一般模拟幸福感（happiness_bp，0–10000）自 R0 起连续演化，可进入事前事后差分回归；"
            "事件/政策满意度（satisfaction_bp）在居民首次获知前严格保持 NA，绝不填 0 冒充事前基线，仅在获知后进入条件描述统计（表 3b）。"
            "表 1 汇总了核心变量的分布特征" + ("与随机基线平衡性（SMD 与不等方差 Welch t 检验）。" if rand else "。")
        },
        {
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("desc_stats", "R3"),
            "table_kind": "desc_stats",
            "caption": "表1 核心变量描述统计" + ("与基线均衡检验" if rand else ""),
            "note": "注：基点变量取值范围为 0–10000；二元变量（received / expressed / completed）取值为 0 或 1；未获知前事件满意度保持 NA。",
            "headers": desc_h,
            "rows": desc_r,
        },
    ]

    # Section 4: Empirical Results (Side-by-side table + Multi-outcome FDR + Event Study)
    mm_h, mm_r, mm_note = _format_multi_model_table(ledger)
    ms_h, ms_r = _format_multi_summary_table(ledger)
    s4_blocks: list[dict[str, Any]] = [
        {"type": "p", "text": p_slot(
            f"表 2 并列汇报主结果变量（{primary_zh}）在渐进设定与替代估计量下的基准回归结果。"
            + (
                f"在共同支持窗口 R0–R{r_end} 内，主模型估计系数为 {{{{stat:main.coef_star}}}}（标准误 {{{{stat:main.se}}}}，95% 置信区间 [{{{{stat:main.lo}}}}, {{{{stat:main.hi}}}}]，p={{{{stat:main.p}}}}，观测值 N={{{{stat:main.n}}}}）。"
                if ledger["main"]
                else "由于样本变异或支持窗口限制，主模型在当前设定下未能获得有效估计，详见主模型回执。"
            )
            + ("表 3 同步汇报各内禀指标的回归、置换检验与多重检验校正结果 {{cite:bh1995}}。" if ms_r else "本次无可报告的多指标检验结果。")
        )},
        {
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("robust_estimators") or ledger["by_tool"].get("did_baseline", "R4"),
            "table_kind": "multi_model",
            "caption": f"表2 基准回归结果（因变量：{primary_zh}）",
            "note": mm_note,
            "headers": mm_h,
            "rows": mm_r,
        },
    ]
    if ms_r:
        sig_names = "、".join(el.OUTCOME_LABELS.get(str(r["outcome"]), str(r["outcome"])) for r in sig_multi) or "无"
        null_names = "、".join(el.OUTCOME_LABELS.get(str(r["outcome"]), str(r["outcome"])) for r in null_multi) or "无"
        s4_blocks.append({
            "type": "p",
            "text": p_slot(
                f"表 3 结果显示：经 Benjamini–Hochberg FDR 多重校正后（q < 0.05），达到统计显著的指标包括【{sig_names}】；"
                f"未拒绝零假设的指标包括【{null_names}】"
                + (f"；另有 {len(unest_multi)} 项指标因无 R0 基线或无变异如实拒估。" if unest_multi else "。")
                + "全部可检指标均如实并列，不因显著与否做任何删减。"
            ),
        })
        s4_blocks.append({
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("multi_summary", "R12"),
            "table_kind": "multi_summary",
            "caption": "表3 全量内禀指标汇总表（含 BH-FDR q 与 500 次置换）",
            "note": "注：固定种子 3321807；置换按居民整段轨迹交换分配/队列标签，双侧经验 p 使用 (尾数+1)/501 修正。*** q<0.01，** q<0.05，* q<0.1。",
            "headers": ms_h,
            "rows": ms_r,
        })
        forest_svg = pf.forest_multi_svg(ledger["multi_rows"])
        if forest_svg:
            s4_blocks.append({
                "type": "receipt_chart",
                "receipt_id": ledger["by_tool"].get("multi_summary", "R12"),
                "caption": "图1 内禀指标估计及其区间（按各自标准误缩放）",
                "svg": forest_svg,
            })

    # Dynamic event study chart + unified Pre/Post parallel-trends table from existing R5 receipt
    ev_id = ledger["by_tool"].get("event_study") or ledger["by_tool"].get("event")
    ev_svg = pf.event_svg(ledger.get("events", []), r_at)
    ev_h, ev_r, ev_note = _format_event_study_table(ledger, r_at)
    if ev_id and (ev_svg or ev_r):
        pre_tests = ledger.get("ev_tests") or []
        pre_msg = "；".join(
            f"{t.get('test')} 统计量={el.fmt_num(t.get('stat'), 3)}（df={el.fmt_num(t.get('df'), 0)}，p={el.fmt_p(t.get('p'))}）"
            for t in pre_tests if not t.get("rc") and t.get("p") is not None
        ) or "Stata 未返回有效的事前联合检验 p 值，无法判断。"
        s4_blocks.append({
            "type": "p",
            "text": f"表 2b 按相对期次列出事前与事后估计。事前联合检验考察可检验的事前差异是否同时为零。{pre_msg} 即使未拒绝零假设，也不能证明平行趋势成立。",
        })
        if ev_r:
            s4_blocks.append({
                "type": "receipt_table",
                "receipt_id": ev_id,
                "table_kind": "event_study",
                "caption": "表2b 事件研究与平行趋势检验（事前 Pre 与事后 Post 合并表）",
                "note": ev_note,
                "headers": ev_h,
                "rows": ev_r,
            })
        if ev_svg:
            s4_blocks.append({
                "type": "receipt_chart",
                "receipt_id": ev_id,
                "svg": ev_svg,
                "note": "注：折线连接相邻可估计期，空心点表示归一化基准，竖线表示逐点 95% 置信区间。缺少估计时断线。",
                "caption": "图2 事件研究与平行趋势动态连线图（相对公告/首次获知轮次）",
            })

    # Post-awareness satisfaction trajectory
    if ledger.get("post_rows"):
        pd_h, pd_r = _format_post_desc_table(ledger)
        sat_svg = pf.post_satisfaction_svg(ledger["post_rows"])
        if sat_svg:
            s4_blocks.append({
                "type": "receipt_chart",
                "receipt_id": ledger["by_tool"].get("post_desc", "R13"),
                "caption": "图3 知晓后事件满意度均值 ± 1 SD 轨迹",
                "svg": sat_svg,
            })
        s4_blocks.append({
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("post_desc", "R13"),
            "caption": "表3b 知晓后事件满意度与条件指标逐轮描述统计",
            "note": "注：本表仅统计已获知或当轮表达居民的条件分布，不纳入事前事后 DID 回归。",
            "headers": pd_h,
            "rows": pd_r,
        })

    # Section 5: Mechanism Tests & Theoretical Evaluation Matrix
    tm_h, tm_r = _format_theory_matrix_table(ledger)
    tt_h, tt_r = _format_theory_tests_table(ledger)
    s5_blocks: list[dict[str, Any]] = [
        {"type": "p", "text": p_slot(
            "本节将实证计量结果逐一映射回第二节提出的研究假说（表 4），并汇报针对八套经典理论的专项计量检验（表 5）。"
            "特别遵循方法论审慎原则：若某理论已被设为当前实验的「驱动机制（driver）」，则即便观察到与预测一致的统计结果，也仅代表规则实现在微观—宏观层面的内部一致性（实现内证据），而非对该理论现实效度的独立验证。"
        )},
        {
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("theory_tests") or "R4",
            "table_kind": "theory_matrix",
            "caption": "表4 理论研究假说—实证证据对照评估矩阵",
            "note": "注：证据角色严格区分“驱动模拟（实现内）”、“自然涌现对照检验”与“外部导入假说”。",
            "headers": tm_h,
            "rows": tm_r,
        },
    ]
    if tt_r:
        s5_blocks.append({
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("theory_tests", "R15"),
            "table_kind": "theory_tests",
            "caption": "表5 八大经典理论专项机制计量检验",
            "note": "注：括号内为稳健或个体聚类标准误；*** p<0.01，** p<0.05，* p<0.1。受反射问题与选择性接触影响，机制系数应作关联诊断解释。",
            "headers": tt_h,
            "rows": tt_r,
        })
    soc_series = soc.get("series") or []
    pol_svg = pf.polarization_dist_svg(soc_series)
    if pol_svg:
        s5_blocks.append({
            "type": "receipt_chart",
            "receipt_id": ledger["by_tool"].get("did_baseline", "R4"),
            "caption": "图4a 私下态度分布基线（R0）与期末（R" + str(r_head) + "）对比",
            "svg": pol_svg,
        })
    sp_svg = pf.spiral_gap_svg(soc_series)
    if sp_svg:
        s5_blocks.append({
            "type": "receipt_chart",
            "receipt_id": ledger["by_tool"].get("did_baseline", "R4"),
            "caption": "图4b 沉默的螺旋：各轮多数派与少数派公开表达率轨迹",
            "svg": sp_svg,
        })

    # Section 6: Robustness, Placebo, Bacon & Heterogeneity
    s6_blocks: list[dict[str, Any]] = [
        {"type": "p", "text": p_slot(
            "为验证基准估计是否受特定估计量设定、交错处理负权重或偶然随机波动驱动，本节说明三项检验口径，实际可估项以回执为准："
            "（1）在观察设计下对比 Callaway–Sant'Anna (2021) {{cite:cs2021}}、Borusyak 等 (2024) 插补法 {{cite:bjs2024}} 与 Sun–Abraham (2021) {{cite:sa2021}} 交叉估计，并借助 Goodman-Bacon (2021) 分解诊断 TWFE 比较权重 {{cite:gb2021}}；"
            + ("（2）固定居民整段轨迹进行 500 次置换（种子 3321807），主指标经验 p 值为 {{stat:perm.p}}（双侧极端尾数 {{stat:perm.extreme}}/{{stat:perm.attempts}}）；"
               if (ledger.get("perm") or {}).get("p") is not None else "（2）主指标没有通过完整核验的置换分布，不报告经验 p 值；")
            +
            "（3）在基线异质性分析中遵循 Gelman 与 Stern (2006) 的统计警示——不得仅因某子组显著而另一子组不显著就宣称存在异质性，必须依靠正式组间差异交互检验 {{cite:gelman2006}}。"
        )},
    ]
    perm_id = ledger["by_tool"].get("placebo_test") or ledger["by_tool"].get("perm")
    panels = pf.permutation_panels(ledger.get("multi_rows") or [], ledger.get("draws") or {}, ledger.get("perm") or {})
    if panels:
        s6_blocks.append({
            "type": "receipt_chart",
            "receipt_id": ledger["by_tool"].get("multi_summary") if ledger.get("draws") else perm_id,
            "caption": "图5  安慰剂检验" if not rand else "图5  随机分派置换检验",
            "svg": panels,
            "note": "注：曲线为置换估计的核密度，底部短线标出各次估计，竖线为原估计。各图横轴独立。每项固定 500 次，双侧经验 p 按加一法计算。" + ("观察性伪队列只用于诊断。" if not rand else ""),
        })
    elif perm_id:
        s6_blocks.append({"type":"p","text":"置换记录不完整或不可核验，未绘制置换分布。"})
    bc_h, bc_r = _format_bacon_table(ledger)
    if not rand and bc_r:
        s6_blocks.append({
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("bacon_diag", "R16"),
            "table_kind": "bacon_diag",
            "caption": "表6 Goodman-Bacon (2021) 交错处理 TWFE 权重分解诊断",
            "note": "注：仅用于诊断传统双向固定效应中“晚处理 vs 早处理”禁用比较可能引发的偏误权重；不作为主因果估计。",
            "headers": bc_h,
            "rows": bc_r,
        })
    sub_h, sub_r = _format_subgroup_table(ledger)
    if sub_r:
        s6_blocks.append({
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("heterogeneity", "R10"),
            "table_kind": "subgroup",
            "caption": "表7 基线个体特质异质性分组估计与组间差异检验",
            "note": "注：按基线特质中位数切分；只有存在 _diff 组间差异检验且 p<0.05 时，方可判定组间效应存在统计差异。",
            "headers": sub_h,
            "rows": sub_r,
        })

    # Section 7: Qualitative-Quantitative Triangulation
    quotes = ledger.get("quotes") or []
    cases = soc.get("cases") or []
    s7_blocks: list[dict[str, Any]] = [
        {"type": "p", "text": (
            f"为弥补汇总回归系数在个体行动动机层面的不可见性，研究在截止轮依据预注册选案规则提取 {len(cases)} 个关键案例（圈内典型、跨圈桥梁、反对案例、政策沉默与态度转折），"
            + (f"并纳入 {len(quotes)} 条经研究者授权导出的模拟访谈摘录。以下证词仅反映虚拟居民在特定可见记忆下的表达逻辑，不能视作现实受访者证据。"
               if quotes else "本次导出未附带逐字访谈文本（或尚未开展深度访谈）；仅列出选案依据以保持透明，不杜撰任何引号内原话。")
        )},
    ]
    for a in cases[:8]:
        s7_blocks.append({"type": "p", "text": f"• R{a.get('round')}〔{a.get('category')}〕{a.get('person')}：{a.get('reason')}。"})
    for q in quotes[:12]:
        s7_blocks.append({
            "type": "quote",
            "text": str(q.get("answer") or ""),
            "source": f"{q.get('person')} · R{q.get('round')} · {'实时干预' if q.get('live') else '历史观察'} · {q.get('source')} · {q.get('id')}",
        })

    # Section 8: Conclusion, Theoretical Implications & Limitations
    s8_blocks = [
        {"type": "p", "text": p_slot(
            f"综合前述量化估计、多理论专项检验与案例证据，本文围绕「{question}」展示了从自然交互到事件扩散的完整微观—宏观演化图景。"
            "必须重申模拟研究与现实经验研究的认识论边界：虚拟社会实验的核心价值在于检验理论逻辑的内部一致性、对比竞争性机制在受控网络约束下的宏观签名，以及为真实社会调查提供可证伪的预注册假设；"
            "单一种子、有限规模合成人口及特定大模型/离线语料设定均不足以支撑现实政策效果的直接外推。"
        )},
        {"type": "list", "items": [
            "网络依赖与外溢风险：跨人传播使个体的观测并非独立同分布，观察设计下的暴露时间亦受网络结构位置与选择性关注影响。",
            "实现内证据边界：对于在导演系统中启用的驱动机制（driver），数据符合预期方向仅验证规则实现与宏观签名的一致性，不得误述为对真实世界理论的独立证实。",
            "单轮语料与语言层局限：当前规则居民发言采用预置离线语料池（corpus_source=" + str(wp.get("rule_corpus_source") or "builtin_offline") + "），Lean 4 仅核验状态更新与部分门槛公式，不评判自然语言真实性。",
            "后续研究议程：建议在离线规则主分支配对运行 5–20 个随机种子检验结论稳健性，针对核心机制设置零权重负控（w=0），并对比“核心领袖”与“全员 AI”模式下的微观决策分歧。",
        ]},
    ]

    # Appendix A: ODD+LLM Protocol Table
    odd_rows = ledger.get("odd_llm") or []
    s_app_blocks = [
        {"type": "p", "text": p_slot(
            "依据 ODD+D 协议框架 {{cite:muller2013}} 并扩展大语言模型与规则混合模拟所需的 Prompt/席位/语料/校验元信息，表 A1 汇总本实验完整技术协议；全部 Stata 脚本、原始脱敏面板、日志与哈希清单已封装于可复现研究包。"
        )},
        {
            "type": "receipt_table",
            "receipt_id": ledger["by_tool"].get("describe_panel", "R1"),
            "table_kind": "odd_llm",
            "caption": "附表1 ODD+LLM 计算社会科学模拟协议摘要",
            "note": "注：完整可复现代码、SHA-256 校验值与脱敏输入面板见随附 Stata 研究包（.zip）。",
            "headers": ["协议维度", "配置项", "实验冻结值"],
            "rows": odd_rows,
        },
    ]

    # Add Dunbar & Latané citations cleanly in Section 1/3 where network constraints are introduced
    s1_blocks[1]["text"] = p_slot(
        f"本次实验设定为「{event_lbl}」情境，在 {n_ag} 名居民构成的「{regime_lbl}」"
        "（网络容量与社会影响约束分别参照 {{cite:dunbar1992}} 与 {{cite:latane1981}}）"
        f"中观察 R0–R{r_head} 共 {r_head} 轮演化，于第 {r_at} 轮启动正式事件公告。理论条件方面，本实验采用「{active_names}」作为核心关注框架"
        + (f"，并显式登记用户外部导入假说「{imported_names}」作为待检理论参照。" if imported_names else "。")
    )
    sections = [
        {"id": "intro", "heading": "一、问题提出", "citations": [x for x in (ledger["by_tool"].get("describe_panel"), ledger["by_tool"].get("did_baseline")) if x], "blocks": s1_blocks},
        {"id": "theory", "heading": "二、理论基础与研究假说", "citations": [x for x in (ledger["by_tool"].get("theory_tests"), ledger["by_tool"].get("did_baseline")) if x], "blocks": s2_blocks},
        {"id": "design", "heading": "三、研究设计", "citations": [x for x in (ledger["by_tool"].get("desc_stats"), ledger["by_tool"].get("did_baseline")) if x], "blocks": s3_blocks},
        {"id": "results", "heading": "四、实证结果与分析", "citations": [x for x in (ledger["by_tool"].get("did_baseline"), ledger["by_tool"].get("multi_summary"), ledger["by_tool"].get("post_desc")) if x], "blocks": s4_blocks},
        {"id": "mechanisms", "heading": "五、机制检验与理论证据评估", "citations": [x for x in (ledger["by_tool"].get("theory_tests"), ledger["by_tool"].get("did_baseline")) if x], "blocks": s5_blocks},
        {"id": "robustness", "heading": "六、稳健性检验与异质性分析", "citations": [x for x in (ledger["by_tool"].get("robust_estimators"), ledger["by_tool"].get("placebo_test"), ledger["by_tool"].get("bacon_diag"), ledger["by_tool"].get("heterogeneity")) if x], "blocks": s6_blocks},
        {"id": "qual", "heading": "七、质性—量化三角互证：典型与反例访谈", "citations": [x for x in (ledger["by_tool"].get("did_baseline"),) if x], "blocks": s7_blocks},
        {"id": "conclusion", "heading": "八、结语", "citations": [x for x in (ledger["by_tool"].get("did_baseline"), ledger["by_tool"].get("multi_summary")) if x], "blocks": s8_blocks},
        {"id": "appendix", "heading": "附录1  ODD+LLM 协议与可复现说明", "citations": [x for x in (ledger["by_tool"].get("describe_panel"),) if x], "blocks": s_app_blocks},
    ]

    rubric = compute_deterministic_rubric(ledger)

    title_str = f"{question}：基于计算社会模拟与多理论检验的实证研究"
    subtitle_str = f"——基于 FisherLab 虚拟社会实验的证据"

    paper_obj = {
        "schema_version": "fl-paper-2",
        "title": title_str,
        "subtitle": subtitle_str,
        "meta_line": f"事件原型：{event_lbl} · 识别策略：{'随机分派 ITT' if rand else '交错双重差分 CS-DID'} · N={n_ag} · R0–R{r_head}（第 {r_at} 轮冲击）· 合成数据（不可推断现实因果）",
        "abstract": abstract,
        "keywords": keywords,
        "cite_style": cite_style,
        "evidence_strength": "exploratory",
        "executive_summary": abstract,
        "key_findings": [
            {"label": f"主指标（{primary_zh}）", "value": ledger["slots"]["main.coef_star"], "detail": f"SE={ledger['slots']['main.se']} · 置换 p={ledger['slots']['perm.p']}", "citations": [ledger["by_tool"].get("did_baseline", "R4")]},
            {"label": "FDR 显著指标", "value": f"{len(sig_multi)} / {len(multi_rows)}", "detail": "BH-FDR q < 0.05（全部可检如实并列）", "citations": [ledger["by_tool"].get("multi_summary", "R12")]},
            {"label": "研究假说覆盖", "value": f"{len(hyps)} 项", "detail": f"含驱动 {sum(h['is_driver'] for h in hyps)} / 导入 {sum(h['status']=='imported_hypothesis' for h in hyps)}", "citations": [ledger["by_tool"].get("theory_tests", "R15")]},
            {"label": "五维审稿自评", "value": f"{rubric['overall']:.2f} / 5.0", "detail": "确定性量规评分（非人工终审）", "citations": []},
        ],
        "hypotheses": hyps,
        "sections": sections,
        "references": [],
        "review_scorecard": rubric,
        "odd_llm": odd_rows,
        "limitations": [
            "虚拟社会模型仅能揭示给定规则、网络约束与参数下的局部机制特征，不能外推为现实世界因果结论。",
            "观察设计下首次获知时间与网络位置、选择性关注高度相关，交错 DID 估计应解释为模拟中的暴露相关变化。",
            "启用的驱动机制（driver）即便与数据相符，也仅属实现内一致性证据，不可表述为现实理论证实。",
            "单一种子实验存在随机初始化波动，需配合多种子扫描与零权重负控检验稳定性。",
        ],
        "next_experiments": rubric["recommendations"],
        "ledger_digest": ledger["digest"],
    }
    return el.finalize_citations(paper_obj, cite_style)
