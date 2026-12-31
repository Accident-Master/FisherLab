"""Expert report orchestrator: isolated Argoism/Stata/Python tool loop + anti-hallucination verifier.

Never stores or returns `reasoning_content` or API keys.
"""

from __future__ import annotations

import copy
import json
import math
import re
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from education.deepseek_provider import input_bound
from education.fisherlab import capability as cap
from education.fisherlab.budget import get_budget_status, init_budget_row, update_budget_limits
from education.fisherlab.commands import FisherLabError, now_iso, payload_digest
from education.fisherlab.scheduler import metered
from education.fisherlab.schema import connect_fl, ensure_fl_schema

from .argoism_bridge import IsolatedArgoismSession, probe_environment

from . import econometrics as econ, evidence_ledger as el, paper_composer as pc, claim_auditor as ca, theory_registry as tr

MAX_PLANNER_TURNS = 2
MAX_TOOL_CALLS = 4
DEFAULT_EXPERT_BUDGET = 1_000_000  # ¥1.00

_SECRET_PAT = re.compile(r"(?:sk-[A-Za-z0-9._-]{10,}|Bearer\s+[A-Za-z0-9._-]{12,}|[0-9a-f]{32}\.[A-Za-z0-9]{10,})", re.I)
_STRONG_CAUSAL_PHRASES = (
    "严格因果", "证实因果", "确定性因果", "证明了",
    "证实了现实",
    "因果效应为",
    "导致了现实",
    "现实政策效果",
    "必然导致",
    "证明政策有效",
    "证明该政策有效",
    "可以直接推广到现实",
    "可以直接外推至现实",
)
_REAL_WORLD_CAUSAL_PHRASES = (
    "现实政策效果",
    "导致了现实",
    "证实了现实",
    "可以直接推广到现实",
    "可以直接外推至现实",
    "真实世界因果",
)
_PVAL_PAT = re.compile(r"(?<![A-Za-z0-9_])p\s*(?:值)?\s*[=<＜≤]\s*(0?\.\d+)", re.I)
_PCT_PAT = re.compile(r"([+-]?\d+\.\d+)\s*%")
_DEC_PAT = re.compile(r"(?<![A-Za-z0-9_.])([+-]?\d+\.\d{2,})(?![A-Za-z0-9_.])")
_DATE_PAT = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_VER_PAT = re.compile(r"\b(?:V|v)?\d+\.\d+\.\d+\b")


