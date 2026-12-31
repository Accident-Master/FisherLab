"""Descriptive pair support. Never feeds unsupported cells into Stata."""

from statistics import mean
import csv, json


def effective(g, phase, measure):
    if g is None or phase is None or measure is None or phase == measure:
        return None
    return g + int(phase > measure)


def grid(paths, first, bad, dep, number):
    result = []
    for g in sorted(set(first.values())):
        if g is None:
            continue
        for t in sorted({t for a in paths.values() for t in a if t >= g}):
            changes = [[], []]
            peer = unknown = interview = 0
            env = [set(), set()]
            for i, a in paths.items():
                if i in bad or (i in first and first[i] != g and first[i] <= t):
                    continue
                now = a.get(t, {})
                pre = a.get(g - 1, {})
                x, y = number(now.get(dep)), number(pre.get(dep))
                if (
                    x is None
                    or y is None
                    or any(v.get("present") != "1" for v in (now, pre))
                ):
                    continue
                grp = int(first.get(i) == g)
                changes[grp].append(x - y)
                env[grp].add(now.get("environment_id") or "")
                if not grp:
                    z = number(now.get("peer_exposure"))
                    unknown += int(z is None)
                    peer += int(bool(z))
                interview += any(a[k].get("intervention") for k in a if g - 1 <= k <= t)
            c, z = changes
            ok = bool(c and z)
            result.append(
                dict(
                    g=g,
                    t=t,
                    base=g - 1,
                    n=len(z),
                    controls=len(c),
                    delta=mean(z) - mean(c) if ok else None,
                    peer=peer,
                    peer_unknown=unknown,
                    interview=interview,
                    environment=bool(env[0] != env[1] and ok),
                    conclusion="描述性差值，因果不可识别"
                    if ok
                    else "NA · 缺少成对观测或未获知对照",
                )
            )
    return result


def attach(info, paths, first, bad, dep, number, src, work):
    if info["design"] == "random":
        return
    cells = grid(paths, first, bad, dep, number)
    if cells:
        with (work / "support.csv").open("w", encoding="utf8", newline="") as out:
            wr = csv.DictWriter(out, fieldnames=list(cells[0]))
            wr.writeheader()
            wr.writerows(cells)
    info["grid"] = cells
    info["warnings"].append(
        "支持格为逐格成对描述，含小队列。推断另限完整轨迹和共同支持。单一社会不能排除未测混杂或圈层同期冲击。"
    )
    for k, note in [
        ("environment", "两组可见环境不同，存在共时冲击风险。"),
        ("peer", "尚未获知对照中存在知情同伴接触，可能外溢。"),
        ("interview", "窗口含研究者实时访谈干预。"),
    ]:
        if any(a[k] for a in cells):
            info["warnings"].append(note)
    if (src / "evidence34.json").exists():
        study = json.loads((src / "world_plan.json").read_text(encoding="utf8"))
        ev = json.loads((src / "evidence34.json").read_text(encoding="utf8"))
        if ev["protocol"] != study["digest"] or ev["cutoff"] != info["head"]:
            raise ValueError("协议或截止轮不符")
        info["society"] = dict(
            ev,
            paths=ev["paths"][:12],
            path_count=len(ev["paths"]),
            plan={
                k: study[k]
                for k in (
                    "condition",
                    "network",
                    "mix",
                    "slots",
                    "relation",
                    "population",
                    "edges",
                    "cross",
                    "delivery",
                    "predictions",
                    "cards",
                    "rounds",
                    "mode",
                    "funding",
                    "event_profile",
                    "network_regime",
                    "community_profile",
                    "rule_corpus_version",
                    "rule_corpus_source",
                )
                if k in study
            },
        )
        ev = info["society"]
        from collections import Counter

        ev.update(
            direct=info["institution"],
            question=study["design"].get("question")
            or "居民获知前后，预定指标如何变化？",
            origins=dict(
                Counter(
                    row.get("source") or "基线"
                    for a in paths.values()
                    for row in a.values()
                )
            ),
            proofs=len(json.loads((src / "proofs.json").read_text(encoding="utf8")))
            if (src / "proofs.json").exists()
            else 0,
        )
        ev["findings"] = findings(ev)
        if (src / "interventions.json").exists():
            ev["quotes"] = [
                a
                for a in json.loads(
                    (src / "interventions.json").read_text(encoding="utf8")
                )
                if a.get("answer")
            ][:24]
        info["timing"] = study["delivery"]
        if study["rounds"] > info["head"]:
            info["warnings"].append("尚未完成计划总轮数，仅分析当前截止轮。")


