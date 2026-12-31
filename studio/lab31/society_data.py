"""V34 committed records only. No raw CSS fields, engine prompts or hidden reasoning."""

from collections import Counter, defaultdict
from statistics import mean, pvariance, median
import json
from education.fisherlab.social import draw

COLUMNS = {
    "y_impact": "当轮网络影响分 0–10000",
    "announcement": "预定公告轮",
    "measure_phase": "轮内测量阶段",
    "read_phase": "首次政策阅知阶段",
    "first_receipt": "首次阅知收据",
    "first_source": "direct/indirect",
    "first_parent": "上游收据",
    "relative_time": "相对首次获知轮，未获知为空",
    "peer_exposure": "当轮知情同伴日常收件数，不代表获知",
    "environment_id": "可见的合成日常机会",
    "intervention": "本轮输入的访谈干预ID",
    "prior_position": "初始结构地位分值",
    "impact": "衰减传播响应分，非说服效果",
    "bridge": "实际跨圈数",
    "selection": "预定模型席位或规则",
    "daily_action": "已提交日常行为",
    "daily_received": "实际日常送达数",
    "private_status": "有效/拒答/技术缺失/政策未知",
    "policy_card": "首次阅知政策卡摘要",
    "input_digest": "可见状态输入摘要",
    "observed_private": "本人态度提案，拒答留空",
    "response": "响应数",
    "fixed": "机制固定者",
    "happiness_bp": "节点内禀一般模拟幸福感 0–10000（R0起连续）",
    "satisfaction_bp": "节点内禀事件/政策满意度（获知前为空）",
    "assimilated_n": "当轮有界信任同化接收次数",
    "ignored_n": "当轮超出信任窗口忽略次数",
    "rejected_n": "当轮超出排斥阈值背离次数",
    "node_out_deg": "当轮基础有向出度（受k_out_max约束）",
    "node_in_deg": "当轮基础有向入度",
}


def cols(f, i, d, exposed):
    s = f["social"]
    log = s["log"]
    p = s["plan"]
    r = log.get("round", 0)
    a = f["states"][i]
    m = s["rank"][i]
    first = exposed.get(i, {})
    t = log.get("inputs", {}).get(i, {})
    status = (
        "技术缺失"
        if d.get("source") == "rule_fallback"
        else "拒答"
        if d.get("proposal", {}).get("private", 1) is None
        else "有效"
        if first
        else "政策未知"
    )
    inf = d.get("influence_filter") or [0, 0, 0]
    net = f.get("network") or {}
    return dict(
        announcement=p["at"],
        measure_phase=7,
        read_phase=first.get("phase"),
        first_receipt=first.get("receipt"),
        first_source=first.get("source"),
        first_parent=first.get("parent"),
        policy_card=first.get("card"),
        relative_time=r - a["aware_at"] if first else None,
        peer_exposure=len(log.get("peer", {}).get(i, [])) if r else None,
        environment_id=t.get("environment"),
        intervention=t.get("live") or None,
        prior_position=m["prior"],
        impact=m["impact"],
        bridge=m["bridge"],
        selection=log.get("slots", {}).get(i, {}).get("kind", "规则") if r else None,
        daily_action=d.get("daily", {}).get("action"),
        daily_received=sum(str(x).startswith("life-") for x in t.get("evidence", [])),
        private_status=status,
        input_digest=t.get("digest"),
        observed_private=(d.get("proposal") or d.get("rule_proposal") or {}).get(
            "private"
        ),
        response=m["respond"],
        fixed=bool(a.get("fixed_stance")),
        happiness_bp=a.get("happiness_bp"),
        satisfaction_bp=a.get("satisfaction_bp"),
        assimilated_n=inf[0],
        ignored_n=inf[1],
        rejected_n=inf[2],
        node_out_deg=len((net.get("out_adj") or {}).get(i, ())),
        node_in_deg=len((net.get("in_adj") or {}).get(i, ())),
    )


