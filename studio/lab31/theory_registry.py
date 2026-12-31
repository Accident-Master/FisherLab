"""Unified theory catalog, verified scholarly citations, hypothesis builder & importer (V3.4.3).

Design principles:
- Covers ALL 8 BUILTIN_MECHANISMS, custom director expression mechanisms (`local_*`),
  and optional user-imported external theory hypotheses (`imported_hypothesis`).
- Every reference entry is grounded, explicitly formatted in GB/T 7714-2015, APA 7th,
  and BibTeX. Non-empirical simplified models (`net_benefit`) are transparently labeled
  rather than assigned fabricated paper citations.
- Distinguishes `driver` (hardwired into simulation rules/thresholds; matches are
  in-mechanism evidence only) vs `tested_natural` vs `imported_hypothesis`.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

# Verified canonical references (theories + econometrics/CSS methodology)
CITATIONS: dict[str, dict[str, Any]] = {
    "noelle1974": {
        "key": "noelle1974",
        "type": "article",
        "authors_apa": "Noelle-Neumann, E.",
        "authors_gb": "NOELLE-NEUMANN E",
        "authors_bib": "Noelle-Neumann, Elisabeth",
        "year": 1974,
        "title": "The spiral of silence: A theory of public opinion",
        "journal": "Journal of Communication",
        "volume": "24",
        "issue": "2",
        "pages": "43–51",
        "pages_bib": "43--51",
        "doi": "10.1111/j.1460-2466.1974.tb00367.x",
    },
    "moscovici1969": {
        "key": "moscovici1969",
        "type": "article",
        "authors_apa": "Moscovici, S., & Zavalloni, M.",
        "authors_gb": "MOSCOVICI S, ZAVALLONI M",
        "authors_bib": "Moscovici, Serge and Zavalloni, Marisa",
        "year": 1969,
        "title": "The group as a polarizer of attitudes",
        "journal": "Journal of Personality and Social Psychology",
        "volume": "12",
        "issue": "2",
        "pages": "125–135",
        "pages_bib": "125--135",
        "doi": "10.1037/h0027568",
    },
    "katz1955": {
        "key": "katz1955",
        "type": "book",
        "authors_apa": "Katz, E., & Lazarsfeld, P. F.",
        "authors_gb": "KATZ E, LAZARSFELD P F",
        "authors_bib": "Katz, Elihu and Lazarsfeld, Paul F.",
        "year": 1955,
        "title": "Personal influence: The part played by people in the flow of mass communications",
        "publisher": "Free Press",
        "address": "Glencoe, IL",
    },
    "mobilia2003": {
        "key": "mobilia2003",
        "type": "article",
        "authors_apa": "Mobilia, M.",
        "authors_gb": "MOBILIA M",
        "authors_bib": "Mobilia, Mauro",
        "year": 2003,
        "title": "Does a single zealot affect an infinite group of voters?",
        "journal": "Physical Review Letters",
        "volume": "91",
        "issue": "2",
        "pages": "028701",
        "pages_bib": "028701",
        "doi": "10.1103/PhysRevLett.91.028701",
    },
    "xie2011": {
        "key": "xie2011",
        "type": "article",
        "authors_apa": "Xie, J., Sreenivasan, S., Korniss, G., Zhang, W., Lim, C., & Szymanski, B. K.",
        "authors_gb": "XIE J, SREENIVASAN S, KORNISS G, et al",
        "authors_bib": "Xie, Jierui and Sreenivasan, Sameet and Korniss, Gyorgy and Zhang, Weituo and Lim, Chjan and Szymanski, Boleslaw K.",
        "year": 2011,
        "title": "Social consensus through the influence of committed minorities",
        "journal": "Physical Review E",
        "volume": "84",
        "issue": "1",
        "pages": "011130",
        "pages_bib": "011130",
        "doi": "10.1103/PhysRevE.84.011130",
    },
    "granovetter1978": {
        "key": "granovetter1978",
        "type": "article",
        "authors_apa": "Granovetter, M.",
        "authors_gb": "GRANOVETTER M",
        "authors_bib": "Granovetter, Mark",
        "year": 1978,
        "title": "Threshold models of collective behavior",
        "journal": "American Journal of Sociology",
        "volume": "83",
        "issue": "6",
        "pages": "1420–1443",
        "pages_bib": "1420--1443",
        "doi": "10.1086/226707",
    },
    "moynihan2015": {
        "key": "moynihan2015",
        "type": "article",
        "authors_apa": "Moynihan, D., Herd, P., & Harvey, H.",
        "authors_gb": "MOYNIHAN D, HERD P, HARVEY H",
        "authors_bib": "Moynihan, Donald and Herd, Pamela and Harvey, Hope",
        "year": 2015,
        "title": "Administrative burden: Learning, psychological, and compliance costs in citizen-state interactions",
        "journal": "Journal of Public Administration Research and Theory",
        "volume": "25",
        "issue": "1",
        "pages": "43–69",
        "pages_bib": "43--69",
        "doi": "10.1093/jopart/muu009",
    },
    "kahneman1979": {
        "key": "kahneman1979",
        "type": "article",
        "authors_apa": "Kahneman, D., & Tversky, A.",
        "authors_gb": "KAHNEMAN D, TVERSKY A",
        "authors_bib": "Kahneman, Daniel and Tversky, Amos",
        "year": 1979,
        "title": "Prospect theory: An analysis of decision under risk",
        "journal": "Econometrica",
        "volume": "47",
        "issue": "2",
        "pages": "263–291",
        "pages_bib": "263--291",
        "doi": "10.2307/1914185",
    },
    "dunbar1992": {
        "key": "dunbar1992",
        "type": "article",
        "authors_apa": "Dunbar, R. I. M.",
        "authors_gb": "DUNBAR R I M",
        "authors_bib": "Dunbar, Robin I. M.",
        "year": 1992,
        "title": "Neocortex size as a constraint on group size in primates",
        "journal": "Journal of Human Evolution",
        "volume": "22",
        "issue": "6",
        "pages": "469–493",
        "pages_bib": "469--493",
        "doi": "10.1016/0047-2484(92)90081-J",
    },
    "latane1981": {
        "key": "latane1981",
        "type": "article",
        "authors_apa": "Latané, B.",
        "authors_gb": "LATANÉ B",
        "authors_bib": "Latané, Bibb",
        "year": 1981,
        "title": "The psychology of social impact",
        "journal": "American Psychologist",
        "volume": "36",
        "issue": "4",
        "pages": "343–356",
        "pages_bib": "343--356",
        "doi": "10.1037/0003-066X.36.4.343",
    },
    "hegselmann2002": {
        "key": "hegselmann2002",
        "type": "article",
        "authors_apa": "Hegselmann, R., & Krause, U.",
        "authors_gb": "HEGSELMANN R, KRAUSE U",
        "authors_bib": "Hegselmann, Rainer and Krause, Ulrich",
        "year": 2002,
        "title": "Opinion dynamics and bounded confidence: Models, analysis and simulation",
        "journal": "Journal of Artificial Societies and Social Simulation",
        "volume": "5",
        "issue": "3",
        "pages": "2",
        "pages_bib": "2",
    },
    "cs2021": {
        "key": "cs2021",
        "type": "article",
        "authors_apa": "Callaway, B., & Sant’Anna, P. H. C.",
        "authors_gb": "CALLAWAY B, SANT'ANNA P H C",
        "authors_bib": "Callaway, Brantly and Sant'Anna, Pedro H. C.",
        "year": 2021,
        "title": "Difference-in-differences with multiple time periods",
        "journal": "Journal of Econometrics",
        "volume": "225",
        "issue": "2",
        "pages": "200–230",
        "pages_bib": "200--230",
        "doi": "10.1016/j.jeconom.2020.12.001",
    },
    "bjs2024": {
        "key": "bjs2024",
        "type": "article",
        "authors_apa": "Borusyak, K., Jaravel, X., & Spiess, J.",
        "authors_gb": "BORUSYAK K, JARAVEL X, SPIESS J",
        "authors_bib": "Borusyak, Kirill and Jaravel, Xavier and Spiess, Jann",
        "year": 2024,
        "title": "Revisiting event-study designs: Robust and efficient estimation",
        "journal": "Review of Economic Studies",
        "volume": "91",
        "issue": "6",
        "pages": "3253–3285",
        "pages_bib": "3253--3285",
        "doi": "10.1093/restud/rdae007",
    },
    "sa2021": {
        "key": "sa2021",
        "type": "article",
        "authors_apa": "Sun, L., & Abraham, S.",
        "authors_gb": "SUN L, ABRAHAM S",
        "authors_bib": "Sun, Liyang and Abraham, Sarah",
        "year": 2021,
        "title": "Estimating dynamic treatment effects in event studies with heterogeneous treatment effects",
        "journal": "Journal of Econometrics",
        "volume": "225",
        "issue": "2",
        "pages": "175–199",
        "pages_bib": "175--199",
        "doi": "10.1016/j.jeconom.2020.09.006",
    },
    "gb2021": {
        "key": "gb2021",
        "type": "article",
        "authors_apa": "Goodman-Bacon, A.",
        "authors_gb": "GOODMAN-BACON A",
        "authors_bib": "Goodman-Bacon, Andrew",
        "year": 2021,
        "title": "Difference-in-differences with variation in treatment timing",
        "journal": "Journal of Econometrics",
        "volume": "225",
        "issue": "2",
        "pages": "254–277",
        "pages_bib": "254--277",
        "doi": "10.1016/j.jeconom.2021.03.014",
    },
    "bh1995": {
        "key": "bh1995",
        "type": "article",
        "authors_apa": "Benjamini, Y., & Hochberg, Y.",
        "authors_gb": "BENJAMINI Y, HOCHBERG Y",
        "authors_bib": "Benjamini, Yoav and Hochberg, Yosef",
        "year": 1995,
        "title": "Controlling the false discovery rate: A practical and powerful approach to multiple testing",
        "journal": "Journal of the Royal Statistical Society: Series B",
        "volume": "57",
        "issue": "1",
        "pages": "289–300",
        "pages_bib": "289--300",
        "doi": "10.1111/j.2517-6161.1995.tb02031.x",
    },
    "gelman2006": {
        "key": "gelman2006",
        "type": "article",
        "authors_apa": "Gelman, A., & Stern, H.",
        "authors_gb": "GELMAN A, STERN H",
        "authors_bib": "Gelman, Andrew and Stern, Hal",
        "year": 2006,
        "title": "The difference between “significant” and “not significant” is not itself statistically significant",
        "journal": "The American Statistician",
        "volume": "60",
        "issue": "4",
        "pages": "328–331",
        "pages_bib": "328--331",
        "doi": "10.1198/000313006X152649",
    },
    "muller2013": {
        "key": "muller2013",
        "type": "article",
        "authors_apa": "Müller, B., Bohn, F., Dreßler, G., Groeneveld, J., Klassert, C., Martin, R., Schlüter, M., Schulze, J., Weise, H., & Schwarz, N.",
        "authors_gb": "MÜLLER B, BOHN F, DREßLER G, et al",
        "authors_bib": "Müller, Birgit and Bohn, Friedrich and Dreßler, Gunnar and Groeneveld, Jürgen and Klassert, Christian and Martin, Romina and Schlüter, Maja and Schulze, Jule and Weise, Hanna and Schwarz, Nina",
        "year": 2013,
        "title": "Describing human decisions in agent-based models – ODD+D, an extension of the ODD protocol",
        "journal": "Environmental Modelling & Software",
        "volume": "48",
        "pages": "37–48",
        "pages_bib": "37--48",
        "doi": "10.1016/j.envsoft.2013.06.003",
    },
}

# Full academic profiles for ALL 8 BUILTIN_MECHANISMS
THEORY_PROFILES: dict[str, dict[str, Any]] = {
    "spiral": {
        "id": "spiral",
        "name_zh": "沉默的螺旋",
        "discipline_zh": "传播学",
        "channel": "speak",
        "cite_keys": ["noelle1974"],
        "expected_dir": "negative",
        "proposition_zh": "当个体感知自身立场属于可见意见少数派且具备孤立敏感倾向时，其公开表达概率受到抑制，形成“公开意见偏向多数而私态分布仍具异质性”的剪刀差。",
        "prediction_zh": "已获知群体中，圈内少数意见持有者的公开表达率低于多数意见持有者；且少数派身份与高孤立敏感度呈现负向交互。",
        "falsification_zh": "少数派与多数派表达率差 ≥ 0、组间差异检验不显著或任一组有效观测不足 5 人时，不支持或无法判别。",
        "competing_zh": "选择性沉默也可能源于表达成本较高、低信任或议题显著性不足，而非感知孤立恐惧。",
        "econometric_spec": "LPM：expressed ~ minor_flag × isolation_c + i.t（个体聚类）与少数/多数表达率差检验",
    },
    "polarization": {
        "id": "polarization",
        "name_zh": "群体极化",
        "discipline_zh": "社会心理学",
        "channel": "private",
        "cite_keys": ["moscovici1969", "hegselmann2002"],
        "expected_dir": "positive",
        "proposition_zh": "同质互动与社会认同强化会使初始倾向相似的个体态度向更极端方向移动，拉大相对中立点的平均偏离度或圈层间分化。",
        "prediction_zh": "知晓后居民相对中立点（5000 基点）的平均绝对离中距离较基线 R0 显著上升，极端态度占比或圈层间方差扩大。",
        "falsification_zh": "偏离中点均值的期末较基线变化 ≤ 0 或配对检验不显著，则不支持群体极化。",
        "competing_zh": "有界信任排斥（bounded confidence rejection）与圈层异质先验亦可在无强极化机制下产生分化。",
        "econometric_spec": "配对前后差分：Δ|attitude_bp − 5000| = |att_end − 5000| − |att_0 − 5000|（t 检验与圈内/圈间方差分解）",
    },
    "two_step": {
        "id": "two_step",
        "name_zh": "两级传播",
        "discipline_zh": "传播学",
        "channel": "reach",
        "cite_keys": ["katz1955"],
        "expected_dir": "positive",
        "proposition_zh": "机构官方信息往往先被高入度/高中心性的意见领袖捕获，再经由可信人际转发跨圈触达普通受众，形成“机构 → 领袖 → 居民”两跳扩散。",
        "prediction_zh": "观察到可追溯父收据的“机构 → 结构核心 → 跨圈居民”两跳转发路径；且经人际间接触达者在响应与态度变化上可能异于直接触达者。",
        "falsification_zh": "存在机构直投但两跳路径数为 0，或间接接触者相对直接触达者无显著差异且触达覆盖未受中介贡献。",
        "competing_zh": "高中心性节点原本连接更多异质群体，两跳数量多可能仅反映初始网络拓扑与结构位置效应。",
        "econometric_spec": "路径溯源审计 + 受控对比（indirect_first vs direct_first 对 Δattitude 与行动率之差异）",
    },
    "zealot": {
        "id": "zealot",
        "name_zh": "坚定少数派",
        "discipline_zh": "社会动力学",
        "channel": "private",
        "cite_keys": ["mobilia2003", "xie2011"],
        "expected_dir": "positive",
        "proposition_zh": "一小部分立场固定、不受同伴意见动摇的坚定少数派通过持续单向表达，可能在长期互动中牵引非坚定外围群体发生同向态度漂移。",
        "prediction_zh": "严格剔除 fixed_stance=1 坚定者本人后，已获知的非坚定居民平均态度仍朝坚定派预设方向出现净移动。",
        "falsification_zh": "排除坚定者后外围非坚定群体净变化为零、反向或不显著，或样本无坚定者（自然模式）。",
        "competing_zh": "外部事件本身的情绪冲击与权威公告措辞可能同样推动外围群体单向移动。",
        "econometric_spec": "非坚定者子样本前后差分：Δattitude_bp（剔除 fixed_stance=1，避免机械自含误差）",
    },
    "threshold": {
        "id": "threshold",
        "name_zh": "集体行为阈值",
        "discipline_zh": "社会学",
        "channel": "apply",
        "cite_keys": ["granovetter1978"],
        "expected_dir": "positive",
        "proposition_zh": "个体是否采取可见行动取决于“周围已行动者比例”是否跨过自身心理阈值 τ，局部微小先动者可能诱发级联式行动扩散。",
        "prediction_zh": "已获知居民中，前期或当期同伴活跃/行动暴露越高（peer_exposure 或圈内已行动占比越高），个体进入行动中或已行动状态的概率越高。",
        "falsification_zh": "同伴暴露系数 ≤ 0 或在控制个体基线与轮次固定效应后不显著。",
        "competing_zh": "同期官方集中推广与共同社区冲击会使同伴行动率与本人行动率同时上升（反射问题，reflection problem）。",
        "econometric_spec": "双向固定效应 LPM：acted ~ peer_exposure + i.t + id FE（个体聚类，提示反射问题边界）",
    },
    "admin_burden": {
        "id": "admin_burden",
        "name_zh": "行政负担",
        "discipline_zh": "公共管理",
        "channel": "apply",
        "cite_keys": ["moynihan2015"],
        "expected_dir": "negative",
        "proposition_zh": "政策交互中的学习成本、遵从成本与心理成本（如材料门槛、流程复杂度与协助缺失）会显著抑制受助者的最终办成与行动完成率，并加剧弱势群体的行动受阻。",
        "prediction_zh": "高成本敏感度或材料不齐全群体（has_docs=0）的行动完成率更低、行动受阻（blocked）概率更高。",
        "falsification_zh": "高成本敏感/缺材料组在受阻率与完成率上未见预期差异，或交互效应不显著（如危机零材料门槛场景）。",
        "competing_zh": "服务窗口容量拥堵或个人需求强度低也可能导致未行动，须结合 blocked 原因分解判断。",
        "econometric_spec": "LPM：blocked/completed ~ cost_sensitivity_c + aware + cost×aware（个体聚类）与行动漏斗统计",
    },
    "loss_aversion": {
        "id": "loss_aversion",
        "name_zh": "参考点与损失厌恶",
        "discipline_zh": "行为经济学",
        "channel": "apply",
        "cite_keys": ["kahneman1979"],
        "expected_dir": "negative",
        "proposition_zh": "面对相同幅度结果，个体对相对参考点的“损失”比等量“收益”更加敏感（λ>1）；在行动风险与成本感知较高时，规避损失动机更强地影响行为决策。",
        "prediction_zh": "当事件涉及潜在损失或成本敏感度较高时，居民在获知后的行动响应或态度波动对成本敏感度与核验倾向呈非对称响应。",
        "falsification_zh": "高成本敏感/低收益预期群体未呈现预期抑制作⽤或方向相反。",
        "competing_zh": "一般风险厌恶与线性净收益权衡同样可产生负向成本弹性。",
        "econometric_spec": "异质响应检验：completed/attitude_bp ~ cost_sensitivity × aware + verify_tendency × aware",
    },
    "net_benefit": {
        "id": "net_benefit",
        "name_zh": "预期净收益门槛",
        "discipline_zh": "经济学",
        "channel": "apply",
        "cite_keys": [],  # Simplified benchmark model — no fake empirical citation
        "custom_ref_zh": "简化主观预期效用比较模型（本系统内部教学基准，非特定实证文献系数）",
        "expected_dir": "positive",
        "proposition_zh": "理性的有限信息个体仅在“主观成功率 × 预期收益 > 行动成本”时发起并推进政策相关行动。",
        "prediction_zh": "数字便利越高、成本敏感度越低或事件收益/紧迫度越高的居民，行动完成概率更高。",
        "falsification_zh": "成本敏感度系数为正或数字便利系数为负/不显著，则与简单净收益模型预测相悖。",
        "competing_zh": "社会规范、习惯与情绪驱动可能使低净收益个体仍采取行动，或高净收益个体因拖延放弃行动。",
        "econometric_spec": "LPM：completed ~ digital_access + cost_sensitivity（获知后样本，个体聚类）",
    },
}

DEFAULT_PREDICTED_IDS = ("spiral", "polarization", "two_step", "zealot")

_SECRET_PAT = re.compile(r"(?:sk-[A-Za-z0-9._-]{10,}|Bearer\s+[A-Za-z0-9._-]{12,})", re.I)


def _clean_text(val: Any, limit: int = 300) -> str:
    txt = str(val or "").strip()
    txt = _SECRET_PAT.sub("[REDACTED]", txt)
    txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", txt)
    return txt[:limit]


def parse_imported_theories(raw: Any) -> list[dict[str, Any]]:
    """Validate optional user-imported external theory hypotheses (JSON list or Markdown bullets)."""
    if not raw:
        return []
    items: list[dict[str, Any]] = []
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        if s.startswith("[") or s.startswith("{"):
            try:
                parsed = json.loads(s)
                raw = [parsed] if isinstance(parsed, dict) else parsed
            except json.JSONDecodeError:
                raw = _parse_markdown_theories(s)
        else:
            raw = _parse_markdown_theories(s)
    if not isinstance(raw, list):
        return []
    for idx, entry in enumerate(raw[:8], 1):
        if not isinstance(entry, dict):
            continue
        name = _clean_text(entry.get("name") or entry.get("title"), 80)
        prop = _clean_text(entry.get("proposition") or entry.get("hypothesis") or entry.get("assumption"), 400)
        if not name or not prop:
            continue
        ref = _clean_text(entry.get("source") or entry.get("citation") or entry.get("reference"), 200)
        direction = str(entry.get("direction") or "uncertain").lower()
        if direction not in ("positive", "negative", "uncertain"):
            direction = "uncertain"
        channel = str(entry.get("channel") or "attitude").lower()
        if channel not in ("attitude", "trust", "happiness", "satisfaction", "speak", "apply", "reach", "private", "relay"):
            channel = "attitude"
        tid = "imp_" + hashlib.blake2s(f"{idx}:{name}:{ref}".encode("utf-8"), digest_size=4).hexdigest()
        items.append({
            "id": tid,
            "name_zh": name,
            "discipline_zh": _clean_text(entry.get("discipline") or "外部导入", 32),
            "channel": channel,
            "expected_dir": direction,
            "proposition_zh": prop,
            "prediction_zh": _clean_text(entry.get("prediction") or prop, 300),
            "falsification_zh": _clean_text(entry.get("falsification") or "实证方向相反、统计不显著或样本支持不足时不支持该外部假说。", 240),
            "competing_zh": _clean_text(entry.get("competing") or "需注意网络依赖、选择性接触与模拟设定带来的替代解释。", 240),
            "custom_ref_zh": ref or "用户导入的外部理论摘要（未内置 DOI 核验）",
            "cite_keys": [],
            "status": "imported_hypothesis",
            "econometric_spec": "对应指标关联核验（仅作外部导入待检假说，不改变引擎底层规则）",
        })
    return items


def _parse_markdown_theories(text: str) -> list[dict[str, Any]]:
    """Parse lightweight Markdown blocks like '- 理论名（作者, 年份）：核心假设'."""
    out = []
    for line in text.splitlines():
        s = line.strip().lstrip("-*•").strip()
        if len(s) < 6 or "：" not in s and ":" not in s:
            continue
        sep = "：" if "：" in s else ":"
        head, body = s.split(sep, 1)
        head, body = head.strip(), body.strip()
        src = ""
        m = re.search(r"[（(]([^（）()]{3,80})[）)]$", head)
        if m:
            src = m.group(1).strip()
            head = head[: m.start()].strip()
        out.append({"name": head, "source": src, "proposition": body})
    return out


def format_citation_inline(key: str, style: str = "gb", order_map: dict[str, int] | None = None) -> str:
    """Format in-text citation in GB/T 7714-2015 sequential `[n]` or APA 7th `(Author, Year)`."""
    ref = CITATIONS.get(key)
    if not ref:
        return ""
    if style == "apa":
        surname = ref["authors_apa"].split(",")[0].strip()
        if "&" in ref["authors_apa"] or ref["authors_apa"].count(",") >= 3:
            if ref["authors_apa"].count(",") >= 3:
                return f"({surname} et al., {ref['year']})"
            second = ref["authors_apa"].split("&")[-1].split(",")[0].strip()
            return f"({surname} & {second}, {ref['year']})"
        return f"({surname}, {ref['year']})"
    idx = (order_map or {}).get(key)
    return f"[{idx}]" if idx else f"({ref['authors_gb'].split(',')[0].title()}, {ref['year']})"


def format_reference_entry(key: str, style: str = "gb", index: int | None = None) -> str:
    """Format full bibliography entry in GB/T 7714-2015 or APA 7th."""
    ref = CITATIONS.get(key)
    if not ref:
        return ""
    if style == "apa":
        if ref["type"] == "book":
            return f"{ref['authors_apa']} ({ref['year']}). {ref['title']}. {ref['publisher']}."
        vol_iss = f"{ref['volume']}({ref['issue']})" if ref.get("issue") else f"{ref.get('volume', '')}"
        doi_part = f" https://doi.org/{ref['doi']}" if ref.get("doi") else ""
        return f"{ref['authors_apa']} ({ref['year']}). {ref['title']}. {ref['journal']}, {vol_iss}, {ref['pages']}.{doi_part}"
    prefix = f"[{index}] " if index is not None else ""
    if ref["type"] == "book":
        return f"{prefix}{ref['authors_gb']}. {ref['title']}[M]. {ref.get('address', '')}: {ref['publisher']}, {ref['year']}."
    vol_iss = f"{ref['volume']}({ref['issue']})" if ref.get("issue") else f"{ref.get('volume', '')}"
    return f"{prefix}{ref['authors_gb']}. {ref['title']}[J]. {ref['journal']}, {ref['year']}, {vol_iss}: {ref['pages']}."


def format_bibtex_entry(key: str) -> str:
    """Format compilable BibTeX entry for verified citation key."""
    ref = CITATIONS.get(key)
    if not ref:
        return ""
    if ref["type"] == "book":
        return (
            f"@book{{{ref['key']},\n"
            f"  author = {{{ref['authors_bib']}}},\n"
            f"  title = {{{ref['title']}}},\n"
            f"  publisher = {{{ref['publisher']}}},\n"
            f"  address = {{{ref.get('address', '')}}},\n"
            f"  year = {{{ref['year']}}}\n"
            f"}}"
        )
    lines = [
        f"@article{{{ref['key']},",
        f"  author = {{{ref['authors_bib']}}},",
        f"  title = {{{ref['title']}}},",
        f"  journal = {{{ref['journal']}}},",
        f"  year = {{{ref['year']}}},",
    ]
    if ref.get("volume"):
        lines.append(f"  volume = {{{ref['volume']}}},")
    if ref.get("issue"):
        lines.append(f"  number = {{{ref['issue']}}},")
    if ref.get("pages_bib"):
        lines.append(f"  pages = {{{ref['pages_bib']}}},")
    if ref.get("doi"):
        lines.append(f"  doi = {{{ref['doi']}}},")
    lines[-1] = lines[-1].rstrip(",")
    lines.append("}")
    return "\n".join(lines)


def build_hypotheses(
    cards: list[dict[str, Any]] | None,
    imported_theories: list[dict[str, Any]] | None = None,
    condition: str = "natural",
) -> list[dict[str, Any]]:
    """Build formal numbered hypotheses (H1..Hk) covering ALL active, custom, and benchmark theories."""
    cards = list(cards or [])
    card_by_id = {str(c.get("id")): c for c in cards if isinstance(c, dict)}
    ordered: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. All explicitly active driver cards (including ALL 8 builtins + custom `local_*`)
    for c in cards:
        cid = str(c.get("id") or "")
        if not cid or cid in seen_ids:
            continue
        seen_ids.add(cid)
        if cid in THEORY_PROFILES:
            prof = dict(THEORY_PROFILES[cid])
            prof["status"] = "driver"
            prof["params"] = c.get("params") or {}
            ordered.append(prof)
        else:
            # Custom director expression mechanism (`local_*`)
            ordered.append({
                "id": cid,
                "name_zh": _clean_text(c.get("title") or cid, 60),
                "discipline_zh": "自定义机制",
                "channel": str(c.get("channel") or "apply"),
                "expected_dir": "uncertain",
                "proposition_zh": _clean_text(c.get("hypothesis") or "研究者在导演系统中定义的局部行为规则。", 350),
                "prediction_zh": _clean_text(c.get("property") or c.get("hypothesis") or "对应通道输出随条件变量呈预设方向变化。", 300),
                "falsification_zh": "对应通道统计检验无显著变化或方向与设定性质相反时不支持。",
                "competing_zh": "网络接触、人口异质性与服务约束可能混杂自定义规则的宏观表现。",
                "custom_ref_zh": f"导演系统自定义表达式机制（id={cid}, v{c.get('version', 1)}）",
                "cite_keys": [],
                "status": "driver",
                "params": c.get("params") or {},
                "econometric_spec": f"通道响应检验（{c.get('channel') or 'apply'} 通道；零权重负控可验证实现边界）",
            })

    # 2. Benchmark classical theories evaluated as natural-emergence predictions (even if not enabled as drivers)
    for bid in DEFAULT_PREDICTED_IDS:
        if bid in seen_ids:
            continue
        seen_ids.add(bid)
        prof = dict(THEORY_PROFILES[bid])
        prof["status"] = "tested_natural"
        prof["params"] = {}
        ordered.append(prof)

    # 3. Also evaluate admin_burden & threshold as natural checks if not already listed
    for bid in ("threshold", "admin_burden"):
        if bid in seen_ids:
            continue
        seen_ids.add(bid)
        prof = dict(THEORY_PROFILES[bid])
        prof["status"] = "tested_natural"
        prof["params"] = {}
        ordered.append(prof)

    # 4. User-imported external theoretical hypotheses (read-only lens, never alters simulation)
    for imp in (imported_theories or []):
        if imp["id"] not in seen_ids:
            seen_ids.add(imp["id"])
            ordered.append(dict(imp))

    out: list[dict[str, Any]] = []
    for idx, item in enumerate(ordered, 1):
        out.append({
            **item,
            "code": f"H{idx}",
            "is_driver": item["status"] == "driver",
            "status_zh": (
                "驱动模拟（符合仅属实现内证据）"
                if item["status"] == "driver"
                else "外部导入假说（仅作待检框架）"
                if item["status"] == "imported_hypothesis"
                else "自然涌现对照检验"
            ),
            "params": card_by_id.get(item["id"], {}).get("params", item.get("params", {})),
        })
    return out