def _scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _SECRET_PAT.sub("[REDACTED]", obj)
    if isinstance(obj, list):
        return [_scrub_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {
            str(k): _scrub_obj(v)
            for k, v in obj.items()
            if str(k) != "reasoning_content"
        }
    return obj


def _compact_receipt_for_llm(rec: dict[str, Any]) -> dict[str, Any]:
    data=rec.get("data") or {}
    rows=[x for x in data.get("rows",[]) if not x.get("rc") and x.get("term")!="ATTgt"]
    return dict(id=rec["receipt_id"],tool=rec["tool"],status=rec["status"],
                estimates=rows[:6],tests=data.get("tests"),permutation_p=data.get("p"),
                diagnostics=(data.get("profile") or {}).get("warnings",[]))


def _compact_study_for_llm(study_data: dict[str, Any]) -> dict[str, Any]:
    plan=study_data.get("plan") or {}
    return dict(design=plan.get("design"),primary=plan.get("primary"),outcome=study_data.get("econ_dep","y"),
                question=study_data.get("followup",""),cutoff=study_data.get("r"))


def _collect_pvalues(obj: Any, bucket: set[float], depth: int = 0) -> None:
    if depth > 12 or obj is None or isinstance(obj, bool):
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in ("p", "pval", "p_val", "pvalue", "p_value", "prob"):
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                    bucket.add(float(v))
            else:
                _collect_pvalues(v, bucket, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _collect_pvalues(item, bucket, depth + 1)


def _collect_numbers(obj: Any, bucket: set[float], depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            val = float(obj)
            bucket.add(val)
            if -2.0 <= val <= 2.0:
                bucket.add(val * 100.0)
            if abs(val) > 1.0:
                bucket.add(val / 100.0)
        return
    if isinstance(obj, str):
        # Extract numeric tokens inside stdout/JSON text produced by Stata or Python.
        for m in re.finditer(r"[-+]?\d+(?:\.\d+)?", obj):
            try:
                v = float(m.group(0))
                if math.isfinite(v):
                    bucket.add(v)
                    if -2.0 <= v <= 2.0:
                        bucket.add(v * 100.0)
            except ValueError:
                pass
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("code_sha256", "input_hash", "bundle_digest", "manifest_hash", "dictionary_hash", "prepared_sha256", "preview_hash", "evidence", "argoism_snapshot_id", "dataset_id", "run_id", "code_preview"):
                continue
            _collect_numbers(v, bucket, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _collect_numbers(item, bucket, depth + 1)


def _extract_prose_texts(report_obj: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for k in ("title", "subtitle", "executive_summary"):
        if isinstance(report_obj.get(k), str):
            texts.append(report_obj[k])
    for kf in report_obj.get("key_findings") or []:
        if isinstance(kf, dict):
            for k in ("label", "value", "detail"):
                if isinstance(kf.get(k), str):
                    texts.append(kf[k])
    for sec in report_obj.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        if isinstance(sec.get("heading"), str):
            texts.append(sec["heading"])
        for blk in sec.get("blocks") or []:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype in ("p", "callout", "quote"):
                for k in ("title", "text", "source"):
                    if isinstance(blk.get(k), str):
                        texts.append(blk[k])
            elif btype == "list":
                for item in blk.get("items") or []:
                    if isinstance(item, str):
                        texts.append(item)
            elif btype == "receipt_table":
                for k in ("caption", "note"):
                    if isinstance(blk.get(k), str):
                        texts.append(blk[k])
    for k in ("limitations", "next_experiments"):
        for item in report_obj.get(k) or []:
            if isinstance(item, str):
                texts.append(item)
    return texts


def _extract_citations(report_obj: dict[str, Any]) -> list[str]:
    cited: list[str] = []
    for kf in report_obj.get("key_findings") or []:
        if isinstance(kf, dict):
            for cid in kf.get("citations") or []:
                cited.append(str(cid))
    for sec in report_obj.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        for cid in sec.get("citations") or []:
            cited.append(str(cid))
        for blk in sec.get("blocks") or []:
            if isinstance(blk, dict) and blk.get("type") == "receipt_table" and blk.get("receipt_id"):
                cited.append(str(blk["receipt_id"]))
    return cited


def _match_num(val: float, corpus: list[float], tol_abs: float, tol_rel: float) -> bool:
    for ref in corpus:
        if abs(val - ref) <= max(tol_abs, tol_rel * abs(ref)):
            return True
    return False


def _validate_report_schema(obj: Any) -> list[str]:
    issues = []
    if not isinstance(obj, dict):
        return ["报告根节点必须为 JSON 对象。"]
    for req_k in ("title", "executive_summary", "sections", "limitations", "next_experiments"):
        if req_k not in obj or not obj.get(req_k):
            issues.append(f"缺少必填字段: {req_k}")
    if not isinstance(obj.get("sections"), list) or len(obj.get("sections") or []) < 2:
        issues.append("sections 至少需要 2 个章节。")
    return issues


def verify_report(
    report_obj: Any,
    receipts: list[dict[str, Any]],
    study_data: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic anti-hallucination verification on citations, numbers, causal claims, and leaks."""
    issues: list[str] = []
    causal_warnings: list[str] = []
    schema_issues = _validate_report_schema(report_obj)
    if isinstance(report_obj, dict) and report_obj.get("schema_version") == "fl-paper-2":
        led = el.build_ledger(receipts, study_data)
        return ca.audit_paper(report_obj, receipts, led, strict_llm=False)
    if schema_issues:
        return dict(
            passed=False,
            issues=schema_issues,
            causal_warnings=[],
            numeric_checked=0,
            citations_checked=0,
            unknown_citations=[],
        )

    raw_json = json.dumps(report_obj, ensure_ascii=False)
    if "reasoning_content" in report_obj or '"reasoning_content"' in raw_json:
        issues.append("检测到禁止存储的 reasoning_content 字段。")
    if _SECRET_PAT.search(raw_json):
        issues.append("检测到疑似凭证/密钥片段，已拦截。")

    valid_ids = {r["receipt_id"] for r in receipts}
    citations = _extract_citations(report_obj)
    for sec in report_obj["sections"]:
        for blk in sec.get("blocks",[]):
            if blk.get("type") in ("receipt_chart","receipt_table"):
                rid=blk.get("receipt_id","")
                if rid not in valid_ids or (blk["type"]=="receipt_chart" and rid not in ("R5","R7","R10")):
                    issues.append("图表引用不匹配 "+str(rid))
    if len(receipts)>=11 and receipts[3].get("tool")=="did_baseline":
        trusted=set(_extract_prose_texts(econ.paper(receipts)))
        for line in _extract_prose_texts(report_obj):
            if line in trusted:continue
            if re.search(r"[“”「」]|引述|受访者说|显著|验证了|支持了|证实|推翻了",line):
                issues.append("专家不可增写访谈原话或判定检验结论")
            clean=re.sub(r"R[0-9]+","",line)
            if re.search(r"(?:[+-]?\d*\.\d+|[0-9]+|[显确]著成立|证实平行趋势|证明平行趋势成立了)",clean):
                issues.append("数值只允许从回执渲染 "+line[:100])
            if re.search(r"(?<!不能)(?<!无法)(?<!不)(严格因果|证明了|显著提高|显著下降|显著增加|证明政策)",clean):
                issues.append("超出回执支持的论断")
    unknown_citations = sorted({c for c in citations if c not in valid_ids})
    if unknown_citations:
        issues.append(f"引用了不存在的分析回执编号: {', '.join(unknown_citations)}")

    # Build grounded numeric corpus from study_data + receipts + derived differences.
    bucket: set[float] = set()
    pval_bucket: set[float] = set()
    _collect_numbers(study_data, bucket)
    for rec in receipts:
        _collect_numbers(rec.get("data"), bucket)
        _collect_numbers(rec.get("stdout"), bucket)
        _collect_pvalues(rec.get("data"), pval_bucket)
        # Also parse explicit p=<num> or "p": <num> tokens in stdout text.
        for m in re.finditer(r'(?:"p"|p_val(?:ue)?|pvalue)\s*[:=]\s*(0?\.\d+(?:e[+-]?\d+)?)', str(rec.get("stdout") or ""), re.I):
            try:
                pv = float(m.group(1))
                if math.isfinite(pv):
                    pval_bucket.add(pv)
            except ValueError:
                pass
    series = study_data.get("series") or []
    for row in series:
        t_v = (row.get("treatment") or {}).get("value")
        c_v = (row.get("control") or {}).get("value")
        if t_v is not None and c_v is not None:
            d = t_v - c_v
            bucket.update([d, abs(d), d * 100.0, abs(d) * 100.0])
        p_v = (row.get("public") or {}).get("value")
        pr_v = (row.get("private") or {}).get("value")
        if p_v is not None and pr_v is not None:
            g = p_v - pr_v
            bucket.update([g, abs(g), g * 100.0, abs(g) * 100.0])
    # Add derived round/coverage percentages.
    n_ag = study_data.get("n") or 1
    r_cut = study_data.get("r") or 1
    attempts = sum(v for k, v in (study_data.get("sources") or {}).items() if k not in ("rule", "rule_fallback"))
    bucket.add(attempts / max(1, n_ag * r_cut))
    bucket.add(100.0 * attempts / max(1, n_ag * r_cut))
    bucket.add(0.0)
    bucket.add(100.0)
    corpus = sorted(bucket)
    pval_corpus = sorted(pval_bucket)

    plan = study_data.get("plan") or {}
    design = plan.get("design")
    last_leak = (series[-1].get("leak") if series else 0) or 0
    weak_causal = design != "random" or last_leak > 0

    texts = _extract_prose_texts(report_obj)
    checked = 0
    flagged_nums: list[str] = []
    seen_spans: set[tuple[int, str]] = set()
    for idx, txt in enumerate(texts):
        cleaned = _DATE_PAT.sub(" ", _VER_PAT.sub(" ", txt))
        # Causal guardrail (allows explicit negated disclaimers like "不能推断真实世界因果").
        for phrase in _REAL_WORLD_CAUSAL_PHRASES:
            start = 0
            while True:
                pos = cleaned.find(phrase, start)
                if pos == -1:
                    break
                start = pos + len(phrase)
                prefix = cleaned[max(0, pos - 10): pos]
                if any(neg in prefix for neg in ("不", "未", "非", "无法", "难以", "不能", "不可", "严禁", "禁止", "不得")):
                    continue
                msg = f"存在现实世界因果外推措辞：「{phrase}」"
                if msg not in issues:
                    issues.append(msg)
        if weak_causal:
            for phrase in _STRONG_CAUSAL_PHRASES:
                start = 0
                while True:
                    pos = cleaned.find(phrase, start)
                    if pos == -1:
                        break
                    start = pos + len(phrase)
                    prefix = cleaned[max(0, pos - 10): pos]
                    if any(neg in prefix for neg in ("不", "未", "非", "无法", "难以", "不能", "不可", "严禁", "禁止", "不得")):
                        continue
                    msg = f"在非随机或存在对照污染 (leak={last_leak}) 条件下出现过强因果表述：「{phrase}」"
                    if msg not in issues:
                        issues.append(msg)
                    causal_warnings.append(phrase)

        # Strip p-values and percentages after checking them so they aren't double-checked as bare decimals.
        for m in _PVAL_PAT.finditer(cleaned):
            raw_v = m.group(1)
            val = float(raw_v)
            checked += 1
            if not pval_corpus or not _match_num(val, pval_corpus, 0.0005, 0.02):
                flagged_nums.append(f"p={raw_v}")
            seen_spans.add((idx, raw_v))
        tmp = _PVAL_PAT.sub(" ", cleaned)

        for m in _PCT_PAT.finditer(tmp):
            raw_v = m.group(1)
            val = float(raw_v)
            checked += 1
            if not _match_num(val, corpus, 0.08, 0.01) and not _match_num(abs(val), corpus, 0.08, 0.01):
                flagged_nums.append(f"{raw_v}%")
        tmp = _PCT_PAT.sub(" ", tmp)

        for m in _DEC_PAT.finditer(tmp):
            raw_v = m.group(1)
            if (idx, raw_v) in seen_spans:
                continue
            val = float(raw_v)
            checked += 1
            tol_a = 0.004 if abs(val) < 1.0 else 0.02
            if not _match_num(val, corpus, tol_a, 0.01) and not _match_num(abs(val), corpus, tol_a, 0.01):
                flagged_nums.append(raw_v)

    if flagged_nums:
        uniq = list(dict.fromkeys(flagged_nums))[:12]
        issues.append(f"以下数值未在实验数据或分析回执中核对到: {', '.join(uniq)}")

    return dict(
        passed=len(issues) == 0,
        issues=issues,
        causal_warnings=list(dict.fromkeys(causal_warnings)),
        numeric_checked=checked,
        citations_checked=len(set(citations)),
        unknown_citations=unknown_citations,
    )


def _build_local_report(
    study_data: dict[str, Any],
    receipts: list[dict[str, Any]],
    argo_manifest: dict[str, Any] | None,
    note_reason: str = "",
) -> dict[str, Any]:
    if len(receipts)>=11 and receipts[3]["tool"]=="did_baseline":
        return econ.paper(receipts)
    plan = study_data.get("plan") or {}
    metric = (plan.get("indicators") or {}).get(plan.get("primary")) or {"name": "主指标", "unit": "", "formula": ""}
    series = study_data.get("series") or []
    last = series[-1] if series else {}
    first = series[0] if series else {}
    ratio = metric.get("unit") == "比例"
    def fmt(v: Any) -> str:
        if v is None:
            return "NA"
        return f"{v * 100:.1f}%" if ratio else f"{float(v):.2f}"
    all_v = (last.get("all") or {}).get("value")
    all_n = (last.get("all") or {}).get("n", 0)
    t_v = (last.get("treatment") or {}).get("value")
    c_v = (last.get("control") or {}).get("value")
    leak = last.get("leak", 0)
    diag_id = next((r["receipt_id"] for r in receipts if r["tool"] == "mechanism_diagnostics"), None)
    desc_id = next((r["receipt_id"] for r in receipts if r["tool"] == "describe_panel"), None)
    ols_id = next((r["receipt_id"] for r in receipts if r["tool"] == "stata_ols_cluster" and r["status"] == "ok"), None)
    cites = [x for x in (desc_id, diag_id, ols_id) if x]

    findings = [
        {
            "label": metric.get("name", "主指标"),
            "value": fmt(all_v),
            "detail": f"观察至第 {study_data.get('r')} 轮，有效人数 {all_n} / {study_data.get('n')}",
            "citations": [x for x in (diag_id,) if x],
        },
        {
            "label": "对照组污染",
            "value": str(leak),
            "detail": "随机对照设计下已获知消息的对照居民人数" if plan.get("design") == "random" else "当前为单组描述设计",
            "citations": [x for x in (diag_id,) if x],
        },
        {
            "label": "私态均值变化",
            "value": f"{first.get('distance', 0):.2f} → {last.get('distance', 0):.2f}",
            "detail": "相对中立点 5000 的平均绝对距离",
            "citations": [x for x in (diag_id,) if x],
        },
    ]
    if ols_id:
        ols_r = next(r for r in receipts if r["receipt_id"] == ols_id)["data"]["result"]
        pred = ols_r["predictor"]
        findings.append(
            {
                "label": f"OLS 系数 ({pred['name']})",
                "value": f"{pred['coef']:.2f}" if pred.get("coef") is not None else "NA",
                "detail": f"聚类标准误 {pred['se']:.2f}" if pred.get("se") is not None else "标准误不可用",
                "citations": [ols_id],
            }
        )

    blocks_stats = [
        {"type": "p", "text": "以下结果直接引用隔离 Argoism / 本机 Stata 18 沙箱返回的只读回执，未经过云端模型改写。"},
    ]
    if desc_id:
        blocks_stats.append({"type": "receipt_table", "receipt_id": desc_id, "caption": "表 1 导出面板快照结构与 Argoism 元数据", "note": "输入快照 SHA-256 已在运行前后核对一致。"})
    if diag_id:
        blocks_stats.append({"type": "receipt_table", "receipt_id": diag_id, "caption": "表 2 确定性机制诊断与基线平衡", "note": "仅描述虚拟实验内部状态，不可外推现实政策效果。"})
    if ols_id:
        blocks_stats.append({"type": "receipt_table", "receipt_id": ols_id, "caption": "表 3 聚类 OLS 回归复算 (ols_cluster_v1)", "note": "与 Argoism ols_cluster_v1 模板完全一致。"})

    summary_prefix = f"（本机确定性报告：{note_reason}）" if note_reason else "（本机隔离 Argoism / Stata 确定性报告，未向云端发送个体记录）"
    return {
        "title": f"{plan.get('question') or '虚拟实验'} · 隔离复算分析报告",
        "subtitle": f"分支 {study_data.get('b')} · 种子 {study_data.get('seed')} · 第 0–{study_data.get('r')} 轮 · 合成社会模拟",
        "evidence_strength": "exploratory",
        "executive_summary": (
            f"{summary_prefix}本报告基于 {study_data.get('n')} 名虚拟居民在 {study_data.get('r')} 轮内的已提交快照生成。"
            f"期末{metric.get('name', '主指标')}为 {fmt(all_v)}（有效 {all_n} 人）"
            + (
                f"，处理组 {fmt(t_v)}，对照组 {fmt(c_v)}，对照污染人数为 {leak}。"
                if plan.get("design") == "random" and t_v is not None and c_v is not None
                else "。"
            )
            + "报告中全部统计表均由本机回执直出。"
        ),
        "key_findings": findings,
        "sections": [
            {
                "id": "design",
                "heading": "1. 实验设计与数据来源",
                "blocks": [
                    {"type": "p", "text": f"本实验编号 {study_data.get('x')}，分支 {study_data.get('b')}，运行模式 {study_data.get('mode')}，随机种子 {study_data.get('seed')}，居民规模 {study_data.get('n')} 人，观察至第 {study_data.get('r')} 轮。"},
                    {"type": "callout", "tone": "warn", "title": "科学边界声明", "text": "当前数据来自 FisherLab 合成社会模拟，仅用于检验机制逻辑、测量定义与稳健性边界，不能推断真实世界因果效应或直接指导现实政策。"},
                ],
                "citations": [x for x in (desc_id,) if x],
            },
            {
                "id": "stats",
                "heading": "2. Argoism 快照托管与 Stata 复算结果",
                "blocks": blocks_stats,
                "citations": cites,
            },
            {
                "id": "limits",
                "heading": "3. 解释边界与竞争机制",
                "blocks": [
                    {"type": "list", "items": [
                        "网络传播可能使对照组受到间接暴露（spillover），此时处理组与对照组均值差不能解释为纯粹直接效应。",
                        "公开表达具有自选择特征，未发言居民保持沉默不应视作反对。",
                        "单一种子结果受随机初始化影响较大，建议在离线规则主分支运行多随机种子扫描。",
                    ]}
                ],
                "citations": [x for x in (diag_id,) if x],
            },
        ],
        "limitations": [
            "虚拟社会模型仅能描述给定规则与参数下的局部结果，不能外推至现实人群。",
            "本报告由本机确定性回执编排生成，未调用云端推理模型。",
        ],
        "next_experiments": [
            "配对运行多个随机种子（如 101–105）以评估结果稳定性。",
            "如使用随机对照设计，检查基线平衡 SMD 并加入阻断跨社区传播的对照场景。",
        ],
    }


def _init_expert_budget(db: Path, budget_exp: str, max_cost_micro_cny: int) -> None:
    ensure_fl_schema(db)
    with closing(connect_fl(db)) as c:
        init_budget_row(
            c,
            budget_exp,
            max_requests=16,
            max_input_tokens=800_000,
            max_output_tokens=600_000,
            max_cost_micro_cny=max(0, int(max_cost_micro_cny)),
        )
        c.commit()
    update_budget_limits(db, budget_exp, max_cost_micro_cny=max(0, int(max_cost_micro_cny)))


def _safe_budget_summary(db: Path, budget_exp: str, cap_cash: int) -> dict[str, Any]:
    try:
        st = get_budget_status(db, budget_exp)
        with closing(connect_fl(db)) as c:
            row = c.execute(
                "select count(*), coalesce(sum(case when status='APPLIED' then 1 else 0 end),0) from fl_jobs where experiment_id=?",
                (budget_exp,),
            ).fetchone()
            calls = row[0] if row else 0
            applied = row[1] if row else 0
        return dict(
            calls=calls,
            applied=applied,
            used_micro_cny=st["used_micro_cny"],
            reserved_micro_cny=st["reserved_micro_cny"],
            unknown_micro_cny=st["frozen_unknown_micro_cny"],
            input_tokens=st["used_input_tokens"],
            output_tokens=st["used_output_tokens"],
            max_cost_micro_cny=st["max_cost_micro_cny"],
        )
    except Exception:
        return dict(
            calls=0, applied=0, used_micro_cny=0, reserved_micro_cny=0,
            unknown_micro_cny=0, input_tokens=0, output_tokens=0,
            max_cost_micro_cny=cap_cash,
        )


_PLANNER_SYS = """仅可查阅已生成的结构化计量回执。需要展开时输出 {"action":"call_tools","calls":[{"tool":"receipt","args":{"id":"R5"}}]}，否则输出 {"action":"ready_to_write"}。严禁生成脚本。"""
_WRITER_SYS = """你是计算社会科学与计量经济学资深研究员，熟悉《经济研究》《社会学研究》及 ASR/AER 写作规范。
请仅依据给出的 verified_ledger（包含全部 Stata 18 MP 汇总结果、正式研究假说 H1–Hk、核实文献白名单与 ODD+LLM 摘要）撰写学术论文核心文字段落。
【硬性零幻觉约束】
1. 严禁自行手写任何回归系数、标准误、p 值、q 值、置信区间或百分比数字！需要引用数字、显著性或文献时，必须使用给定槽位：
   - 数值槽位：如 {{stat:main.coef_star}}、{{stat:main.se}}、{{stat:main.p}}、{{stat:perm.p}}、{{stat:multi.y_happiness.coef_star}}、{{stat:multi.y_happiness.fdr_q}}、{{stat:multi.y_happiness.perm_p}}
   - 假说判定：如 {{verdict:spiral}}、{{verdict:polarization}}、{{verdict:admin_burden}}
   - 文献引用：仅限 available_cites 中的键，如 {{cite:noelle1974}}、{{cite:cs2021}}、{{cite:bh1995}}、{{cite:muller2013}}
2. 严禁宣称“证明了现实政策有效”“证实了现实因果”，严禁将 driver（驱动机制）表述为“自然涌现独立验证”或“现实证实”。
3. 严禁编造访谈原话；全部表格与 SVG 图表由系统确定性插入，勿输出表格或代码。
4. 仅输出 JSON 对象，包含字段：
   - title (字符串)
   - abstract (300-450 字结构化摘要，使用槽位引用核心指标)
   - keywords (3-6 个中文关键词数组)
   - intro_paragraphs (2-3 段中文引言字符串数组，提出理论谜题与边际贡献)
   - theory_dialogue_paragraphs (2-3 段理论对话字符串数组，深入阐释所选/导入理论与竞争解释)
   - mechanism_paragraphs (2-3 段机制阐释字符串数组，解释定量结果如何对应假说 H1–Hk，严格区分模拟内/实现内/自然涌现)
   - discussion_paragraphs (2-3 段结论、理论启示与政策/认识论边界字符串数组)
   - limitations (3-5 条局限字符串数组)
   - next_experiments (3-5 条后续实验建议字符串数组)"""
_REVIEWER_SYS = """你是《经济研究》与《社会学研究》匿名审稿人。仅依据给出的论文草稿与计量回执摘要，按 5 维度（1–5 整数分）评估质量，每项须指出具体证据或缺失，不得泛泛表扬。
仅输出 JSON：{"dimensions":[{"name":"理论对话与假说","score":1-5,"note":"..."},{"name":"识别策略与边界","score":1-5,"note":"..."},{"name":"机制检验厚度","score":1-5,"note":"..."},{"name":"稳健性与多重校正","score":1-5,"note":"..."},{"name":"异质性与组间检验","score":1-5,"note":"..."}],"recommendations":["..."]}"""


def _merge_llm_into_paper(
    base_paper: dict[str, Any],
    llm_draft: dict[str, Any],
    ledger: dict[str, Any],
    cite_style: str,
) -> tuple[dict[str, Any], list[str]]:
    """Deterministically hydrate LLM slot prose and merge into publication-structured v2 manuscript."""
    merged = copy.deepcopy(base_paper)
    cite_order: dict[str, int] = {}
    all_cites: list[str] = []
    unresolved_all: list[str] = []

    def _h(txt: Any) -> str:
        # Defer `{{cite:key}}` to finalize_citations() so the ENTIRE merged paper is strictly [1],[2],[3]...
        saved: list[str] = []
        def _hold(m: re.Match) -> str:
            saved.append(m.group(0))
            return f"\x00C{len(saved) - 1}\x00"
        masked = re.sub(r"\{\{\s*cite\s*:\s*[a-zA-Z0-9_.\-]+\s*\}\}", _hold, str(txt or ""))
        out, _, un = el.hydrate_slots(masked, ledger, cite_style, None)
        for idx, tok in enumerate(saved):
            out = out.replace(f"\x00C{idx}\x00", tok)
        unresolved_all.extend(un)
        return out

    if isinstance(llm_draft.get("title"), str) and len(llm_draft["title"].strip()) >= 6:
        merged["title"] = _h(llm_draft["title"].strip())
    if isinstance(llm_draft.get("abstract"), str) and len(llm_draft["abstract"].strip()) >= 60:
        abs_h = _h(llm_draft["abstract"].strip())
        merged["abstract"] = abs_h
        merged["executive_summary"] = abs_h
    if isinstance(llm_draft.get("keywords"), list) and llm_draft["keywords"]:
        merged["keywords"] = [str(k).strip()[:24] for k in llm_draft["keywords"][:6] if str(k).strip()]

    # Merge LLM narrative paragraphs cleanly into the right academic sections while preserving ALL Stata tables/SVG figures & formal H1-Hk blocks
    def _clean_paras(arr: Any) -> list[dict[str, Any]]:
        if not isinstance(arr, list):
            return []
        return [{"type": "p", "text": _h(x)} for x in arr[:4] if isinstance(x, str) and len(x.strip()) >= 20]

    for sec in merged.get("sections") or []:
        sid = sec.get("id")
        if sid == "intro":
            ps = _clean_paras(llm_draft.get("intro_paragraphs"))
            if ps:
                sec["blocks"] = ps
        elif sid == "theory":
            ps = _clean_paras(llm_draft.get("theory_dialogue_paragraphs"))
            if ps:
                # Keep ALL formal H1..Hk hypothesis definitions right below LLM literature dialogue
                sec["blocks"] = ps + [b for b in sec["blocks"] if b.get("type") == "p" and str(b.get("text", "")).startswith("H")]
        elif sid == "mechanisms":
            ps = _clean_paras(llm_draft.get("mechanism_paragraphs"))
            if ps:
                tables_figs = [b for b in sec["blocks"] if b.get("type") in ("receipt_table", "receipt_chart")]
                sec["blocks"] = ps + tables_figs
        elif sid == "conclusion":
            ps = _clean_paras(llm_draft.get("discussion_paragraphs"))
            if ps:
                lists = [b for b in sec["blocks"] if b.get("type") == "list"]
                sec["blocks"] = ps + lists

    if isinstance(llm_draft.get("limitations"), list) and llm_draft["limitations"]:
        merged["limitations"] = [_h(x) for x in llm_draft["limitations"][:6] if isinstance(x, str) and x.strip()]
    if isinstance(llm_draft.get("next_experiments"), list) and llm_draft["next_experiments"]:
        merged["next_experiments"] = [_h(x) for x in llm_draft["next_experiments"][:6] if isinstance(x, str) and x.strip()]

    # Single-pass strict reading-order canonicalization across ALL sections (LLM + base tables/appendix!)
    el.finalize_citations(merged, cite_style)
    merged["authored_by"] = "llm_grounded_slots"
    return merged, unresolved_all


def _validate_llm_v2_draft(obj: Any) -> tuple[bool, Any, str]:
    if not isinstance(obj, dict):
        return False, None, "必须返回 JSON 对象。"
    for req_k in ("title", "abstract", "intro_paragraphs", "mechanism_paragraphs", "discussion_paragraphs", "limitations", "next_experiments"):
        if not obj.get(req_k):
            return False, None, f"缺少必填字段：{req_k}"
    return True, obj, ""


def _validate_reviewer_json(obj: Any) -> tuple[bool, Any, str]:
    if not isinstance(obj, dict) or not isinstance(obj.get("dimensions"), list) or len(obj["dimensions"]) < 3:
        return False, None, "审稿 JSON 须包含 dimensions 数组（≥3项）。"
    dims = []
    for d in obj["dimensions"][:5]:
        if not isinstance(d, dict) or not d.get("name"):
            continue
        sc = d.get("score")
        if not isinstance(sc, (int, float)) or not (1 <= int(sc) <= 5):
            sc = 3
        dims.append({"name": str(d["name"])[:24], "score": int(sc), "note": str(d.get("note") or "")[:300]})
    if not dims:
        return False, None, "有效评估维度为空。"
    overall = round(sum(d["score"] for d in dims) / len(dims), 2)
    recs = [str(x)[:260] for x in (obj.get("recommendations") or [])[:6] if isinstance(x, str) and x.strip()]
    return True, {"source": "llm_reviewer", "overall": overall, "dimensions": dims, "recommendations": recs}, ""


def run_expert_analysis(
    db: Path,
    runtime_root: Path,
    study_data: dict[str, Any],
    bundle_bytes: bytes,
    expert_opts: dict[str, Any] | None = None,
    *,
    provider=None,
    progress: dict[str, Any] | None = None,
    local_only: bool = False,
    allow_argoism: bool = True,
    stop_event=None,
    cite_style: str = "gb",
    imported_theories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute full V3.4.3 publication-grade expert report pipeline with zero-hallucination slot binding."""
    x = study_data["x"]
    b = study_data["b"]
    r = study_data["r"]
    ev = study_data["evidence"]
    opts = expert_opts or {}
    cite_style = "apa" if str(cite_style or study_data.get("cite_style") or "gb").lower() == "apa" else "gb"
    imp_list = tr.parse_imported_theories(imported_theories if imported_theories is not None else study_data.get("imported_theories"))
    cap_cash = int((opts.get("budget") or {}).get("max_cost_micro_cny", DEFAULT_EXPERT_BUDGET))
    budget_exp = f"expert-{x}-{b}-r{r}"

    def set_phase(text: str, done: int | None = None, total: int | None = None) -> None:
        if progress is not None:
            progress["phase"] = text
            if done is not None:
                progress["done"] = done
            if total is not None:
                progress["total"] = total

    def check_stop() -> bool:
        return bool(stop_event is not None and stop_event.is_set())

    set_phase("正在启动隔离 Argoism 环境并导入面板快照…", 0, 5)
    sess = None
    receipts: list[dict[str, Any]] = []
    argo_manifest: dict[str, Any] | None = None
    try:
        if not bundle_bytes:raise ValueError("缺少分析快照")
        if bundle_bytes:
            runtime_root.mkdir(parents=True, exist_ok=True)
            sess = IsolatedArgoismSession(runtime_root, f"{x}-{b}-r{r}", bundle_bytes, study_data, enable_host=allow_argoism,snapshot_only=True)
            argo_manifest = sess.manifest_summary()
            set_phase("正在执行面板描述与机制诊断…", 1, 5)
            sess.describe_panel()
            sess.mechanism_diagnostics()
            set_phase("正在运行 Stata 18 · 全量内禀指标分析、事件研究与 500 次置换…", 2, 5)
            dep_req = study_data.get("econ_dep", "y")
            if dep_req == "all":
                package = econ.battery_multi(sess, runtime_root, study_data.get("econ_weight", 50))
            else:
                package = econ.battery(sess, runtime_root, dep_req, study_data.get("econ_weight", 50))
            if local_only and study_data.get("plan", {}).get("design") == "random":
                env = sess.env_info
                if env.get("stata_available"):
                    set_phase("另附末期横截面对照，非 DID…", 3, 5)
                    sess.stata_ols_cluster("attitude_bp", "treated", "community_id", round_filter=r)
            receipts = list(sess.receipts)

        ledger = el.build_ledger(receipts, study_data, imp_list)
        base_paper = pc.compose_offline(ledger, cite_style=cite_style)

        if local_only or provider is None:
            set_phase("正在生成出版级离线学术论文并执行四层核验…", 4, 5)
            ver = ca.audit_paper(base_paper, receipts, ledger, strict_llm=False)
            set_phase("已完成", 5, 5)
            return _scrub_obj(
                dict(
                    kind="expert_report", package=package,
                    schema="fl-expert-report-2",
                    created_at=now_iso(),
                    evidence=ev,
                    experiment_id=x,
                    branch_id=b,
                    cutoff_round=r,
                    expert_mode="local_only",
                    cite_style=cite_style,
                    imported_theories=imp_list,
                    ledger_digest=ledger["digest"],
                    provider="local",
                    model="deterministic-scholarly-v2",
                    thinking_policy="NOT_APPLICABLE",
                    thinking_effort="none",
                    budget_exp=None,
                    usage_summary=dict(
                        calls=0, applied=0, used_micro_cny=0, reserved_micro_cny=0,
                        unknown_micro_cny=0, input_tokens=0, output_tokens=0,
                        max_cost_micro_cny=0,
                    ),
                    argoism_manifest=argo_manifest,
                    receipts=receipts,
                    report=base_paper,
                    verification={**ver, "retried": False},
                )
            )

        # Initialize isolated ¥1.00 (or configured) budget pool for expert calls.
        _init_expert_budget(db, budget_exp, cap_cash)
        spec = cap.policy(provider, "report") if hasattr(provider, "exception") else {}
        max_out = cap.output_limit(provider, "report") if hasattr(provider, "exception") else 32768
        compact_study = _compact_study_for_llm(study_data)
        if len(receipts)>=4:
            ev=(receipts[3].get("data",{}).get("profile") or {}).get("society")
            if ev:compact_study.update(frozen_findings=ev["findings"],condition=ev["plan"]["condition"])
        planner_warnings: list[str] = []
        used_tool_calls = 0

        def _invoke_metered(step_tag: str, msgs: list[dict[str, str]], validator: Callable[[Any], tuple[bool, Any, str]]):
            usage=_safe_budget_summary(db,budget_exp,cap_cash)
            if usage["used_micro_cny"]+usage["reserved_micro_cny"]>=cap_cash:
                raise FisherLabError("BUDGET_LIMIT","专家预算没有剩余额度。")
            # Unique task key per step & evidence & model so cached/rerun calls remain auditable.
            key = payload_digest([budget_exp, ev, provider.model, step_tag, cap_cash, msgs])
            def _do():
                obj, out = provider._call_json(msgs, max_output_tokens=max_out)
                if obj is None:
                    return out
                ok, val, hint = validator(obj)
                if not ok:
                    ctx = cap.CURRENT.get()
                    if isinstance(ctx, dict) and hint:
                        ctx["repair_hint"] = hint[:380]
                    out.status = "fallback"
                    out.reason = "invalid_output"
                    out.detail = hint[:200] or "专家模型输出未通过结构校验。"
                else:
                    out.intent = val
                return out

            return metered(
                db,
                budget_exp,
                b,
                r,
                "report",
                None,
                key,
                provider,
                (input_bound(msgs), payload_digest(msgs), msgs),
                _do,
                stop=stop_event,
            )

        # Stage 1: Bounded Planner Loop (two turns, up to four receipt lookups).
        if sess is not None and study_data.get("followup",None) != "":
            for turn in range(1, MAX_PLANNER_TURNS + 1):
                if check_stop() or used_tool_calls >= MAX_TOOL_CALLS:
                    break
                set_phase(f"专家规划分析步骤（第 {turn}/{MAX_PLANNER_TURNS} 轮，已调用 {used_tool_calls}/{MAX_TOOL_CALLS} 工具）…", 2, 5)
                planner_payload = dict(
                    turn=turn,
                    remaining_tool_calls=MAX_TOOL_CALLS - used_tool_calls,
                    environment="Stata 18 MP",
                    study_summary=compact_study,
                    receipts=[_compact_receipt_for_llm(rc) for rc in sess.receipts],
                )
                msgs = [
                    {"role": "system", "content": _PLANNER_SYS},
                    {"role": "user", "content": json.dumps(planner_payload, ensure_ascii=False)},
                ]

                def _val_plan(obj: Any) -> tuple[bool, Any, str]:
                    if not isinstance(obj, dict):
                        return False, None, '必须返回 JSON 对象 {"action":"call_tools"|"ready_to_write",...}'
                    act = obj.get("action")
                    if act == "ready_to_write":
                        return True, {"action": "ready_to_write", "calls": []}, ""
                    if act != "call_tools":
                        return False, None, 'action 仅允许 "call_tools" 或 "ready_to_write"。'
                    calls = obj.get("calls")
                    if not isinstance(calls, list):
                        return False, None, "calls 必须为数组。"
                    allowed = {"receipt"}
                    clean = []
                    for item in calls[:3]:
                        if isinstance(item,dict) and item.get("tool")=="stata_ols_cluster":
                            clean.append({"tool":"receipt","args":{"id":"R4"}})
                        if isinstance(item, dict) and item.get("tool") in allowed:
                            clean.append({"tool": item["tool"], "args": item.get("args") if isinstance(item.get("args"), dict) else {}})
                    return True, {"action": "call_tools", "calls": clean}, ""

                try:
                    decision = _invoke_metered(f"plan-{turn}", msgs, _val_plan)
                except FisherLabError as exc:
                    planner_warnings.append(f"规划第 {turn} 轮中止: {exc.message_zh}")
                    break
                if decision.get("action") != "call_tools" or not decision.get("calls"):
                    break
                for call in decision["calls"]:
                    if check_stop() or used_tool_calls >= MAX_TOOL_CALLS:
                        break
                    rid=call["args"].get("id")
                    for rec in sess.receipts[2:11]:
                        if rec["receipt_id"]==rid:
                            compact_study[rid]=[x for x in rec["data"]["rows"] if not x.get("rc")][:18]
                    used_tool_calls += 1
            receipts = list(sess.receipts)

        # Stage 2: Write publication-grade structured prose via grounded slot binding (Track B).
        set_phase("正在撰写理论驱动学术论文（槽位绑定防幻觉）…", 3, 5)
        wp = ledger.get("world_plan") or {}
        writer_payload = dict(
            question=(ledger.get("society") or {}).get("question") or compact_study.get("question"),
            design="random_ITT" if ledger["rand"] else "staggered_observe_CS",
            event_profile=wp.get("event_profile"),
            network_regime=wp.get("network_regime"),
            rule_corpus_source=wp.get("rule_corpus_source", "builtin_offline"),
            hypotheses=[
                {k: h.get(k) for k in ("code", "id", "name_zh", "status", "proposition_zh", "prediction_zh", "verdict", "verdict_detail", "cite_keys", "custom_ref_zh")}
                for h in ledger["hypotheses"]
            ],
            verified_slots=ledger["slots"],
            multi_summary=ledger["multi_rows"],
            robust_estimators=ledger["rob_rows"],
            theory_tests=ledger["th_rows"],
            bacon_diag=ledger["bc_rows"],
            available_cites=ledger["available_cites"],
            cite_style=cite_style,
            planner_warnings=planner_warnings,
            followup=study_data.get("followup") or "",
        )
        writer_msgs = [
            {"role": "system", "content": _WRITER_SYS},
            {"role": "user", "content": json.dumps(writer_payload, ensure_ascii=False)},
        ]

        report_obj = base_paper
        verification = ca.audit_paper(base_paper, receipts, ledger, strict_llm=False)
        retried = False
        try:
            llm_draft = _invoke_metered("write-1", writer_msgs, _validate_llm_v2_draft)
            candidate, _unres = _merge_llm_into_paper(base_paper, llm_draft, ledger, cite_style)
            set_phase("正在执行四层论断-证据审计…", 4, 5)
            ver_c = ca.audit_paper(candidate, receipts, ledger, strict_llm=True)
            if not ver_c["passed"] and not check_stop():
                retried = True
                set_phase("审计发现待修订项，正在执行 1 次定向修正…", 4, 5)
                fix_msgs = [
                    {"role": "system", "content": _WRITER_SYS},
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                **writer_payload,
                                "previous_draft": llm_draft,
                                "verification_issues_to_fix": ver_c["issues"],
                                "instruction": "请修正全部 verification_issues_to_fix（删除未核对数字、修正方向/显著性矛盾、改用 verified_slots 槽位与 available_cites 键），保留学术写作质量与完整 JSON 字段。",
                            },
                            ensure_ascii=False,
                        ),
                    },
                ]
                try:
                    fixed = _invoke_metered("write-repair", fix_msgs, _validate_llm_v2_draft)
                    candidate, _ = _merge_llm_into_paper(base_paper, fixed, ledger, cite_style)
                    ver_c = ca.audit_paper(candidate, receipts, ledger, strict_llm=True)
                except FisherLabError as exc:
                    ver_c["issues"].append(f"自动修正未完成: {exc.message_zh}")
            if ver_c["passed"]:
                report_obj = candidate
                verification = ver_c
                # Optional 5-dimension peer-reviewer critique (bounded single call)
                if not check_stop():
                    try:
                        set_phase("正在执行五维匿名审稿人自检…", 4, 5)
                        rev_msgs = [
                            {"role": "system", "content": _REVIEWER_SYS},
                            {
                                "role": "user",
                                "content": json.dumps(
                                    {
                                        "title": report_obj["title"],
                                        "abstract": report_obj["abstract"],
                                        "hypotheses": writer_payload["hypotheses"],
                                        "multi_summary": ledger["multi_rows"],
                                        "robust_estimators": ledger["rob_rows"],
                                        "theory_tests": ledger["th_rows"],
                                    },
                                    ensure_ascii=False,
                                ),
                            },
                        ]
                        rev_card = _invoke_metered("review-1", rev_msgs, _validate_reviewer_json)
                        report_obj["review_scorecard"] = rev_card
                    except FisherLabError:
                        pass  # Keep deterministic rubric scorecard
            else:
                verification = {
                    **ver_c,
                    "issues": ver_c["issues"] + ["云端槽位草稿未完全通过四层审计，已安全回退至零幻觉离线学术长文。"],
                }
        except FisherLabError as exc:
            verification = {
                **verification,
                "passed": False,
                "issues": [f"云端专家模型未完成，已保留出版级离线学术长文：{exc.message_zh}"],
            }

        verification["retried"] = retried
        if planner_warnings:
            verification["planner_warnings"] = planner_warnings

        usage = _safe_budget_summary(db, budget_exp, cap_cash)
        set_phase("已完成", 5, 5)
        return _scrub_obj(
            dict(
                kind="expert_report", package=package,
                schema="fl-expert-report-2",
                created_at=now_iso(),
                evidence=ev,
                experiment_id=x,
                branch_id=b,
                cutoff_round=r,
                expert_mode="llm_with_argoism" if sess is not None else "llm_only",
                cite_style=cite_style,
                imported_theories=imp_list,
                ledger_digest=ledger["digest"],
                provider=getattr(provider, "vendor", "deepseek"),
                model=getattr(provider, "model", "deepseek-flash"),
                thinking_policy=spec.get("thinking_policy"),
                thinking_effort=spec.get("thinking_effort"),
                budget_exp=budget_exp,
                usage_summary=usage,
                argoism_manifest=argo_manifest,
                receipts=receipts,
                report=report_obj,
                verification=verification,
            )
        )
    finally:
        if sess is not None:
            sess.close()