def cases(f):
    s = f["social"]
    p = s["plan"]
    rank = s["rank"]
    states = f["states"]
    r = s["log"].get("round", 0)
    pool = defaultdict(list)
    groups = defaultdict(list)
    for i, v in states.items():
        groups[p["circles"][i][0]].append(i)
    for g, ids in sorted(groups.items()):
        mid = median(states[i]["attitude_bp"] for i in ids)
        for i in ids:
            v = states[i]
            a = rank[i]
            value = v["attitude_bp"]

            def add(label, score, reason):
                pool[label].append(
                    dict(
                        person=i,
                        group=g,
                        round=r,
                        score=score,
                        reason=reason,
                        tie=draw(p["seed"], r, i, label),
                    )
                )

            add("圈内典型", -abs(mid - value), f"{g} 态度 {value}，圈内中位 {mid:g}")
            if not r:
                continue
            if a["reach"]:
                add(
                    "传播节点",
                    a["impact"],
                    f"当轮触达 {a['reach']} 人，收到 {a['respond']} 次响应",
                )
            if a["bridge"]:
                add("跨圈桥梁", a["bridge"], f"当轮触及 {a['bridge']} 个外圈")
            if v["aware_at"] is None:
                add("未获知", a["prior"], "截至快照无政策阅知事件")
            elif value < 4500:
                add("反对案例", 5000 - value, f"已获知且态度 {value} < 4500")
            if v["expressed_at"] is None:
                add("政策沉默", a["prior"], "暂无政策发言")
            if abs(a.get("turn", 0)) >= 300:
                add("态度转折", abs(a["turn"]), f"较上轮变化 {a['turn']:+} 基点")
            if a["dissent"]:
                add("收到反驳", a["dissent"], f"当轮 {a['dissent']} 次反驳")
    for k, items in pool.items():
        items.sort(key=lambda a: (-a["score"], a["tie"], a["person"]))
    chosen = []
    for k, items in pool.items():
        seen = set()
        for a in items:
            if a["group"] not in seen and (k == "圈内典型" or not seen):
                chosen.append(dict(a, category=k))
                seen.add(a["group"])
    return dict(
        seed=p["seed"],
        round=r,
        rule="同类按分值降序，种子破平。典型每圈一人，其余取首位，允许重叠。其余未达阈值或排序靠后，无替补。",
        pool=pool,
        chosen=chosen,
        coverage={k: len(a) for k, a in groups.items()},
    )


def snapshot(f, detailed=False):
    s = f["social"]
    rank = s["rank"]
    log = s["log"]
    p = s["plan"]
    return dict(
        plan=p
        if detailed
        else {
            k: p[k]
            for k in (
                "digest",
                "at",
                "condition",
                "mix",
                "cards",
                "predictions",
                "relation",
                "delivery",
                "cross",
                "edges",
                "network",
                "event_profile",
                "network_regime",
                "community_profile",
                "mix_preset",
            )
            if k in p
        },
        cases=cases(f)["chosen"],
        rank=rank,
        edges=[
            [
                i,
                j,
                v["fam"],
                v["trust"],
                v["count"],
                v["kind"],
                10000
                - abs(f["states"][i]["attitude_bp"] - f["states"][j]["attitude_bp"])
                if all(
                    f["states"][k]["aware_at"] is not None
                    and f["states"][k].get("private_observed")
                    for k in (i, j)
                )
                else None,
            ]
            for i, a in s["ties"].items()
            for j, v in a.items()
        ],
        **{
            k: log.get(k)
            for k in (
                "daily",
                "delivered",
                "environment",
                "activity",
                "backlog",
                "changed",
                "quiet",
                "slots",
                "exposure",
                "peer",
                "influence_stats",
            )
        },
    )


