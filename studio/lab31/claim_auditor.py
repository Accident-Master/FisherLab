"""4-layer deterministic claim-evidence auditor (CiteAudit / citation-audit inspired, V3.4.3).

Layers:
1. Placeholder & Citation Integrity: zero unresolved `{{...}}`, valid receipt IDs, approved bib keys.
2. Residual Numeric Audit: ignores structural labels (H1, 表 2, 图 1, R0–R8, dates/versions,
   standard alpha cutoffs), verifies remaining free-prose decimals/percentages/p-values against ledger.
3. Claim-Direction & Epistemic Alignment: ensures directional/significance claims match Stata
   signs & p/q values, blocks real-world causal overclaims, and prevents driver-as-emergence claims.
4. Security & Privacy Hygiene: blocks secrets, `reasoning_content`, and unauthorized raw quotes.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from . import theory_registry as tr

_SECRET_PAT = re.compile(r"(?:sk-[A-Za-z0-9._-]{10,}|Bearer\s+[A-Za-z0-9._-]{12,}|[0-9a-f]{32}\.[A-Za-z0-9]{10,})", re.I)
_UNRESOLVED_SLOT_PAT = re.compile(r"\{\{[^}]+\}\}")
_STRUCT_LABEL_PAT = re.compile(r"(?:H\d+|表\s*[A-Z]?\d+[a-z]?|图\s*\d+[a-z]?|第\s*\d+\s*轮|R\d+|V\d+\.\d+(?:\.\d+)?|\d{4}-\d{2}-\d{2}|20\d{2}|19\d{2}|95%\s*CI|95%\s*置信区间|p\s*[<≤＜]\s*0?\.(?:1|05|01|001|0001)|q\s*[<≤＜]\s*0?\.(?:1|05|01)|5%\s*水平|1%\s*水平|10%\s*水平|\(\d+\))", re.I)
_PCT_PAT = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*%")
_DEC_PAT = re.compile(r"(?<![A-Za-z0-9_.])([+-]?\d+\.\d{2,})(?![A-Za-z0-9_.])")
_PVAL_PAT = re.compile(r"(?<![A-Za-z0-9_])p\s*(?:值)?\s*[=＝]\s*(0?\.\d+)", re.I)

_NEG_TOKENS = ("不", "未", "非", "无法", "难以", "不能", "不可", "严禁", "禁止", "不得", "并非", "绝不", "杜绝")
_REAL_WORLD_OVERCLAIMS = (
    "证明了现实",
    "证实了现实",
    "证明现实政策有效",
    "证明该政策有效",
    "导致了现实",
    "真实世界因果",
    "可以直接推广到现实",
    "可以直接外推至现实",
    "证实了该理论的现实效度",
)
_OUTCOME_ALIASES = {
    "内禀幸福感": "y_happiness",
    "幸福感": "y_happiness",
    "信任": "trust_bp",
    "态度": "attitude_bp",
    "动态影响": "y_impact",
    "行动参与": "y_participation",
    "公开表达": "y_voice",
}


def _collect_numbers(obj: Any, bucket: set[float], depth: int = 0) -> None:
    if depth > 10 or obj is None or isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            v = float(obj)
            bucket.update((v, abs(v)))
            if -2.0 <= v <= 2.0:
                bucket.update((v * 100.0, abs(v) * 100.0))
        return
    if isinstance(obj, str):
        for m in re.finditer(r"[-+]?\d+(?:\.\d+)?", obj):
            try:
                v = float(m.group(0))
                if math.isfinite(v):
                    bucket.update((v, abs(v)))
            except ValueError:
                pass
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("code_sha256", "input_hash", "data_sha256", "digest", "protocol", "package", "draws", "distributions", "values"):
                continue
            _collect_numbers(v, bucket, depth + 1)
    elif isinstance(obj, list):
        for x in obj:
            _collect_numbers(x, bucket, depth + 1)


def _match_num(val: float, corpus: list[float], tol_abs: float, tol_rel: float) -> bool:
    for ref in corpus:
        if abs(val - ref) <= max(tol_abs, tol_rel * abs(ref)):
            return True
    return False


def _has_neg_prefix(text: str, pos: int, window: int = 12) -> bool:
    prefix = text[max(0, pos - window): pos]
    return any(tok in prefix for tok in _NEG_TOKENS)


def _iter_prose_blocks(report: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for k in ("title", "subtitle", "abstract", "executive_summary"):
        if isinstance(report.get(k), str) and report[k].strip():
            out.append(report[k])
    for sec in report.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        if isinstance(sec.get("heading"), str):
            out.append(sec["heading"])
        for blk in sec.get("blocks") or []:
            if not isinstance(blk, dict):
                continue
            bt = blk.get("type")
            if bt in ("p", "callout"):
                for k in ("title", "text"):
                    if isinstance(blk.get(k), str):
                        out.append(blk[k])
            elif bt == "list":
                out.extend(str(i) for i in (blk.get("items") or []))
            elif bt == "receipt_table":
                for k in ("caption", "note"):
                    if isinstance(blk.get(k), str):
                        out.append(blk[k])
    out.extend(str(x) for x in (report.get("limitations") or []))
    out.extend(str(x) for x in (report.get("next_experiments") or []))
    return out


def audit_paper(
    report: dict[str, Any],
    receipts: list[dict[str, Any]],
    ledger: dict[str, Any],
    *,
    strict_llm: bool = False,
) -> dict[str, Any]:
    """Audit a composed v2 manuscript across all 4 grounding & epistemic layers."""
    issues: list[str] = []
    warnings: list[str] = []
    if not isinstance(report, dict):
        return {"passed": False, "issues": ["报告根节点必须为 JSON 对象。"], "warnings": [], "numeric_checked": 0, "citations_checked": 0, "unknown_citations": []}

    raw = json.dumps(report, ensure_ascii=False)
    # Layer 4a: security / secret / prohibited fields
    if "reasoning_content" in report or '"reasoning_content"' in raw:
        issues.append("检测到禁止存储的 reasoning_content 字段。")
    if _SECRET_PAT.search(raw):
        issues.append("检测到疑似凭证/密钥片段，已拦截。")

    # Layer 1: placeholders, receipt IDs, reference keys
    unresolved = sorted(set(_UNRESOLVED_SLOT_PAT.findall(raw)))
    if unresolved:
        issues.append("存在未解析证据槽位: " + ", ".join(unresolved[:8]))

    valid_rids = {str(r.get("receipt_id")) for r in receipts if r.get("receipt_id")}
    cited_rids: list[str] = []
    for sec in report.get("sections") or []:
        cited_rids.extend(str(x) for x in (sec.get("citations") or []))
        for blk in sec.get("blocks") or []:
            if isinstance(blk, dict) and blk.get("type") in ("receipt_table", "receipt_chart") and blk.get("receipt_id"):
                cited_rids.append(str(blk["receipt_id"]))
    unknown_rids = sorted({c for c in cited_rids if c not in valid_rids})
    if unknown_rids:
        issues.append("引用了不存在的回执编号: " + ", ".join(unknown_rids))

    bad_bib = [r.get("key") for r in (report.get("references") or []) if r.get("key") not in tr.CITATIONS]
    if bad_bib:
        issues.append("参考文献包含未核实条目: " + ", ".join(str(x) for x in bad_bib))

    # Layer 1b: Strict sequential GB/T 7714-2015 first-appearance check ([1], [2], [3], ..., [N])
    if (report.get("cite_style") or "gb") == "gb":
        first_seen: list[int] = []
        scan_chunks: list[str] = []
        if isinstance(report.get("abstract"), str):
            scan_chunks.append(report["abstract"])
        for sec in report.get("sections") or []:
            for blk in sec.get("blocks") or []:
                if isinstance(blk, dict) and blk.get("type") in ("p", "callout", "formula") and isinstance(blk.get("text"), str):
                    scan_chunks.append(blk["text"])
                elif isinstance(blk, dict) and blk.get("type") == "list":
                    scan_chunks.extend(str(x) for x in (blk.get("items") or []))
        valid_ref_nums = {int(r["index"]) for r in (report.get("references") or []) if str(r.get("index", "")).isdigit()}
        for ch in scan_chunks:
            for m in re.finditer(r"\[(\d{1,3})\](?!\()", ch):
                num_i = int(m.group(1))
                if num_i not in valid_ref_nums:
                    issues.append(f"文内引文 [{num_i}] 缺少对应的已核实文献。")
                elif num_i not in first_seen:
                    first_seen.append(num_i)
        expected_seq = list(range(1, len(first_seen) + 1))
        if first_seen != expected_seq:
            issues.append(f"参考文献文内首次出现顺序非严格递增: 实测 {first_seen[:18]}，应为 {expected_seq[:18]}")

    # Build numeric & pvalue corpora (only real grounded values + small structural constants; NO blanket 100.0)
    corpus_set: set[float] = {0.0, 1.0, 5.0, 10.0, 95.0, 0.01, 0.05, 0.1, 500.0, 501.0, 5000.0, 10000.0}
    _collect_numbers(ledger.get("slots"), corpus_set)
    for rec in receipts:
        _collect_numbers(rec.get("data"), corpus_set)
    corpus = sorted(corpus_set)

    multi_by_out = ledger.get("multi_by_out") or {}
    driver_names = [h["name_zh"] for h in (ledger.get("hypotheses") or []) if h.get("is_driver")]

    checked = 0
    flagged_nums: list[str] = []
    texts = _iter_prose_blocks(report)

    for txt in texts:
        # Layer 3a: real-world overclaim check
        for phrase in _REAL_WORLD_OVERCLAIMS:
            pos = 0
            while (idx := txt.find(phrase, pos)) != -1:
                pos = idx + len(phrase)
                if not _has_neg_prefix(txt, idx):
                    msg = f"存在过强的现实因果或效度外推表述：「{phrase}」"
                    if msg not in issues:
                        issues.append(msg)

        # Layer 3b: driver-as-natural-emergence claim check
        for dn in driver_names:
            for m in re.finditer(re.escape(dn) + r"[^。；\n]{0,24}(?:自然涌现验证|独立证实了现实|证明了该理论在现实)", txt):
                if not _has_neg_prefix(txt, m.start()):
                    issues.append(f"机制「{dn}」为驱动规则，不可宣称为自然涌现独立验证或现实证实。")

        # Layer 3c: sentence-level directional & significance alignment check
        for sent in re.split(r"[。；\n]+", txt):
            if not sent.strip():
                continue
            for alias, out_k in _OUTCOME_ALIASES.items():
                row = multi_by_out.get(out_k)
                if not row or (row.get("rc") or 0) != 0 or row.get("coef") is None:
                    continue
                if alias not in sent:
                    continue
                coef = float(row["coef"])
                pv = float(row["fdr_q"] if row.get("fdr_q") is not None else (row.get("p") if row.get("p") is not None else 1.0))
                if ("负向显著" in sent or "显著下降" in sent or "显著抑制" in sent) and not _has_neg_prefix(sent, sent.find("显著") if "显著" in sent else 0, 8):
                    if coef > 0 and pv < 0.05:
                        issues.append(f"论断方向与 Stata 回执相反：{alias} 实际 β={coef:.3f}（正向），但正文声称负向显著。")
                if ("正向显著" in sent or "显著上升" in sent or "显著提升" in sent) and not _has_neg_prefix(sent, sent.find("显著") if "显著" in sent else 0, 8):
                    if coef < 0 and pv < 0.05:
                        issues.append(f"论断方向与 Stata 回执相反：{alias} 实际 β={coef:.3f}（负向），但正文声称正向显著。")

        # Layer 2: residual numeric scan (only outside structured tables & structural labels)
        cleaned = _STRUCT_LABEL_PAT.sub(" ", txt)
        for m in _PVAL_PAT.finditer(cleaned):
            val = float(m.group(1))
            checked += 1
            if not _match_num(val, corpus, 0.0005, 0.02):
                flagged_nums.append(f"p={m.group(1)}")
        tmp = _PVAL_PAT.sub(" ", cleaned)
        for m in _PCT_PAT.finditer(tmp):
            raw_p = m.group(1)
            val = float(raw_p)
            checked += 1
            decs = len(raw_p.split(".")[1]) if "." in raw_p else 0
            tol_p = 0.0055 if decs >= 2 else 0.055
            tol_r = 0.0 if decs >= 2 else 0.0005
            if not _match_num(val, corpus, tol_p, tol_r):
                flagged_nums.append(f"{raw_p}%")
        tmp = _PCT_PAT.sub(" ", tmp)
        for m in _DEC_PAT.finditer(tmp):
            val = float(m.group(1))
            # Skip simple scoring denominators like 4.20 / 5.0
            if strict_llm is False and re.search(r"5\.0", tmp[m.end(): m.end() + 8]):
                continue
            checked += 1
            tol_a = 0.004 if abs(val) < 1.0 else 0.02
            if not _match_num(val, corpus, tol_a, 0.01):
                flagged_nums.append(m.group(1))

    if flagged_nums:
        uniq = list(dict.fromkeys(flagged_nums))[:12]
        issues.append("以下数值未在实验数据或 Stata 回执中核对到: " + ", ".join(uniq))

    # Layer 4b: unauthorized quotes check in strict_llm mode
    if strict_llm:
        allowed_q = {str(q.get("answer") or "").strip() for q in (ledger.get("quotes") or [])}
        for sec in report.get("sections") or []:
            for blk in sec.get("blocks") or []:
                if isinstance(blk, dict) and blk.get("type") == "quote":
                    qt = str(blk.get("text") or "").strip()
                    if qt and qt not in allowed_q:
                        issues.append("检测到未经授权或疑似编造的访谈原话引文。")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "numeric_checked": checked,
        "citations_checked": len(set(cited_rids)),
        "unknown_citations": unknown_rids,
        "unresolved_slots": unresolved,
    }