def findings(ev):
    p = ev["plan"]
    s = ev["series"][-1]
    cards = {c["id"]: c.get("params", {}) for c in p["cards"] if c.get("enabled", True)}
    n, m = s.get("minor", 0), s.get("major", 0)
    a, b = s.get("minor_speech", 0), s.get("major_speech", 0)
    outside = s.get("outside", 0)
    count = s.get("aware", 0)
    observed = [
        (
            f"圈内少数表达 {a}/{n}，多数表达 {b}/{m}，按各圈已知晓有效私态相对中点计数，剔除中立与平局。",
            a * m < b * n if min(n, m) >= 5 else None,
        ),
        (
            f"已知晓者 {count} 人，较本人基线的绝对离中距离变化合计 {s.get('distance', 0)} 基点。按人数加权的圈内与圈间方差见附图。",
            s.get("distance", 0) > 0 if count else None,
        ),
        (
            f"机构直接收件经初始结构核心再跨圈送达 {ev['path_count']} 次，仅追踪有直接父收据的两跳。",
            ev["path_count"] > 0 if ev["direct"] else None,
        ),
        (
            f"已阅知非坚定者 {outside} 人，净态度变化 {s.get('shift', 0)} 基点。",
            s.get("shift", 0) * (-1 if cards.get("zealot", {}).get("against") else 1)
            > 0
            if s.get("fixed_aware") and outside
            else None,
        ),
        ("非随机选择、结构地位、同质性和共同环境仍可解释差异。", None),
    ]
    out = []
    for (name, ref, pred, contra), (value, ok), key in zip(
        p["predictions"],
        observed,
        ["spiral", "polarization", "two_step", "zealot", "selection"],
    ):
        scope = (
            "驱动模拟，方向符合也仅属实现内证据" if key in cards else "仅作待检验预测"
        )
        out.append(
            dict(
                name=name,
                source=ref,
                prediction=pred,
                counter=contra,
                observation=value,
                scope=scope,
                result="无法区分"
                if ok is None
                else "符合预测方向"
                if ok
                else "不支持预测方向",
            )
        )
    return out


def sections34(info, sections, sec, text):
    ev = info.get("society")
    if not ev:
        return sections
    p = ev["plan"]
    iv = ev.get("quotes", [])
    theories = [
        text(
            f"{v['name']}（{v['source']}） · {v['scope']}。预测为{v['prediction']}。反例或不可判条件为{v['counter']}。"
        )
        for v in ev["findings"]
    ]
    comparisons = [
        text(f"{v['name']} · {v['result']}。{v['observation']}") for v in ev["findings"]
    ]
    examples = [
        text(f"R{a['round']}　{a['category']} · {a['person']}　{a['reason']}。")
        for a in ev["cases"]
    ]
    quotes = [
        dict(
            type="quote",
            text=a["answer"],
            source=f"{a['person']} · R{a['round']} · "
            + ("实时干预" if a["live"] else "历史观察")
            + f" · {a['source']} · {a['id']}",
        )
        for a in iv
    ]
    path = [
        text(
            f"机构收据 {v['institution']} → {v['leader']}（R{v['arrived']}）→ {v['person']}（R{v['round']}，{v['receipt']}）。当轮政策行动 {v['reply']}，私态变化 {v['delta']} 基点，不能归因于单条收件。"
        )
        for v in ev["paths"][:3]
    ]
    return [
        sec(
            "研究问题与样本",
            [1, 4],
            text(ev["question"]),
            text(
                f"虚拟社会 · {info['n']} 人，R0 为基线，第 {info['at']} 轮公告，观察至 R{info['head']}。主要结果 {info['primary']}，本次计算 {info['dep']}。幸福变化按态度与信任相对基线的平均变化构造，不等同 CSS 调查测量。"
            ),
        ),
        sec(
            "事前理论与竞争预测",
            [4],
            text(
                "冻结版本 "
                + ev["protocol"]
                + "。选定机制从公告开始作用，其他解释均须标为探索。"
            ),
            *theories,
        ),
        sec(
            "社会构造与测量",
            [4],
            text(
                f"人口来源 {p['population']}。{p['network']}。初始有向边 {p['edges']} 条，跨圈 {p['cross']} 条。"
                + p["relation"]
            ),
            text(
                f"每轮模型席位 {p['slots']}，固定、动态和轮换按 {p['mix']} 分配。身份延续，动态选择可改变组成。费用上限 {p['funding']} 微元。记录来源 {ev['origins']}。"
            ),
            text(
                f"实际 Lean 核验 {ev['proofs']} 批，仅核查所列门槛与特定状态更新。未核验语言真实性、一般关系规则与因果。"
            ),
        ),
        *sections[:-1],
        sec("机制轨迹与竞争解释", [4, 8], *comparisons, *path),
        sec(
            "典型与反例访谈",
            [4],
            text(
                f"案例按截止轮记录筛选，不能代表现实群体。共 {ev['interviews']} 次虚拟访谈，其中实时干预 {ev['live']} 次。以下为模拟角色证词。"
                if iv
                else f"记录 {ev['interviews']} 次虚拟访谈，其中实时干预 {ev['live']} 次。无获准引文，以下仅列选案依据。"
            ),
            *examples,
            *quotes,
        ),
        sec(
            "讨论与后续检验",
            [4, 8],
            text(
                "圈层同期冲击、接触选择、模拟网络与模型分配可能共同改变表达及获知。访谈会引入研究者干预。单一社会无法提供跨社会独立重复。建议另行预注册跨种子复制并比较未触达及拒答者的构成。"
            ),
        ),
        dict(
            sections[-1],
            heading="附录 · 数据与复算",
            blocks=sections[-1]["blocks"]
            + [
                text(
                    "world_plan.json 固定预测，social_rounds.json 记录行为与关系变化，evidence34.json 记录轨迹，support.csv 列示成对支持格。访谈按导出时授权冻结。"
                )
            ],
        ),
    ]