class Evidence:
    def __init__(self, f):
        s = f["social"]
        self.plan = s["plan"]
        self.initial = s["ties"]
        self.exposed = {}
        self.logs = []
        self.series = []
        self.paths = []
        self.parents = {}
        self.positions = {
            a["id"] for a in f["profiles"] if a["id"] in f["network"]["brokers"]
        }
        self.base = {i: v["attitude_bp"] for i, v in f["states"].items()}

    def append(self, f, decisions, inbox, r, text):
        s = f["social"]
        log = s["log"]
        self.exposed.update(log.get("exposure", {}))
        circles = self.plan["circles"]
        records = {}
        valid = {}
        by = defaultdict(list)
        count = Counter()
        for i, v in f["states"].items():
            d = decisions.get(i, {})
            a = d.get("proposal") or d.get("rule_proposal") or {}
            records[i] = {
                k: v
                for k, v in a.items()
                if text or k not in ("text", "reason", "subject")
            }
            if a.get("private", 1) is None or d.get("source") == "rule_fallback":
                continue
            valid[i] = v["attitude_bp"]
            if v.get("aware_at") is not None:
                by[circles[i][0]].append(valid[i])
        for i, v in valid.items():
            st = f["states"][i]
            if st["aware_at"] is None:
                continue
            group = by[circles[i][0]]
            side = (v > 5000) - (v < 5000)
            if side:
                diff = sum((x > 5000) - (x < 5000) for x in group)
                if diff:
                    label = "minor" if diff * side < 0 else "major"
                    count[label] += 1
                    count[label + "_speech"] += (
                        decisions[i]["chosen"]["communication"] != "silent"
                    )
            count["distance"] += abs(v - 5000) - abs(self.base[i] - 5000)
            count["aware"] += 1
            if not st.get("fixed_stance"):
                count["outside"] += 1
                count["shift"] += v - self.base[i]
        for row in inbox:
            j = row["recipient_id"]
            i = row["source_id"]
            parent = self.parents.get(row.get("upstream_receipt_id"))
            if i == "institution":
                self.parents[row["receipt_id"]] = (j, r)
            if (
                row["kind"] == "relay"
                and parent
                and parent[0] == i
                and parent[1] < r
                and i in self.positions
                and circles[i][0] != circles[j][0]
            ):
                self.paths.append(
                    dict(
                        institution=row["upstream_receipt_id"],
                        leader=i,
                        person=j,
                        round=r,
                        receipt=row["receipt_id"],
                        arrived=parent[1],
                        reply=decisions[j]["chosen"]["communication"],
                        delta=s["rank"][j].get("turn"),
                    )
                )
        groups = list(by.values())
        means = [mean(g) for g in groups for _ in g]
        count["fixed_aware"] = count["aware"] - count["outside"]
        self.series.append(
            dict(
                round=r,
                **count,
                within=sum(len(g) * pvariance(g) for g in groups) / len(means)
                if means
                else None,
                between=pvariance(means) if means else None,
                distribution=[
                    sum(
                        lo <= v < lo + 2001 if lo == 8000 else lo <= v < lo + 2000
                        for v in valid.values()
                    )
                    for lo in range(0, 10000, 2000)
                ],
                activity=log.get("activity"),
                changed=log.get("changed"),
                backlog=log.get("backlog"),
            )
        )
        summary = dict(log)
        if not text:
            for k in ("daily", "delivered"):
                summary[k] = [
                    {key: v for key, v in m.items() if key not in ("text", "topic")}
                    for m in log.get(k, [])
                ]
        self.logs.append(dict(round=r, log=summary, rank=s["rank"], proposal=records))

    def export(self, emit, c, f, exp, branch, head, interview, person, at):
        from .panel import encode

        iv = []
        for row in c.execute(
            "select data from lab_results where exp=? and branch=? and r<=? and kind='interview34' order by rowid",
            (exp, branch, head),
        ):
            a = json.loads(row[0])
            if (person and a["person"] != person) or (
                at is not None and a["round"] != at
            ):
                continue
            iv.append(
                a
                if interview
                else {
                    k: a.get(k)
                    for k in ("id", "person", "round", "live", "effective", "source")
                }
            )
        for name, data in dict(
            world_plan=self.plan,
            initial_ties=self.initial,
            social_rounds=self.logs,
            case_pool=cases(f),
            interventions=iv,
            evidence34=dict(
                cutoff=head,
                series=self.series,
                paths=self.paths,
                interviews=len(iv),
                live=sum(bool(a["live"]) for a in iv),
                cases=cases(f)["chosen"],
                protocol=self.plan["digest"],
                schema="34.1",
                keys="experiment/branch/round/person，关系 i→j，变化 event 连接事件或决定",
                units="fam/trust/impact/private 0–10000，空缺不补0。distribution 每2000基点一组，末组含10000。within/between 按获知者人数加权方差。",
            ),
        ).items():
            emit(name + ".json", encode(data))
