"""Research projections. Read only lineage-bounded data, never expose credentials."""

import json
from education.fisherlab.commands import payload_digest
from education.fisherlab.queries import lineage
from education.fisherlab.formal_bridge import probe_formal_status
from wfl_engine.fisherlab.policy import BUILTIN_MECHANISMS


def trace(c, exp, branch, limit, receipt):
    path = []
    while receipt and limit > 0:
        found = None
        for b, cap in lineage(c, exp, branch, limit):
            found = c.execute(
                "select * from fl_receipts where experiment_id=? and branch_id=? and receipt_id=? and round<=?",
                (exp, b, receipt, cap),
            ).fetchone()
            if found:
                break
        if not found:
            break
        path.append(dict(found))
        receipt = found["upstream_receipt_id"]
        limit = found["round"] - 1
    return path[::-1]


def group_stats(c, exp, sv):
    rows = c.execute(
        """select p.community_id,count(*),sum(i.status in ('responded','partial')) from fl_survey_invites i
                     join fl_profiles p on p.person_id=i.person_id and p.experiment_id=?
                     where i.survey_id=? group by p.community_id""",
        (exp, sv),
    ).fetchall()
    if any(n < 5 or k < 5 or 0 < n - k < 5 for _, n, k in rows):
        return {}
    return {g: [n, k] for g, n, k in rows}


def research_index(c, exp, b, r, frame, series, proof):
    checkpoints = []
    events = []
    for br, cap in reversed(list(lineage(c, exp, b, r))):
        checkpoints.extend(
            dict(x)
            for x in c.execute(
                "select round,digest from fl_checkpoints where experiment_id=? and branch_id=? and round<=? order by round",
                (exp, br, cap),
            )
        )
        spec = c.execute(
            "select fork_round,locked_config_json from fl_worlds where experiment_id=? and branch_id=?",
            (exp, br),
        ).fetchone()
        if spec[0] is not None and spec[0] <= cap:
            events.append(
                dict(round=spec[0], config_digest=payload_digest(json.loads(spec[1])))
            )
    status = probe_formal_status() if proof else {}
    manifest = status.get("manifest") or {}
    total = sum(m["total_n"] for m in series)
    proportions = (
        {
            k: sum(m.get(k, 0) for m in series) / total
            for k in ("rule_n", "model_n", "fallback_n")
        }
        if total
        else {}
    )
    return dict(
        checkpoints=checkpoints,
        forks=events,
        source_proportions=proportions,
        theory_definitions=[
            BUILTIN_MECHANISMS[x["id"]]
            for x in frame["locked_plan"]
            if x["id"] in BUILTIN_MECHANISMS
        ],
        current_manifest_hash=status.get("manifest_hash"),
        local_proof_catalog=manifest,
        formal_note="清单反映本机当前构建，实际执行版本见逐轮证据。",
        method="固定种子。抽样概率倒数为基础权重。调查误差分解采用同一时点、同一总体的 Q3 五级量表。公开版不含个人明细和资料原文。",
        reproducibility="可核对摘要与汇总。完整复现需保留本机政策和干预记录。在线生成存在随机性。",
    )


def highlights(c, exp, b, r, only=0):
    items = []
    first = {}
    for br, cap in reversed(list(lineage(c, exp, b, r))):
        for row in c.execute(
            """select p.community_id,min(q.round) from fl_receipts q join fl_profiles p on p.experiment_id=q.experiment_id and p.person_id=q.recipient_id
          where q.experiment_id=? and q.branch_id=? and q.round<=? and q.channel!='service' group by p.community_id""",
            (exp, br, cap),
        ):
            first.setdefault(row[0], row[1])
        for t, count in c.execute(
            """select q.round,count(*) from fl_receipts q
            join fl_profiles p on p.experiment_id=q.experiment_id and p.person_id=q.recipient_id
            join fl_profiles s on s.experiment_id=q.experiment_id and s.person_id=q.source_id
            where q.experiment_id=? and q.branch_id=? and q.round<=? and q.channel='social' and p.community_id<>s.community_id group by q.round""",
            (exp, br, cap),
        ):
            items.append((t, f"跨社区送达 {count} 次"))
        for t, raw in c.execute(
            "select round,metrics_json from fl_round_deltas where experiment_id=? and branch_id=? and round<=?",
            (exp, br, cap),
        ):
            m = json.loads(raw)
            if m.get("capacity_saturated"):
                items.append((t, f"办理容量已用满，仍有 {m['applied_n']} 人在排队"))
        for t, stamp, data in c.execute(
            "select r,stamp,data from lab_ops where exp=? and branch=? and r<=?",
            (exp, br, cap),
        ):
            items.append(
                (t, f"研究者介入 {len(json.loads(data))} 项 · {stamp[:19]} UTC")
            )
    for g, t in first.items():
        items.append((t, f"社区 {int(g[1:]) + 1} 首次收到消息"))
    return [
        dict(r=t, text=msg, origin="fact", id=None)
        for t, msg in items
        if not only or t == only
    ]
